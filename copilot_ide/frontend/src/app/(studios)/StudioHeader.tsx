"use client";
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Link, { useLinkStatus } from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { RouteDial } from '../components/ui/RouteDial';
import { useFeedback } from '../components/ui/Feedback';
import { useAuth } from './AuthContext';
import { ServiceStatus } from './ServiceStatus';
import { SoundToggle } from './SoundProvider';
import { usePaletteShortcut } from './CommandPalette';
import { useCommand, useOpenCommandPalette } from '../components/workspace/commandsContext';
import { useRunner } from '../components/workspace/useRunner';
import { API_BASE } from '@/lib/api';
import { EVAL_PREF_EVENT, EVAL_PREF_KEY, readEvalPref, writeEvalPref } from '@/lib/evalPref';

const APP_VERSION = 'v1.0';

const CORE_STUDIOS = [
  { href: '/ide', label: 'Editor' },
  { href: '/architect', label: 'Architect' },
  { href: '/conformance', label: 'Conformance' },
];

const EVAL_STUDIOS = [
  { href: '/evaluation', label: 'Evaluation' },
];

/* While a tab's navigation is blocked (in dev: the route compiling), cover the page with the loading
   dial. Portalled because the header's backdrop-blur would trap position:fixed inside it. */
function NavPending({ label }: { label: string }) {
  const { pending } = useLinkStatus();
  if (!pending) return null;
  return createPortal(
    <RouteDial delayed label={`OPENING ${label.toUpperCase()}`} className="fixed inset-x-0 top-[56px] bottom-0 z-40" />,
    document.body
  );
}

/* ── Top Universal Header & Studio Nav ─────────────────────── */
function AccountMenu() {
  const { user, authRequired, isBypass, memorySummary, refreshMemory, clearMemory, logout } = useAuth();
  const { confirmDialog, toast } = useFeedback();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    void refreshMemory();
    const onOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [open, refreshMemory]);

  if (!user || !authRequired) return null;

  const initials = (user.display_name || user.username || 'U')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(part => part[0]?.toUpperCase() || '')
    .join('') || 'U';
  const label = isBypass ? 'Local' : user.username;

  const handleClear = async () => {
    setOpen(false);
    const ok = await confirmDialog({
      title: 'Clear persistent memory?',
      body: 'This removes your saved chat history, recent repositories, open tab lists, and studio snapshots from this account.',
      confirmLabel: 'Clear memory',
      danger: true,
    });
    if (!ok) return;
    try {
      await clearMemory();
      toast({ tone: 'success', title: 'Persistent memory cleared' });
    } catch {
      toast({ tone: 'error', title: 'Could not clear memory' });
    }
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        aria-expanded={open}
        aria-haspopup="menu"
        title={`Signed in as ${user.display_name || user.username}`}
        className="flex items-center gap-1.5 pl-1 pr-2 py-0.5 rounded-full border border-line-subtle bg-surface hover:border-line-strong text-xs text-fg-soft hover:text-fg-strong transition-colors cursor-pointer"
      >
        <span className="w-5 h-5 rounded-full bg-raised border border-line text-[10px] font-mono font-semibold text-accent-fg flex items-center justify-center">
          {initials}
        </span>
        <span className="hidden sm:inline max-w-[96px] truncate font-mono">{label}</span>
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 mt-2 w-64 bg-surface border border-line-strong rounded-dialog shadow-raised p-3 z-50 space-y-3"
        >
          <div className="min-w-0 border-b border-line-subtle pb-2.5">
            <div className="text-sm font-medium text-fg-strong truncate">
              {user.display_name || user.username}
            </div>
            <div className="text-xs font-mono text-fg-muted truncate">@{user.username}</div>
            <div className="text-xs text-fg-subtle truncate mt-0.5">{user.email}</div>
          </div>

          <div className="grid grid-cols-3 gap-1.5 text-center">
            <div className="bg-canvas border border-line-subtle rounded-control py-1.5 px-1">
              <div className="text-sm font-mono font-semibold text-fg-strong tabular-nums">
                {memorySummary?.thread_count ?? 0}
              </div>
              <div className="text-[10px] text-fg-subtle">Chats</div>
            </div>
            <div className="bg-canvas border border-line-subtle rounded-control py-1.5 px-1">
              <div className="text-sm font-mono font-semibold text-fg-strong tabular-nums">
                {memorySummary?.recent_projects_count ?? 0}
              </div>
              <div className="text-[10px] text-fg-subtle">Repos</div>
            </div>
            <div className="bg-canvas border border-line-subtle rounded-control py-1.5 px-1">
              <div className="text-sm font-mono font-semibold text-fg-strong tabular-nums">
                {memorySummary?.studio_snapshots_count ?? 0}
              </div>
              <div className="text-[10px] text-fg-subtle">Studios</div>
            </div>
          </div>

          <div className="flex flex-col gap-1 border-t border-line-subtle pt-2">
            <button
              type="button"
              role="menuitem"
              onClick={() => void handleClear()}
              className="w-full text-left px-2.5 py-1.5 text-xs text-fg-muted hover:text-danger-fg hover:bg-danger/10 rounded-control transition-colors cursor-pointer"
            >
              Clear persistent memory
            </button>
            {!isBypass && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  void logout();
                }}
                className="w-full text-left px-2.5 py-1.5 text-xs text-fg-soft hover:text-fg-strong hover:bg-raised rounded-control transition-colors cursor-pointer"
              >
                Sign out
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function StudioHeader() {
  const pathname = usePathname();
  const router = useRouter();
  const { logout } = useAuth();
  const openPalette = useOpenCommandPalette();
  const shortcut = usePaletteShortcut();
  const runner = useRunner();
  const [evalParam, setEvalParam] = useState(false);
  const [evalPref, setEvalPref] = useState(false);
  const [discordConnected, setDiscordConnected] = useState(false);

  const toggleEvalPref = () => {
    const next = !evalPref;
    setEvalPref(next);
    writeEvalPref(next);
  };

  useCommand('settings.discord', { run: () => router.push('/discord') });
  useCommand('settings.toggleEval', { run: toggleEvalPref });
  useCommand('account.signOut', { run: () => void logout() });

  useEffect(() => {
    setEvalPref(readEvalPref());
    const onEvalPref = (ev: Event) => {
      const detail = (ev as CustomEvent<{ enabled?: boolean }>).detail;
      setEvalPref(typeof detail?.enabled === 'boolean' ? detail.enabled : readEvalPref());
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === EVAL_PREF_KEY) setEvalPref(readEvalPref());
    };
    window.addEventListener(EVAL_PREF_EVENT, onEvalPref);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(EVAL_PREF_EVENT, onEvalPref);
      window.removeEventListener('storage', onStorage);
    };
  }, []);

  useEffect(() => {
    if (typeof window !== 'undefined') {
      setEvalParam(window.location.search.includes('eval=1'));
    }
  }, [pathname]);

  useEffect(() => {
    fetch(`${API_BASE}/api/platform/discord/status`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d) setDiscordConnected(Boolean(d.bot_configured || d.webhook_configured));
      })
      .catch(() => {});

    const onDiscordStatus = (ev: Event) => {
      const detail = (ev as CustomEvent<{ connected?: boolean }>).detail;
      if (typeof detail?.connected === 'boolean') {
        setDiscordConnected(detail.connected);
      }
    };
    window.addEventListener('archon:discord-status', onDiscordStatus);
    return () => window.removeEventListener('archon:discord-status', onDiscordStatus);
  }, []);

  const showEvalStudios =
    evalPref ||
    evalParam ||
    pathname.startsWith('/evaluation') ||
    (runner.status === 'online' && Boolean(runner.info.eval_mode));

  if (!pathname || pathname === '/' || pathname === '/index.html' || pathname === '/login' || pathname.startsWith('/login/')) return null;

  const studios = showEvalStudios ? [...CORE_STUDIOS, ...EVAL_STUDIOS] : CORE_STUDIOS;

  return (
    <header className="border-b border-line-subtle bg-canvas/95 backdrop-blur-md sticky top-0 z-50 select-none">
      <div className="w-full px-4 sm:px-5 h-[56px] flex items-center justify-between gap-4">

        <div className="flex items-center gap-6 min-w-0">
          <Link href="/" className="flex items-center gap-2.5 flex-shrink-0 group">
            <img src="/aionlabs.svg" alt="" className="w-[18px] h-[18px] object-contain opacity-85 group-hover:opacity-100 transition-opacity" />
            <span className="hidden sm:inline text-sm font-medium text-fg-strong tracking-tight">
              Archon
            </span>
          </Link>

          {/* Unboxed typographic Studio Switcher */}
          <nav aria-label="Studios" className="flex items-center gap-1 min-w-0">
            {studios.map(({ href, label }) => {
              const active = pathname === href || pathname.startsWith(`${href}/`);
              return (
                <Link
                  key={href}
                  href={href}
                  aria-current={active ? 'page' : undefined}
                  title={label}
                  className={`h-[56px] inline-flex items-center px-2.5 sm:px-3 text-sm transition-colors relative whitespace-nowrap cursor-pointer ${
                    active
                      ? 'text-fg-strong font-medium after:absolute after:inset-x-2.5 after:bottom-0 after:h-[1.5px] after:bg-accent-fg'
                      : 'text-fg-muted hover:text-fg'
                  }`}
                >
                  <span>{label}</span>
                  <NavPending label={label} />
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="flex items-center gap-3 flex-shrink-0">
          <button
            type="button"
            onClick={() => {
              const next = showEvalStudios ? false : true;
              setEvalPref(next);
              writeEvalPref(next);
              if (!next && evalParam && typeof window !== 'undefined') {
                setEvalParam(false);
              }
            }}
            aria-pressed={showEvalStudios}
            title={showEvalStudios ? 'Hide Evaluation tab' : 'Show Evaluation tab'}
            className={`flex items-center gap-1.5 px-1.5 py-1 text-xs transition-colors cursor-pointer ${
              showEvalStudios ? 'text-fg-strong font-medium' : 'text-fg-muted hover:text-fg'
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${showEvalStudios ? 'bg-accent-fg' : 'bg-fg-subtle'}`} />
            <span className="hidden sm:inline">Eval</span>
          </button>
          <Link
            href="/discord"
            aria-current={pathname === '/discord' || pathname.startsWith('/discord/') ? 'page' : undefined}
            title={discordConnected ? 'Discord connected — open Discord portal' : 'Connect Discord bot or channel webhook'}
            className={`flex items-center gap-1.5 px-1.5 py-1 text-xs transition-colors ${
              pathname === '/discord' || pathname.startsWith('/discord/')
                ? 'text-fg-strong font-medium'
                : 'text-fg-muted hover:text-fg'
            }`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${discordConnected ? 'bg-success' : 'bg-fg-subtle'}`} />
            <span className="hidden sm:inline">Discord</span>
            <NavPending label="Discord" />
          </Link>
          <button
            onClick={openPalette}
            title={`Command palette (${shortcut})`}
            aria-label={`Command palette (${shortcut})`}
            className="hidden sm:flex items-center px-1.5 py-1 text-xs font-mono text-fg-subtle hover:text-fg cursor-pointer transition-colors"
          >
            <kbd>{shortcut}</kbd>
          </button>
          <SoundToggle />
          <ServiceStatus appVersion={APP_VERSION} />
          <AccountMenu />
        </div>
      </div>
    </header>
  );
}
