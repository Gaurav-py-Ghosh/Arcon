"use client";
import React, { useEffect, useRef } from 'react';
import { detectTargetFilename } from '../../components/ui/markdown/CodeBlock';
import { parseDiffBlocks, applyDiffBlocks } from '@/lib/diff';
import { errorDetail, errorMessage } from '@/lib/api';
import { githubFetch } from '@/lib/github';
import type { IdeProps } from './IdeContext';
import type { IdeStore, LocalFileHandle } from './useIdeStore';
import type { PendingEdit } from './types';
import { useFeedback } from '../../components/ui/Feedback';
import { pathHits } from './violationUtils';

/* -- Tabs and editor buffer: open, close, edit, save, apply agent edits, shortcuts - */
export function useEditorActions(ide: IdeProps & IdeStore) {
  const { toast } = useFeedback();
  const {
    activeTabPath,
    agentEdits,
    apiBase,
    currentGitHubBranch,
    editorContent,
    editorPrefs,
    editorStates,
    githubAuth,
    githubRepoInfo,
    isDirty,
    isGitHubWorkspace,
    localFileHandles,
    openTabs,
    remoteFileShas,
    setActiveTabPath,
    setCursorPos,
    setAgentEdits,
    setEditorContent,
    setIsDirty,
    setLastAppliedNotice,
    setOpenTabs,
    setPendingEdit,
    setRemoteFileShas,
    setSaveStatus,
    setWorkspaceTree,
    pendingEdit,
  } = ide;

  // Open a file from explorer (Local or Remote GitHub)
  // Resolves to the path that opened, or null if it couldn't be read
  const handleOpenFile = async (path: string): Promise<string | null> => {
    const existing = openTabs.find(t => t.path === path || pathHits(t.path, path));
    if (existing) {
      setActiveTabPath(existing.path);
      setEditorContent(existing.content);
      setIsDirty(existing.content !== existing.original);
      return existing.path;
    }

    // Remote GitHub Workspace file fetch
    if (isGitHubWorkspace && githubRepoInfo) {
      try {
        const res = await githubFetch('file', apiBase, githubAuth, {
          query: { owner: githubRepoInfo.owner, repo: githubRepoInfo.repo, path, branch: currentGitHubBranch },
        });
        if (res.ok) {
          const data = await res.json();
          if (data.sha) {
            setRemoteFileShas(prev => ({ ...prev, [path]: data.sha }));
          }
          const newTab = {
            path: data.path,
            name: path.split('/').pop() || path,
            content: data.content,
            original: data.content,
            source: 'github' as const,
          };
          editorStates.current.delete(data.path);
          setOpenTabs(prev => [...prev, newTab]);
          setActiveTabPath(data.path);
          setEditorContent(data.content);
          setIsDirty(false);
          return data.path;
        }
        toast({ tone: 'error', title: `Couldn't open ${path}`, detail: errorDetail(await res.text()) });
        return null;
      } catch {
        toast({ tone: 'error', title: `Couldn't open ${path}`, detail: `The orchestrator service (${apiBase}) isn't responding.` });
        return null;
      }
    }

    // Local workspace file fetch
    try {
      const res = await fetch(`${apiBase}/api/workspace/file?path=${encodeURIComponent(path)}`);
      if (res.ok) {
        const data = await res.json();
        const newTab = {
          path: data.path,
          name: data.filename,
          content: data.content,
          original: data.content,
          source: 'workspace' as const,
        };
        editorStates.current.delete(data.path);
        setOpenTabs(prev => [...prev, newTab]);
        setActiveTabPath(data.path);
        setEditorContent(data.content);
        setIsDirty(false);
        return data.path as string;
      }
      toast({ tone: 'error', title: `Couldn't open ${path}`, detail: errorDetail(await res.text()) });
    } catch {
      toast({ tone: 'error', title: `Couldn't open ${path}`, detail: `The orchestrator service (${apiBase}) isn't responding.` });
    }
    return null;
  };

  // Create and open a new file in workspace
  const handleCreateAndOpenFile = async (filename: string, content: string) => {
    try {
      const res = await fetch(`${apiBase}/api/workspace/file`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: filename, content: content })
      });
      if (res.ok) {
        const newTab = { path: filename, name: filename, content: content, original: content };
        editorStates.current.delete(filename);
        setOpenTabs(prev => {
          const idx = prev.findIndex(t => t.path === filename);
          if (idx >= 0) {
            const clone = [...prev];
            clone[idx] = newTab;
            return clone;
          }
          return [...prev, newTab];
        });
        setActiveTabPath(filename);
        setEditorContent(content);
        setIsDirty(false);
        toast({ tone: 'success', title: `Created ${filename}` });

        // Refresh File Tree
        const treeRes = await fetch(`${apiBase}/api/workspace/tree`);
        if (treeRes.ok) {
          const treeData = await treeRes.json();
          setWorkspaceTree(treeData.tree || []);
        }
        window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
      }
    } catch (e) {
      console.error("Failed to create file", e);
    }
  };

  // Open a file directly from the user's computer (works both locally and on hosted Azure)
  const openLocalFileEntry = (name: string, content: string, handle?: LocalFileHandle): string => {
    const cleanName = name.trim() || 'untitled.txt';
    const tabPath = `local://${cleanName}`;
    if (handle) {
      localFileHandles.current.set(tabPath, handle);
    }
    editorStates.current.delete(tabPath);
    setOpenTabs(prev => {
      const idx = prev.findIndex(t => t.path === tabPath);
      const nextTab = { path: tabPath, name: cleanName, content, original: content, source: 'local' as const };
      if (idx >= 0) {
        const clone = [...prev];
        clone[idx] = nextTab;
        return clone;
      }
      return [...prev, nextTab];
    });
    setActiveTabPath(tabPath);
    setEditorContent(content);
    setIsDirty(false);
    return tabPath;
  };

  // Pick one or more local files via File System Access API (with <input type="file"> fallback)
  const handlePickLocalFiles = async (): Promise<boolean> => {
    const w = typeof window !== 'undefined' ? (window as unknown as {
      showOpenFilePicker?: (opts?: { multiple?: boolean }) => Promise<LocalFileHandle[]>;
    }) : null;
    if (w && typeof w.showOpenFilePicker === 'function') {
      try {
        const handles = await w.showOpenFilePicker({ multiple: true });
        for (const h of handles) {
          const file = await h.getFile();
          const text = await file.text();
          openLocalFileEntry(file.name, text, h);
        }
        return handles.length > 0;
      } catch (err) {
        if ((err as { name?: string })?.name === 'AbortError') return false;
      }
    }
    return new Promise(resolve => {
      const input = document.createElement('input');
      input.type = 'file';
      input.multiple = true;
      input.onchange = async () => {
        const list = input.files;
        if (!list || list.length === 0) {
          resolve(false);
          return;
        }
        for (const file of Array.from(list)) {
          const text = await file.text();
          openLocalFileEntry(file.name, text);
        }
        resolve(true);
      };
      input.click();
    });
  };

  // Open files dragged & dropped from OS file explorer onto the editor
  const handleOpenDroppedFiles = async (files: FileList): Promise<void> => {
    const list = Array.from(files);
    for (const file of list) {
      try {
        const text = await file.text();
        openLocalFileEntry(file.name, text);
      } catch (err) {
        toast({ tone: 'error', title: `Couldn't read ${file.name}`, detail: errorMessage(err) });
      }
    }
  };

  // Close tab helpers (VS Code context menu)
  const handleCloseTab = (path: string, e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    const filtered = openTabs.filter(t => t.path !== path);
    setOpenTabs(filtered);
    editorStates.current.delete(path);
    localFileHandles.current.delete(path);
    if (pendingEdit?.path === path) setPendingEdit(null);
    if (activeTabPath === path) {
      if (filtered.length > 0) {
        const next = filtered[filtered.length - 1];
        setActiveTabPath(next.path);
        setEditorContent(next.content);
        setIsDirty(next.content !== next.original);
      } else {
        setActiveTabPath('');
        setEditorContent('');
        setIsDirty(false);
      }
    }
  };

  const handleCloseOtherTabs = (keepPath: string) => {
    const keep = openTabs.find(t => t.path === keepPath);
    if (!keep) return;
    for (const t of openTabs) {
      if (t.path !== keepPath) {
        editorStates.current.delete(t.path);
        localFileHandles.current.delete(t.path);
      }
    }
    setOpenTabs([keep]);
    setActiveTabPath(keep.path);
    setEditorContent(keep.content);
    setIsDirty(keep.content !== keep.original);
  };

  const handleCloseTabsToRight = (path: string) => {
    const idx = openTabs.findIndex(t => t.path === path);
    if (idx < 0) return;
    const kept = openTabs.slice(0, idx + 1);
    const removed = openTabs.slice(idx + 1);
    for (const t of removed) {
      editorStates.current.delete(t.path);
      localFileHandles.current.delete(t.path);
    }
    setOpenTabs(kept);
    if (!kept.some(t => t.path === activeTabPath)) {
      const next = kept[kept.length - 1];
      setActiveTabPath(next ? next.path : '');
      setEditorContent(next ? next.content : '');
      setIsDirty(next ? next.content !== next.original : false);
    }
  };

  const handleCloseSavedTabs = () => {
    const kept = openTabs.filter(t => t.content !== t.original);
    for (const t of openTabs) {
      if (t.content === t.original) {
        editorStates.current.delete(t.path);
        localFileHandles.current.delete(t.path);
      }
    }
    setOpenTabs(kept);
    if (!kept.some(t => t.path === activeTabPath)) {
      const next = kept[kept.length - 1];
      setActiveTabPath(next ? next.path : '');
      setEditorContent(next ? next.content : '');
      setIsDirty(next ? next.content !== next.original : false);
    }
  };

  const handleCloseAllTabs = () => {
    for (const t of openTabs) {
      editorStates.current.delete(t.path);
      localFileHandles.current.delete(t.path);
    }
    setOpenTabs([]);
    setActiveTabPath('');
    setEditorContent('');
    setIsDirty(false);
    setPendingEdit(null);
  };

  // Update editor content
  const handleEditorChange = (val: string) => {
    setEditorContent(val);
    const active = openTabs.find(t => t.path === activeTabPath);
    if (active) {
      setIsDirty(val !== active.original);
      setOpenTabs(prev => prev.map(t => t.path === activeTabPath ? { ...t, content: val } : t));
    }
  };

  // Track cursor position
  const handleCursorChange = (line: number, col: number) => {
    setCursorPos({ line, col });
  };

  // Save file to local handle/download, backend workspace, or GitHub commit (Ctrl+S)
  const handleSaveFile = async (overridePath?: string, overrideContent?: string) => {
    const targetPath = overridePath || activeTabPath;
    if (!targetPath) return;
    const targetTab = openTabs.find(t => t.path === targetPath);
    const contentToSave = overrideContent !== undefined ? overrideContent : (targetPath === activeTabPath ? editorContent : (targetTab?.content ?? ''));

    // Browser-opened local file (File System Access API write-back or Blob download)
    if (targetTab?.source === 'local' || targetPath.startsWith('local://')) {
      const handle = localFileHandles.current.get(targetPath);
      const fileName = targetTab?.name || targetPath.replace(/^local:\/\//, '') || 'untitled.txt';
      if (handle) {
        setSaveStatus('Saving...');
        try {
          const writable = await handle.createWritable();
          await writable.write(contentToSave);
          await writable.close();
          setOpenTabs(prev => prev.map(t => t.path === targetPath ? { ...t, original: contentToSave } : t));
          if (targetPath === activeTabPath) setIsDirty(false);
          setSaveStatus('');
          setLastAppliedNotice(null);
          toast({ tone: 'success', title: `Saved ${fileName}` });
          return;
        } catch (err) {
          setSaveStatus('');
          toast({ tone: 'error', title: `Couldn't write ${fileName}`, detail: errorMessage(err) });
          return;
        }
      }
      try {
        const blob = new Blob([contentToSave], { type: 'text/plain;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fileName;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        setOpenTabs(prev => prev.map(t => t.path === targetPath ? { ...t, original: contentToSave } : t));
        if (targetPath === activeTabPath) setIsDirty(false);
        setSaveStatus('');
        setLastAppliedNotice(null);
        toast({ tone: 'success', title: `Downloaded ${fileName}` });
      } catch (err) {
        toast({ tone: 'error', title: `Couldn't export ${fileName}`, detail: errorMessage(err) });
      }
      return;
    }

    // Direct commit to remote GitHub repository without local cloning
    if (isGitHubWorkspace && githubRepoInfo) {
      setSaveStatus('Committing to GitHub...');
      try {
        const res = await githubFetch('save', apiBase, githubAuth, {
          body: {
            owner: githubRepoInfo.owner,
            repo: githubRepoInfo.repo,
            path: targetPath,
            content: contentToSave,
            commit_message: `Update ${targetPath} via Archon Copilot`,
            branch: currentGitHubBranch,
            sha: remoteFileShas[targetPath] || undefined,
          },
        });

        if (res.ok) {
          const data = await res.json();
          if (data.new_file_sha) {
            setRemoteFileShas(prev => ({ ...prev, [targetPath]: data.new_file_sha }));
          }
          setOpenTabs(prev => prev.map(t => t.path === targetPath ? { ...t, original: contentToSave } : t));
          if (targetPath === activeTabPath) setIsDirty(false);
          setSaveStatus('');
          setLastAppliedNotice(null);
          toast({
            tone: 'success',
            title: `Committed ${targetPath}`,
            detail: `${githubRepoInfo.full_name} on ${currentGitHubBranch}`,
          });
          return;
        } else {
          const errData = await res.text();
          setSaveStatus('');
          toast({
            tone: 'error',
            title: `Couldn't commit ${targetPath} to GitHub`,
            detail: `${errorDetail(errData)} Your changes are still in the editor. Check the token can write to the repo, then press Ctrl+S again.`,
          });
          return;
        }
      } catch (e) {
        setSaveStatus('');
        toast({
          tone: 'error',
          title: `Couldn't reach the server to commit ${targetPath}`,
          detail: `${errorMessage(e)}. Your changes are still in the editor; press Ctrl+S to retry.`,
        });
        return;
      }
    }

    // Local workspace save
    setSaveStatus('Saving...');
    try {
      const res = await fetch(`${apiBase}/api/workspace/file`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: targetPath, content: contentToSave })
      });
      if (res.ok) {
        setOpenTabs(prev => prev.map(t => t.path === targetPath ? { ...t, original: contentToSave } : t));
        if (targetPath === activeTabPath) setIsDirty(false);
        setSaveStatus('');
        setLastAppliedNotice(null);
        window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
      } else {
        setSaveStatus('');
        toast({
          tone: 'error',
          title: `Couldn't save ${targetPath}`,
          detail: `${errorDetail(await res.text())} Your changes are still in the editor; press Ctrl+S to try again.`,
        });
      }
    } catch (e) {
      setSaveStatus('');
      toast({
        tone: 'error',
        title: `Couldn't save ${targetPath}`,
        detail: `The orchestrator service (${apiBase}) isn't responding. Your changes are still in the editor; press Ctrl+S to try again.`,
      });
    }
  };

  const handleSaveAllFiles = async () => {
    const dirtyTabs = openTabs.filter(t => t.content !== t.original);
    for (const tab of dirtyTabs) {
      await handleSaveFile(tab.path, tab.content);
    }
  };

  // Auto-save active workspace file after brief typing pause
  const saveFileRef = useRef(handleSaveFile);
  useEffect(() => {
    saveFileRef.current = handleSaveFile;
  });
  useEffect(() => {
    if (!editorPrefs.autoSave || !isDirty || !activeTabPath || isGitHubWorkspace) return;
    const active = openTabs.find(t => t.path === activeTabPath);
    if (!active || active.source === 'local' || activeTabPath.startsWith('local://')) return;
    const timer = setTimeout(() => {
      void saveFileRef.current(activeTabPath, editorContent);
    }, 1200);
    return () => clearTimeout(timer);
  }, [editorPrefs.autoSave, isDirty, activeTabPath, editorContent, isGitHubWorkspace, openTabs]);

  // Put new text into a tab's buffer; the editor takes it in as one undo step
  const setTabContent = (path: string, content: string) => {
    const tab = openTabs.find(t => t.path === path);
    if (!tab) return;
    setOpenTabs(prev => prev.map(t => t.path === path ? { ...t, content } : t));
    if (path === activeTabPath) {
      setEditorContent(content);
      setIsDirty(content !== tab.original);
    }
  };

  // Apply an agent edit and log it, so Ctrl+Z or Revert in the chat panel undoes it
  const commitAgentEdit = (edit: PendingEdit) => {
    setTabContent(edit.path, edit.after);
    setAgentEdits(prev => [...prev, edit]);
  };

  // Review the edit as a diff, or (auto-apply) apply it straight away
  const deliverAgentEdit = (edit: Omit<PendingEdit, 'id'>, notice: string, review: boolean) => {
    if (edit.after === edit.before) return;
    const withId = { ...edit, id: `edit-${Date.now()}` };
    if (review) {
      setPendingEdit(withId);
      return;
    }
    commitAgentEdit(withId);
    setLastAppliedNotice(notice);
  };

  // Close the diff review with the text the user kept
  const finishReview = (keptText: string) => {
    if (!pendingEdit) return;
    const edit = pendingEdit;
    setPendingEdit(null);
    const accepted = keptText !== edit.before;
    if (edit.onDecision) {
      void edit.onDecision(keptText, accepted);
      return;
    }
    if (!accepted) return;
    commitAgentEdit({ ...edit, after: keptText });
    setLastAppliedNotice(`✓ Applied reviewed edit to ${edit.name} • (Ctrl+S to save)`);
  };

  // Ensure a tab exists in memory for a newly created file before opening inline diff review
  const openScratchTab = (path: string, name: string, initialContent = ''): string => {
    const existing = openTabs.find(t => t.path === path || pathHits(t.path, path));
    if (existing) {
      setActiveTabPath(existing.path);
      setEditorContent(existing.content);
      setIsDirty(existing.content !== existing.original);
      return existing.path;
    }
    editorStates.current.delete(path);
    setOpenTabs(prev => [...prev, { path, name, content: initialContent, original: initialContent }]);
    setActiveTabPath(path);
    setEditorContent(initialContent);
    setIsDirty(false);
    return path;
  };

  // Persist an accepted heal patch via /api/agent/apply-edit and sync the IDE tab
  const applyPersistedEdit = async (
    path: string,
    name: string,
    before: string,
    keptText: string,
    summary: string,
  ): Promise<boolean> => {
    try {
      const res = await fetch(`${apiBase}/api/agent/apply-edit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, content: keptText }),
      });
      if (!res.ok) {
        toast({ tone: 'error', title: `Failed to apply ${name}`, detail: errorDetail(await res.text()) });
        return false;
      }
      const existing = openTabs.find(t => t.path === path || pathHits(t.path, path));
      const resolvedPath = existing?.path || path;
      editorStates.current.delete(resolvedPath);
      if (existing) {
        setOpenTabs(prev => prev.map(t => (t.path === resolvedPath ? { ...t, content: keptText, original: keptText } : t)));
      } else {
        setOpenTabs(prev => [...prev, { path: resolvedPath, name, content: keptText, original: keptText }]);
      }
      setActiveTabPath(resolvedPath);
      setEditorContent(keptText);
      setIsDirty(false);
      const editId =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? `heal-${crypto.randomUUID()}`
          : `heal-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setAgentEdits(prev => [...prev, { id: editId, path: resolvedPath, name, before, after: keptText, summary }]);
      window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
      setLastAppliedNotice(null);
      toast({ tone: 'success', title: `Healed & saved ${name}` });
      return true;
    } catch (e) {
      toast({ tone: 'error', title: `Failed to apply ${name}`, detail: errorMessage(e) });
      return false;
    }
  };

  // Revert applied heal files on disk (restores modified files to `before`, deletes created files)
  const revertPersistedChanges = async (
    items: Array<{ path: string; name: string; operation: 'modify' | 'create'; before: string }>,
  ): Promise<boolean> => {
    if (!items.length) return true;
    const deletedPaths: string[] = [];
    const restoredMap = new Map<string, string>();
    const failures: string[] = [];

    for (const item of items) {
      try {
        if (item.operation === 'create') {
          const res = await fetch(`${apiBase}/api/workspace/delete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: item.path }),
          });
          if (res.ok || res.status === 404) {
            deletedPaths.push(item.path);
          } else {
            failures.push(`${item.name}: ${errorDetail(await res.text())}`);
          }
        } else {
          const res = await fetch(`${apiBase}/api/agent/apply-edit`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: item.path, content: item.before }),
          });
          if (res.ok) {
            restoredMap.set(item.path, item.before);
          } else {
            failures.push(`${item.name}: ${errorDetail(await res.text())}`);
          }
        }
      } catch (e) {
        failures.push(`${item.name}: ${errorMessage(e)}`);
      }
    }

    const findRestored = (tabPath: string): string | undefined => {
      for (const [p, text] of restoredMap.entries()) {
        if (p === tabPath || pathHits(tabPath, p)) return text;
      }
      return undefined;
    };
    const isDeleted = (tabPath: string) => deletedPaths.some(p => p === tabPath || pathHits(tabPath, p));

    for (const p of [...deletedPaths, ...restoredMap.keys()]) {
      editorStates.current.delete(p);
    }

    setOpenTabs(prev => {
      const next = prev
        .filter(t => !isDeleted(t.path))
        .map(t => {
          const restored = findRestored(t.path);
          return restored !== undefined ? { ...t, content: restored, original: restored } : t;
        });
      for (const t of prev) {
        if (isDeleted(t.path) || findRestored(t.path) !== undefined) {
          editorStates.current.delete(t.path);
        }
      }
      if (isDeleted(activeTabPath)) {
        const fallback = next[next.length - 1];
        setActiveTabPath(fallback ? fallback.path : '');
        setEditorContent(fallback ? fallback.content : '');
        setIsDirty(fallback ? fallback.content !== fallback.original : false);
      } else {
        const activeRestored = findRestored(activeTabPath);
        if (activeRestored !== undefined) {
          setEditorContent(activeRestored);
          setIsDirty(false);
        }
      }
      return next;
    });

    setLastAppliedNotice(null);
    if (failures.length > 0) {
      toast({ tone: 'error', title: 'Some files failed to revert', detail: failures.join('; ') });
      return false;
    }
    toast({ tone: 'success', title: `Reverted ${items.length} file${items.length === 1 ? '' : 's'} to pre-heal state` });
    return true;
  };

  // Restore a file to how it was before an agent edit (only while the edit is still the latest text)
  const revertAgentEdit = (id: string) => {
    const edit = agentEdits.find(e => e.id === id);
    if (!edit) return;
    setTabContent(edit.path, edit.before);
    setAgentEdits(prev => prev.map(e => e.id === id ? { ...e, reverted: true } : e));
  };

  // Surgically apply Diff blocks to active editor buffer (review first unless auto-applying)
  const handleApplyDiff = (diffSnippet: string, { review = true } = {}) => {
    const active = openTabs.find(t => t.path === activeTabPath);
    if (!active) {
      toast({ tone: 'warning', title: 'Open the file first', detail: 'Open the file this diff is for in the editor, then press Apply again.' });
      return;
    }

    // Safety Guard: Block lazy placeholder code from being applied
    const lazyPatterns = [
      /\/\/\s*\.{3}\s*(rest|remaining|unchanged|continues|code remains)/i,
      /\/\*\s*\.{3}\s*(rest|remaining|unchanged|continues)/i,
      /#\s*\.{3}\s*(rest|remaining|unchanged|continues)/i,
      /\/\/\s*\(rest of/i,
      /\/\/\s*\.\.\./,
    ];
    if (lazyPatterns.some(p => p.test(diffSnippet))) {
      toast({
        tone: 'warning',
        title: 'Edit not applied: the reply has placeholder code',
        detail: 'It contains lines like "// ... rest of code unchanged", which would delete code. Ask the agent for the complete change.',
      });
      return;
    }

    // Protection for empty / new files: if editor is empty, populate full code directly
    if (editorContent.trim().length < 15) {
      const blocks = parseDiffBlocks(diffSnippet);
      if (blocks.length > 0) {
        const codeToUse = (blocks[0].replace.trim().length > 0 && blocks[0].replace.trim() !== '>>>>>>> REPLACE')
          ? blocks[0].replace
          : blocks[0].search;
        if (codeToUse.trim().length > 0) {
          deliverAgentEdit(
            { path: active.path, name: active.name, before: editorContent, after: codeToUse, summary: 'filled an empty file' },
            `✓ Populated ${active.name} with code • (Ctrl+S to save)`, review,
          );
          return;
        }
      }
    }

    const result = applyDiffBlocks(editorContent, diffSnippet);
    if (result.success) {
      const edits = `${result.appliedCount} diff ${result.appliedCount === 1 ? 'edit' : 'edits'}`;
      deliverAgentEdit(
        { path: active.path, name: active.name, before: editorContent, after: result.newContent, summary: edits },
        `✓ Surgically applied ${edits} to ${active.name} • (Ctrl+S to save)`, review,
      );
    } else {
      const errDetail = result.errors.join(' ');
      toast({
        tone: 'error',
        title: `Couldn't apply the diff to ${active.name}`,
        detail: `${errDetail} The file is unchanged; copy the code from the reply or ask the agent to retry.`,
      });
    }
  };

  // Apply AI code snippet into active editor buffer (review first unless auto-applying)
  const handleApplyCodeToEditor = (snippet: string, { review = true } = {}) => {
    const active = openTabs.find(t => t.path === activeTabPath);
    if (active) {
      deliverAgentEdit(
        { path: active.path, name: active.name, before: editorContent, after: snippet, summary: 'replaced the file' },
        `Archon Agent applied edits to ${active.name} • (Ctrl+S to save)`, review,
      );
    } else {
      const tempPath = detectTargetFilename(snippet) || 'solution.py';
      handleCreateAndOpenFile(tempPath, snippet);
    }
  };

  return {
    handleOpenFile,
    openLocalFileEntry,
    handlePickLocalFiles,
    handleOpenDroppedFiles,
    handleCreateAndOpenFile,
    handleCloseTab,
    handleCloseOtherTabs,
    handleCloseTabsToRight,
    handleCloseSavedTabs,
    handleCloseAllTabs,
    handleEditorChange,
    handleCursorChange,
    handleSaveFile,
    handleSaveAllFiles,
    finishReview,
    openScratchTab,
    applyPersistedEdit,
    revertPersistedChanges,
    revertAgentEdit,
    handleApplyDiff,
    handleApplyCodeToEditor,
  };
}

export type EditorApi = ReturnType<typeof useEditorActions>;
