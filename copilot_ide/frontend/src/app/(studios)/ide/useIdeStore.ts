"use client";
import { useState, useRef, useEffect, useCallback } from 'react';
import type { KnowledgeGraphData, FlowStep } from '../../components/workspace/CodeKnowledgeGraph';
import type { GitHubRepoInfo } from '../../components/workspace/GitHubOpenModal';
import type { ContextFileItem, SuggestedFileItem } from '../../components/workspace/ContextFileChips';
import type { TreeNode } from './FileTree';
import type { EditorState } from '@codemirror/state';
import type { TerminalTab, AgentMessage, PendingEdit, AgentEdit, PendingHealPatch, HealReviewActions, PermissionMode, LiveConformanceSummary } from './types';
import { WELCOME_MESSAGE } from './chatHistory';
import { useGitHubAuth } from '../../components/workspace/useRunner';
import { DEFAULT_EDITOR_PREFS, readEditorPrefs, writeEditorPrefs, type EditorPrefs } from './editorPrefs';
import type { ChatThreadSummary } from '@/lib/memory';
import { useAuth } from '../AuthContext';

export interface LocalFileHandle {
  name: string;
  getFile: () => Promise<File>;
  createWritable: () => Promise<{ write: (data: string) => Promise<void>; close: () => Promise<void> }>;
}

export interface WorkspaceSearchResult {
  path: string;
  name: string;
  line: number;
  col: number;
  preview: string;
}

export interface OpenTabItem {
  path: string;
  name: string;
  content: string;
  original: string;
  source?: 'workspace' | 'github' | 'local';
}

export type MarkerKind = 'violation' | 'cycle';

export interface ViolationMarker {
  kind?: MarkerKind;
  path: string;
  line?: number | null;
  message: string;
  source_layer?: string;
  target_layer?: string;
  severity?: string;
}

/* -- All IDE state in one place; the action hooks and panels read it through IdeContext - */
export function useIdeStore() {
  // Project & Workspace State
  // No project until the user opens one (or a remembered one is reopened on load)
  const [currentProjectName, setCurrentProjectName] = useState('');
  const [currentProjectPath, setCurrentProjectPath] = useState('');
  const [gitBranch, setGitBranch] = useState('main');
  const [recentProjects, setRecentProjects] = useState<string[]>([]);
  const [showOpenProjectModal, setShowOpenProjectModal] = useState(false);
  const [showApiKeysModal, setShowApiKeysModal] = useState(false);
  const [showIndexDrawer, setShowIndexDrawer] = useState(false);
  const [showKnowledgeGraph, setShowKnowledgeGraph] = useState(false);
  const [knowledgeGraphData, setKnowledgeGraphData] = useState<KnowledgeGraphData | null>(null);
  const [activeFlowSequence, setActiveFlowSequence] = useState<string[] | null>(null);
  const [activeFlowSteps, setActiveFlowSteps] = useState<FlowStep[] | null>(null);
  
  // Remote Clone-Free GitHub Workspace State
  const [showGitHubModal, setShowGitHubModal] = useState(false);
  const [showAutoForkModal, setShowAutoForkModal] = useState(false);
  const [githubRepoInfo, setGithubRepoInfoState] = useState<GitHubRepoInfo | null>(() => {
    try {
      const saved = localStorage.getItem('archon.ide.githubRepoInfo');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const setGithubRepoInfo = (info: GitHubRepoInfo | null) => {
    setGithubRepoInfoState(info);
    try {
      if (info) localStorage.setItem('archon.ide.githubRepoInfo', JSON.stringify(info));
      else localStorage.removeItem('archon.ide.githubRepoInfo');
    } catch {}
  };
  // A token typed this session; kept in memory only. The local runner keeps one between visits.
  const [githubToken, setGithubToken] = useState('');
  const githubAuth = useGitHubAuth(githubToken);
  const [isGitHubWorkspace, setIsGitHubWorkspace] = useState(() => {
    try {
      return !!localStorage.getItem('archon.ide.githubRepoInfo');
    } catch {
      return false;
    }
  });
  const [currentGitHubBranch, setCurrentGitHubBranch] = useState('main');
  const [remoteFileShas, setRemoteFileShas] = useState<Record<string, string>>({});

  const [apiKeys, setApiKeys] = useState<{[provider: string]: {configured: boolean; masked_key: string; base_url?: string; model?: string; source?: string}}>({});
  const [apiKeyInputs, setApiKeyInputs] = useState<{[provider: string]: string}>({
    openai: '',
    anthropic: '',
    gemini: '',
    groq: '',
    freellmapi: '',
    freellmapi_base_url: 'http://host.docker.internal:31415/v1',
    freellmapi_model: 'auto',
  });
  const [apiKeySaveStatus, setApiKeySaveStatus] = useState<{[provider: string]: string}>({});
  const [apiKeyTestStatus, setApiKeyTestStatus] = useState<{[provider: string]: {status: 'testing'|'ok'|'error'; latency?: number; model?: string; message?: string}}>({});
  const [projectPathInput, setProjectPathInput] = useState('');
  
  // File Explorer State
  const [workspaceTree, setWorkspaceTree] = useState<TreeNode[]>([]);
  const [loadingTree, setLoadingTree] = useState(false);
  const [filterQuery, setFilterQuery] = useState('');
  const [inlineCreateState, setInlineCreateState] = useState<{ parentPath: string; isDir: boolean } | null>(null);
  const [inlineCreateName, setInlineCreateName] = useState('');
  const [renameTarget, setRenameTarget] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [workspaceError, setWorkspaceError] = useState<string | null>(null);
  
  // Quick Open (Ctrl+P) State
  const [showQuickOpen, setShowQuickOpen] = useState(false);
  const [quickOpenQuery, setQuickOpenQuery] = useState('');
  const [allFiles, setAllFiles] = useState<Array<{ name: string; path: string; extension: string }>>([]);
  const [quickOpenIndex, setQuickOpenIndex] = useState(0);
  const quickOpenInputRef = useRef<HTMLInputElement>(null);
  
  // Tabbed Editor State
  const [openTabs, setOpenTabs] = useState<OpenTabItem[]>([]);
  const [activeTabPath, setActiveTabPath] = useState<string>('');
  const [editorContent, setEditorContent] = useState<string>('');
  const [isDirty, setIsDirty] = useState<boolean>(false);
  const [cursorPos, setCursorPos] = useState({ line: 1, col: 1 });
  const [selectionInfo, setSelectionInfo] = useState({ chars: 0, count: 1 });
  const [saveStatus, setSaveStatus] = useState<string>('');
  const [lastAppliedNotice, setLastAppliedNotice] = useState<string | null>(null);
  const localFileHandles = useRef(new Map<string, LocalFileHandle>());

  // VS Code-style Editor Preferences (word wrap, tab size, font size, auto save, whitespace)
  const { user: authUser, memory: authMemory, updateMemory: updateAuthMemory } = useAuth();
  const [editorPrefs, setEditorPrefsState] = useState<EditorPrefs>(DEFAULT_EDITOR_PREFS);
  const editorPrefsHydratedRef = useRef(false);
  const editorPrefsSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    const localPrefs = readEditorPrefs();
    const remote = authMemory?.editor_prefs;
    if (remote && typeof remote === 'object' && Object.keys(remote).length > 0 && !editorPrefsHydratedRef.current) {
      editorPrefsHydratedRef.current = true;
      const merged = { ...localPrefs, ...(remote as Partial<EditorPrefs>) };
      setEditorPrefsState(merged);
      writeEditorPrefs(merged);
    } else if (!editorPrefsHydratedRef.current) {
      setEditorPrefsState(localPrefs);
    }
  }, [authMemory?.editor_prefs]);
  useEffect(() => {
    return () => {
      if (editorPrefsSaveTimerRef.current) clearTimeout(editorPrefsSaveTimerRef.current);
    };
  }, []);
  const updateEditorPrefs = useCallback((patch: Partial<EditorPrefs> | ((prev: EditorPrefs) => EditorPrefs)) => {
    setEditorPrefsState(prev => {
      const next = typeof patch === 'function' ? patch(prev) : { ...prev, ...patch };
      writeEditorPrefs(next);
      if (authUser) {
        if (editorPrefsSaveTimerRef.current) clearTimeout(editorPrefsSaveTimerRef.current);
        editorPrefsSaveTimerRef.current = setTimeout(() => {
          void updateAuthMemory({ editor_prefs: next as unknown as Record<string, unknown> });
        }, 400);
      }
      return next;
    });
  }, [authUser, updateAuthMemory]);

  // Sidebar visibility & workspace text search state
  const [sidebarVisible, setSidebarVisible] = useState(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchCaseSensitive, setSearchCaseSensitive] = useState(false);
  const [searchRegex, setSearchRegex] = useState(false);
  const [searchResults, setSearchResults] = useState<WorkspaceSearchResult[]>([]);
  const [searchTruncated, setSearchTruncated] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [searchingWorkspace, setSearchingWorkspace] = useState(false);

  // CodeMirror state per open tab (text, undo history, folds), keyed by path
  const editorStates = useRef(new Map<string, EditorState>());

  // Agent edits: one waiting for review, and those applied this session
  const [pendingEdit, setPendingEdit] = useState<PendingEdit | null>(null);
  const [agentEdits, setAgentEdits] = useState<AgentEdit[]>([]);

  // Phase 4 heal patch review queue synced across Conformance panel, Explorer, and open file pages
  const [pendingHealPatches, setPendingHealPatches] = useState<PendingHealPatch[]>([]);
  const [healApplying, setHealApplying] = useState<boolean>(false);
  const [dismissedHealPreviewPaths, setDismissedHealPreviewPaths] = useState<string[]>([]);
  const healActionsRef = useRef<HealReviewActions | null>(null);
  

  // Layout & Activity State
  const [activeActivity, setActiveActivity] = useState<'explorer' | 'search' | 'copilot' | 'diagnostics'>('explorer');
  const [rightPanelTab, setRightPanelTab] = useState<'agent' | 'conformance'>('agent');
  const [violationMarkers, setViolationMarkers] = useState<ViolationMarker[]>([]);
  const [liveConformance, setLiveConformance] = useState<LiveConformanceSummary | null>(null);
  const [showBottomPanel, setShowBottomPanel] = useState<boolean>(false);
  const [bottomTab, setBottomTab] = useState<'terminal' | 'output' | 'diagnostics'>('terminal');

  // Interactive Multi-Terminal State
  const [terminals, setTerminals] = useState<TerminalTab[]>([
    {
      id: 'term-1',
      name: 'bash 1',
      history: [
        { type: 'system', text: `Archon Interactive Shell v2.0 initialized. Type any command (e.g. ls, git status, npm test, python)...` }
      ],
      commandHistory: [],
      historyIndex: -1,
      input: '',
      cwd: ''
    }
  ]);
  const [activeTermId, setActiveTermId] = useState('term-1');
  const [executingCmd, setExecutingCmd] = useState(false);
  const [terminalCopied, setTerminalCopied] = useState(false);
  const termScrollRef = useRef<HTMLDivElement>(null);
  const termInputRef = useRef<HTMLInputElement>(null);

  // Archon Agent Multi-Turn Chat & Permission Mode State
  const [permissionMode, setPermissionModeState] = useState<PermissionMode>('approval');
  const [autoApplyEdits, setAutoApplyEditsState] = useState<boolean>(false);
  const setPermissionMode = (mode: PermissionMode) => {
    setPermissionModeState(mode);
    setAutoApplyEditsState(mode !== 'approval');
  };
  const setAutoApplyEdits = (auto: boolean) => {
    setAutoApplyEditsState(auto);
    setPermissionModeState(auto ? 'auto_edit' : 'approval');
  };
  const [agentMessages, setAgentMessages] = useState<AgentMessage[]>([WELCOME_MESSAGE]);
  // Project whose saved conversation is loaded ('' = none yet)
  const [chatProjectKey, setChatProjectKey] = useState('');
  // Persistent multi-thread chat history (SQLite per user & project)
  const [activeChatThreadId, setActiveChatThreadId] = useState('');
  const [chatThreads, setChatThreads] = useState<ChatThreadSummary[]>([]);
  const [showChatHistory, setShowChatHistory] = useState(false);
  const [loadingChatHistory, setLoadingChatHistory] = useState(false);
  const agentAbortRef = useRef<AbortController | null>(null);
  const agentInputRef = useRef<HTMLTextAreaElement>(null);
  // A line to scroll to once its file is in the editor (deep links)
  const [pendingReveal, setPendingReveal] = useState<{ path: string; line: number } | null>(null);

  const [agentInput, setAgentInput] = useState('');
  const [agentLoading, setAgentLoading] = useState(false);
  const [includeFileContext, setIncludeFileContext] = useState(true);
  const chatScrollRef = useRef<HTMLDivElement>(null);

  // Attached Context Files & OmniKey 95/2 File Suggestions
  const [contextFiles, setContextFiles] = useState<ContextFileItem[]>([]);
  const [suggestedFiles, setSuggestedFiles] = useState<SuggestedFileItem[]>([]);
  const [isDraggingOverChat, setIsDraggingOverChat] = useState(false);

  // Derived each render
  const rawLines = editorContent.split('\n');
  const activeTab = openTabs.find(t => t.path === activeTabPath);
  const currentTerm = terminals.find(t => t.id === activeTermId) || terminals[0];

  return {
    currentProjectName,
    setCurrentProjectName,
    currentProjectPath,
    setCurrentProjectPath,
    gitBranch,
    setGitBranch,
    recentProjects,
    setRecentProjects,
    showOpenProjectModal,
    setShowOpenProjectModal,
    showApiKeysModal,
    setShowApiKeysModal,
    showIndexDrawer,
    setShowIndexDrawer,
    showKnowledgeGraph,
    setShowKnowledgeGraph,
    knowledgeGraphData,
    setKnowledgeGraphData,
    activeFlowSequence,
    setActiveFlowSequence,
    activeFlowSteps,
    setActiveFlowSteps,
    showGitHubModal,
    setShowGitHubModal,
    showAutoForkModal,
    setShowAutoForkModal,
    githubRepoInfo,
    setGithubRepoInfo,
    githubToken,
    setGithubToken,
    githubAuth,
    isGitHubWorkspace,
    setIsGitHubWorkspace,
    currentGitHubBranch,
    setCurrentGitHubBranch,
    remoteFileShas,
    setRemoteFileShas,
    apiKeys,
    setApiKeys,
    apiKeyInputs,
    setApiKeyInputs,
    apiKeySaveStatus,
    setApiKeySaveStatus,
    apiKeyTestStatus,
    setApiKeyTestStatus,
    projectPathInput,
    setProjectPathInput,
    workspaceTree,
    setWorkspaceTree,
    loadingTree,
    setLoadingTree,
    filterQuery,
    setFilterQuery,
    inlineCreateState,
    setInlineCreateState,
    inlineCreateName,
    setInlineCreateName,
    renameTarget,
    setRenameTarget,
    renameValue,
    setRenameValue,
    workspaceError,
    setWorkspaceError,
    showQuickOpen,
    setShowQuickOpen,
    quickOpenQuery,
    setQuickOpenQuery,
    allFiles,
    setAllFiles,
    quickOpenIndex,
    setQuickOpenIndex,
    quickOpenInputRef,
    openTabs,
    setOpenTabs,
    activeTabPath,
    setActiveTabPath,
    editorContent,
    setEditorContent,
    isDirty,
    setIsDirty,
    cursorPos,
    setCursorPos,
    selectionInfo,
    setSelectionInfo,
    saveStatus,
    setSaveStatus,
    lastAppliedNotice,
    setLastAppliedNotice,
    localFileHandles,
    editorPrefs,
    updateEditorPrefs,
    sidebarVisible,
    setSidebarVisible,
    searchQuery,
    setSearchQuery,
    searchCaseSensitive,
    setSearchCaseSensitive,
    searchRegex,
    setSearchRegex,
    searchResults,
    setSearchResults,
    searchTruncated,
    setSearchTruncated,
    searchError,
    setSearchError,
    searchingWorkspace,
    setSearchingWorkspace,
    editorStates,
    pendingEdit,
    setPendingEdit,
    agentEdits,
    setAgentEdits,
    pendingHealPatches,
    setPendingHealPatches,
    healApplying,
    setHealApplying,
    dismissedHealPreviewPaths,
    setDismissedHealPreviewPaths,
    healActionsRef,
    activeActivity,
    setActiveActivity,
    rightPanelTab,
    setRightPanelTab,
    violationMarkers,
    setViolationMarkers,
    liveConformance,
    setLiveConformance,
    showBottomPanel,
    setShowBottomPanel,
    bottomTab,
    setBottomTab,
    terminals,
    setTerminals,
    activeTermId,
    setActiveTermId,
    executingCmd,
    setExecutingCmd,
    terminalCopied,
    setTerminalCopied,
    termScrollRef,
    termInputRef,
    permissionMode,
    setPermissionMode,
    autoApplyEdits,
    setAutoApplyEdits,
    agentMessages,
    setAgentMessages,
    chatProjectKey,
    setChatProjectKey,
    activeChatThreadId,
    setActiveChatThreadId,
    chatThreads,
    setChatThreads,
    showChatHistory,
    setShowChatHistory,
    loadingChatHistory,
    setLoadingChatHistory,
    agentAbortRef,
    agentInputRef,
    pendingReveal,
    setPendingReveal,
    agentInput,
    setAgentInput,
    agentLoading,
    setAgentLoading,
    includeFileContext,
    setIncludeFileContext,
    chatScrollRef,
    contextFiles,
    setContextFiles,
    suggestedFiles,
    setSuggestedFiles,
    isDraggingOverChat,
    setIsDraggingOverChat,
    rawLines,
    activeTab,
    currentTerm,
  };
}

export type IdeStore = ReturnType<typeof useIdeStore>;
