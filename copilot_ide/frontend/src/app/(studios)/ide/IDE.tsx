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
import { API_BASE } from '@/lib/api';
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

/* -- VS Code Style Archon Agent IDE Workspace ---------------- */
function VSCodeAgentIDE(props: IdeProps) {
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
    gitBranch,
    githubRepoInfo,
    githubAuth,
    githubToken,
    handleOpenFile,
    isGitHubWorkspace,
    knowledgeGraphData,
    liveConformance,
    selectedModel,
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
    setViolationMarkers,
    setWorkspaceTree,
    showAutoForkModal,
    showBottomPanel,
    showGitHubModal,
    showIndexDrawer,
    showKnowledgeGraph,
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

  useCommand('workspace.openFolder', { run: () => ide.setShowOpenProjectModal(true) });
  useCommand('workspace.openGitHub', { run: () => setShowGitHubModal(true) });
  useCommand('workspace.quickOpen', { run: () => ide.setShowQuickOpen(true) });
  useCommand('workspace.index', { run: () => setShowIndexDrawer(true) });
  useCommand('workspace.graph', { run: () => setShowKnowledgeGraph(true) });
  useCommand('editor.save', { run: () => ide.handleSaveFile() });
  useCommand('editor.closeTab', { run: () => activeTabPath && ide.handleCloseTab(activeTabPath) });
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
      <div className="h-[24px] bg-canvas border-t border-line-subtle px-3 flex justify-between items-center text-xs font-mono text-fg-subtle flex-shrink-0 select-none">
        <div className="flex items-center gap-4">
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
            <span>
              Ln {cursorPos.line}, Col {cursorPos.col}
            </span>
          )}
        </div>

        <div className="flex items-center gap-4">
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
