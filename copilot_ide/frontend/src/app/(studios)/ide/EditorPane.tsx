"use client";
import React, { useEffect, useState } from 'react';
import { Icons } from '../../components/ui/Icons';
import { getFileIcon } from './FileTree';
import { CodeEditor } from './CodeEditor';
import { EditReview } from './EditReview';
import { useIde } from './IdeContext';
import { TerminalPanel } from './TerminalPanel';
import { pathHits } from './violationUtils';
import { ARCHON_ASCII_ART } from './editorText';

/* -- Tabs, editor and the bottom panel - */
export function EditorPane() {
  const {
    activeTab,
    activeTabPath,
    currentProjectName,
    currentProjectPath,
    editorContent,
    editorPrefs,
    updateEditorPrefs,
    editorStates,
    finishReview,
    gitBranch,
    handleCloseTab,
    handleCloseOtherTabs,
    handleCloseTabsToRight,
    handleCloseSavedTabs,
    handleCloseAllTabs,
    handleCursorChange,
    handleEditorChange,
    handleOpenDroppedFiles,
    handleOpenFile,
    handleOpenProject,
    handleSaveFile,
    handleSaveAllFiles,
    isDirty,
    isGitHubWorkspace,
    lastAppliedNotice,
    openTabs,
    pendingEdit,
    pendingHealPatches,
    healApplying,
    dismissedHealPreviewPaths,
    setDismissedHealPreviewPaths,
    healActionsRef,
    pendingReveal,
    setPendingReveal,
    recentProjects,
    saveStatus,
    setActiveTabPath,
    setEditorContent,
    setIsDirty,
    setLastAppliedNotice,
    setProjectPathInput,
    setSelectionInfo,
    setShowGitHubModal,
    setShowOpenProjectModal,
    violationMarkers,
  } = useIde();

  const [tabMenu, setTabMenu] = useState<{ path: string; x: number; y: number } | null>(null);
  const [draggingFile, setDraggingFile] = useState(false);
  const [copiedPath, setCopiedPath] = useState(false);

  useEffect(() => {
    if (!tabMenu) return;
    const close = () => setTabMenu(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
    };
    window.addEventListener('click', close);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('click', close);
      window.removeEventListener('keydown', onKey);
    };
  }, [tabMenu]);

  const dirtyCount = openTabs.filter(t => t.content !== t.original).length;

  const openFileModal = () => {
    window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'file' } }));
    setShowOpenProjectModal(true);
  };

  const dispatchEditorAction = (action: 'find' | 'gotoLine' | 'foldAll' | 'unfoldAll') => {
    window.dispatchEvent(new CustomEvent('archon:editor-action', { detail: { action } }));
  };

  const copyPath = (path: string) => {
    try {
      void navigator.clipboard.writeText(path);
      setCopiedPath(true);
      setTimeout(() => setCopiedPath(false), 1200);
    } catch {}
  };

  return (
    <>
      {/* ── 3. Central Code Editor Panel (Flex-1) ────────────────── */}
      <div
        className="flex-1 min-w-0 isolate flex flex-col bg-canvas overflow-hidden relative"
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes('Files')) {
            e.preventDefault();
            setDraggingFile(true);
          }
        }}
        onDragLeave={(e) => {
          if (e.currentTarget === e.target) setDraggingFile(false);
        }}
        onDrop={(e) => {
          setDraggingFile(false);
          if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
            e.preventDefault();
            void handleOpenDroppedFiles(e.dataTransfer.files);
          }
        }}
      >
        {draggingFile && (
          <div className="absolute inset-0 z-50 pointer-events-none bg-accent/10 border-2 border-dashed border-accent flex items-center justify-center">
            <div className="px-4 py-2 rounded-panel bg-surface border border-accent text-sm font-mono text-accent-fg shadow-raised">
              Drop file(s) to open in editor
            </div>
          </div>
        )}

        {/* Tab Bar */}
        <div className="flex items-center bg-canvas border-b border-line-subtle overflow-x-auto custom-scrollbar flex-shrink-0 h-[38px] select-none">
          {openTabs.map(tab => {
            const isActive = tab.path === activeTabPath;
            const dirty = tab.content !== tab.original;
            return (
              <div
                key={tab.path}
                onClick={() => {
                  setActiveTabPath(tab.path);
                  setEditorContent(tab.content);
                  setIsDirty(dirty);
                }}
                onAuxClick={(e) => {
                  if (e.button === 1) {
                    e.preventDefault();
                    handleCloseTab(tab.path);
                  }
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setTabMenu({ path: tab.path, x: e.clientX, y: e.clientY });
                }}
                title={`${tab.path} (middle-click to close, right-click for options)`}
                className={`flex items-center gap-2 px-3.5 h-full border-r border-line-subtle cursor-pointer text-sm font-mono transition-colors relative group flex-shrink-0 ${
                  isActive
                    ? 'bg-surface text-fg border-t-2 border-t-accent'
                    : 'text-fg-subtle hover:bg-surface hover:text-fg-muted'
                }`}
              >
                {getFileIcon(tab.name)}
                <span className="truncate max-w-[140px]">{tab.name}</span>
                {tab.source === 'local' && (
                  <span className="text-[9px] uppercase px-1 rounded bg-raised border border-line text-fg-subtle">
                    local
                  </span>
                )}
                {dirty && <span className="w-2 h-2 rounded-full bg-accent ml-1" title="Unsaved changes" />}
                <button aria-label={`Close ${tab.name}`}
                  onClick={(e) => handleCloseTab(tab.path, e)}
                  className="opacity-0 group-hover:opacity-100 hover:text-danger p-0.5 rounded-control transition-opacity ml-1"
                >
                  <Icons.Close />
                </button>
              </div>
            );
          })}
          {openTabs.length === 0 && (
            <div className="px-4 text-xs font-mono text-fg-subtle italic">
              Select a file from the explorer, or click + to open a file
            </div>
          )}
          <button
            type="button"
            onClick={openFileModal}
            title="Open file (Ctrl+O)"
            aria-label="Open file (Ctrl+O)"
            className="px-2.5 h-full text-fg-subtle hover:text-fg hover:bg-surface transition-colors flex items-center justify-center flex-shrink-0 cursor-pointer"
          >
            +
          </button>
        </div>

        {/* Tab Right-Click Context Menu */}
        {tabMenu && (
          <div
            style={{ top: tabMenu.y, left: tabMenu.x }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-50 w-48 rounded-panel border border-line-strong bg-surface shadow-raised py-1 text-xs"
          >
            <button
              type="button"
              onClick={() => { handleCloseTab(tabMenu.path); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Close
            </button>
            <button
              type="button"
              onClick={() => { handleCloseOtherTabs(tabMenu.path); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Close Others
            </button>
            <button
              type="button"
              onClick={() => { handleCloseTabsToRight(tabMenu.path); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Close to the Right
            </button>
            <button
              type="button"
              onClick={() => { handleCloseSavedTabs(); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Close Saved
            </button>
            <button
              type="button"
              onClick={() => { handleCloseAllTabs(); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Close All
            </button>
            <div className="my-1 border-t border-line-subtle" />
            <button
              type="button"
              onClick={() => { copyPath(tabMenu.path); setTabMenu(null); }}
              className="w-full px-3 py-1.5 text-left text-fg-soft hover:bg-raised hover:text-fg cursor-pointer"
            >
              Copy Path
            </button>
          </div>
        )}

        {/* Archon Agent Auto-Apply Notification Bar */}
        {lastAppliedNotice && (
          <div className="bg-success/15 border-b border-success/30 px-4 py-1.5 text-sm font-mono text-success flex justify-between items-center animate-fade-in select-none">
            <div className="flex items-center gap-2">
              <span className="text-success flex items-center"><Icons.Sparkles /></span>
              <span>{lastAppliedNotice}</span>
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={() => void handleSaveFile()}
                className="bg-success/20 hover:bg-success/35 text-success px-2 py-0.5 rounded-control border border-success/40 text-xs cursor-pointer font-semibold"
              >
                Save (Ctrl+S)
              </button>
              <button aria-label="Dismiss" onClick={() => setLastAppliedNotice(null)} className="hover:text-white cursor-pointer px-1">✕</button>
            </div>
          </div>
        )}

        {/* Breadcrumbs & Quick Toolbar */}
        {activeTab && (
          <div className="flex justify-between items-center gap-2 px-4 py-1.5 bg-surface border-b border-line-subtle text-xs font-mono text-fg-subtle select-none">
            <div className="flex items-center gap-1.5 truncate min-w-0">
              <span className="text-accent">{activeTab.source === 'local' ? 'Local' : currentProjectName}</span>
              {activeTab.path.replace(/^local:\/\//, '').split('/').map((seg, i, arr) => (
                <React.Fragment key={i}>
                  <span>›</span>
                  <span className={i === arr.length - 1 ? 'text-fg font-medium' : ''}>{seg}</span>
                </React.Fragment>
              ))}
              <button
                type="button"
                onClick={() => copyPath(activeTab.path)}
                title="Copy file path"
                aria-label="Copy file path"
                className="ml-1 px-1 py-0.5 rounded hover:bg-overlay text-fg-subtle hover:text-fg cursor-pointer text-[10px]"
              >
                {copiedPath ? '✓' : '⧉'}
              </button>
            </div>
            <div className="flex items-center gap-1.5 flex-shrink-0">
              {saveStatus && (
                <span className="text-xs text-success font-mono font-medium mr-1">
                  {saveStatus}
                </span>
              )}
              {isDirty && (
                <span className="text-xs text-warning font-mono flex items-center gap-1 mr-1">
                  ● Unsaved
                </span>
              )}
              <button
                type="button"
                onClick={() => dispatchEditorAction('find')}
                title="Find & Replace in file (Ctrl+F)"
                className="bg-raised hover:bg-overlay text-fg-muted hover:text-fg px-2 py-1 rounded-control text-[11px] font-mono transition-colors border border-line cursor-pointer"
              >
                Find
              </button>
              <button
                type="button"
                onClick={() => updateEditorPrefs(p => ({ ...p, wordWrap: !p.wordWrap }))}
                title="Toggle Word Wrap (Alt+Z)"
                aria-pressed={editorPrefs.wordWrap}
                className={`px-2 py-1 rounded-control text-[11px] font-mono transition-colors border cursor-pointer ${
                  editorPrefs.wordWrap
                    ? 'bg-selected border-accent/60 text-accent-fg'
                    : 'bg-raised hover:bg-overlay border-line text-fg-muted hover:text-fg'
                }`}
              >
                Wrap
              </button>
              <button
                type="button"
                onClick={() => updateEditorPrefs(p => ({ ...p, autoSave: !p.autoSave }))}
                title="Toggle Auto Save (saves workspace files 1.2s after typing)"
                aria-pressed={editorPrefs.autoSave}
                className={`px-2 py-1 rounded-control text-[11px] font-mono transition-colors border cursor-pointer hidden sm:inline-flex ${
                  editorPrefs.autoSave
                    ? 'bg-success/15 border-success/50 text-success'
                    : 'bg-raised hover:bg-overlay border-line text-fg-muted hover:text-fg'
                }`}
              >
                Auto
              </button>
              {dirtyCount > 1 && (
                <button
                  type="button"
                  onClick={() => void handleSaveAllFiles()}
                  title={`Save all ${dirtyCount} unsaved files`}
                  className="bg-raised hover:bg-overlay text-warning border border-warning/40 px-2 py-1 rounded-control text-[11px] font-mono transition-colors cursor-pointer"
                >
                  Save All ({dirtyCount})
                </button>
              )}
              <button
                onClick={() => void handleSaveFile()}
                title="Save (Ctrl+S)"
                className="bg-raised hover:bg-overlay text-fg-muted hover:text-fg px-2.5 py-1 rounded-control text-xs font-mono transition-colors border border-line cursor-pointer flex items-center gap-1.5"
              >
                <Icons.Save />
                <span>Save</span>
              </button>
            </div>
          </div>
        )}

        {/* Editor (CodeMirror), or inline diff review of an active agent / heal edit */}
        {activeTab ? (
          (() => {
            if (pendingEdit && pendingEdit.path === activeTab.path) {
              return <EditReview key={pendingEdit.id} edit={pendingEdit} onFinish={finishReview} />;
            }
            const healIdx = !dismissedHealPreviewPaths.includes(activeTab.path)
              ? pendingHealPatches.findIndex(p => p.status === 'pending' && pathHits(activeTab.path, p.path))
              : -1;
            const activeHeal = healIdx >= 0 ? pendingHealPatches[healIdx] : null;
            const pendingHealCount = pendingHealPatches.filter(p => p.status === 'pending').length;
            if (activeHeal) {
              return (
                <EditReview
                  key={`heal-${activeHeal.path}-${activeHeal.after.length}`}
                  edit={{
                    id: `heal-${activeHeal.path}`,
                    path: activeTab.path,
                    name: activeHeal.name,
                    before: activeHeal.before,
                    after: activeHeal.after,
                    summary: activeHeal.summary || 'Architectural heal patch',
                  }}
                  onFinish={keptText => {
                    if (keptText === activeHeal.before) {
                      void healActionsRef.current?.rejectFile(activeHeal.path);
                    } else {
                      void healActionsRef.current?.acceptFile(activeHeal.path, keptText);
                    }
                  }}
                  healActions={{
                    label: `File ${healIdx + 1} of ${pendingHealPatches.length}`,
                    busy: healApplying,
                    onAccept: keptText => void healActionsRef.current?.acceptFile(activeHeal.path, keptText),
                    onReject: () => void healActionsRef.current?.rejectFile(activeHeal.path),
                    onAcceptAll: pendingHealCount > 1 ? () => void healActionsRef.current?.acceptAll() : undefined,
                    onClosePreview: () => setDismissedHealPreviewPaths(prev => [...prev, activeTab.path]),
                  }}
                />
              );
            }
            return (
              <div className="flex-1 relative overflow-hidden bg-canvas">
                <CodeEditor
                  path={activeTab.path}
                  value={editorContent}
                  states={editorStates}
                  prefs={editorPrefs}
                  onChange={handleEditorChange}
                  onCursor={handleCursorChange}
                  onSelectionChange={(chars, count) => setSelectionInfo({ chars, count })}
                  onSave={() => void handleSaveFile()}
                  onToggleWordWrap={() => updateEditorPrefs(p => ({ ...p, wordWrap: !p.wordWrap }))}
                  revealLine={pendingReveal && pathHits(activeTab.path, pendingReveal.path) ? pendingReveal.line : undefined}
                  onRevealed={() => setPendingReveal(null)}
                  violationMarkers={violationMarkers}
                />
              </div>
            );
          })()
        ) : !currentProjectPath && !isGitHubWorkspace ? (
          /* No project yet: offer the ways to open one */
          <div className="flex-1 flex flex-col items-center justify-center text-center p-6 bg-canvas select-none overflow-y-auto custom-scrollbar">
            <h3 className="text-lg font-semibold text-fg mb-1">No folder open</h3>
            <p className="text-sm text-fg-muted mb-5">Open a folder, pick a file, or clone a GitHub repository to start.</p>

            <div className="flex flex-wrap items-center justify-center gap-3">
              <button
                onClick={() => {
                  setProjectPathInput('');
                  window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
                  setShowOpenProjectModal(true);
                }}
                className="bg-fg-strong hover:bg-fg text-canvas px-4 py-2 rounded-control text-sm transition-all cursor-pointer font-semibold flex items-center gap-2"
              >
                <Icons.FolderClosed />
                <span>Open folder</span>
              </button>
              <button
                onClick={openFileModal}
                className="bg-raised hover:bg-overlay text-fg-soft border border-line hover:border-accent/40 px-4 py-2 rounded-control text-sm transition-all cursor-pointer font-medium flex items-center gap-2"
              >
                <Icons.FileCode />
                <span>Open file</span>
              </button>
              <button
                onClick={() => setShowGitHubModal(true)}
                className="bg-raised hover:bg-overlay text-fg-soft border border-line hover:border-accent/30 px-4 py-2 rounded-control text-sm transition-all cursor-pointer flex items-center gap-2"
              >
                <Icons.GitHub />
                <span>Open from GitHub</span>
              </button>
              <button
                onClick={() => handleOpenProject('test_codebases/ecommerce_platform', false)}
                className="bg-raised hover:bg-overlay text-accent-fg border border-accent/40 hover:border-accent px-4 py-2 rounded-control text-sm transition-all cursor-pointer font-medium flex items-center gap-2"
              >
                <Icons.Sparkles />
                <span>Ecommerce Demo</span>
              </button>
            </div>

            {recentProjects.length > 0 && (
              <div className="mt-6 w-full max-w-[420px] text-left">
                <div className="text-xs text-fg-muted uppercase tracking-wider mb-2">Recent</div>
                <div className="space-y-1.5">
                  {recentProjects.map(p => (
                    <button
                      key={p}
                      onClick={() => handleOpenProject(p, false)}
                      className="w-full text-left p-2 rounded-control bg-canvas hover:bg-raised border border-line hover:border-accent/40 text-sm font-mono text-fg-muted hover:text-accent-fg transition-colors flex items-center gap-2 cursor-pointer"
                    >
                      <Icons.FolderClosed />
                      <span className="truncate">{p}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="flex-1 flex flex-col items-center justify-center text-center p-6 bg-canvas select-none overflow-y-auto custom-scrollbar">
            <div className="w-full max-w-md space-y-5">
              <pre
                aria-hidden="true"
                className="mx-auto font-mono text-[6px] leading-[1.1] text-fg opacity-[0.14] pointer-events-none select-none w-fit"
              >
                {ARCHON_ASCII_ART}
              </pre>

              <div className="space-y-1">
                <div className="flex items-center justify-center gap-2">
                  <h3 className="text-base font-medium text-fg-strong truncate">{currentProjectName}</h3>
                  {gitBranch && (
                    <span className="text-[11px] font-mono text-accent-fg flex-shrink-0">
                      ⎇ {gitBranch}
                    </span>
                  )}
                </div>
                <p className="text-xs font-mono text-fg-subtle truncate" title={currentProjectPath}>
                  {currentProjectPath}
                </p>
              </div>

              <div className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-xs">
                <button
                  onClick={() => {
                    window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'scaffold' } }));
                    setShowOpenProjectModal(true);
                  }}
                  className="text-accent-fg hover:text-fg-strong transition-colors cursor-pointer font-medium"
                >
                  New scaffold
                </button>
                <button
                  onClick={openFileModal}
                  className="text-fg-muted hover:text-fg-strong transition-colors cursor-pointer"
                >
                  Open file
                </button>
                <button
                  onClick={() => {
                    window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
                    setShowOpenProjectModal(true);
                  }}
                  className="text-fg-muted hover:text-fg-strong transition-colors cursor-pointer"
                >
                  Switch folder
                </button>
                <button
                  onClick={() => setShowGitHubModal(true)}
                  className="text-fg-muted hover:text-fg-strong transition-colors cursor-pointer"
                >
                  Open from GitHub
                </button>
                <button
                  onClick={() => handleOpenProject('test_codebases/ecommerce_platform', false)}
                  className="text-accent-fg hover:text-fg-strong transition-colors cursor-pointer"
                >
                  Ecommerce Demo
                </button>
                <button
                  onClick={() => handleOpenFile('README.md')}
                  className="text-fg-muted hover:text-fg-strong transition-colors cursor-pointer"
                >
                  README.md
                </button>
              </div>

              <div className="pt-2 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-[11px] font-mono text-fg-subtle">
                <span>Ctrl+O Open file</span>
                <span>Ctrl+P Quick open</span>
                <span>Ctrl+Shift+F Search</span>
                <span>Ctrl+B Sidebar</span>
                <span>Alt+Z Wrap</span>
                <span>Ctrl+` Terminal</span>
                <span>Ctrl+K Commands</span>
              </div>
            </div>
          </div>
        )}

        <TerminalPanel />
      </div>
    </>
  );
}
