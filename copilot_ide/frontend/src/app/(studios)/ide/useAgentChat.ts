"use client";
import { useEffect, useRef } from 'react';
import { useRouter } from 'next/navigation';
import { detectTargetFilename } from '../../components/ui/markdown/CodeBlock';
import { parseDiffBlocks } from '@/lib/diff';
import { errorDetail } from '@/lib/api';
import { applySlashSideEffects, resolveSlashInput } from '@/lib/slashCommands';
import type { IdeProps } from './IdeContext';
import type { IdeStore } from './useIdeStore';
import type { EditorApi } from './useEditorActions';
import type { ProjectApi } from './useProjectActions';
import type { TerminalApi } from './useTerminalActions';
import type { AgentMessage, AgentPatchItem, AgentTurnMeta, PermissionMode } from './types';
import type { ContextFileItem } from '../../components/workspace/ContextFileChips';
import { readChat, writeChat, WELCOME_MESSAGE } from './chatHistory';

let messageCount = 0;
const messageId = (role: string) => `${role}-${Date.now()}-${++messageCount}`;
const MODE_ORDER: PermissionMode[] = ['approval', 'auto_edit', 'full_auto'];

/* -- Agent chat: context files, file suggestions, harness SSE, diff review & undo - */
export function useAgentChat(ide: IdeProps & IdeStore & EditorApi & ProjectApi & TerminalApi) {
  const router = useRouter();
  const pendingPromptConsumedRef = useRef(false);
  const {
    activeTab,
    activeTabPath,
    agentAbortRef,
    agentInput,
    agentLoading,
    agentMessages,
    apiBase,
    applyPersistedEdit,
    autoApplyEdits,
    chatProjectKey,
    chatScrollRef,
    contextFiles,
    currentProjectPath,
    fetchProjectsAndTree,
    githubRepoInfo,
    handleApplyCodeToEditor,
    handleApplyDiff,
    handleCloseTab,
    handleCreateAndOpenFile,
    handleOpenFile,
    healActionsRef,
    includeFileContext,
    openScratchTab,
    openTabs,
    permissionMode,
    revertPersistedChanges,
    selectedModel,
    setAgentInput,
    setAgentLoading,
    setAgentMessages,
    setChatProjectKey,
    setContextFiles,
    setDismissedHealPreviewPaths,
    setEditorContent,
    setHealApplying,
    setOpenTabs,
    setPendingHealPatches,
    setPermissionMode,
    setSuggestedFiles,
    editorContent,
  } = ide;

  const { isGitHubWorkspace } = ide;
  const projectKey = isGitHubWorkspace && githubRepoInfo ? `github:${githubRepoInfo.full_name}` : currentProjectPath;
  if (projectKey !== chatProjectKey) {
    setChatProjectKey(projectKey);
    // Opening the first folder keeps a chat started before it; otherwise load that project's chat
    const keepCurrent = chatProjectKey === '' && agentMessages.some(m => m.role === 'user');
    setAgentMessages(readChat(projectKey) ?? (keepCurrent ? agentMessages : [WELCOME_MESSAGE]));
  }

  // Pull cross-surface CLI/Web history from <workspace>/.archon/session.json when opening a folder
  useEffect(() => {
    if (!currentProjectPath || isGitHubWorkspace) return;
    let cancelled = false;
    fetch(`${apiBase}/api/platform/session`)
      .then(r => (r.ok ? r.json() : null))
      .then(data => {
        if (cancelled) return;
        const serverMsgs = data?.session?.chat_history;
        if (Array.isArray(serverMsgs) && serverMsgs.length > 0 && !readChat(projectKey)) {
          const restored: AgentMessage[] = serverMsgs
            .filter((m: { role?: string; content?: string }) => m && m.role && typeof m.content === 'string')
            .map((m: { role: string; content: string }, i: number) => ({
              id: `session-${i}`,
              role: m.role === 'assistant' ? 'assistant' : 'user',
              content: m.content,
            }));
          if (restored.length > 0) setAgentMessages(restored);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [apiBase, currentProjectPath, isGitHubWorkspace, projectKey, setAgentMessages]);

  useEffect(() => {
    if (!agentLoading) {
      writeChat(chatProjectKey, agentMessages);
      if (currentProjectPath && !isGitHubWorkspace && chatProjectKey === currentProjectPath) {
        const keep = agentMessages
          .filter(m => m.id !== WELCOME_MESSAGE.id)
          .slice(-100)
          .map(m => ({ role: m.role, content: m.content }));
        fetch(`${apiBase}/api/platform/session`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            workspace_path: currentProjectPath,
            active_model: selectedModel,
            chat_history: keep,
          }),
        }).catch(() => {});
      }
    }
  }, [agentMessages, agentLoading, apiBase, chatProjectKey, currentProjectPath, isGitHubWorkspace, selectedModel]);

  // Sync initial permission_mode from ~/.archon/config.toml
  useEffect(() => {
    let cancelled = false;
    fetch(`${apiBase}/api/platform/config`)
      .then(r => (r.ok ? r.json() : null))
      .then(data => {
        const mode = data?.config?.permission_mode;
        if (!cancelled && (mode === 'approval' || mode === 'auto_edit' || mode === 'full_auto')) {
          setPermissionMode(mode);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase]);

  const handleCyclePermissionMode = (explicit?: PermissionMode) => {
    const idx = MODE_ORDER.indexOf(permissionMode);
    const next = explicit ?? MODE_ORDER[(idx + 1) % MODE_ORDER.length];
    setPermissionMode(next);
    fetch(`${apiBase}/api/platform/config`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ permission_mode: next }),
    }).catch(() => {});
  };

  // A reply still streaming for the previous project (or after leaving the IDE) is dropped
  useEffect(() => () => agentAbortRef.current?.abort(), [chatProjectKey, agentAbortRef]);

  const handleAddContextFile = async (path: string, name?: string) => {
    if (contextFiles.some(f => f.path === path)) return;
    const fileName = name || path.split('/').pop() || path;
    const item: ContextFileItem = { path, name: fileName };
    setContextFiles(prev => [...prev, item]);

    try {
      const res = await fetch(`${apiBase}/api/workspace/file?path=${encodeURIComponent(path)}`);
      if (res.ok) {
        const data = await res.json();
        setContextFiles(prev => prev.map(f => f.path === path ? { ...f, content: data.content } : f));
      }
    } catch (e) {
      console.error("Failed to read context file content", e);
    }
  };

  const handleRemoveContextFile = (path: string) => {
    setContextFiles(prev => prev.filter(f => f.path !== path));
  };

  // Debounced 95/2 Rule Pre-Prompt Suggestion via OmniKey
  useEffect(() => {
    const trimmed = agentInput.trim();
    const words = trimmed.split(/\s+/).filter(Boolean);

    // Fire after 1+ words with at least 3 chars AND 1.5s pause
    if (words.length < 1 || trimmed.length < 3) {
      setSuggestedFiles([]);
      return;
    }

    const timer = setTimeout(async () => {
      try {
        const activeTab = openTabs.find(t => t.path === activeTabPath);
        const res = await fetch(`${apiBase}/api/agent/suggest-files`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            prompt: trimmed,
            active_file_path: activeTab?.path || null,
            attached_files: contextFiles.map(c => c.path)
          })
        });
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data.suggestions)) {
            setSuggestedFiles(data.suggestions);
          }
        }
      } catch (err) {
        console.error("Failed to fetch file suggestions", err);
      }
    }, 1500);

    return () => clearTimeout(timer);
  }, [agentInput, activeTabPath, contextFiles, apiBase, openTabs, setSuggestedFiles]);

  // Auto-scroll chat
  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [agentMessages, chatScrollRef]);

  const pendingReply = (): AgentMessage => ({
    id: messageId('assistant'),
    role: 'assistant',
    content: '',
    status: includeFileContext && activeTab ? `Inspecting ${activeTab.name} & generating response...` : 'Connecting to Archon Agent...',
  });

  // Send Archon Agent Message (Multi-turn SSE Stream with Line-Buffer & ID-based state)
  const handleSendAgentMessage = async (customPrompt?: string) => {
    const textToSend = customPrompt || agentInput;
    if (!textToSend.trim() || agentLoading) return;

    const trimmed = textToSend.trim();
    if (trimmed.startsWith('/')) {
      const action = resolveSlashInput(trimmed);
      if (action && action.kind === 'navigate') {
        applySlashSideEffects(action);
        setAgentInput('');
        router.push(action.href);
        return;
      }
    }

    // Record exactly which files go with this message
    const context = [
      ...(includeFileContext && activeTab ? [{ path: activeTab.path, name: activeTab.name }] : []),
      ...contextFiles.filter(f => f.path !== activeTab?.path).map(f => ({ path: f.path, name: f.name })),
    ];
    const userMsg: AgentMessage = { id: messageId('user'), role: 'user', content: textToSend, context: context.length ? context : undefined };
    const assistantMsg = pendingReply();

    const newHistory = [...agentMessages, userMsg];
    setAgentMessages(prev => [...prev, userMsg, assistantMsg]);
    setAgentInput('');
    setSuggestedFiles([]);
    await streamReply(newHistory, assistantMsg.id);
  };

  // Ask again for the reply to the last message (same files, as they are now)
  const handleRetryAgentMessage = (assistantMsgId: string) => {
    if (agentLoading) return;
    const at = agentMessages.findIndex(m => m.id === assistantMsgId);
    const userAt = agentMessages.slice(0, at).map(m => m.role).lastIndexOf('user');
    if (at < 0 || userAt < 0) return;
    const history = agentMessages.slice(0, userAt + 1);
    const assistantMsg = pendingReply();
    setAgentMessages([...history, assistantMsg]);
    streamReply(history, assistantMsg.id);
  };

  const handleStopAgent = () => agentAbortRef.current?.abort();

  const handleNewChat = () => {
    agentAbortRef.current?.abort();
    setAgentMessages([WELCOME_MESSAGE]);
  };

  const _applyPatchesToDiskAndTabs = async (patches: AgentPatchItem[], msgId?: string) => {
    if (!patches.length) return;
    setHealApplying(true);
    try {
      const res = await fetch(`${apiBase}/api/agent/apply-batch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ patches }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setPendingHealPatches([]);
        setDismissedHealPreviewPaths([]);
        for (const p of patches) {
          setOpenTabs(prev => {
            const exists = prev.find(t => t.path === p.path);
            if (exists) {
              return prev.map(t => (t.path === p.path ? { ...t, content: p.after, original: p.after } : t));
            }
            return [...prev, { path: p.path, name: p.name, content: p.after, original: p.after }];
          });
          if (activeTabPath === p.path) setEditorContent(p.after);
        }
        await fetchProjectsAndTree();
        window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
        if (msgId) {
          setAgentMessages(prev =>
            prev.map(m =>
              m.id === msgId && m.agentTurn
                ? { ...m, agentTurn: { ...m.agentTurn, applied: true, undo_id: data.undo_id ?? m.agentTurn.undo_id } }
                : m,
            ),
          );
        }
      }
    } finally {
      setHealApplying(false);
    }
  };

  const handleAcceptTurnPatches = async (msgId: string) => {
    const msg = agentMessages.find(m => m.id === msgId);
    const patches = msg?.agentTurn?.patches || [];
    await _applyPatchesToDiskAndTabs(patches, msgId);
  };

  const handleRejectTurnPatches = (msgId: string) => {
    setPendingHealPatches([]);
    setDismissedHealPreviewPaths([]);
    setAgentMessages(prev =>
      prev.map(m => (m.id === msgId && m.agentTurn ? { ...m, agentTurn: { ...m.agentTurn, rejected: true } } : m)),
    );
  };

  const handleUndoAgentTurn = async (msgId: string, undoId?: string | null) => {
    try {
      const res = await fetch(`${apiBase}/api/agent/undo`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ undo_id: undoId || null }),
      });
      if (!res.ok) return;
      const data = await res.json();
      const entries: Array<{ path: string; operation: 'create' | 'modify'; before: string }> =
        data?.checkpoint?.entries || [];
      for (const e of entries) {
        if (e.operation === 'create') {
          handleCloseTab(e.path);
        } else {
          setOpenTabs(prev =>
            prev.map(t => (t.path === e.path ? { ...t, content: e.before, original: e.before } : t)),
          );
          if (activeTabPath === e.path) setEditorContent(e.before);
        }
      }
      await fetchProjectsAndTree();
      window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
      setAgentMessages(prev =>
        prev.map(m => (m.id === msgId && m.agentTurn ? { ...m, agentTurn: { ...m.agentTurn, undone: true } } : m)),
      );
    } catch {}
  };

  const streamReply = async (newHistory: AgentMessage[], assistantMsgId: string) => {
    const controller = new AbortController();
    agentAbortRef.current = controller;
    setAgentLoading(true);
    let streamedResponse = '';
    let harnessHandledTurn = false;

    try {
      const activeTab = openTabs.find(t => t.path === activeTabPath);
      const res = await fetch(`${apiBase}/api/agent/chat`, {
        method: 'POST',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          messages: newHistory.map(m => ({ role: m.role, content: m.content })),
          active_file_path: includeFileContext && activeTab ? activeTab.path : null,
          active_file_content: includeFileContext && activeTab ? editorContent : null,
          context_files: contextFiles.map(cf => ({ path: cf.path, content: cf.content })),
          model: selectedModel,
          permission_mode: permissionMode,
          use_harness: true,
        })
      });

      if (!res.ok) {
        const detail = errorDetail(await res.text());
        setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? { ...m, content: `❌ **Error:** The agent service answered ${res.status}. ${detail}`, status: undefined } : m));
        if (agentAbortRef.current === controller) agentAbortRef.current = null;
        setAgentLoading(false);
        return;
      }

      const reader = res.body?.getReader();
      const decoder = new TextDecoder();
      let lineBuffer = '';

      if (reader) {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          lineBuffer += decoder.decode(value, { stream: true });
          const lines = lineBuffer.split('\n');
          lineBuffer = lines.pop() || '';

          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (line.startsWith('data: ')) {
              try {
                const data = JSON.parse(line.slice(6));
                
                // RAG Source Citations event
                if (data.rag_sources) {
                  setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? {
                    ...m,
                    rag_sources: data.rag_sources,
                    status: 'Synthesizing solution with retrieved documentation...'
                  } : m));
                }

                // Synaptic Flow Trace event
                if (data.flow_sequence && data.flow_steps) {
                  setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? {
                    ...m,
                    flowSequence: data.flow_sequence,
                    flowSteps: data.flow_steps,
                  } : m));
                }

                // Harness tool progress event
                if (data.tool_event) {
                  const ev = data.tool_event as { tool?: string; status?: string; summary?: string };
                  setAgentMessages(prev => prev.map(m => {
                    if (m.id !== assistantMsgId) return m;
                    const steps = [...(m.toolSteps || [])];
                    if (ev.status === 'done' || ev.status === 'error') {
                      steps.push({ tool: ev.tool || 'tool', summary: ev.summary || '', ok: ev.status === 'done' });
                    }
                    return { ...m, status: ev.summary || m.status, toolSteps: steps };
                  }));
                }

                // Harness structured turn completion (multi-file patches, undo_id, proposed commands)
                if (data.agent_turn) {
                  harnessHandledTurn = true;
                  const turn = data.agent_turn as AgentTurnMeta;
                  setAgentMessages(prev =>
                    prev.map(m => (m.id === assistantMsgId ? { ...m, agentTurn: turn, status: undefined } : m)),
                  );
                  const patches = turn.patches || [];
                  if (patches.length > 0 && turn.applied) {
                    for (const p of patches) {
                      const existing = openTabs.find(t => t.path === p.path);
                      if (existing) {
                        setOpenTabs(prev =>
                          prev.map(t => (t.path === p.path ? { ...t, content: p.after, original: p.after } : t)),
                        );
                        if (activeTabPath === p.path) setEditorContent(p.after);
                      }
                    }
                    void fetchProjectsAndTree();
                    window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
                  } else if (patches.length > 0 && !turn.applied) {
                    patches.forEach(p => { openScratchTab(p.path, p.name, p.before); });
                    setDismissedHealPreviewPaths([]);
                    setPendingHealPatches(
                      patches.map(p => ({
                        path: p.path,
                        name: p.name,
                        operation: p.operation,
                        before: p.before,
                        after: p.after,
                        summary: p.summary,
                        status: 'pending',
                      })),
                    );
                    healActionsRef.current = {
                      acceptFile: async (pPath: string, keptText?: string) => {
                        const target = patches.find(p => p.path === pPath);
                        if (!target) return;
                        setHealApplying(true);
                        await applyPersistedEdit(target.path, target.name, target.before, keptText ?? target.after, target.summary);
                        setPendingHealPatches(prev => {
                          const next = prev.map(item => (item.path === pPath ? { ...item, status: 'applied' as const } : item));
                          return next.some(item => item.status === 'pending') ? next : [];
                        });
                        setHealApplying(false);
                      },
                      rejectFile: async (pPath: string) => {
                        setPendingHealPatches(prev => {
                          const next = prev.map(item => (item.path === pPath ? { ...item, status: 'rejected' as const } : item));
                          return next.some(item => item.status === 'pending') ? next : [];
                        });
                      },
                      acceptAll: async () => {
                        await _applyPatchesToDiskAndTabs(patches, assistantMsgId);
                      },
                    };
                  }
                }

                // Token streaming
                if (data.token) {
                  streamedResponse += data.token;
                  setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? {
                    ...m,
                    content: streamedResponse,
                    status: undefined
                  } : m));
                }

                if (data.done) {
                  setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? {
                    ...m,
                    status: undefined
                  } : m));

                  // Legacy fallback if auto-apply ran without structured harness turn
                  if (!harnessHandledTurn && autoApplyEdits) {
                    const diffBlocks = parseDiffBlocks(streamedResponse);
                    if (diffBlocks.length > 0) {
                      handleApplyDiff(streamedResponse, { review: false });
                    } else {
                      const codeMatch = /```(?:[a-zA-Z0-9_-]+)?\n([\s\S]*?)```/.exec(streamedResponse);
                      if (codeMatch && codeMatch[1]) {
                        const detected = detectTargetFilename(codeMatch[1]);
                        const current = activeTab?.name;
                        if (detected && current && detected.toLowerCase() !== current.toLowerCase()) {
                          handleCreateAndOpenFile(detected, codeMatch[1].trim());
                        } else {
                          handleApplyCodeToEditor(codeMatch[1].trim(), { review: false });
                        }
                      }
                    }
                  }
                  break;
                }

                if (data.error) {
                  streamedResponse += `\n\n> ⚠️ **Error:** ${data.error}`;
                  setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? {
                    ...m,
                    content: streamedResponse,
                    status: undefined
                  } : m));
                  break;
                }
              } catch (e) {}
            }
          }
        }
      }
    } catch {
      if (controller.signal.aborted) {
        // Stopped by the user: keep what arrived so far
        setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? { ...m, content: streamedResponse, status: undefined, stopped: true } : m));
      } else {
        setAgentMessages(prev => prev.map(m => m.id === assistantMsgId ? { ...m, content: `❌ **Error:** Lost the connection to the orchestrator service (${apiBase}). Retry, or check it's running.`, status: undefined } : m));
      }
    }
    if (agentAbortRef.current === controller) agentAbortRef.current = null;
    setAgentLoading(false);
  };

  // Consume a pending free-form prompt handed off from the Home "/" prompt bar
  useEffect(() => {
    if (pendingPromptConsumedRef.current || typeof window === 'undefined') return;
    let pending: string | null = null;
    try {
      pending = window.sessionStorage.getItem('archon:pendingIdePrompt');
      if (pending) window.sessionStorage.removeItem('archon:pendingIdePrompt');
    } catch {
      pending = null;
    }
    if (pending && pending.trim()) {
      pendingPromptConsumedRef.current = true;
      void handleSendAgentMessage(pending);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    handleAddContextFile,
    handleRemoveContextFile,
    handleSendAgentMessage,
    handleRetryAgentMessage,
    handleStopAgent,
    handleNewChat,
    handleCyclePermissionMode,
    handleAcceptTurnPatches,
    handleRejectTurnPatches,
    handleUndoAgentTurn,
  };
}

export type AgentApi = ReturnType<typeof useAgentChat>;
