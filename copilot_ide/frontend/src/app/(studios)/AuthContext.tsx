"use client";
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { API_BASE } from '@/lib/api';
import {
  AUTH_UNAUTHORIZED_EVENT,
  clearAuthToken,
  clearUserBrowserCache,
  fetchAuthMe,
  installAuthFetch,
  loginUser,
  logoutUser,
  registerUser,
  setAuthToken,
  type AuthUser,
} from '@/lib/auth';
import {
  clearAllMemory,
  fetchMemoryBootstrap,
  patchMemoryState,
  saveProjectTabs,
  upsertRecentProject,
  type MemorySummary,
  type RecentProjectRecord,
  type UserMemoryState,
} from '@/lib/memory';

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  authRequired: boolean;
  isBypass: boolean;
  memory: UserMemoryState | null;
  recentProjects: RecentProjectRecord[];
  memorySummary: MemorySummary | null;
  refreshMemory: () => Promise<void>;
  updateMemory: (patch: Partial<Omit<UserMemoryState, 'updated_at'>>) => Promise<void>;
  recordProjectOpen: (payload: {
    project_key: string;
    project_path: string;
    project_name?: string;
    kind?: 'local' | 'github' | 'uploaded' | string;
    git_branch?: string;
    github_meta?: Record<string, unknown> | null;
    open_tabs?: string[];
    active_tab_path?: string;
    set_as_last?: boolean;
  }) => Promise<void>;
  saveTabsForProject: (projectKey: string, openTabs: string[], activeTabPath: string) => Promise<void>;
  login: (identifier: string, password: string) => Promise<void>;
  register: (payload: { username: string; email: string; password: string; display_name?: string }) => Promise<void>;
  logout: () => Promise<void>;
  clearMemory: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const TRACKED_STUDIO_ROUTES = new Set(['/ide', '/architect', '/conformance', '/discord']);

function isLoginPath(pathname: string | null): boolean {
  if (!pathname) return false;
  return pathname === '/login' || pathname === '/login/' || pathname.startsWith('/login/');
}

function safeNextRoute(rawNext: string | null): string {
  if (!rawNext) return '/ide';
  const trimmed = rawNext.trim();
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || isLoginPath(trimmed)) {
    return '/ide';
  }
  return trimmed;
}

if (typeof window !== 'undefined') {
  installAuthFetch(API_BASE);
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();

  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(true);
  const [isBypass, setIsBypass] = useState(false);
  const [memory, setMemory] = useState<UserMemoryState | null>(null);
  const [recentProjects, setRecentProjects] = useState<RecentProjectRecord[]>([]);
  const [memorySummary, setMemorySummary] = useState<MemorySummary | null>(null);
  const lastTrackedRouteRef = useRef<string>('');

  const refreshMemory = useCallback(async () => {
    try {
      const boot = await fetchMemoryBootstrap(API_BASE);
      setMemory(boot.memory);
      setRecentProjects(boot.recent_projects || []);
      setMemorySummary(boot.summary || null);
    } catch {
      // Keep existing state if backend is momentarily unavailable
    }
  }, []);

  useEffect(() => {
    installAuthFetch(API_BASE);
    let cancelled = false;

    const bootstrap = async () => {
      try {
        const me = await fetchAuthMe(API_BASE);
        if (cancelled) return;
        setAuthRequired(Boolean(me.auth_required));
        setIsBypass(Boolean(me.bypass));
        if (me.authenticated && me.user) {
          setUser(me.user);
          try {
            const boot = await fetchMemoryBootstrap(API_BASE);
            if (!cancelled) {
              setMemory(boot.memory);
              setRecentProjects(boot.recent_projects || []);
              setMemorySummary(boot.summary || null);
            }
          } catch {}
        } else {
          setUser(null);
          setMemory(null);
          setRecentProjects([]);
          setMemorySummary(null);
        }
      } catch {
        if (!cancelled) {
          setUser(null);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      if (isLoginPath(pathname)) return;
      clearAuthToken();
      setUser(null);
      setMemory(null);
      setRecentProjects([]);
      setMemorySummary(null);
      const search = typeof window !== 'undefined' ? window.location.search : '';
      const next = `${pathname || '/ide'}${search}`;
      router.replace(`/login?next=${encodeURIComponent(next)}`);
    };
    window.addEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized);
  }, [pathname, router]);

  const onLoginPage = isLoginPath(pathname);

  // Route guard: redirect unauthenticated users to /login when auth is required
  useEffect(() => {
    if (loading) return;
    if (authRequired && !user && !onLoginPage) {
      const search = typeof window !== 'undefined' ? window.location.search : '';
      const next = `${pathname || '/ide'}${search}`;
      router.replace(`/login?next=${encodeURIComponent(next)}`);
      return;
    }
    if (onLoginPage && (!authRequired || user)) {
      const params = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null;
      const target = safeNextRoute(params?.get('next') ?? null);
      router.replace(target);
    }
  }, [loading, authRequired, user, onLoginPage, pathname, router]);

  const updateMemory = useCallback(async (patch: Partial<Omit<UserMemoryState, 'updated_at'>>) => {
    setMemory(prev => (prev ? { ...prev, ...patch } : prev));
    try {
      const res = await patchMemoryState(API_BASE, patch);
      setMemory(res.memory);
    } catch {}
  }, []);

  const recordProjectOpen = useCallback(
    async (payload: {
      project_key: string;
      project_path: string;
      project_name?: string;
      kind?: 'local' | 'github' | 'uploaded' | string;
      git_branch?: string;
      github_meta?: Record<string, unknown> | null;
      open_tabs?: string[];
      active_tab_path?: string;
      set_as_last?: boolean;
    }) => {
      if (!user) return;
      try {
        const res = await upsertRecentProject(API_BASE, payload);
        setRecentProjects(res.recent_projects || []);
        setMemory(res.memory);
        setMemorySummary(prev =>
          prev
            ? {
                ...prev,
                recent_projects_count: (res.recent_projects || []).length,
                last_project_name: res.memory?.last_project_name || prev.last_project_name,
              }
            : prev,
        );
      } catch {}
    },
    [user],
  );

  const saveTabsForProject = useCallback(
    async (projectKey: string, openTabs: string[], activeTabPath: string) => {
      if (!user || !projectKey) return;
      try {
        const res = await saveProjectTabs(API_BASE, projectKey, openTabs, activeTabPath);
        if (res?.project) {
          setRecentProjects(prev =>
            prev.map(p => (p.project_key === res.project.project_key ? res.project : p)),
          );
        }
      } catch {}
    },
    [user],
  );

  // Track last visited studio route per user
  useEffect(() => {
    if (loading || !user || !pathname) return;
    const normalized = pathname.endsWith('/') && pathname.length > 1 ? pathname.slice(0, -1) : pathname;
    if (!TRACKED_STUDIO_ROUTES.has(normalized)) return;
    if (lastTrackedRouteRef.current === normalized) return;
    lastTrackedRouteRef.current = normalized;
    void updateMemory({ last_studio_route: normalized });
  }, [loading, user, pathname, updateMemory]);

  const finishAuth = useCallback(async (token: string, nextUser: AuthUser) => {
    clearUserBrowserCache();
    setAuthToken(token);
    setUser(nextUser);
    setIsBypass(false);
    try {
      const boot = await fetchMemoryBootstrap(API_BASE);
      setMemory(boot.memory);
      setRecentProjects(boot.recent_projects || []);
      setMemorySummary(boot.summary || null);
    } catch {}
    const params = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null;
    const target = safeNextRoute(params?.get('next') ?? null);
    router.replace(target);
  }, [router]);

  const login = useCallback(
    async (identifier: string, password: string) => {
      const res = await loginUser(API_BASE, identifier, password);
      await finishAuth(res.token, res.user);
    },
    [finishAuth],
  );

  const register = useCallback(
    async (payload: { username: string; email: string; password: string; display_name?: string }) => {
      const res = await registerUser(API_BASE, payload);
      await finishAuth(res.token, res.user);
    },
    [finishAuth],
  );

  const logout = useCallback(async () => {
    await logoutUser(API_BASE);
    clearAuthToken();
    clearUserBrowserCache();
    setUser(null);
    setMemory(null);
    setRecentProjects([]);
    setMemorySummary(null);
    lastTrackedRouteRef.current = '';
    router.replace('/login');
  }, [router]);

  const clearMemory = useCallback(async () => {
    if (!user) return;
    const fresh = await clearAllMemory(API_BASE);
    clearUserBrowserCache();
    setMemory(fresh.memory);
    setRecentProjects([]);
    setMemorySummary(fresh.summary);
  }, [user]);

  const shouldBlockRender = loading || (authRequired && !user && !onLoginPage);

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        authRequired,
        isBypass,
        memory,
        recentProjects,
        memorySummary,
        refreshMemory,
        updateMemory,
        recordProjectOpen,
        saveTabsForProject,
        login,
        register,
        logout,
        clearMemory,
      }}
    >
      {shouldBlockRender ? (
        <div className="min-h-screen bg-canvas flex flex-col items-center justify-center gap-3 text-fg-muted select-none">
          <img src="/aionlabs.svg" alt="" className="w-7 h-7 opacity-80 animate-pulse-slow" />
          <span className="text-xs font-mono tracking-wider uppercase text-fg-subtle">
            {loading ? 'Restoring session…' : 'Redirecting to sign in…'}
          </span>
        </div>
      ) : (
        children
      )}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}
