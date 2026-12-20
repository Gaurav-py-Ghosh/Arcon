"use client";
import React, { useEffect, useRef } from 'react';
import { useSearchParams } from 'next/navigation';
import { parseIdeLink, replaceQuery } from '@/lib/deepLinks';
import { Icons } from '../../components/ui/Icons';
import CodeKnowledgeGraph from '../../components/workspace/CodeKnowledgeGraph';
import SourcegraphIndexDrawer from '../../components/workspace/SourcegraphIndexDrawer';
import GitHubOpenModal from '../../components/workspace/GitHubOpenModal';
import AutoForkPromptModal from '../../components/workspace/AutoForkPromptModal';
import { useModels } from '../ModelsContext';
import { useAuth } from '../AuthContext';
import { API_BASE } from '@/lib/api';
import { normalizeProjectKey } from '@/lib/memory';
import { githubFetch } from '@/lib/github';
import { saveGitHubToken, takeLegacyToken } from '@/lib/runner';
import { useRunner } from '../../components/workspace/useRunner';
import { IdeContext, Ide, IdeProps } from './IdeContext';
import { useIdeStore } from './useIdeStore';
import { mapSessionMarkers } from './violationUtils';
import { useApiKeys } from './useApiKeys';
import { useEditorActions } from './useEditorActions';
import { useProjectActions } from './useProjectActions';
import { useTerminalActions } from './useTerminalActions';
import { useAgentChat } from './useAgentChat';
import { Sidebar } from './Sidebar';
import { EditorPane } from './EditorPane';
import { AgentChat } from './AgentChat';
import { IdeDialogs } from './IdeDialogs';
import { useCommand } from '../../components/workspace/commandsContext';
import { writeLastProject } from './lastProject';
import { languageLabelFor } from './codemirror';
import { clampFontSize, DEFAULT_EDITOR_PREFS } from './editorPrefs';

/* -- VS Code Style Archon Agent IDE Workspace ---------------- */
function VSCodeAgentIDE(props: IdeProps) {
  const { recordProjectOpen } = useAuth();
  const store = useIdeStore();
  const base = { ...props, ...store };
  const apiKeys = useApiKeys(base);
  const editor = useEditorActions(base);
  const project = useProjectActions({ ...base, ...apiKeys, ...editor });
  const terminal = useTerminalActions(base);
  const agent = useAgentChat({ ...base, ...editor, ...project, ...terminal });
  const ide: Ide = { ...base, ...apiKeys, ...editor, ...project, ...terminal, ...agent };

  const {
    activeFlowSequence,
    activeFlowSteps,
    activeTab,
    apiBase,
    currentGitHubBranch,
    currentProjectName,
    currentProjectPath,
    cursorPos,
    editorPrefs,
    updateEditorPrefs,
    gitBranch,
    githubRepoInfo,
    githubAuth,
    githubToken,
    handleOpenFile,
    isGitHubWorkspace,
    knowledgeGraphData,
    liveConformance,
    selectedModel,
    selectionInfo,
    setActiveActivity,
    setActiveFlowSequence,
    setActiveFlowSteps,
    setActiveTabPath,
    setCurrentGitHubBranch,
    setCurrentProjectName,
    setCurrentProjectPath,
    setEditorContent,
    setGitBranch,
    setGithubRepoInfo,
    setGithubToken,
    setIsGitHubWorkspace,
    setKnowledgeGraphData,
    setLiveConformance,
    setOpenTabs,
    setRightPanelTab,
    setShowAutoForkModal,
    setShowBottomPanel,
    setShowGitHubModal,
    setShowIndexDrawer,
    setShowKnowledgeGraph,
    setSidebarVisible,
    setViolationMarkers,
    setWorkspaceTree,
    showAutoForkModal,
    showBottomPanel,
    showGitHubModal,
    showIndexDrawer,
    showKnowledgeGraph,
    sidebarVisible,
  } = ide;

  // Deep link: open the file (and line) once its project has loaded
  const deepLinkDone = useRef(!props.deepLink?.file);
  const { activeTabPath, loadingTree, setPendingReveal } = ide;
  useEffect(() => {
    const link = props.deepLink;
    if (deepLinkDone.current || !link?.file || !currentProjectPath || loadingTree) return;
    deepLinkDone.current = true;
    handleOpenFile(link.file).then(opened => {
      if (opened && link.line) setPendingReveal({ path: opened, line: link.line });
    });
  }, [currentProjectPath, loadingTree, props.deepLink, handleOpenFile, setPendingReveal]);

  // Keep the URL pointing at what's open, so it can be copied or bookmarked
  useEffect(() => {
    if (!deepLinkDone.current || isGitHubWorkspace) return;
    replaceQuery({ project: currentProjectPath || undefined, file: activeTabPath || undefined });
  }, [currentProjectPath, activeTabPath, isGitHubWorkspace]);

  // Continuous background AST conformance guard: re-runs automatically after saves/agent edits/undo
  useEffect(() => {
    if (!currentProjectPath || isGitHubWorkspace) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    const runLiveCheck = async () => {
      try {
        const res = await fetch(`${apiBase}/api/conformance/audit`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target_path: currentProjectPath }),
        });
        if (!res.ok || cancelled) return;
        const data = await res.json();
        if (cancelled) return;
        setViolationMarkers(mapSessionMarkers(data));
        setLiveConformance({
          score: Number(data?.metrics?.healthScore ?? 100),
          violations: Number(data?.metrics?.totalViolations ?? 0),
          cycles: Number(data?.metrics?.cyclesCount ?? 0),
          blueprint: String(data?.blueprint?.name || data?.blueprint?.id || 'Workspace'),
        });
        window.dispatchEvent(new CustomEvent('archon:audit-completed', { detail: data }));
      } catch {
        // offline
      }
    };

    const scheduleCheck = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => { void runLiveCheck(); }, 250);
    };

    scheduleCheck();
    window.addEventListener('archon:workspace-mutated', scheduleCheck);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
      window.removeEventListener('archon:workspace-mutated', scheduleCheck);
    };
  }, [apiBase, currentProjectPath, isGitHubWorkspace, setLiveConformance, setViolationMarkers]);

  // A token older versions left in localStorage: give it to the runner, or keep it in memory for this tab
  const runner = useRunner();
  const legacyTokenDone = useRef(false);
  useEffect(() => {
    if (legacyTokenDone.current || runner.status === 'checking') return;
    legacyTokenDone.current = true;
    const legacy = takeLegacyToken();
    if (!legacy || (runner.status === 'online' && runner.info.github.connected)) return;
    const keep = runner.status === 'online' ? saveGitHubToken(legacy) : Promise.reject();
    keep.catch(() => setGithubToken(legacy));
  }, [runner, setGithubToken]);

  // Global VS Code font zoom shortcuts (Ctrl+=, Ctrl+-, Ctrl+0)
  useEffect(() => {
    const onZoomKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      if (e.key === '=' || e.key === '+') {
        e.preventDefault();
        updateEditorPrefs(p => ({ ...p, fontSize: clampFontSize(p.fontSize + 1) }));
      } else if (e.key === '-') {
        e.preventDefault();
        updateEditorPrefs(p => ({ ...p, fontSize: clampFontSize(p.fontSize - 1) }));
      } else if (e.key === '0') {
        const el = document.activeElement as HTMLElement | null;
        if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') && !el.closest('.cm-editor')) return;
        e.preventDefault();
        updateEditorPrefs(p => ({ ...p, fontSize: DEFAULT_EDITOR_PREFS.fontSize }));
      }
    };
    window.addEventListener('keydown', onZoomKey);
    return () => window.removeEventListener('keydown', onZoomKey);
  }, [updateEditorPrefs]);

  useCommand('workspace.openFolder', {
    run: () => {
      window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
      ide.setShowOpenProjectModal(true);
    },
  });
  useCommand('workspace.openFile', {
    run: () => {
      window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'file' } }));
      ide.setShowOpenProjectModal(true);
    },
  });
  useCommand('workspace.searchFiles', {
    run: () => {
      setActiveActivity('search');
      setSidebarVisible(true);
    },
  });
  useCommand('workspace.openGitHub', { run: () => setShowGitHubModal(true) });
  useCommand('workspace.quickOpen', { run: () => ide.setShowQuickOpen(true) });
  useCommand('workspace.index', { run: () => setShowIndexDrawer(true) });
  useCommand('workspace.graph', { run: () => setShowKnowledgeGraph(true) });
  useCommand('editor.save', { run: () => void ide.handleSaveFile() });
  useCommand('editor.saveAll', { run: () => void ide.handleSaveAllFiles() });
  useCommand('editor.find', {
    run: () => window.dispatchEvent(new CustomEvent('archon:editor-action', { detail: { action: 'find' } })),
  });
  useCommand('editor.goToLine', {
    run: () => window.dispatchEvent(new CustomEvent('archon:editor-action', { detail: { action: 'gotoLine' } })),
  });
  useCommand('editor.toggleSidebar', { run: () => setSidebarVisible(!sidebarVisible) });
  useCommand('editor.toggleWordWrap', { run: () => updateEditorPrefs(p => ({ ...p, wordWrap: !p.wordWrap })) });
  useCommand('editor.toggleAutoSave', { run: () => updateEditorPrefs(p => ({ ...p, autoSave: !p.autoSave })) });
  useCommand('editor.zoomIn', { run: () => updateEditorPrefs(p => ({ ...p, fontSize: clampFontSize(p.fontSize + 1) })) });
  useCommand('editor.zoomOut', { run: () => updateEditorPrefs(p => ({ ...p, fontSize: clampFontSize(p.fontSize - 1) })) });
  useCommand('editor.resetZoom', { run: () => updateEditorPrefs(p => ({ ...p, fontSize: DEFAULT_EDITOR_PREFS.fontSize })) });
  useCommand('editor.closeTab', { run: () => activeTabPath && ide.handleCloseTab(activeTabPath) });
  useCommand('editor.closeOtherTabs', { run: () => activeTabPath && ide.handleCloseOtherTabs(activeTabPath) });
  useCommand('editor.closeAllTabs', { run: () => ide.handleCloseAllTabs() });
  useCommand('terminal.toggle', { run: () => setShowBottomPanel(!showBottomPanel) });
  useCommand('chat.new', { run: () => ide.handleNewChat() });
  useCommand('chat.focus', { run: () => ide.agentInputRef.current?.focus() });
  useCommand('settings.apiKeys', {
    run: () => {
      ide.setShowApiKeysModal(true);
      ide.fetchApiKeyStatus();
    },
  });

  return (
    <IdeContext.Provider value={ide}>
    <div className="flex flex-col h-full w-full bg-canvas text-fg-soft overflow-hidden border-0">
      
      {/* Main Workspace Row */}
      <div className="flex flex-1 overflow-hidden">
        <Sidebar />
        <EditorPane />
        <AgentChat />
      </div>

      {/* ── 5. Status Bar (Bottom, 24px) ──────────────────────────── */}
      <div className="h-[24px] bg-canvas border-t border-line-subtle px-3 flex justify-between items-center gap-3 text-xs font-mono text-fg-subtle flex-shrink-0 select-none overflow-x-auto">
        <div className="flex items-center gap-3 flex-shrink-0">
          <button
            type="button"
            onClick={() => {
              ide.setProjectPathInput(currentProjectPath);
              window.dispatchEvent(new CustomEvent('archon:workspace-modal-tab', { detail: { tab: 'open' } }));
              ide.setShowOpenProjectModal(true);
            }}
            title="Switch workspace folder or repository"
            className="text-accent-fg hover:text-fg-strong flex items-center gap-1 font-medium cursor-pointer transition-colors"
          >
            <span>⎇ {gitBranch} ({currentProjectName || 'No folder'})</span>
          </button>
          {activeTab && (
            <button
              type="button"
              onClick={() => window.dispatchEvent(new CustomEvent('archon:editor-action', { detail: { action: 'gotoLine' } }))}
              title="Go to Line (Ctrl+G)"
              className="hover:text-fg cursor-pointer"
            >
              Ln {cursorPos.line}, Col {cursorPos.col}
              {selectionInfo.chars > 0 && ` (${selectionInfo.chars} selected)`}
            </button>
          )}
        </div>

        <div className="flex items-center gap-3 flex-shrink-0">
          {activeTab && (
            <>
              <button
                type="button"
                onClick={() => updateEditorPrefs(p => ({ ...p, tabSize: p.tabSize === 2 ? 4 : 2 }))}
                title="Toggle indentation size"
                className="hover:text-fg cursor-pointer hidden md:inline"
              >
                Spaces: {editorPrefs.tabSize}
              </button>
              <button
                type="button"
                onClick={() => updateEditorPrefs(p => ({ ...p, wordWrap: !p.wordWrap }))}
                title="Toggle word wrap (Alt+Z)"
                className={`hover:text-fg cursor-pointer hidden md:inline ${editorPrefs.wordWrap ? 'text-accent-fg' : ''}`}
              >
                Wrap: {editorPrefs.wordWrap ? 'On' : 'Off'}
              </button>
              <button
                type="button"
                onClick={() => updateEditorPrefs(p => ({ ...p, autoSave: !p.autoSave }))}
                title="Toggle auto save"
                className={`hover:text-fg cursor-pointer hidden lg:inline ${editorPrefs.autoSave ? 'text-success' : ''}`}
              >
                {editorPrefs.autoSave ? 'Auto Save: On' : 'Auto Save'}
              </button>
              {editorPrefs.fontSize !== DEFAULT_EDITOR_PREFS.fontSize && (
                <button
                  type="button"
                  onClick={() => updateEditorPrefs(p => ({ ...p, fontSize: DEFAULT_EDITOR_PREFS.fontSize }))}
                  title="Reset font size (Ctrl+0)"
                  className="text-accent-fg hover:text-fg cursor-pointer"
                >
                  {editorPrefs.fontSize}px
                </button>
              )}
              <span className="hidden lg:inline">UTF-8</span>
              <span className="hidden lg:inline">LF</span>
              <span className="text-fg-muted hidden sm:inline">{languageLabelFor(activeTab.path)}</span>
            </>
          )}
          {liveConformance && (
            <button
              onClick={() => setRightPanelTab('conformance')}
              title={`${liveConformance.blueprint}: ${liveConformance.violations} violation(s), ${liveConformance.cycles} cycle(s)`}
              className={`cursor-pointer flex items-center gap-1 px-1.5 py-0.5 rounded transition-colors ${
                liveConformance.violations === 0 && liveConformance.cycles === 0
                  ? 'text-success hover:bg-surface'
                  : 'text-accent-fg hover:bg-surface font-semibold'
              }`}
            >
              <span>
                {liveConformance.violations === 0 && liveConformance.cycles === 0
                  ? `✓ Arch: ${Math.round(liveConformance.score)}%`
                  : `⚠ Arch: ${Math.round(liveConformance.score)}% (${liveConformance.violations})`}
              </span>
            </button>
          )}
          <button
            onClick={() => setShowBottomPanel(!showBottomPanel)}
            className="hover:text-fg-soft cursor-pointer flex items-center gap-1"
          >
            <Icons.Terminal />
            <span>{showBottomPanel ? '▾ Panel' : '▸ Panel'}</span>
          </button>
          <span className="text-success flex items-center gap-1">
            ● Archon: {selectedModel}
          </span>
        </div>
      </div>

      <IdeDialogs />

      {/* ── Sourcegraph SCIP Indexing Drawer ───────────────────────── */}
      <SourcegraphIndexDrawer
        isOpen={showIndexDrawer}
        onClose={() => setShowIndexDrawer(false)}
        projectName={currentProjectName}
        apiBase={apiBase}
        workspacePath={currentProjectPath}
        isGitHubWorkspace={isGitHubWorkspace}
        githubRepoInfo={githubRepoInfo}
        githubAuth={githubAuth}
        currentGitHubBranch={currentGitHubBranch}
        onIndexingComplete={(data) => {
          setKnowledgeGraphData(data);
        }}
        onOpenGraph={() => setShowKnowledgeGraph(true)}
      />

      {/* ── Interactive 60fps Canvas Knowledge Graph Visualizer ────── */}
      {showKnowledgeGraph && (
        <CodeKnowledgeGraph
          graphData={knowledgeGraphData}
          onClose={() => {
            setShowKnowledgeGraph(false);
            setActiveFlowSequence(null);
            setActiveFlowSteps(null);
          }}
          onOpenFile={(path) => {
            handleOpenFile(path);
          }}
          activeFlowSequence={activeFlowSequence}
          activeFlowSteps={activeFlowSteps}
        />
      )}

      {/* ── Remote GitHub Workspace Modal ─────────────────────────── */}
      <GitHubOpenModal
        isOpen={showGitHubModal}
        onClose={() => setShowGitHubModal(false)}
        apiBase={apiBase}
        sessionToken={githubToken}
        onOpenRepo={(info, branch, tree, token, clonedPath) => {
          setGithubRepoInfo(info);
          setGithubToken(token);
          setIsGitHubWorkspace(true);
          setCurrentGitHubBranch(branch);
          setCurrentProjectName(info.full_name);
          setGitBranch(branch);
          setWorkspaceTree(tree);
          setOpenTabs([]);
          setActiveTabPath('');
          setEditorContent('');
          if (clonedPath) {
            setCurrentProjectPath(clonedPath);
            writeLastProject(clonedPath);
          }
          void recordProjectOpen({
            project_key: normalizeProjectKey(clonedPath || '', info.full_name),
            project_path: clonedPath || info.full_name,
            project_name: info.full_name,
            kind: 'github',
            git_branch: branch,
            github_meta: { ...info, branch },
            set_as_last: true,
          });
        }}
        onForkNeeded={(info, token) => {
          setGithubRepoInfo(info);
          setGithubToken(token);
          setShowAutoForkModal(true);
        }}
      />

      {/* ── Auto-Fork Prompt Modal ─────────────────────────────────── */}
      <AutoForkPromptModal
        isOpen={showAutoForkModal}
        onClose={() => setShowAutoForkModal(false)}
        repoInfo={githubRepoInfo}
        auth={githubAuth}
        apiBase={apiBase}
        onForkSuccess={async (forkOwner, forkRepo, defaultBranch) => {
          try {
            const res = await githubFetch('openRepo', apiBase, githubAuth, {
              body: { repo_url: `${forkOwner}/${forkRepo}`, branch: defaultBranch },
            });
            if (res.ok) {
              const data = await res.json();
              setGithubRepoInfo(data.repo_info);
              setIsGitHubWorkspace(true);
              setCurrentGitHubBranch(data.branch);
              setCurrentProjectName(data.repo_info.full_name);
              setGitBranch(data.branch);
              setWorkspaceTree(data.tree);
              setOpenTabs([]);
              setActiveTabPath('');
              setEditorContent('');
              const p = data.cloned_path || data.repo_info?.cloned_path;
              if (p) {
                setCurrentProjectPath(p);
                writeLastProject(p);
              }
              void recordProjectOpen({
                project_key: normalizeProjectKey(p || '', data.repo_info.full_name),
                project_path: p || data.repo_info.full_name,
                project_name: data.repo_info.full_name,
                kind: 'github',
                git_branch: data.branch,
                github_meta: { ...data.repo_info, branch: data.branch },
                set_as_last: true,
              });
            }
          } catch (e) {
            console.error("Failed to open forked repository", e);
          }
        }}
        onContinueReadOnly={async () => {
          if (githubRepoInfo) {
            try {
              const res = await githubFetch('openRepo', apiBase, githubAuth, {
                body: { repo_url: githubRepoInfo.full_name, branch: githubRepoInfo.default_branch },
              });
              if (res.ok) {
                const data = await res.json();
                setIsGitHubWorkspace(true);
                setCurrentGitHubBranch(data.branch);
                setCurrentProjectName(data.repo_info.full_name);
                setGitBranch(data.branch);
                setWorkspaceTree(data.tree);
                setOpenTabs([]);
                setActiveTabPath('');
                setEditorContent('');
                const p = data.cloned_path || data.repo_info?.cloned_path;
                if (p) {
                  setCurrentProjectPath(p);
                  writeLastProject(p);
                }
                void recordProjectOpen({
                  project_key: normalizeProjectKey(p || '', data.repo_info.full_name),
                  project_path: p || data.repo_info.full_name,
                  project_name: data.repo_info.full_name,
                  kind: 'github',
                  git_branch: data.branch,
                  github_meta: { ...data.repo_info, branch: data.branch },
                  set_as_last: true,
                });
              }
            } catch (e) {
              console.error("Failed to open read-only repository", e);
            }
          }
        }}
      />
    </div>
    </IdeContext.Provider>
  );
}

/* -- IDE route: the agent IDE bound to the shared model selection - */
export function IdeStudio() {
  const { models, setModels, selectedModel, setSelectedModel } = useModels();
  const searchParams = useSearchParams();
  // Read once: later URL updates come from the IDE itself
  const [deepLink] = React.useState(() => parseIdeLink(searchParams));
  return (
    <VSCodeAgentIDE
      apiBase={API_BASE}
      deepLink={deepLink}
      models={models}
      setModels={setModels}
      selectedModel={selectedModel}
      setSelectedModel={setSelectedModel}
    />
  );
}
