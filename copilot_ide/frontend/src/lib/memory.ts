/* -- Persistent per-user memory types, pure helpers, and API client -- */

export interface UserMemoryState {
  last_project_path: string;
  last_project_name: string;
  last_project_kind: 'local' | 'github' | 'uploaded' | string;
  last_github_repo: Record<string, unknown> | null;
  last_studio_route: string;
  selected_model: string;
  permission_mode: 'approval' | 'auto_edit' | 'full_auto' | string;
  editor_prefs: Record<string, unknown>;
  ui_prefs: Record<string, unknown>;
  updated_at: number;
}

export interface RecentProjectRecord {
  project_key: string;
  project_path: string;
  project_name: string;
  kind: 'local' | 'github' | 'uploaded' | string;
  git_branch: string;
  github_meta: Record<string, unknown> | null;
  open_tabs: string[];
  active_tab_path: string;
  last_opened_at: number;
}

export interface ChatThreadSummary {
  id: string;
  project_key: string;
  title: string;
  message_count: number;
  preview: string;
  created_at: number;
  updated_at: number;
}

export interface ChatThreadDetail extends ChatThreadSummary {
  messages: Array<Record<string, unknown>>;
}

export interface MemorySummary {
  thread_count: number;
  recent_projects_count: number;
  studio_snapshots_count: number;
  last_project_name: string;
  updated_at: number;
}

export interface MemoryBootstrap {
  memory: UserMemoryState;
  recent_projects: RecentProjectRecord[];
  summary: MemorySummary;
}

export interface StudioSnapshot<T = Record<string, unknown>> {
  studio: 'architect' | 'conformance';
  snapshot_key: string;
  title: string;
  payload: T;
  updated_at: number;
}

export interface ArchitectMemoryPayload {
  studioMode?: string;
  prompt?: string;
  srsText?: string;
  uploadedSrsName?: string;
  linkedTargetCodebase?: string;
  asrSummary?: unknown;
  currentQuestion?: unknown;
  shouldStop?: boolean;
  readyToGenerate?: boolean;
  stopReason?: string;
  generatedArch?: unknown;
  juryEnabled?: boolean;
  jury?: unknown;
  diagramChanges?: unknown;
}

export interface ConformanceMemoryPayload {
  targetPath?: string;
  selectedBlueprintId?: string;
  mode?: string;
  includeExternal?: boolean;
  classifier?: string;
  lastScore?: number;
}

/** Pure helper: derive a concise thread title from the first user message. */
export function deriveThreadTitle(messages: Array<{ role?: string; content?: string }>): string {
  for (const msg of messages) {
    if (msg && msg.role === 'user' && typeof msg.content === 'string') {
      const trimmed = msg.content.trim();
      if (trimmed) {
        const firstLine = trimmed.split(/\r?\n/)[0].trim();
        return firstLine.length > 60 ? `${firstLine.slice(0, 60)}…` : firstLine;
      }
    }
  }
  return 'New chat';
}

/** Pure helper: compute canonical project key for local or GitHub workspaces. */
export function normalizeProjectKey(path: string, githubFullName?: string | null): string {
  const gh = (githubFullName || '').trim();
  if (gh) return `github:${gh}`;
  return (path || '').replace(/\\/g, '/').replace(/\/+$/, '').trim();
}

/** Pure helper: merge user-persisted recent project paths ahead of server paths without duplicates. */
export function mergeRecentProjectPaths(
  userProjects: Array<Pick<RecentProjectRecord, 'project_path' | 'kind'>>,
  serverPaths: string[],
): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  const add = (raw: string) => {
    const clean = (raw || '').replace(/\\/g, '/').trim();
    if (!clean || seen.has(clean)) return;
    seen.add(clean);
    out.push(clean);
  };
  for (const proj of userProjects) {
    if (proj.kind !== 'github') add(proj.project_path);
  }
  for (const p of serverPaths) add(p);
  return out;
}

function getHeaders(): Headers {
  const headers = new Headers({ 'Content-Type': 'application/json' });
  if (typeof window !== 'undefined') {
    try {
      const token = window.localStorage.getItem('archon.auth.token') || '';
      if (token) headers.set('Authorization', `Bearer ${token}`);
    } catch {}
  }
  return headers;
}

export async function fetchMemoryBootstrap(apiBase: string): Promise<MemoryBootstrap> {
  const res = await fetch(`${apiBase}/api/memory/bootstrap`, { headers: getHeaders() });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function patchMemoryState(
  apiBase: string,
  patch: Partial<Omit<UserMemoryState, 'updated_at'>>,
): Promise<{ memory: UserMemoryState }> {
  const res = await fetch(`${apiBase}/api/memory/state`, {
    method: 'PATCH',
    headers: getHeaders(),
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function upsertRecentProject(
  apiBase: string,
  payload: {
    project_key: string;
    project_path: string;
    project_name?: string;
    kind?: 'local' | 'github' | 'uploaded' | string;
    git_branch?: string;
    github_meta?: Record<string, unknown> | null;
    open_tabs?: string[];
    active_tab_path?: string;
    set_as_last?: boolean;
  },
): Promise<{ project: RecentProjectRecord; recent_projects: RecentProjectRecord[]; memory: UserMemoryState }> {
  const res = await fetch(`${apiBase}/api/memory/projects`, {
    method: 'PUT',
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function saveProjectTabs(
  apiBase: string,
  projectKey: string,
  openTabs: string[],
  activeTabPath: string,
): Promise<{ project: RecentProjectRecord } | null> {
  const res = await fetch(`${apiBase}/api/memory/projects/tabs`, {
    method: 'PUT',
    headers: getHeaders(),
    body: JSON.stringify({
      project_key: projectKey,
      open_tabs: openTabs,
      active_tab_path: activeTabPath,
    }),
  });
  if (!res.ok) return null;
  return res.json();
}

export async function deleteRecentProject(
  apiBase: string,
  projectKey: string,
): Promise<{ recent_projects: RecentProjectRecord[] }> {
  const res = await fetch(`${apiBase}/api/memory/projects?project_key=${encodeURIComponent(projectKey)}`, {
    method: 'DELETE',
    headers: getHeaders(),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function listChatThreads(
  apiBase: string,
  projectKey?: string,
  limit = 50,
): Promise<ChatThreadSummary[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (projectKey) params.set('project_key', projectKey);
  const res = await fetch(`${apiBase}/api/memory/chats?${params.toString()}`, { headers: getHeaders() });
  if (!res.ok) return [];
  const data = await res.json();
  return Array.isArray(data?.threads) ? data.threads : [];
}

export async function getChatThread(apiBase: string, threadId: string): Promise<ChatThreadDetail | null> {
  const res = await fetch(`${apiBase}/api/memory/chats/${encodeURIComponent(threadId)}`, { headers: getHeaders() });
  if (!res.ok) return null;
  const data = await res.json();
  return data?.thread ?? null;
}

export async function saveChatThread(
  apiBase: string,
  threadId: string,
  payload: { project_key: string; title?: string; messages: Array<Record<string, unknown>> },
): Promise<ChatThreadDetail | null> {
  const res = await fetch(`${apiBase}/api/memory/chats/${encodeURIComponent(threadId)}`, {
    method: 'PUT',
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  if (!res.ok) return null;
  const data = await res.json();
  return data?.thread ?? null;
}

export async function deleteChatThread(apiBase: string, threadId: string): Promise<boolean> {
  const res = await fetch(`${apiBase}/api/memory/chats/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
    headers: getHeaders(),
  });
  return res.ok;
}

export async function getStudioSnapshot<T = Record<string, unknown>>(
  apiBase: string,
  studio: 'architect' | 'conformance',
): Promise<{ latest: StudioSnapshot<T> | null; history: Array<StudioSnapshot<T>> }> {
  const res = await fetch(`${apiBase}/api/memory/studio/${studio}`, { headers: getHeaders() });
  if (!res.ok) return { latest: null, history: [] };
  return res.json();
}

export async function saveStudioSnapshot<T = Record<string, unknown>>(
  apiBase: string,
  studio: 'architect' | 'conformance',
  payload: T,
  snapshotKey = 'latest',
  title = '',
): Promise<StudioSnapshot<T> | null> {
  const res = await fetch(`${apiBase}/api/memory/studio/${studio}`, {
    method: 'PUT',
    headers: getHeaders(),
    body: JSON.stringify({ snapshot_key: snapshotKey, title, payload }),
  });
  if (!res.ok) return null;
  const data = await res.json();
  return data?.snapshot ?? null;
}

export async function deleteStudioSnapshot(
  apiBase: string,
  studio: 'architect' | 'conformance',
  snapshotKey: string,
): Promise<boolean> {
  const res = await fetch(
    `${apiBase}/api/memory/studio/${studio}/${encodeURIComponent(snapshotKey)}`,
    { method: 'DELETE', headers: getHeaders() },
  );
  return res.ok;
}

export async function clearAllMemory(apiBase: string): Promise<MemoryBootstrap> {
  const res = await fetch(`${apiBase}/api/memory/all`, {
    method: 'DELETE',
    headers: getHeaders(),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}
