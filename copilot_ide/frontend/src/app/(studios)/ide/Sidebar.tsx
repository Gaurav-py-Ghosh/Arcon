"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Icons, Glyph } from '../../components/ui/Icons';
import { FileTree, InlineNameInput, type InlineNameEdit, type TreeNode, type TreeProblemFlag } from './FileTree';
import { useIde } from './IdeContext';
import { ResizeHandle, usePanelSize } from '../../components/ui/ResizeHandle';
import { ErrorState, Skeleton } from '../../components/ui/StateViews';
import type { PendingHealPatch } from './types';
import { normPath, pathHits } from './violationUtils';

function mergePendingCreateNodes(tree: TreeNode[], pending: PendingHealPatch[]): TreeNode[] {
  const creates = (pending || []).filter(p => p.status === 'pending' && p.operation === 'create');
  if (!creates.length) return tree;

  const cloneNodes = (list: TreeNode[]): TreeNode[] =>
    list.map(n => (n.children ? { ...n, children: cloneNodes(n.children) } : { ...n }));
  const rootList = cloneNodes(tree);

  const sortNodes = (list: TreeNode[]) =>
    list.sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === 'directory' ? -1 : 1));

  for (const patch of creates) {
    const parts = normPath(patch.path).split('/').filter(Boolean);
    if (!parts.length) continue;
    let level = rootList;
    let prefix = '';
    for (let i = 0; i < parts.length; i++) {
      const seg = parts[i];
      prefix = prefix ? `${prefix}/${seg}` : seg;
      const isLeaf = i === parts.length - 1;
      if (isLeaf) {
        const exists = level.some(n => n.type === 'file' && (n.name === seg || pathHits(n.path, prefix)));
        if (!exists) {
          level.push({ name: seg, path: prefix, type: 'file', virtual: true });
          sortNodes(level);
        }
      } else {
        let dir = level.find(n => n.type === 'directory' && (n.name === seg || pathHits(n.path, prefix)));
        if (!dir) {
          dir = { name: seg, path: prefix, type: 'directory', children: [], virtual: true };
          level.push(dir);
          sortNodes(level);
        } else if (!dir.children) {
          dir.children = [];
        }
        level = dir.children!;
      }
    }
  }
  return rootList;
}

/* -- Activity bar and file explorer - */
export function Sidebar() {
  const {
    activeActivity,
    activeTabPath,
    currentProjectName,
    currentProjectPath,
    fetchProjectsAndTree,
    filterQuery,
    handleConfirmInlineCreate,
    handleDeleteItem,
    handleOpenFile,
    handleOpenProject,
    handleRenameItem,
    isGitHubWorkspace,
    handleConfirmRename,
    cancelRename,
    renameTarget,
    renameValue,
    setRenameValue,
    workspaceError,
    inlineCreateName,
    inlineCreateState,
    loadingTree,
    rightPanelTab,
    setRightPanelTab,
    setActiveActivity,
    setFilterQuery,
    setInlineCreateName,
    setInlineCreateState,
    setProjectPathInput,
    setShowGitHubModal,
    setShowIndexDrawer,
    setShowKnowledgeGraph,
    setShowOpenProjectModal,
    workspaceTree,
    violationMarkers,
    pendingHealPatches,
    setDismissedHealPreviewPaths,
    openScratchTab,
  } = useIde();

  const displayTree = useMemo(
    () => mergePendingCreateNodes(workspaceTree, pendingHealPatches),
    [workspaceTree, pendingHealPatches],
  );

  const flagPath = useCallback((path: string, isDir: boolean): TreeProblemFlag | null => {
    const patches = pendingHealPatches || [];
    const appliedPatches = patches.filter(p => p.status === 'applied');
    const pendingCreates = patches.filter(p => p.status === 'pending' && p.operation === 'create');
    const healHits = appliedPatches.filter(p => isDir
      ? normPath(p.path).split('/').slice(0, -1).some((_, i, a) => pathHits(path, a.slice(0, i + 1).join('/')))
      : pathHits(path, p.path));
    const pendingCreateHits = !isDir ? pendingCreates.filter(p => pathHits(path, p.path)) : [];
    const markerHits = (violationMarkers || []).filter(m => {
      if (isDir) {
        if (appliedPatches.some(hp => pathHits(hp.path, m.path))) return false;
        return normPath(m.path).split('/').slice(0, -1).some((_, i, a) => pathHits(path, a.slice(0, i + 1).join('/')));
      }
      return pathHits(path, m.path);
    });
    if (!markerHits.length && !healHits.length && !pendingCreateHits.length) return null;

    const hasHeal = healHits.length > 0;
    const hasPendingCreate = !hasHeal && pendingCreateHits.length > 0;
    // Accepted/healed files show only the green dot; unaccepted pending files keep their violation state until accepted.
    const hasViolation = isDir || !hasHeal ? markerHits.some(m => m.kind !== 'cycle') : false;
    const hasCycle = isDir || !hasHeal ? markerHits.some(m => m.kind === 'cycle') : false;
    const healKind = !isDir && healHits.some(h => h.operation === 'create') ? 'create' : 'modify';
    const vCount = hasViolation ? markerHits.filter(m => m.kind !== 'cycle').length : 0;
    const cCount = hasCycle ? markerHits.filter(m => m.kind === 'cycle').length : 0;
    const summaryParts = [
      hasHeal ? `${healHits.length} healed file(s)` : '',
      vCount > 0 ? `${vCount} violation(s)` : '',
      cCount > 0 ? `${cCount} cycle hop(s)` : '',
    ].filter(Boolean);
    return {
      hasViolation,
      hasCycle,
      hasHeal,
      hasPendingCreate,
      healKind,
      tooltip: isDir
        ? `${summaryParts.join(', ')} inside`
        : [
            ...healHits.map(h => `Healed & saved: ${h.summary || h.operation}`),
            ...pendingCreateHits.map(h => `Pending new file preview (not accepted yet): ${h.summary || h.path}`),
            ...(!hasHeal ? markerHits.map(m => `${m.line ? `L${m.line}: ` : ''}${m.message}`) : []),
          ].join('\n'),
    };
  }, [pendingHealPatches, violationMarkers]);
  const inlineEdit: InlineNameEdit | null = renameTarget
    ? {
        mode: 'rename',
        path: renameTarget,
        isDir: false,
        value: renameValue,
        onChange: setRenameValue,
        onConfirm: handleConfirmRename,
        onCancel: cancelRename,
      }
    : inlineCreateState
      ? {
          mode: 'create',
          path: inlineCreateState.parentPath,
          isDir: inlineCreateState.isDir,
          value: inlineCreateName,
          onChange: setInlineCreateName,
          onConfirm: handleConfirmInlineCreate,
          onCancel: () => setInlineCreateState(null),
        }
      : null;
  const startCreate = (parentPath: string, isDir: boolean) => {
    cancelRename();
    setInlineCreateState({ parentPath, isDir });
    setInlineCreateName('');
  };
  const panel = usePanelSize('ide.sidebar', { initial: 260, min: 180, max: 560 });
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  return (
    <>
      {/* ── 1. Activity Bar (Left, 46px) ────────────────────────── */}
      <div className="w-[46px] bg-canvas border-r border-line-subtle flex flex-col items-center py-2.5 justify-between z-10 flex-shrink-0 select-none">
        <div className="flex flex-col items-center gap-3">
          <div className="w-8 h-8 rounded-panel bg-raised border border-line flex items-center justify-center p-1" title="Archon Workspace">
            <img src="/aionlabs.svg" alt="Archon" className="w-full h-full object-contain" />
          </div>
          <button
            onClick={() => setActiveActivity('explorer')}
            title="File Explorer (Ctrl+Shift+E)" aria-label="File Explorer (Ctrl+Shift+E)"
            className={`w-8 h-8 rounded-control flex items-center justify-center transition-all cursor-pointer ${
              activeActivity === 'explorer'
                ? 'bg-raised text-accent-fg border border-accent/30 shadow-[0_0_12px_rgba(59,130,246,0.15)]'
                : 'text-fg-subtle hover:text-fg-soft hover:bg-surface'
            }`}
          >
            <Icons.Explorer />
          </button>
          <button
            onClick={() => setActiveActivity('search')}
            title="Search Workspace (Ctrl+Shift+F)" aria-label="Search Workspace (Ctrl+Shift+F)"
            className={`w-8 h-8 rounded-control flex items-center justify-center transition-all cursor-pointer ${
              activeActivity === 'search'
                ? 'bg-raised text-accent-fg border border-accent/30'
                : 'text-fg-subtle hover:text-fg-soft hover:bg-surface'
            }`}
          >
            <Icons.Search />
          </button>
          <button
            onClick={() => {
              setActiveActivity('copilot');
              setRightPanelTab('agent');
            }}
            title="Archon Agent Chat (Right Panel)" aria-label="Archon Agent Chat (Right Panel)"
            className={`w-8 h-8 rounded-control flex items-center justify-center transition-all cursor-pointer ${
              activeActivity === 'copilot' || rightPanelTab === 'agent'
                ? 'bg-raised text-accent-fg border border-accent/30'
                : 'text-fg-subtle hover:text-fg-soft hover:bg-surface'
            }`}
          >
            <Icons.ArchonAI />
          </button>
          <button
            onClick={() => {
              setActiveActivity('diagnostics');
              setRightPanelTab('conformance');
            }}
            title="Conformance Violations (Right Panel)" aria-label="Conformance Violations (Right Panel)"
            className={`w-8 h-8 rounded-control flex items-center justify-center transition-all cursor-pointer ${
              activeActivity === 'diagnostics' || rightPanelTab === 'conformance'
                ? 'bg-raised text-accent-fg border border-accent/35'
                : 'text-fg-subtle hover:text-fg-soft hover:bg-surface'
            }`}
          >
            <Icons.Conformance />
          </button>
        </div>

      </div>


      {/* ── 2. Sidebar (Explorer / Search, resizable) ──────────────── */}
      <div style={{ width: panel.size }} className="bg-surface border-r border-line-subtle flex flex-col flex-shrink-0 overflow-hidden select-none">
        {/* Project Title Bar & Clean Explorer Toolbar */}
        <div className="px-3 py-2 border-b border-line-subtle flex justify-between items-center bg-canvas">
          <div className="flex items-center gap-1.5 min-w-0">
            <button
              type="button"
              onClick={() => {
                setProjectPathInput(currentProjectPath);
                window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
                setShowOpenProjectModal(true);
              }}
              title={currentProjectPath ? `Switch folder (${currentProjectPath})` : 'Open folder or repository'}
              className="flex items-center gap-1 min-w-0 text-xs font-mono font-bold tracking-wider text-fg hover:text-accent-fg uppercase transition-colors cursor-pointer"
            >
              <span className="truncate">{currentProjectName || 'No folder open'}</span>
              <span className="text-[10px] text-fg-subtle flex-shrink-0">▾</span>
            </button>
          </div>

          <div className="flex items-center gap-0.5 flex-shrink-0">
            <button
              onClick={() => startCreate('', false)}
              title="New File" aria-label="New File"
              className="text-fg-subtle hover:text-accent-fg p-1 rounded-control hover:bg-overlay cursor-pointer"
            >
              <Icons.FilePlus />
            </button>
            <button
              onClick={() => startCreate('', true)}
              title="New Folder" aria-label="New Folder"
              className="text-fg-subtle hover:text-accent-fg p-1 rounded-control hover:bg-overlay cursor-pointer"
            >
              <Icons.FolderPlus />
            </button>

            <div className="relative" ref={menuRef}>
              <button
                type="button"
                onClick={() => setMenuOpen(o => !o)}
                title="Workspace actions"
                aria-label="Workspace actions"
                aria-expanded={menuOpen}
                className="text-fg-subtle hover:text-fg p-1 rounded-control hover:bg-overlay cursor-pointer"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <circle cx="5" cy="12" r="2" />
                  <circle cx="12" cy="12" r="2" />
                  <circle cx="19" cy="12" r="2" />
                </svg>
              </button>

              {menuOpen && (
                <div
                  role="menu"
                  className="absolute right-0 top-full mt-1 w-52 rounded-panel border border-line-strong bg-surface shadow-raised py-1 z-40 text-xs"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setProjectPathInput(currentProjectPath);
                      window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
                      setShowOpenProjectModal(true);
                    }}
                    className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg flex items-center gap-2 cursor-pointer"
                  >
                    <Icons.FolderClosed />
                    <span>Open Folder…</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setProjectPathInput(currentProjectPath);
                      window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'scaffold' } }));
                      setShowOpenProjectModal(true);
                    }}
                    className="w-full px-3 py-1.5 text-left text-emerald-400 hover:bg-raised flex items-center gap-2 cursor-pointer"
                  >
                    <Icons.Sparkles />
                    <span>New App / Scaffold…</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setShowGitHubModal(true);
                    }}
                    className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg flex items-center gap-2 cursor-pointer"
                  >
                    <Icons.GitHub />
                    <span>Open from GitHub…</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      handleOpenProject('test_codebases/ecommerce_platform', false);
                    }}
                    className="w-full px-3 py-1.5 text-left text-accent-fg hover:bg-raised flex items-center gap-2 cursor-pointer"
                  >
                    <Icons.Sparkles />
                    <span>Open Ecommerce Demo</span>
                  </button>
                  <div className="my-1 border-t border-line-subtle" />
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      fetchProjectsAndTree();
                    }}
                    className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg flex items-center gap-2 cursor-pointer"
                  >
                    <Icons.Refresh />
                    <span>Refresh Files</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setShowIndexDrawer(true);
                    }}
                    className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg flex items-center gap-2 cursor-pointer"
                  >
                    <Glyph name="zap" />
                    <span>Index Codebase (SCIP)</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setShowKnowledgeGraph(true);
                    }}
                    className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg flex items-center gap-2 cursor-pointer"
                  >
                    <Glyph name="globe" />
                    <span>Knowledge Graph</span>
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Quick Open Folder / GitHub Repo / Demo Bar */}
        <div className="px-2 pt-2 pb-1 flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              setProjectPathInput(currentProjectPath);
              window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
              setShowOpenProjectModal(true);
            }}
            title="Open or switch local workspace folder"
            className="flex-1 inline-flex items-center justify-center gap-1 px-2 py-1 rounded-control bg-canvas hover:bg-raised border border-line text-[11px] font-medium text-fg-soft hover:text-fg transition-colors cursor-pointer"
          >
            <Icons.FolderClosed />
            <span>Open</span>
          </button>
          <button
            type="button"
            onClick={() => setShowGitHubModal(true)}
            title="Clone or open a GitHub repository"
            className="flex-1 inline-flex items-center justify-center gap-1 px-2 py-1 rounded-control bg-canvas hover:bg-raised border border-line text-[11px] font-medium text-fg-soft hover:text-fg transition-colors cursor-pointer"
          >
            <Icons.GitHub />
            <span>GitHub</span>
          </button>
          <button
            type="button"
            onClick={() => handleOpenProject('test_codebases/ecommerce_platform', false)}
            title="Open Ecommerce Platform demo codebase (test_codebases/ecommerce_platform)"
            className="inline-flex items-center justify-center gap-1 px-2 py-1 rounded-control bg-canvas hover:bg-raised border border-line hover:border-accent/50 text-[11px] font-medium text-accent-fg transition-colors cursor-pointer"
          >
            <Icons.Sparkles />
            <span>Demo</span>
          </button>
        </div>

        {/* Quick Filter Input */}
        <div className="p-2 border-b border-line-subtle/60">
          <input
            type="text"
            value={filterQuery}
            onChange={(e) => setFilterQuery(e.target.value)}
            placeholder="Filter files… (Ctrl+P)"
            className="w-full bg-canvas border border-line rounded-control px-2.5 py-1 text-xs font-mono text-fg-soft focus:outline-none focus:border-accent/50 placeholder-fg-subtle"
          />
        </div>

        {/* Inline Creation Prompt at Root */}
        {inlineEdit?.mode === 'create' && inlineEdit.path === '' && (
          <div className="p-2 bg-raised border-b border-accent/30 flex items-center gap-1.5">
            <span className="text-accent-fg">
              {inlineEdit.isDir ? <Icons.FolderPlus /> : <Icons.FilePlus />}
            </span>
            <InlineNameInput edit={inlineEdit} />
          </div>
        )}

        {/* File Tree List */}
        <div className="flex-1 overflow-y-auto p-1.5 custom-scrollbar">
          {workspaceError && !loadingTree ? (
            <ErrorState compact title="Couldn't load the workspace" detail={workspaceError} onRetry={fetchProjectsAndTree} />
          ) : loadingTree && workspaceTree.length === 0 ? (
            <Skeleton rows={9} indent label="Loading files" />
          ) : displayTree.length > 0 ? (
            <FileTree
                nodes={displayTree}
                activePath={activeTabPath}
                inlineEdit={inlineEdit}
                onSelectFile={p => {
                  setDismissedHealPreviewPaths(prev => prev.filter(x => !pathHits(x, p)));
                  const pendingCreate = (pendingHealPatches || []).find(
                    h => h.status === 'pending' && h.operation === 'create' && pathHits(h.path, p),
                  );
                  if (pendingCreate) {
                    openScratchTab(pendingCreate.path, pendingCreate.name, pendingCreate.before);
                    return;
                  }
                  void handleOpenFile(p);
                }}
                onDelete={handleDeleteItem}
                onRename={handleRenameItem}
                onNewFileInDir={p => startCreate(p, false)}
                onNewFolderInDir={p => startCreate(p, true)}
                flag={flagPath}
              />
          ) : (
            <div className="p-3 flex flex-col gap-2 text-xs text-fg-muted">
              {currentProjectPath || isGitHubWorkspace ? (
                <span>This folder is empty. Use the New File button above to add one.</span>
              ) : (
                <>
                  <span>No folder open.</span>
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      onClick={() => setShowOpenProjectModal(true)}
                      className="px-2.5 py-1 rounded-control border border-line text-fg-soft hover:bg-raised cursor-pointer"
                    >
                      Open folder
                    </button>
                    <button
                      onClick={() => handleOpenProject('test_codebases/ecommerce_platform', false)}
                      className="px-2.5 py-1 rounded-control border border-accent/40 text-accent-fg hover:bg-raised cursor-pointer"
                    >
                      Ecommerce Demo
                    </button>
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </div>
      <ResizeHandle
        edge="right"
        label="Resize explorer"
        size={panel.size}
        min={180}
        max={() => Math.min(560, window.innerWidth * 0.4)}
        onResize={panel.setSize}
        onReset={panel.reset}
      />

    </>
  );
}
