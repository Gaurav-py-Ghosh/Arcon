"use client";
import React, { useEffect, useRef, useState } from 'react';
import { Dialog } from '../../components/ui/Dialog';
import { Icons } from '../../components/ui/Icons';
import { getFileIcon } from './FileTree';
import { useIde } from './IdeContext';
import { API_BASE } from '@/lib/api';

type CloudProviderId = 'openai' | 'anthropic' | 'gemini' | 'groq' | 'freellmapi';

const CLOUD_PROVIDERS: Array<{
  id: CloudProviderId;
  name: string;
  models: string;
  placeholder: string;
  allowClearEnv?: boolean;
}> = [
  { id: 'openai', name: 'OpenAI', models: 'gpt-4.1 · o3 · o4-mini', placeholder: 'sk-...' },
  { id: 'anthropic', name: 'Anthropic', models: 'claude-sonnet-4 · claude-haiku-4', placeholder: 'sk-ant-...' },
  { id: 'gemini', name: 'Google Gemini', models: 'gemini-2.5-pro · gemini-2.5-flash', placeholder: 'AIza... or AQ....' },
  { id: 'groq', name: 'Groq Cloud', models: 'gpt-oss-120b · qwen3', placeholder: 'gsk_...', allowClearEnv: false },
  { id: 'freellmapi', name: 'FreeLLMAPI', models: 'auto router across providers', placeholder: 'freellmapi-...', allowClearEnv: false },
];

/* -- Open project, Models & API keys, and quick-open dialogs - */
export function IdeDialogs() {
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const [workspaceTab, setWorkspaceTab] = useState<'open' | 'file' | 'scaffold'>('open');
  const [filePathInput, setFilePathInput] = useState('');
  const [uploadingFolder, setUploadingFolder] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [browseDirData, setBrowseDirData] = useState<{
    current_path: string;
    parent_path: string | null;
    directories: { name: string; path: string }[];
    files?: { name: string; path: string; extension?: string }[];
  } | null>(null);

  const [modelsTab, setModelsTab] = useState<'local' | 'cloud'>('local');
  const [selectedProvider, setSelectedProvider] = useState<CloudProviderId>('openai');
  const [localNameInput, setLocalNameInput] = useState('vllm');
  const [localUrlInput, setLocalUrlInput] = useState('http://127.0.0.1:8080/v1');
  const [localModelInput, setLocalModelInput] = useState('');
  const [localKindInput, setLocalKindInput] = useState<'openai_compat' | 'ollama'>('openai_compat');
  const [localStatusMsg, setLocalStatusMsg] = useState('');
  const [probingLocal, setProbingLocal] = useState(false);
  const [localEndpoints, setLocalEndpoints] = useState<Record<string, { name: string; kind: string; base_url: string; reachable: boolean; models: string[] }>>({});

  const [initBlueprint, setInitBlueprint] = useState<'clean' | 'layered' | 'mvc'>('clean');
  const [initStack, setInitStack] = useState<'python' | 'ts' | 'fullstack' | 'none'>('python');
  const [initPrompt, setInitPrompt] = useState('');
  const [initializingApp, setInitializingApp] = useState(false);
  const [initError, setInitError] = useState('');

  const {
    allFiles,
    apiKeyInputs,
    apiKeySaveStatus,
    apiKeyTestStatus,
    apiKeys,
    handleClearApiKey,
    handleOpenFile,
    handleOpenProject,
    handlePickLocalFiles,
    handleUploadLocalFolder,
    handleSaveApiKey,
    handleTestApiKey,
    projectPathInput,
    quickOpenIndex,
    quickOpenInputRef,
    quickOpenQuery,
    recentProjects,
    setApiKeyInputs,
    setProjectPathInput,
    setQuickOpenIndex,
    setQuickOpenQuery,
    setShowApiKeysModal,
    setShowGitHubModal,
    setShowOpenProjectModal,
    setShowQuickOpen,
    showApiKeysModal,
    showOpenProjectModal,
    showQuickOpen,
  } = useIde();

  useEffect(() => {
    const onTabEvent = (ev: Event) => {
      const tab = (ev as CustomEvent<{ tab?: 'open' | 'file' | 'scaffold' }>).detail?.tab;
      if (tab === 'open' || tab === 'file' || tab === 'scaffold') {
        setWorkspaceTab(tab);
        if (tab === 'file') {
          void loadDirectories();
        }
      }
    };
    window.addEventListener('archon:workspace-modal-tab', onTabEvent);
    return () => window.removeEventListener('archon:workspace-modal-tab', onTabEvent);
  }, []);

  const probeLocalEndpoints = async () => {
    setProbingLocal(true);
    try {
      const r = await fetch(`${API_BASE}/api/platform/local-endpoints`);
      if (r.ok) {
        const d = await r.json();
        setLocalEndpoints(d.local_endpoints || {});
      }
    } catch {
      // ignore offline
    } finally {
      setProbingLocal(false);
    }
  };

  useEffect(() => {
    if (showApiKeysModal) {
      void probeLocalEndpoints();
    }
  }, [showApiKeysModal]);

  const isHostedOrigin =
    typeof window !== 'undefined' &&
    !['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);

  const handleFolderPicked = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;
    const firstRel = files[0].webkitRelativePath || files[0].name;
    const folderName = firstRel.split('/')[0] || files[0].name;
    try {
      const res = await fetch(`${API_BASE}/api/workspace/resolve-folder?name=${encodeURIComponent(folderName)}`);
      if (res.ok) {
        const data = await res.json();
        if (data.found) {
          setProjectPathInput(data.path);
          e.target.value = '';
          return;
        }
      }
    } catch {}
    setUploadingFolder(true);
    try {
      await handleUploadLocalFolder(files);
    } finally {
      setUploadingFolder(false);
      e.target.value = '';
    }
  };

  const loadDirectories = async (path?: string) => {
    try {
      const url = path ? `${API_BASE}/api/workspace/browse-directory?path=${encodeURIComponent(path)}` : `${API_BASE}/api/workspace/browse-directory`;
      const res = await fetch(url);
      if (res.ok) {
        const data = await res.json();
        setBrowseDirData(data);
      }
    } catch {}
  };

  const activeProviderMeta = CLOUD_PROVIDERS.find(p => p.id === selectedProvider) ?? CLOUD_PROVIDERS[0];
  const activeKeyInfo = apiKeys[selectedProvider];
  const activeTest = apiKeyTestStatus[selectedProvider];
  const canClearSelected =
    Boolean(activeKeyInfo?.configured) &&
    (activeProviderMeta.allowClearEnv === false ? activeKeyInfo?.source !== 'env' : true);

  return (
    <>
      {/* ── Workspace Dialog (2 Tabs: Open Workspace | New App) ─── */}
      {showOpenProjectModal && (
        <Dialog onClose={() => setShowOpenProjectModal(false)} label="Workspace" className="flex items-center justify-center p-4" backdrop="backdrop:bg-black/80 backdrop:backdrop-blur-sm" closeOnBackdrop={false}>
          <div className="bg-surface border border-line rounded-dialog max-w-[540px] w-full shadow-raised overflow-hidden">
            <div className="px-5 py-3.5 border-b border-line-subtle bg-canvas flex justify-between items-center">
              <div className="flex items-center gap-2.5">
                <div className="w-6 h-6 rounded-control bg-raised border border-line flex items-center justify-center p-0.5">
                  <img src="/aionlabs.svg" alt="Archon" className="w-full h-full object-contain" />
                </div>
                <h3 className="text-base font-semibold text-fg">Workspace</h3>
              </div>
              <button
                aria-label="Close"
                onClick={() => setShowOpenProjectModal(false)}
                className="text-fg-subtle hover:text-fg-soft p-1 cursor-pointer"
              >
                <Icons.Close />
              </button>
            </div>

            {/* Mode Tabs */}
            <div className="flex border-b border-line-subtle bg-canvas px-5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setWorkspaceTab('open')}
                className={`px-3 py-2 border-b-2 transition-colors cursor-pointer ${
                  workspaceTab === 'open'
                    ? 'border-accent text-fg'
                    : 'border-transparent text-fg-subtle hover:text-fg-soft'
                }`}
              >
                Open Folder
              </button>
              <button
                type="button"
                onClick={() => {
                  setWorkspaceTab('file');
                  if (!browseDirData) void loadDirectories();
                }}
                className={`px-3 py-2 border-b-2 transition-colors cursor-pointer ${
                  workspaceTab === 'file'
                    ? 'border-accent text-fg'
                    : 'border-transparent text-fg-subtle hover:text-fg-soft'
                }`}
              >
                Open File
              </button>
              <button
                type="button"
                onClick={() => setWorkspaceTab('scaffold')}
                className={`px-3 py-2 border-b-2 transition-colors cursor-pointer ${
                  workspaceTab === 'scaffold'
                    ? 'border-emerald-400 text-fg'
                    : 'border-transparent text-fg-subtle hover:text-fg-soft'
                }`}
              >
                New App (Scaffold)
              </button>
            </div>

            <div className="p-5 space-y-4">
              {workspaceTab === 'open' ? (
                <>
                  <div className="space-y-2">
                    <label className="text-xs text-fg-muted">Folder path or GitHub URL</label>
                    <div className="flex gap-2">
                      <input
                        type="file"
                        ref={folderInputRef}
                        // @ts-ignore
                        webkitdirectory=""
                        directory=""
                        multiple
                        className="hidden"
                        onChange={handleFolderPicked}
                      />
                      <input
                        type="text"
                        value={projectPathInput}
                        onChange={(e) => setProjectPathInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && projectPathInput.trim()) {
                            e.preventDefault();
                            handleOpenProject(projectPathInput, false);
                          }
                        }}
                        placeholder="~/Projects/my-app or https://github.com/owner/repo"
                        className="flex-1 bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent"
                      />
                      <button
                        type="button"
                        disabled={uploadingFolder}
                        onClick={() => folderInputRef.current?.click()}
                        title="Choose folder from your computer"
                        className="bg-raised hover:bg-overlay text-fg-soft border border-line px-3 py-2 rounded-control text-xs font-medium flex items-center gap-1.5 cursor-pointer flex-shrink-0 disabled:opacity-60"
                      >
                        <Icons.FolderClosed />
                        <span>{uploadingFolder ? 'Uploading…' : 'Browse'}</span>
                      </button>
                    </div>
                    {isHostedOrigin && (
                      <p className="text-[11px] text-fg-subtle">
                        Hosted mode: click <span className="text-fg-soft font-medium">Browse</span> to upload a project folder from your computer, or paste a GitHub URL.
                      </p>
                    )}

                    <div className="flex items-center justify-between pt-1">
                      <div className="flex items-center gap-3">
                        <button
                          type="button"
                          onClick={() => {
                            if (!browsing) loadDirectories(projectPathInput || undefined);
                            setBrowsing(!browsing);
                          }}
                          className="text-xs text-fg-subtle hover:text-accent-fg cursor-pointer"
                        >
                          {browsing ? '▾ Hide server folders' : '▸ Browse server folders'}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setShowOpenProjectModal(false);
                            setShowGitHubModal(true);
                          }}
                          className="inline-flex items-center gap-1 text-xs text-fg-subtle hover:text-accent-fg cursor-pointer"
                        >
                          <Icons.GitHub />
                          <span>GitHub Repo…</span>
                        </button>
                      </div>

                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => handleOpenProject(projectPathInput, true)}
                          title="Create directory if missing"
                          className="bg-raised hover:bg-overlay text-fg-soft border border-line px-3 py-1.5 rounded-control text-xs font-medium cursor-pointer"
                        >
                          Create &amp; Open
                        </button>
                        <button
                          onClick={() => handleOpenProject(projectPathInput, false)}
                          className="bg-accent-strong hover:bg-accent-hover text-white px-4 py-1.5 rounded-control text-xs font-semibold cursor-pointer"
                        >
                          Open
                        </button>
                      </div>
                    </div>

                    {browsing && browseDirData && (
                      <div className="bg-canvas border border-line rounded-control p-2.5 max-h-40 overflow-y-auto space-y-1 text-xs font-mono">
                        <div className="text-fg-subtle flex items-center justify-between gap-2 pb-1 border-b border-line-subtle">
                          <span className="truncate" title={browseDirData.current_path}>📂 {browseDirData.current_path}</span>
                          <div className="flex items-center gap-2 flex-shrink-0">
                            <button
                              type="button"
                              onClick={() => loadDirectories('~')}
                              className="text-fg-soft hover:text-accent-fg hover:underline cursor-pointer"
                            >
                              Home (~)
                            </button>
                            {browseDirData.parent_path && (
                              <button
                                type="button"
                                onClick={() => loadDirectories(browseDirData.parent_path!)}
                                className="text-accent-fg hover:underline cursor-pointer"
                              >
                                ↑ Up
                              </button>
                            )}
                          </div>
                        </div>
                        {browseDirData.directories.length === 0 ? (
                          <div className="text-fg-muted italic p-1">No subdirectories found</div>
                        ) : (
                          browseDirData.directories.map((dir) => (
                            <div
                              key={dir.path}
                              className="flex items-center justify-between py-1 px-1.5 hover:bg-raised rounded cursor-pointer group"
                              onClick={() => setProjectPathInput(dir.path)}
                              onDoubleClick={() => loadDirectories(dir.path)}
                            >
                              <span className="text-fg group-hover:text-accent-fg truncate">📁 {dir.name}</span>
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  loadDirectories(dir.path);
                                }}
                                className="text-fg-subtle hover:text-white px-1 text-[11px]"
                              >
                                Enter →
                              </button>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>

                  <div className="space-y-2 pt-3 border-t border-line-subtle">
                    <div className="text-xs font-medium text-fg-muted">Example Codebase</div>
                    <button
                      type="button"
                      onClick={() => handleOpenProject('test_codebases/ecommerce_platform', false)}
                      className="w-full text-left px-3 py-2 rounded-control bg-canvas hover:bg-raised border border-accent/35 hover:border-accent text-xs transition-colors flex items-center justify-between gap-2 cursor-pointer"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <Icons.Sparkles />
                        <div className="min-w-0">
                          <div className="font-semibold text-accent-fg">Ecommerce Platform (Demo Repo)</div>
                          <div className="font-mono text-[11px] text-fg-subtle truncate">test_codebases/ecommerce_platform</div>
                        </div>
                      </div>
                      <span className="text-[11px] font-mono text-fg-soft shrink-0">Open →</span>
                    </button>
                  </div>

                  {recentProjects.length > 0 && (
                    <div className="space-y-2 pt-3 border-t border-line-subtle">
                      <div className="text-xs font-medium text-fg-muted">Recent</div>
                      <div className="space-y-1 max-h-[160px] overflow-y-auto custom-scrollbar">
                        {recentProjects.map((p, i) => (
                          <button
                            key={i}
                            onClick={() => handleOpenProject(p, false)}
                            className="w-full text-left px-2.5 py-2 rounded-control bg-canvas hover:bg-raised border border-line hover:border-accent/40 text-xs font-mono text-fg-muted hover:text-accent-fg transition-colors truncate flex items-center gap-2 cursor-pointer"
                          >
                            <Icons.FolderClosed />
                            <span className="truncate">{p}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </>
              ) : workspaceTab === 'file' ? (
                <div className="space-y-4">
                  <button
                    type="button"
                    onClick={async () => {
                      const picked = await handlePickLocalFiles();
                      if (picked) setShowOpenProjectModal(false);
                    }}
                    className="w-full py-2.5 px-4 rounded-control bg-accent-strong hover:bg-accent-hover text-white text-sm font-semibold flex items-center justify-center gap-2 cursor-pointer transition-colors"
                  >
                    <Icons.FileCode />
                    <span>Pick file(s) from your computer</span>
                  </button>
                  <p className="text-[11px] text-fg-subtle -mt-2 text-center">
                    Works locally and on hosted Azure. Chromium browsers write back directly on Ctrl+S.
                  </p>

                  <div className="space-y-2 pt-3 border-t border-line-subtle">
                    <label className="text-xs text-fg-muted">Or open a file by workspace / server path</label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={filePathInput}
                        onChange={(e) => setFilePathInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && filePathInput.trim()) {
                            e.preventDefault();
                            void handleOpenFile(filePathInput.trim()).then(opened => {
                              if (opened) setShowOpenProjectModal(false);
                            });
                          }
                        }}
                        placeholder="path/to/file.py"
                        className="flex-1 bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent"
                      />
                      <button
                        type="button"
                        onClick={() => {
                          if (!filePathInput.trim()) return;
                          void handleOpenFile(filePathInput.trim()).then(opened => {
                            if (opened) setShowOpenProjectModal(false);
                          });
                        }}
                        className="bg-raised hover:bg-overlay text-fg border border-line px-4 py-2 rounded-control text-xs font-semibold cursor-pointer"
                      >
                        Open
                      </button>
                    </div>
                  </div>

                  {browseDirData && (
                    <div className="bg-canvas border border-line rounded-control p-2.5 max-h-56 overflow-y-auto custom-scrollbar space-y-1 text-xs font-mono">
                      <div className="text-fg-subtle flex items-center justify-between gap-2 pb-1 border-b border-line-subtle">
                        <span className="truncate" title={browseDirData.current_path}>📂 {browseDirData.current_path}</span>
                        <div className="flex items-center gap-2 flex-shrink-0">
                          <button
                            type="button"
                            onClick={() => loadDirectories('~')}
                            className="text-fg-soft hover:text-accent-fg hover:underline cursor-pointer"
                          >
                            Home (~)
                          </button>
                          {browseDirData.parent_path && (
                            <button
                              type="button"
                              onClick={() => loadDirectories(browseDirData.parent_path!)}
                              className="text-accent-fg hover:underline cursor-pointer"
                            >
                              ↑ Up
                            </button>
                          )}
                        </div>
                      </div>
                      {browseDirData.directories.map((dir) => (
                        <div
                          key={dir.path}
                          className="flex items-center justify-between py-1 px-1.5 hover:bg-raised rounded cursor-pointer group"
                          onClick={() => loadDirectories(dir.path)}
                        >
                          <span className="text-fg group-hover:text-accent-fg truncate">📁 {dir.name}</span>
                          <span className="text-fg-subtle text-[11px]">→</span>
                        </div>
                      ))}
                      {(browseDirData.files || []).map((file) => (
                        <div
                          key={file.path}
                          className="flex items-center justify-between py-1 px-1.5 hover:bg-raised rounded cursor-pointer group"
                          onClick={() => {
                            setFilePathInput(file.path);
                            void handleOpenFile(file.path).then(opened => {
                              if (opened) setShowOpenProjectModal(false);
                            });
                          }}
                        >
                          <span className="flex items-center gap-1.5 min-w-0 text-fg-soft group-hover:text-accent-fg">
                            {getFileIcon(file.name)}
                            <span className="truncate">{file.name}</span>
                          </span>
                          <span className="text-fg-subtle text-[10px] uppercase flex-shrink-0">{file.extension || 'file'}</span>
                        </div>
                      ))}
                      {browseDirData.directories.length === 0 && (!browseDirData.files || browseDirData.files.length === 0) && (
                        <div className="text-fg-muted italic p-1">Empty directory</div>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div className="space-y-3">
                  <p className="text-xs text-fg-muted leading-relaxed">
                    Generate a clean starter workspace with a live <code className="font-mono text-fg-soft">.archon/ruleset.json</code> architecture contract.
                  </p>

                  <div>
                    <label className="block text-xs text-fg-muted mb-1">Target folder path</label>
                    <input
                      type="text"
                      value={projectPathInput}
                      onChange={(e) => setProjectPathInput(e.target.value)}
                      placeholder="~/Projects/my-new-app (leave blank for current workspace)"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-xs font-mono text-fg focus:outline-none focus:border-accent"
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Architecture Blueprint</label>
                      <select
                        aria-label="Architecture Blueprint"
                        value={initBlueprint}
                        onChange={(e) => setInitBlueprint(e.target.value as 'clean' | 'layered' | 'mvc')}
                        className="w-full bg-canvas border border-line rounded-control px-2.5 py-2 text-xs text-fg focus:outline-none focus:border-accent"
                      >
                        <option value="clean">Clean Architecture</option>
                        <option value="layered">Layered (3-Tier)</option>
                        <option value="mvc">MVC</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Stack</label>
                      <select
                        aria-label="Target Stack"
                        value={initStack}
                        onChange={(e) => setInitStack(e.target.value as 'python' | 'ts' | 'fullstack' | 'none')}
                        className="w-full bg-canvas border border-line rounded-control px-2.5 py-2 text-xs text-fg focus:outline-none focus:border-accent"
                      >
                        <option value="python">Python</option>
                        <option value="ts">TypeScript / React</option>
                        <option value="fullstack">Fullstack (Python + TS)</option>
                        <option value="none">Contract Only (.archon/ruleset.json)</option>
                      </select>
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs text-fg-muted mb-1">App description (optional)</label>
                    <input
                      type="text"
                      value={initPrompt}
                      onChange={(e) => setInitPrompt(e.target.value)}
                      placeholder="e.g. FastAPI invoice service with Stripe webhooks"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-xs text-fg focus:outline-none focus:border-accent"
                    />
                  </div>

                  {initError && <div className="text-xs font-mono text-danger-fg">{initError}</div>}

                  <div className="flex justify-end gap-2 pt-2">
                    <button
                      onClick={() => setShowOpenProjectModal(false)}
                      className="bg-raised hover:bg-overlay text-fg-muted px-3.5 py-1.5 rounded-control text-xs cursor-pointer border border-line"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={initializingApp}
                      onClick={async () => {
                        setInitializingApp(true);
                        setInitError('');
                        try {
                          const res = await fetch(`${API_BASE}/api/platform/init`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                              target_path: projectPathInput.trim() || undefined,
                              create_dir: true,
                              blueprint: initBlueprint,
                              stack: initStack,
                              prompt: initPrompt.trim() || undefined,
                            }),
                          });
                          const data = await res.json().catch(() => ({}));
                          if (!res.ok) {
                            setInitError(data.detail || `Init failed (${res.status})`);
                            return;
                          }
                          const targetWs = data.workspace_path || projectPathInput.trim();
                          if (targetWs) {
                            await handleOpenProject(targetWs, false);
                          }
                          const firstFile = data.created_files?.[0] || '.archon/ruleset.json';
                          if (firstFile) {
                            await handleOpenFile(firstFile);
                          }
                          window.dispatchEvent(new CustomEvent('archon:workspace-mutated'));
                          setShowOpenProjectModal(false);
                        } catch (err) {
                          setInitError(String(err));
                        } finally {
                          setInitializingApp(false);
                        }
                      }}
                      className="bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white px-4 py-1.5 rounded-control text-xs font-semibold cursor-pointer flex items-center gap-1.5"
                    >
                      <Icons.Sparkles />
                      <span>{initializingApp ? 'Scaffolding…' : 'Create & Scaffold'}</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </Dialog>
      )}

      {/* ── Models & API Keys Modal (2 Tabs: Local Models | Cloud Keys) ─ */}
      {showApiKeysModal && (
        <Dialog onClose={() => setShowApiKeysModal(false)} label="Models and API keys" className="flex items-center justify-center p-4" backdrop="backdrop:bg-black/70 backdrop:backdrop-blur-xs">
          <div
            className="bg-surface border border-line rounded-dialog max-w-[520px] w-full shadow-raised overflow-hidden flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-line-subtle bg-canvas flex items-center justify-between">
              <div className="flex items-center gap-2">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>
                </svg>
                <span className="text-base font-semibold text-fg">Models &amp; API Keys</span>
              </div>
              <button aria-label="Close" onClick={() => setShowApiKeysModal(false)} className="text-fg-subtle hover:text-fg-soft cursor-pointer">
                <Icons.Close />
              </button>
            </div>

            <div className="flex border-b border-line-subtle bg-canvas px-5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setModelsTab('local')}
                className={`px-3 py-2 border-b-2 transition-colors cursor-pointer ${
                  modelsTab === 'local'
                    ? 'border-emerald-400 text-fg'
                    : 'border-transparent text-fg-subtle hover:text-fg-soft'
                }`}
              >
                Local Models
              </button>
              <button
                type="button"
                onClick={() => setModelsTab('cloud')}
                className={`px-3 py-2 border-b-2 transition-colors cursor-pointer ${
                  modelsTab === 'cloud'
                    ? 'border-accent text-fg'
                    : 'border-transparent text-fg-subtle hover:text-fg-soft'
                }`}
              >
                Cloud Keys
              </button>
            </div>

            <div className="p-5 space-y-4 max-h-[520px] overflow-y-auto custom-scrollbar">
              {modelsTab === 'local' ? (
                <>
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs text-fg-muted">
                      Connect Ollama, LM Studio, vLLM, or llama.cpp — no API key needed.
                    </p>
                    <button
                      type="button"
                      disabled={probingLocal}
                      onClick={probeLocalEndpoints}
                      className="text-xs bg-raised hover:bg-selected text-fg-soft px-2.5 py-1 rounded-control border border-line cursor-pointer flex-shrink-0 disabled:opacity-50"
                    >
                      {probingLocal ? 'Probing…' : 'Probe Local'}
                    </button>
                  </div>

                  {Object.keys(localEndpoints).length > 0 ? (
                    <div className="space-y-1.5">
                      {Object.values(localEndpoints).map(ep => (
                        <div key={ep.name} className="flex items-center justify-between bg-canvas px-3 py-2 rounded-control border border-line text-xs font-mono">
                          <div className="min-w-0">
                            <span className="text-fg font-semibold">{ep.name}</span>
                            <span className="text-fg-subtle ml-2 truncate">{ep.base_url}</span>
                          </div>
                          <span className={`flex-shrink-0 ml-2 ${ep.reachable ? 'text-success-fg' : 'text-fg-subtle'}`}>
                            {ep.reachable ? `Online (${ep.models.length})` : 'Offline'}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="text-xs text-fg-subtle bg-canvas border border-line-subtle rounded-control p-3">
                      {probingLocal ? 'Checking local servers…' : 'No local endpoints detected yet. Start Ollama or add a custom server below.'}
                    </div>
                  )}

                  <details className="rounded-panel border border-line bg-canvas">
                    <summary className="px-3.5 py-2.5 text-xs font-medium text-fg-soft hover:text-fg cursor-pointer select-none">
                      Add Custom Local Server
                    </summary>
                    <div className="px-3.5 pb-3.5 pt-2 border-t border-line-subtle space-y-2.5">
                      <div className="grid grid-cols-4 gap-2">
                        <input
                          type="text"
                          value={localNameInput}
                          onChange={(e) => setLocalNameInput(e.target.value)}
                          placeholder="vllm"
                          className="bg-surface text-xs font-mono text-fg-soft px-2 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent"
                        />
                        <input
                          type="text"
                          value={localUrlInput}
                          onChange={(e) => setLocalUrlInput(e.target.value)}
                          placeholder="http://127.0.0.1:8080/v1"
                          className="col-span-2 bg-surface text-xs font-mono text-fg-soft px-2 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent"
                        />
                        <select
                          value={localKindInput}
                          onChange={(e) => setLocalKindInput(e.target.value === 'ollama' ? 'ollama' : 'openai_compat')}
                          className="bg-surface text-xs font-mono text-fg-soft px-2 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent"
                        >
                          <option value="openai_compat">OpenAI API</option>
                          <option value="ollama">Ollama</option>
                        </select>
                      </div>
                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          value={localModelInput}
                          onChange={(e) => setLocalModelInput(e.target.value)}
                          placeholder="Default model ID (optional, auto-detected)"
                          className="flex-1 bg-surface text-xs font-mono text-fg-soft px-2.5 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent"
                        />
                        <button
                          type="button"
                          onClick={async () => {
                            setLocalStatusMsg('Connecting…');
                            try {
                              const res = await fetch(`${API_BASE}/api/platform/local-endpoints`, {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({
                                  name: localNameInput,
                                  kind: localKindInput,
                                  base_url: localUrlInput,
                                  default_model: localModelInput,
                                  activate: true,
                                }),
                              });
                              const data = await res.json();
                              if (res.ok) {
                                setLocalStatusMsg(
                                  data.reachable
                                    ? `Connected (${(data.models || []).length} model(s))`
                                    : `Saved (${data.error || 'server offline'})`
                                );
                                await probeLocalEndpoints();
                              } else {
                                setLocalStatusMsg(data.detail || 'Error');
                              }
                            } catch {
                              setLocalStatusMsg('Request failed');
                            }
                          }}
                          className="text-xs font-medium bg-accent-strong hover:bg-accent-hover text-white px-3 py-1.5 rounded-control cursor-pointer"
                        >
                          Add &amp; Use
                        </button>
                      </div>
                      {localStatusMsg && (
                        <div className="text-xs font-mono text-fg-muted">{localStatusMsg}</div>
                      )}
                    </div>
                  </details>
                </>
              ) : (
                <>
                  <p className="text-xs text-fg-muted">
                    Saved securely to <code className="font-mono text-fg-soft">~/.archon/</code> and shared across CLI, Editor, and Architect.
                  </p>

                  {/* Provider Picker Pills */}
                  <div className="flex flex-wrap gap-1.5">
                    {CLOUD_PROVIDERS.map(p => {
                      const configured = Boolean(apiKeys[p.id]?.configured);
                      const active = selectedProvider === p.id;
                      return (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() => setSelectedProvider(p.id)}
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-control text-xs border cursor-pointer transition-colors ${
                            active
                              ? 'bg-selected border-accent/60 text-fg font-medium'
                              : 'bg-canvas border-line text-fg-muted hover:text-fg-soft hover:border-line-strong'
                          }`}
                        >
                          <span className={`w-1.5 h-1.5 rounded-full ${configured ? 'bg-success' : 'bg-fg-subtle/50'}`} />
                          <span>{p.name}</span>
                        </button>
                      );
                    })}
                  </div>

                  {/* Single Active Provider Editor Card */}
                  <div className="border border-line rounded-panel p-4 bg-canvas space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold text-fg">{activeProviderMeta.name}</div>
                        <div className="text-xs font-mono text-fg-subtle">{activeProviderMeta.models}</div>
                      </div>
                      <div className="flex items-center gap-2 flex-shrink-0">
                        {activeTest?.status === 'ok' && (
                          <span className="text-xs font-mono text-success bg-success/10 px-2 py-0.5 rounded-control">
                            Connected ({activeTest.latency}ms)
                          </span>
                        )}
                        {activeTest?.status === 'error' && (
                          <span className="text-xs font-mono text-danger bg-danger/10 px-2 py-0.5 rounded-control">
                            Failed
                          </span>
                        )}
                        {activeKeyInfo?.configured && !activeTest?.status && (
                          <span className="text-xs font-mono text-success-fg bg-success/10 px-2 py-0.5 rounded-control">
                            Active: {activeKeyInfo.masked_key}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <input
                        type="password"
                        value={apiKeyInputs[selectedProvider] || ''}
                        onChange={(e) => setApiKeyInputs(prev => ({ ...prev, [selectedProvider]: e.target.value }))}
                        placeholder={activeKeyInfo?.configured ? 'Key configured — paste new key to replace' : activeProviderMeta.placeholder}
                        className="flex-1 bg-surface text-xs font-mono text-fg px-3 py-2 rounded-control border border-line focus:outline-none focus:border-accent placeholder-fg-subtle"
                      />
                      <button
                        onClick={() => handleSaveApiKey(selectedProvider)}
                        disabled={!apiKeyInputs[selectedProvider]?.trim() && !activeKeyInfo?.configured}
                        className="text-xs font-medium bg-accent-strong hover:bg-accent-hover text-white disabled:opacity-40 px-3 py-2 rounded-control cursor-pointer"
                      >
                        {apiKeySaveStatus[selectedProvider] || 'Save'}
                      </button>
                      <button
                        onClick={() => handleTestApiKey(selectedProvider)}
                        disabled={activeTest?.status === 'testing' || (!activeKeyInfo?.configured && !apiKeyInputs[selectedProvider]?.trim())}
                        className="text-xs bg-raised hover:bg-selected text-fg-soft disabled:opacity-40 px-3 py-2 rounded-control border border-line cursor-pointer"
                      >
                        {activeTest?.status === 'testing' ? 'Testing…' : 'Test'}
                      </button>
                      {canClearSelected && (
                        <button
                          onClick={() => handleClearApiKey(selectedProvider)}
                          className="text-xs text-danger-fg hover:bg-danger/10 px-2.5 py-2 rounded-control border border-danger/30 cursor-pointer"
                        >
                          Clear
                        </button>
                      )}
                    </div>

                    {selectedProvider === 'freellmapi' && (
                      <div className="grid grid-cols-3 gap-2 pt-1">
                        <input
                          type="text"
                          value={apiKeyInputs.freellmapi_base_url ?? ''}
                          onChange={(e) => setApiKeyInputs(prev => ({ ...prev, freellmapi_base_url: e.target.value }))}
                          placeholder="http://host.docker.internal:31415/v1"
                          title="FreeLLMAPI Base URL"
                          className="col-span-2 bg-surface text-xs font-mono text-fg-soft px-2.5 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent placeholder-fg-subtle"
                        />
                        <input
                          type="text"
                          value={apiKeyInputs.freellmapi_model ?? ''}
                          onChange={(e) => setApiKeyInputs(prev => ({ ...prev, freellmapi_model: e.target.value }))}
                          placeholder="auto"
                          title="Routing model"
                          className="bg-surface text-xs font-mono text-fg-soft px-2.5 py-1.5 rounded-control border border-line focus:outline-none focus:border-accent placeholder-fg-subtle"
                        />
                      </div>
                    )}

                    {activeTest?.status === 'error' && activeTest.message && (
                      <div className="text-xs font-mono text-danger-fg break-words bg-danger/10 px-2.5 py-1.5 rounded-control border border-danger/20">
                        {activeTest.message}
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          </div>
        </Dialog>
      )}

      {/* ── Quick Open (Ctrl+P) Search Modal ────────────────────── */}
      {showQuickOpen && (
        <Dialog onClose={() => setShowQuickOpen(false)} label="Quick open file" className="flex items-start justify-center pt-24 p-4" backdrop="backdrop:bg-black/70 backdrop:backdrop-blur-xs">
          <div
            className="bg-surface border border-line rounded-dialog max-w-[620px] w-full shadow-raised overflow-hidden flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="p-3 border-b border-line-subtle bg-canvas flex items-center gap-2">
              <span className="text-accent-fg"><Icons.Search /></span>
              <input
                ref={quickOpenInputRef}
                type="text"
                value={quickOpenQuery}
                onChange={(e) => {
                  setQuickOpenQuery(e.target.value);
                  setQuickOpenIndex(0);
                }}
                onKeyDown={(e) => {
                  const filtered = allFiles.filter(f =>
                    !quickOpenQuery.trim() ||
                    f.path.toLowerCase().includes(quickOpenQuery.toLowerCase()) ||
                    f.name.toLowerCase().includes(quickOpenQuery.toLowerCase())
                  );
                  if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    setQuickOpenIndex(prev => Math.min(prev + 1, Math.max(0, filtered.length - 1)));
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    setQuickOpenIndex(prev => Math.max(0, prev - 1));
                  } else if (e.key === 'Enter') {
                    e.preventDefault();
                    if (filtered.length > 0 && filtered[quickOpenIndex]) {
                      handleOpenFile(filtered[quickOpenIndex].path);
                      setShowQuickOpen(false);
                    } else if (quickOpenQuery.trim()) {
                      handleOpenFile(quickOpenQuery.trim());
                      setShowQuickOpen(false);
                    }
                  } else if (e.key === 'Escape') {
                    setShowQuickOpen(false);
                  }
                }}
                placeholder="Type a file name or path (e.g. main.py)..."
                className="w-full bg-transparent text-base font-mono text-fg focus:outline-none placeholder-fg-subtle"
              />
              <span className="text-xs font-mono text-fg-subtle bg-raised px-2 py-0.5 rounded-control border border-line">
                ESC
              </span>
            </div>

            <div className="max-h-[340px] overflow-y-auto custom-scrollbar p-1.5 space-y-0.5">
              {(() => {
                const filtered = allFiles.filter(f =>
                  !quickOpenQuery.trim() ||
                  f.path.toLowerCase().includes(quickOpenQuery.toLowerCase()) ||
                  f.name.toLowerCase().includes(quickOpenQuery.toLowerCase())
                );
                if (filtered.length === 0) {
                  return (
                    <div className="p-4 text-center text-sm font-mono text-fg-subtle space-y-2">
                      <div>No matching files found in workspace tree.</div>
                      {quickOpenQuery.trim() && (
                        <button
                          onClick={() => {
                            handleOpenFile(quickOpenQuery.trim());
                            setShowQuickOpen(false);
                          }}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-control bg-selected hover:bg-accent text-accent-fg hover:text-white border border-accent/40 transition-colors text-xs cursor-pointer"
                        >
                          <Icons.FileCode />
                          <span>Open &quot;{quickOpenQuery.trim()}&quot; from disk</span>
                        </button>
                      )}
                    </div>
                  );
                }
                return filtered.slice(0, 50).map((file, idx) => {
                  const isSelected = idx === quickOpenIndex;
                  return (
                    <div
                      key={file.path}
                      onClick={() => {
                        handleOpenFile(file.path);
                        setShowQuickOpen(false);
                      }}
                      onMouseEnter={() => setQuickOpenIndex(idx)}
                      className={`flex items-center justify-between px-3 py-2 rounded-panel cursor-pointer font-mono text-sm transition-colors ${
                        isSelected
                          ? 'bg-selected text-accent-fg border border-accent/30'
                          : 'text-fg-muted hover:bg-raised hover:text-fg'
                      }`}
                    >
                      <div className="flex items-center gap-2 truncate">
                        {getFileIcon(file.name)}
                        <span className="font-medium text-fg">{file.name}</span>
                        <span className="text-xs text-fg-subtle truncate">{file.path}</span>
                      </div>
                      <span className="text-xs text-fg-subtle uppercase font-bold">{file.extension || 'file'}</span>
                    </div>
                  );
                });
              })()}
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
