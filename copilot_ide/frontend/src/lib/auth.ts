/* -- Browser authentication token storage, fetch interceptor, and auth API client -- */

export const AUTH_TOKEN_KEY = 'archon.auth.token';
export const AUTH_UNAUTHORIZED_EVENT = 'archon:auth-unauthorized';

export interface AuthUser {
  id: string;
  username: string;
  email: string;
  display_name: string;
  created_at: number;
  last_login_at: number | null;
}

export interface AuthStatusResponse {
  auth_required: boolean;
  has_users: boolean;
}

export interface AuthMeResponse {
  authenticated: boolean;
  auth_required: boolean;
  bypass: boolean;
  user: AuthUser | null;
}

export interface AuthSessionResponse {
  token: string;
  expires_at: number;
  user: AuthUser;
  auth_required: boolean;
}

export function getAuthToken(): string {
  if (typeof window === 'undefined') return '';
  try {
    return window.localStorage.getItem(AUTH_TOKEN_KEY) || '';
  } catch {
    return '';
  }
}

export function setAuthToken(token: string): void {
  if (typeof window === 'undefined') return;
  try {
    if (token) window.localStorage.setItem(AUTH_TOKEN_KEY, token);
    else window.localStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {}
}

export function clearAuthToken(): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {}
}

export function authHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const token = getAuthToken();
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return headers;
}

/** Clear per-user browser caches so switching accounts on a shared browser never leaks state. */
export function clearUserBrowserCache(): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem('archon.ide.lastProject');
    window.localStorage.removeItem('archon.ide.githubRepoInfo');
    const toRemove: string[] = [];
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (k && k.startsWith('archon.chat.v1:')) toRemove.push(k);
    }
    for (const k of toRemove) window.localStorage.removeItem(k);
  } catch {}
  try {
    const sessRemove: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i++) {
      const k = window.sessionStorage.key(i);
      if (k && k.startsWith('arcgen:')) sessRemove.push(k);
    }
    for (const k of sessRemove) window.sessionStorage.removeItem(k);
  } catch {}
}

let fetchWrapped = false;
let trackedApiBase = '';

function shouldAttachAuth(urlStr: string, apiBase: string): boolean {
  if (!urlStr) return false;
  if (apiBase && urlStr.startsWith(apiBase)) return true;
  if (urlStr.startsWith('/api/')) return true;
  if (typeof window !== 'undefined' && urlStr.startsWith(window.location.origin + '/api/')) return true;
  return false;
}

function isAuthEndpoint(urlStr: string): boolean {
  return urlStr.includes('/api/auth/');
}

/** Idempotently wrap window.fetch so requests to the orchestrator carry the Bearer token. */
export function installAuthFetch(apiBase: string): void {
  if (typeof window === 'undefined') return;
  trackedApiBase = (apiBase || '').replace(/\/+$/, '');
  if (fetchWrapped) return;
  fetchWrapped = true;

  const originalFetch = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const urlStr =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;

    const attach = shouldAttachAuth(urlStr, trackedApiBase);
    let response: Response;
    if (attach) {
      const token = getAuthToken();
      if (token) {
        const mergedHeaders = new Headers(
          init?.headers ?? (input instanceof Request ? input.headers : undefined),
        );
        if (!mergedHeaders.has('Authorization')) {
          mergedHeaders.set('Authorization', `Bearer ${token}`);
        }
        response = await originalFetch(input, { ...init, headers: mergedHeaders });
      } else {
        response = await originalFetch(input, init);
      }
      if (response.status === 401 && !isAuthEndpoint(urlStr)) {
        window.dispatchEvent(new CustomEvent(AUTH_UNAUTHORIZED_EVENT));
      }
      return response;
    }

    return originalFetch(input, init);
  };
}

function parseErrorMessage(body: string, fallback: string): string {
  try {
    const parsed = JSON.parse(body);
    if (typeof parsed?.detail === 'string' && parsed.detail) return parsed.detail;
  } catch {}
  const text = body.trim().slice(0, 200);
  return text || fallback;
}

export async function fetchAuthStatus(apiBase: string): Promise<AuthStatusResponse> {
  const res = await fetch(`${apiBase}/api/auth/status`);
  if (!res.ok) throw new Error(parseErrorMessage(await res.text(), 'Could not check auth status.'));
  return res.json();
}

export async function fetchAuthMe(apiBase: string): Promise<AuthMeResponse> {
  const res = await fetch(`${apiBase}/api/auth/me`, { headers: authHeaders() });
  if (!res.ok) throw new Error(parseErrorMessage(await res.text(), 'Could not verify session.'));
  return res.json();
}

export async function loginUser(
  apiBase: string,
  identifier: string,
  password: string,
): Promise<AuthSessionResponse> {
  const res = await fetch(`${apiBase}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ identifier, password }),
  });
  if (!res.ok) throw new Error(parseErrorMessage(await res.text(), 'Invalid credentials.'));
  return res.json();
}

export async function registerUser(
  apiBase: string,
  payload: { username: string; email: string; password: string; display_name?: string },
): Promise<AuthSessionResponse> {
  const res = await fetch(`${apiBase}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(parseErrorMessage(await res.text(), 'Could not create account.'));
  return res.json();
}

export async function logoutUser(apiBase: string): Promise<void> {
  try {
    await fetch(`${apiBase}/api/auth/logout`, {
      method: 'POST',
      headers: authHeaders(),
    });
  } catch {}
}

export async function updateUserProfile(
  apiBase: string,
  payload: { display_name?: string; current_password?: string; new_password?: string },
): Promise<{ user: AuthUser }> {
  const res = await fetch(`${apiBase}/api/auth/profile`, {
    method: 'PUT',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(parseErrorMessage(await res.text(), 'Could not update profile.'));
  return res.json();
}
