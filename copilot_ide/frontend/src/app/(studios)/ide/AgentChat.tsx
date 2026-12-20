"use client";
import React, { useState } from 'react';
import { Icons, Glyph } from '../../components/ui/Icons';
import { FormattedMarkdown } from '../../components/ui/markdown/FormattedMarkdown';
import { detectTargetFilename } from '../../components/ui/markdown/CodeBlock';
import ContextFileChips from '../../components/workspace/ContextFileChips';
import { useIde } from './IdeContext';
import { ResizeHandle, usePanelSize } from '../../components/ui/ResizeHandle';
import { ConformancePanel } from './ConformancePanel';

/* -- Agent chat panel - */
export function AgentChat() {
  const {
    activeChatThreadId,
    activeTab,
    agentEdits,
    agentInput,
    agentInputRef,
    handleDeleteChatThread,
    handleNewChat,
    handleRetryAgentMessage,
    handleSelectChatThread,
    handleStopAgent,
    agentLoading,
    agentMessages,
    apiBase,
    autoApplyEdits,
    chatScrollRef,
    chatThreads,
    contextFiles,
    fetchApiKeyStatus,
    handleAddContextFile,
    handleApplyCodeToEditor,
    handleApplyDiff,
    handleAcceptTurnPatches,
    handleCreateAndOpenFile,
    handleCyclePermissionMode,
    handleRejectTurnPatches,
    handleRemoveContextFile,
    handleRunTerminalCommand,
    handleSendAgentMessage,
    handleUndoAgentTurn,
    includeFileContext,
    loadingChatHistory,
    openTabs,
    permissionMode,
    revertAgentEdit,
    rightPanelTab,
    setRightPanelTab,
    setShowChatHistory,
    showChatHistory,
    isDraggingOverChat,
    knowledgeGraphData,
    models,
    selectedModel,
    setActiveFlowSequence,
    setActiveFlowSteps,
    setAgentInput,
    setAutoApplyEdits,
    setIncludeFileContext,
    setIsDraggingOverChat,
    setKnowledgeGraphData,
    setSelectedModel,
    setShowApiKeysModal,
    setShowKnowledgeGraph,
    setSuggestedFiles,
    suggestedFiles,
    violationMarkers,
  } = useIde();
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const lastReplyId = [...agentMessages].reverse().find(m => m.role === 'assistant')?.id;
  const copyMessage = async (id: string, content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedId(id);
      setTimeout(() => setCopiedId(c => (c === id ? null : c)), 1500);
    } catch {
      // clipboard blocked: nothing to show
    }
  };
  const panel = usePanelSize('ide.chat', { initial: 380, min: 300, max: 760 });

  return (
    <>
      <ResizeHandle
        edge="left"
        label="Resize agent chat"
        size={panel.size}
        min={300}
        max={() => Math.min(760, window.innerWidth * 0.5)}
        onResize={panel.setSize}
        onReset={panel.reset}
      />
      {/* ── 4. Archon Agent Chat Panel (Right, resizable) ─────────── */}
      <div style={{ width: panel.size }} className="bg-surface border-l border-line-subtle flex flex-col flex-shrink-0 overflow-hidden select-none relative">
        
        {/* Single Crisp Header Bar: Agent | Conformance + New Chat */}
        <div className="h-[38px] flex items-stretch flex-shrink-0 border-b border-line-subtle bg-canvas text-xs font-mono select-none">
          <button
            onClick={() => setRightPanelTab('agent')}
            className={`flex-1 flex items-center justify-center gap-1.5 cursor-pointer border-b-2 transition-all ${
              rightPanelTab === 'agent'
                ? 'text-accent-fg border-accent bg-surface font-semibold'
                : 'text-fg-subtle border-transparent hover:text-fg hover:bg-surface/40'
            }`}
          >
            <Icons.ArchonAI />
            <span>Agent</span>
          </button>
          <button
            onClick={() => setRightPanelTab('conformance')}
            className={`flex-1 flex items-center justify-center gap-1.5 cursor-pointer border-b-2 transition-all ${
              rightPanelTab === 'conformance'
                ? 'text-accent-fg border-accent bg-surface font-semibold'
                : 'text-fg-subtle border-transparent hover:text-fg hover:bg-surface/40'
            }`}
          >
            <Icons.Conformance />
            <span>Conformance</span>
            {violationMarkers.length > 0 && (
              <span className="px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-accent/15 text-accent-fg border border-accent/35">
                {violationMarkers.length}
              </span>
            )}
          </button>
          {rightPanelTab === 'agent' && (
            <>
              <button
                onClick={() => setShowChatHistory(!showChatHistory)}
                title="Saved chat history"
                aria-label="Saved chat history"
                aria-pressed={showChatHistory}
                className={`px-2.5 border-l border-line-subtle cursor-pointer flex items-center gap-1 flex-shrink-0 transition-colors ${
                  showChatHistory
                    ? 'text-accent-fg bg-surface font-semibold'
                    : 'text-fg-subtle hover:text-fg-soft hover:bg-surface/60'
                }`}
              >
                <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                  <path d="M3 3v5h5" />
                  <path d="M12 7v5l3 2" />
                </svg>
                {chatThreads.length > 0 && (
                  <span className="text-[10px] tabular-nums">{chatThreads.length}</span>
                )}
              </button>
              <button
                onClick={handleNewChat}
                title="New chat (saves current thread to History)"
                aria-label="New chat"
                className="px-2.5 text-fg-subtle hover:text-fg-soft hover:bg-surface/60 border-l border-line-subtle cursor-pointer flex items-center justify-center flex-shrink-0"
              >
                <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <line x1="12" y1="5" x2="12" y2="19" />
                  <line x1="5" y1="12" x2="19" y2="12" />
                </svg>
              </button>
            </>
          )}
        </div>

        {/* Inline Saved Chat History Drawer */}
        {rightPanelTab === 'agent' && showChatHistory && (
          <div className="bg-canvas border-b border-line-subtle max-h-[260px] flex flex-col flex-shrink-0 select-text">
            <div className="px-3 py-2 flex items-center justify-between border-b border-line-subtle text-xs">
              <span className="font-mono font-semibold text-fg-muted">Chat History</span>
              <button
                type="button"
                onClick={handleNewChat}
                className="px-2 py-0.5 rounded-control border border-line text-accent-fg hover:bg-surface cursor-pointer font-mono"
              >
                + New chat
              </button>
            </div>
            <div className="overflow-y-auto custom-scrollbar divide-y divide-line-subtle/60">
              {loadingChatHistory ? (
                <div className="px-3 py-4 text-xs text-fg-subtle font-mono">Loading history…</div>
              ) : chatThreads.length === 0 ? (
                <div className="px-3 py-4 text-xs text-fg-subtle font-mono">No saved chats for this repository yet.</div>
              ) : (
                chatThreads.map(thread => {
                  const active = thread.id === activeChatThreadId;
                  const relDate = new Date(thread.updated_at * 1000).toLocaleString([], {
                    month: 'short',
                    day: 'numeric',
                    hour: '2-digit',
                    minute: '2-digit',
                  });
                  return (
                    <div
                      key={thread.id}
                      className={`px-3 py-2 flex items-start justify-between gap-2 transition-colors ${
                        active ? 'bg-selected/70' : 'hover:bg-surface/80'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => void handleSelectChatThread(thread.id)}
                        className="flex-1 min-w-0 text-left cursor-pointer"
                      >
                        <div className={`text-xs font-medium truncate ${active ? 'text-accent-fg' : 'text-fg-soft'}`}>
                          {thread.title}
                        </div>
                        <div className="text-[10px] font-mono text-fg-subtle mt-0.5 flex items-center gap-2">
                          <span>{thread.message_count} msg</span>
                          <span>·</span>
                          <span>{relDate}</span>
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDeleteChatThread(thread.id)}
                        title="Delete chat thread"
                        aria-label={`Delete ${thread.title}`}
                        className="p-1 text-fg-subtle hover:text-danger-fg cursor-pointer flex-shrink-0"
                      >
                        <Icons.Trash />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* Conformance overlay keeps AgentChat mounted underneath so chat history is preserved */}
        {rightPanelTab === 'conformance' && (
          <div className="absolute inset-x-0 bottom-0 top-[38px] z-20 bg-surface flex flex-col min-h-0 select-text">
            <ConformancePanel />
          </div>
        )}

        {/* Agent edits applied this session, newest first, each revertible */}
        {agentEdits.length > 0 && (
          <details className="px-3 py-1.5 bg-surface border-b border-line-subtle text-xs">
            <summary className="cursor-pointer text-fg-muted select-none">
              Edits this session ({agentEdits.length})
            </summary>
            <ul className="mt-1.5 space-y-1 max-h-[140px] overflow-y-auto custom-scrollbar">
              {[...agentEdits].reverse().map(edit => {
                const tab = openTabs.find(t => t.path === edit.path);
                const canRevert = !edit.reverted && tab?.content === edit.after;
                const why = !tab
                  ? `Open ${edit.name} to revert this edit`
                  : canRevert
                    ? `Restore ${edit.name} to how it was before this edit`
                    : 'The file changed after this edit; use Ctrl+Z in the editor';
                return (
                  <li key={edit.id} className="flex items-center justify-between gap-2">
                    <span className="truncate" title={edit.path}>
                      <span className="font-mono text-fg-soft">{edit.name}</span>
                      <span className="text-fg-subtle"> · {edit.summary}</span>
                    </span>
                    {edit.reverted ? (
                      <span className="text-fg-subtle flex-shrink-0">Reverted</span>
                    ) : (
                      <button
                        onClick={() => revertAgentEdit(edit.id)}
                        disabled={!canRevert}
                        title={why}
                        className="flex-shrink-0 px-2 py-0.5 rounded-control border border-line text-fg-soft hover:border-danger/50 hover:text-danger-fg disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                      >
                        Revert
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </details>
        )}

        <div ref={chatScrollRef} className="flex-1 overflow-y-auto p-3.5 space-y-4 custom-scrollbar select-text">
          {agentMessages.map((msg) => (
            <div
              key={msg.id}
              className={`p-3 rounded-panel border text-sm font-mono leading-relaxed select-text transition-all ${
                msg.role === 'user'
                  ? 'bg-raised border-line-strong text-fg'
                  : 'bg-surface border-line-subtle text-fg-soft'
              }`}
            >
              <div className="flex items-center justify-between mb-1.5 text-xs font-mono font-bold select-none border-b border-line-subtle/60 pb-1">
                {msg.role === 'user' ? (
                  <span className="text-accent-fg flex items-center gap-1.5">
                    <Icons.User />
                    <span>Developer</span>
                  </span>
                ) : (
                  <span className="text-success flex items-center gap-1.5">
                    <Icons.ArchonAI />
                    <span>Archon Agent</span>
                  </span>
                )}

                <span className="flex items-center gap-1 ml-auto mr-2 font-normal">
                  {msg.stopped && <span className="text-warning-fg">Stopped</span>}
                  {!msg.status && msg.content && msg.id !== 'welcome' && (
                    <button
                      onClick={() => copyMessage(msg.id, msg.content)}
                      aria-label="Copy message"
                      title="Copy message"
                      className="px-1.5 py-0.5 rounded-control text-fg-subtle hover:text-fg-soft hover:bg-overlay cursor-pointer"
                    >
                      {copiedId === msg.id ? 'Copied' : <Icons.Copy />}
                    </button>
                  )}
                  {msg.role === 'assistant' && msg.id === lastReplyId && msg.id !== 'welcome' && !agentLoading && (
                    <button
                      onClick={() => handleRetryAgentMessage(msg.id)}
                      aria-label="Retry reply"
                      title="Ask again"
                      className="px-1.5 py-0.5 rounded-control text-fg-subtle hover:text-fg-soft hover:bg-overlay cursor-pointer"
                    >
                      <Icons.Refresh />
                    </button>
                  )}
                </span>
                {msg.status ? (
                  <span className="text-xs text-accent-fg font-mono flex items-center gap-1.5 animate-pulse">
                    <span className="w-1.5 h-1.5 rounded-full bg-accent-fg" />
                    <span>{msg.status}</span>
                  </span>
                ) : msg.role === 'assistant' && msg.content.includes('```') && (
                  <button
                    onClick={() => {
                      const codeMatch = /```(?:[a-zA-Z0-9_-]+)?\n([\s\S]*?)```/.exec(msg.content);
                      if (codeMatch && codeMatch[1]) {
                        const detected = detectTargetFilename(codeMatch[1]);
                        const current = activeTab?.name;
                        if (detected && current && detected.toLowerCase() !== current.toLowerCase()) {
                          handleCreateAndOpenFile(detected, codeMatch[1].trim());
                        } else {
                          handleApplyCodeToEditor(codeMatch[1].trim());
                        }
                      }
                    }}
                    className="text-accent-fg hover:text-[#93c5fd] bg-selected/70 hover:bg-selected px-2 py-0.5 rounded-control text-xs font-mono flex items-center gap-1 border border-accent/30 cursor-pointer"
                  >
                    <Icons.Sparkles />
                    <span>Apply Code</span>
                  </button>
                )}
              </div>

              {/* ── RAG Citations with Interactive Hover Tooltip ──── */}
              {msg.rag_sources && msg.rag_sources.length > 0 && (
                <div className="mb-3 p-2 bg-canvas border border-line-subtle rounded-panel">
                  <div className="flex items-center gap-1.5 mb-1 text-xs font-mono text-fg-subtle uppercase tracking-wider font-semibold select-none">
                    <Icons.Book />
                    <span>Retrieved Enterprise API Sources (Hybrid RAG):</span>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {msg.rag_sources.map((src, sIdx) => (
                      <div key={sIdx} className="relative group/src">
                        <div className="flex items-center gap-1.5 px-2 py-0.5 rounded-control bg-success/10 border border-success/30 text-success text-xs font-mono cursor-pointer hover:bg-success/20 transition-colors">
                          <Icons.FileCode />
                          <span>{src.file || src.title}</span>
                          <span className="text-xs bg-success/25 px-1 py-0.2 rounded-control font-bold">{src.score}</span>
                        </div>

                        {/* Hover Popover showing exact extracted chunk */}
                        <div className="absolute left-0 bottom-full mb-1.5 hidden group-hover/src:block z-50 w-[320px] p-3 rounded-panel bg-surface border border-line-strong shadow-raised text-xs font-mono text-fg-soft animate-fade-in pointer-events-auto">
                          <div className="flex justify-between items-center pb-1.5 mb-1.5 border-b border-line-strong">
                            <span className="font-bold text-success truncate max-w-[200px]" title={src.title}>{src.title}</span>
                            <span className="text-xs text-accent-fg font-semibold">Match: {src.score}</span>
                          </div>
                          <div className="text-xs text-fg-subtle mb-1">
                            Source Spec: <span className="text-fg-soft">{src.file}</span>
                          </div>
                          <div className="text-xs text-fg-muted leading-relaxed max-h-[160px] overflow-y-auto custom-scrollbar whitespace-pre-wrap bg-canvas p-2 rounded-control border border-line-subtle">
                            {src.text}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* ── Synaptic Architecture Flow Trace ──────────────── */}
              {msg.flowSequence && msg.flowSequence.length > 0 && (
                <div className="mb-3 p-2.5 bg-canvas border border-warning/30 rounded-panel flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2">
                    <span className="flex h-2 w-2 relative">
                      <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-warning opacity-75"></span>
                      <span className="relative inline-flex rounded-full h-2 w-2 bg-warning"></span>
                    </span>
                    <span className="text-xs font-mono text-fg-soft">
                      Synaptic Path Traced: <strong className="text-warning">{msg.flowSequence.length} nodes</strong> across architecture
                    </span>
                  </div>
                  <button
                    onClick={async () => {
                      if (!knowledgeGraphData) {
                        try {
                          const r = await fetch(`${apiBase}/api/workspace/graph`);
                          if (r.ok) {
                            const d = await r.json();
                            setKnowledgeGraphData(d);
                          }
                        } catch (e) {}
                      }
                      setActiveFlowSequence(msg.flowSequence || null);
                      setActiveFlowSteps(msg.flowSteps || null);
                      setShowKnowledgeGraph(true);
                    }}
                    className="px-2.5 py-1 rounded-control bg-warning/15 hover:bg-warning/25 border border-warning/35 hover:border-warning/60 text-warning-fg text-xs font-mono font-medium flex items-center gap-1.5 transition-all cursor-pointer"
                  >
                    <span><Glyph name="zap" /> Trace Synaptic Path in Graph</span>
                    <span>→</span>
                  </button>
                </div>
              )}

              {msg.context && msg.context.length > 0 && (
                <div className="mb-2 flex flex-wrap items-center gap-1 text-xs font-normal" aria-label="Files sent with this message">
                  <span className="text-fg-subtle">Sent with</span>
                  {msg.context.map(f => (
                    <span key={f.path} title={f.path} className="px-1.5 py-0.5 rounded-control border border-accent/25 bg-accent/10 text-accent-fg">
                      {f.name}
                    </span>
                  ))}
                </div>
              )}
              {msg.toolSteps && msg.toolSteps.length > 0 && (
                <details className="mb-2 text-[11px] font-mono text-fg-subtle bg-canvas/60 border border-line-subtle rounded-control px-2 py-1">
                  <summary className="cursor-pointer select-none">
                    Agent steps ({msg.toolSteps.length})
                  </summary>
                  <ul className="mt-1 space-y-0.5">
                    {msg.toolSteps.map((st, idx) => (
                      <li key={idx} className={st.ok === false ? 'text-warning-fg' : 'text-fg-muted'}>
                        ↳ {st.summary}
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {msg.content ? (
                <FormattedMarkdown
                  content={msg.content}
                  onApplyCode={handleApplyCodeToEditor}
                  onApplyDiff={handleApplyDiff}
                  onCreateNewFile={handleCreateAndOpenFile}
                  activeFileName={activeTab?.name}
                />
              ) : msg.status ? (
                <div className="py-3 flex items-center gap-2.5 text-sm text-fg-subtle font-mono">
                  <div className="w-3.5 h-3.5 border-2 border-line border-t-accent-fg rounded-full animate-spin flex-shrink-0" />
                  <span>{msg.status}</span>
                </div>
              ) : msg.stopped ? (
                <p className="text-sm text-fg-subtle">Stopped before the agent replied. Use Retry to ask again.</p>
              ) : null}

              {msg.agentTurn && (msg.agentTurn.patches.length > 0 || (msg.agentTurn.proposed_commands && msg.agentTurn.proposed_commands.length > 0)) && (
                <div className="mt-2.5 pt-2 border-t border-line-subtle space-y-2 text-xs font-mono">
                  {msg.agentTurn.patches.length > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2 bg-canvas/80 px-2.5 py-1.5 rounded-control border border-line">
                      <span className="text-fg-soft truncate">
                        {msg.agentTurn.undone
                          ? `Reverted ${msg.agentTurn.patches.length} file(s)`
                          : msg.agentTurn.rejected
                            ? `Rejected ${msg.agentTurn.patches.length} file(s)`
                            : msg.agentTurn.applied
                              ? `Applied ${msg.agentTurn.patches.map(p => p.name).join(', ')}`
                              : `Proposed edits: ${msg.agentTurn.patches.map(p => p.name).join(', ')}`}
                      </span>
                      {!msg.agentTurn.undone && !msg.agentTurn.rejected && (
                        <div className="flex items-center gap-1.5">
                          {msg.agentTurn.applied ? (
                            <button
                              onClick={() => handleUndoAgentTurn(msg.id, msg.agentTurn?.undo_id)}
                              className="px-2 py-0.5 rounded-control border border-warning/40 text-warning-fg hover:bg-warning/15 cursor-pointer"
                            >
                              ↩ Undo Turn
                            </button>
                          ) : (
                            <>
                              <button
                                onClick={() => handleAcceptTurnPatches(msg.id)}
                                className="px-2 py-0.5 rounded-control bg-accent-strong hover:bg-accent-hover text-white cursor-pointer"
                              >
                                ✓ Accept All
                              </button>
                              <button
                                onClick={() => handleRejectTurnPatches(msg.id)}
                                className="px-2 py-0.5 rounded-control border border-danger/40 text-danger-fg hover:bg-danger/15 cursor-pointer"
                              >
                                Reject
                              </button>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {msg.agentTurn.proposed_commands && msg.agentTurn.proposed_commands.length > 0 && (
                    <div className="space-y-1">
                      {msg.agentTurn.proposed_commands.map((c, idx) => (
                        <div key={idx} className="flex items-center justify-between gap-2 bg-canvas/80 px-2.5 py-1 rounded-control border border-line">
                          <code className="text-[11px] text-fg-soft truncate">$ {c.command}</code>
                          {c.executed ? (
                            <span className={c.exit_code === 0 ? 'text-success' : 'text-warning-fg'}>
                              exit {c.exit_code ?? 0}
                            </span>
                          ) : (
                            <button
                              onClick={() => handleRunTerminalCommand(c.command)}
                              className="px-2 py-0.5 rounded-control border border-accent/40 text-accent-fg hover:bg-accent/15 cursor-pointer flex-shrink-0"
                            >
                              ▶ Run
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {msg.agentTurn?.telemetry && (
                <div className="mt-2 pt-1.5 border-t border-line-subtle/60 flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-fg-subtle">
                  <span>
                    ↑{msg.agentTurn.telemetry.total_input_tokens.toLocaleString()} ↓
                    {msg.agentTurn.telemetry.total_output_tokens.toLocaleString()} tok ·{' '}
                    {(msg.agentTurn.telemetry.duration_ms / 1000).toFixed(2)}s ·{' '}
                    {msg.agentTurn.telemetry.llm_calls} LLM
                  </span>
                  {msg.agentTurn.telemetry.langsmith?.enabled &&
                    (msg.agentTurn.telemetry.langsmith.url ? (
                      <a
                        href={msg.agentTurn.telemetry.langsmith.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-success-fg hover:underline"
                      >
                        LangSmith ↗
                      </a>
                    ) : (
                      <span className="text-success-fg">
                        LangSmith · {msg.agentTurn.telemetry.langsmith.project || 'archon'}
                      </span>
                    ))}
                </div>
              )}
            </div>
          ))}

          {agentLoading && (
            <div className="p-3 bg-canvas border border-line-subtle rounded-panel text-sm font-mono text-accent-fg flex items-center gap-2 animate-pulse">
              <Icons.Sparkles />
              <span>Archon Agent synthesizing solution...</span>
            </div>
          )}
        </div>

        {activeTab && agentMessages.length <= 1 && (
          <div className="px-3 pt-2 pb-1 bg-canvas flex items-center gap-1.5 overflow-x-auto custom-scrollbar select-none">
            <button
              onClick={() => handleSendAgentMessage(`Refactor ${activeTab.path} to improve code cleanliness, maintainability, and error handling. Output the updated code.`)}
              className="whitespace-nowrap px-2.5 py-1 rounded-full text-xs bg-surface hover:bg-raised text-fg-muted hover:text-fg border border-line transition-colors cursor-pointer"
            >
              Refactor
            </button>
            <button
              onClick={() => handleSendAgentMessage(`Review ${activeTab.path} for any bugs or edge cases, fix them, and provide the updated complete implementation.`)}
              className="whitespace-nowrap px-2.5 py-1 rounded-full text-xs bg-surface hover:bg-raised text-fg-muted hover:text-fg border border-line transition-colors cursor-pointer"
            >
              Fix Bugs
            </button>
            <button
              onClick={() => handleSendAgentMessage(`Explain what ${activeTab.path} does and summarize its key methods.`)}
              className="whitespace-nowrap px-2.5 py-1 rounded-full text-xs bg-surface hover:bg-raised text-fg-muted hover:text-fg border border-line transition-colors cursor-pointer"
            >
              Explain
            </button>
          </div>
        )}

        <div
          className="p-3 border-t border-line-subtle bg-canvas"
          onDragOver={(e) => {
            e.preventDefault();
            setIsDraggingOverChat(true);
          }}
          onDragLeave={() => setIsDraggingOverChat(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDraggingOverChat(false);
            try {
              const dataStr = e.dataTransfer.getData("application/json");
              if (dataStr) {
                const data = JSON.parse(dataStr);
                if (data.path) {
                  handleAddContextFile(data.path, data.name);
                }
              }
            } catch {}
          }}
        >
          <div className="relative border border-line-subtle focus-within:border-line-strong rounded-panel bg-raised/50 transition-all overflow-hidden">
            {activeTab && (
              <div className="px-2.5 pt-2 flex items-center gap-1.5 flex-wrap">
                <button
                  type="button"
                  onClick={() => setIncludeFileContext(!includeFileContext)}
                  title={includeFileContext ? `Included in context: ${activeTab.path} (click to detach)` : `Attach ${activeTab.path} to context`}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-control text-[11px] font-mono border cursor-pointer transition-colors max-w-full ${
                    includeFileContext
                      ? 'bg-accent/10 border-accent/30 text-accent-fg'
                      : 'bg-canvas border-line text-fg-subtle hover:text-fg-muted'
                  }`}
                >
                  <Icons.FileCode />
                  <span className="truncate max-w-[180px]">{includeFileContext ? activeTab.name : `Attach ${activeTab.name}`}</span>
                  {includeFileContext && <span className="opacity-70 ml-0.5">×</span>}
                </button>
              </div>
            )}
            <ContextFileChips
              contextFiles={contextFiles}
              onRemoveFile={handleRemoveContextFile}
              suggestedFiles={suggestedFiles}
              onAddSuggestedFile={(sug) => {
                handleAddContextFile(sug.path);
                setSuggestedFiles(prev => prev.filter(s => s.path !== sug.path));
              }}
              isDraggingOver={isDraggingOverChat}
            />
            <textarea
              ref={agentInputRef}
              value={agentInput}
              onChange={(e) => setAgentInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Tab' && e.shiftKey) {
                  e.preventDefault();
                  handleCyclePermissionMode();
                  return;
                }
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  handleSendAgentMessage();
                }
              }}
              placeholder="Ask Archon, or /gen, /conf…"
              rows={2}
              className="w-full bg-transparent text-fg-soft p-2.5 text-sm font-mono focus:outline-none resize-none custom-scrollbar placeholder-fg-subtle select-text"
            />
            <div className="flex justify-between items-center gap-1.5 px-2.5 pb-2 select-none min-w-0">
              <div className="min-w-0 flex-1 flex items-center gap-1">
                <select
                  aria-label="Model"
                  value={selectedModel}
                  onChange={(e) => setSelectedModel(e.target.value)}
                  className="min-w-0 max-w-[140px] bg-transparent text-fg-subtle hover:text-fg-soft text-xs font-mono rounded-control px-1.5 py-1 border-0 focus:outline-none cursor-pointer truncate"
                  title={selectedModel}
                >
                  {models.map(m => (
                    <option key={m} value={m} className="bg-surface">{m}</option>
                  ))}
                </select>
                <button
                  onClick={() => { setShowApiKeysModal(true); fetchApiKeyStatus(); }}
                  title="Models & API keys" aria-label="Models & API keys"
                  className="flex-shrink-0 text-fg-subtle hover:text-accent-fg p-1 rounded-control cursor-pointer transition-colors"
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <circle cx="12" cy="12" r="3"/>
                    <path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42"/>
                  </svg>
                </button>
                <button
                  onClick={() => handleCyclePermissionMode()}
                  title="Permission mode (Shift+Tab): Ask Approval → Auto-Edit → Full Auto"
                  className={`flex-shrink-0 px-2 py-1 rounded-control text-[11px] font-mono transition-colors cursor-pointer whitespace-nowrap ${
                    permissionMode === 'full_auto'
                      ? 'text-success-fg font-semibold'
                      : permissionMode === 'auto_edit'
                        ? 'text-accent-fg font-semibold'
                        : 'text-fg-subtle hover:text-fg-muted'
                  }`}
                >
                  {permissionMode === 'full_auto'
                    ? 'Full Auto'
                    : permissionMode === 'auto_edit'
                      ? 'Auto-Edit'
                      : 'Ask'}
                </button>
              </div>

              {agentLoading ? (
              <button
                onClick={handleStopAgent}
                className="flex-shrink-0 whitespace-nowrap px-3 py-1 rounded-control text-xs font-mono font-semibold flex items-center gap-1.5 cursor-pointer bg-danger/15 text-danger-fg border border-danger/40 hover:bg-danger/25"
              >
                <span className="w-2 h-2 bg-current rounded-[1px]" />
                <span>Stop</span>
              </button>
              ) : (
              <button
                onClick={() => handleSendAgentMessage()}
                disabled={!agentInput.trim() || agentLoading}
                className={`flex-shrink-0 whitespace-nowrap px-2.5 py-1 rounded-control text-xs font-mono font-medium transition-all flex items-center gap-1 ${
                  agentInput.trim() && !agentLoading
                    ? 'bg-fg-strong hover:bg-fg text-canvas cursor-pointer'
                    : 'text-fg-subtle cursor-not-allowed'
                }`}
              >
                <span>Send</span>
                <span className="text-xs opacity-75">↵</span>
              </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
