"use client";
import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import Link, { useLinkStatus } from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { RouteDial } from '../components/ui/RouteDial';
import { Icons } from '../components/ui/Icons';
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
  { href: '/ask', label: 'Ask' },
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
export function StudioHeader() {
  const pathname = usePathname();
  const router = useRouter();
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
    pathname.startsWith('/ask') ||
    pathname.startsWith('/evaluation') ||
    (runner.status === 'online' && Boolean(runner.info.eval_mode));

  if (!pathname || pathname === '/' || pathname === '/index.html') return null;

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
            title={showEvalStudios ? 'Hide Evaluation & Ask tabs' : 'Show Evaluation & Ask tabs'}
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
        </div>
      </div>
    </header>
  );
}
