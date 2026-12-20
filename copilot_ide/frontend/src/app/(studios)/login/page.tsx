"use client";
import React, { Suspense, useEffect, useState } from 'react';
import { API_BASE } from '@/lib/api';
import { fetchAuthStatus } from '@/lib/auth';
import { useAuth } from '../AuthContext';

type AuthMode = 'login' | 'register';

function LoginFormInner() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<AuthMode>('login');
  const [identifier, setIdentifier] = useState('');
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    fetchAuthStatus(API_BASE)
      .then((st) => {
        if (!cancelled && st && st.has_users === false) {
          setMode('register');
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const switchMode = (next: AuthMode) => {
    setMode(next);
    setError('');
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');

    if (mode === 'login') {
      if (!identifier.trim() || !password) {
        setError('Enter your username or email and password.');
        return;
      }
      setSubmitting(true);
      try {
        await login(identifier.trim(), password);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Sign in failed.');
      } finally {
        setSubmitting(false);
      }
      return;
    }

    const cleanUser = username.trim();
    const cleanEmail = email.trim();
    if (!/^[a-zA-Z0-9._-]{3,32}$/.test(cleanUser)) {
      setError("Username must be 3-32 characters (letters, numbers, '.', '_', '-').");
      return;
    }
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cleanEmail)) {
      setError('Enter a valid email address.');
      return;
    }
    if (password.length < 6) {
      setError('Password must be at least 6 characters.');
      return;
    }
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }

    setSubmitting(true);
    try {
      await register({
        username: cleanUser,
        email: cleanEmail,
        password,
        display_name: displayName.trim() || undefined,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create account.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas text-fg flex flex-col items-center justify-center px-4 py-12 relative overflow-hidden">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            'radial-gradient(50% 42% at 50% 28%, rgba(229, 198, 143, 0.08) 0%, rgba(168, 126, 60, 0.03) 40%, transparent 75%)',
        }}
      />

      <div className="relative z-10 w-full max-w-[400px] space-y-6">
        <div className="flex flex-col items-center gap-3 text-center">
          <img src="/aionlabs.svg" alt="Archon" className="w-8 h-8 object-contain opacity-95" />
          <div>
            <h1 className="text-xl font-medium text-fg-strong tracking-tight">Archon</h1>
            <p className="text-sm text-fg-muted mt-1">
              {mode === 'login'
                ? 'Sign in to restore your workspace, chats, and studio sessions.'
                : 'Create an account to keep your repos, chats, and architecture history.'}
            </p>
          </div>
        </div>

        <div className="bg-surface border border-line rounded-dialog p-6 shadow-raised">
          {/* Segmented Mode Tabs */}
          <div className="grid grid-cols-2 gap-1 p-1 bg-canvas border border-line-subtle rounded-control mb-5">
            <button
              type="button"
              onClick={() => switchMode('login')}
              className={`py-1.5 text-sm font-medium rounded-control transition-colors cursor-pointer ${
                mode === 'login'
                  ? 'bg-raised text-fg-strong border border-line'
                  : 'text-fg-muted hover:text-fg border border-transparent'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => switchMode('register')}
              className={`py-1.5 text-sm font-medium rounded-control transition-colors cursor-pointer ${
                mode === 'register'
                  ? 'bg-raised text-fg-strong border border-line'
                  : 'text-fg-muted hover:text-fg border border-transparent'
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'login' ? (
              <div>
                <label htmlFor="auth-identifier" className="block text-xs font-medium text-fg-muted mb-1.5">
                  Username or email
                </label>
                <input
                  id="auth-identifier"
                  type="text"
                  autoComplete="username"
                  autoFocus
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="developer or you@example.com"
                  className="w-full px-3 py-2 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                />
              </div>
            ) : (
              <>
                <div>
                  <label htmlFor="auth-username" className="block text-xs font-medium text-fg-muted mb-1.5">
                    Username
                  </label>
                  <input
                    id="auth-username"
                    type="text"
                    autoComplete="username"
                    autoFocus
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="dev_name"
                    className="w-full px-3 py-2 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label htmlFor="auth-email" className="block text-xs font-medium text-fg-muted mb-1.5">
                    Email
                  </label>
                  <input
                    id="auth-email"
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    className="w-full px-3 py-2 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                  />
                </div>
                <div>
                  <label htmlFor="auth-display" className="block text-xs font-medium text-fg-muted mb-1.5">
                    Display name <span className="text-fg-subtle font-normal">(optional)</span>
                  </label>
                  <input
                    id="auth-display"
                    type="text"
                    autoComplete="name"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="Ada Lovelace"
                    className="w-full px-3 py-2 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                  />
                </div>
              </>
            )}

            <div>
              <label htmlFor="auth-password" className="block text-xs font-medium text-fg-muted mb-1.5">
                Password
              </label>
              <div className="relative">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === 'login' ? 'Enter password' : 'At least 6 characters'}
                  className="w-full px-3 py-2 pr-14 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xs font-mono text-fg-subtle hover:text-fg cursor-pointer"
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            {mode === 'register' && (
              <div>
                <label htmlFor="auth-confirm" className="block text-xs font-medium text-fg-muted mb-1.5">
                  Confirm password
                </label>
                <input
                  id="auth-confirm"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter password"
                  className="w-full px-3 py-2 text-sm bg-canvas border border-line rounded-control text-fg-strong placeholder-fg-subtle focus:outline-none focus:border-accent"
                />
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="px-3 py-2 text-xs text-danger-fg bg-danger/10 border border-danger/30 rounded-control"
              >
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full py-2.5 text-sm font-medium text-canvas bg-accent hover:bg-accent-fg disabled:opacity-60 disabled:cursor-not-allowed rounded-control transition-colors cursor-pointer"
            >
              {submitting
                ? mode === 'login'
                  ? 'Signing in…'
                  : 'Creating account…'
                : mode === 'login'
                  ? 'Sign In'
                  : 'Create Account'}
            </button>
          </form>
        </div>

        <p className="text-center text-xs text-fg-subtle leading-relaxed">
          Persistent chat history, last opened repository &amp; tabs, Architect drafts, and Conformance snapshots are synced to your account.
        </p>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen bg-canvas flex items-center justify-center text-xs font-mono text-fg-subtle">
          Loading…
        </div>
      }
    >
      <LoginFormInner />
    </Suspense>
  );
}
