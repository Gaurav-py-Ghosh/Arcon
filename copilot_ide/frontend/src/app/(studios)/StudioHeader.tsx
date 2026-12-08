"use client";
import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import Link, { useLinkStatus } from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { RouteDial } from '../components/ui/RouteDial';
import { Icons } from '../components/ui/Icons';
import { ServiceStatus } from './ServiceStatus';
import { usePaletteShortcut } from './CommandPalette';
import { useCommand, useOpenCommandPalette } from '../components/workspace/commandsContext';
import { useRunner } from '../components/workspace/useRunner';
import { API_BASE } from '@/lib/api';

const APP_VERSION = 'v1.0';

const CORE_STUDIOS = [
  { href: '/ide', label: 'Editor', Icon: Icons.ArchonAI, activeClass: 'bg-selected text-accent-fg border border-accent/30 shadow-md' },
  { href: '/architect', label: 'Architect', Icon: Icons.Architecture, activeClass: 'bg-selected text-ai border border-[#8b5cf6]/40 shadow-md' },
  { href: '/conformance', label: 'Conformance', Icon: Icons.Conformance, activeClass: 'bg-[#1b1b1a] text-[#e8ff00] border border-[#e8ff00]/50 shadow-md' },
];

const EVAL_STUDIOS = [
  { href: '/ask', label: 'Ask', Icon: Icons.Bolt, activeClass: 'bg-selected text-accent-fg border border-accent/30 shadow-md' },
  { href: '/evaluation', label: 'Evaluation', Icon: Icons.Chart, activeClass: 'bg-selected text-success-fg border border-success/40 shadow-md' },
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
  const [discordConnected, setDiscordConnected] = useState(false);

  useCommand('settings.discord', { run: () => router.push('/discord') });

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
    evalParam ||
    pathname.startsWith('/ask') ||
    pathname.startsWith('/evaluation') ||
    (runner.status === 'online' && Boolean(runner.info.eval_mode));

  const studios = showEvalStudios ? [...CORE_STUDIOS, ...EVAL_STUDIOS] : CORE_STUDIOS;

  return (
    <header className="border-b border-line-subtle bg-canvas/95 backdrop-blur-md sticky top-0 z-50 select-none">
      <div className="max-w-[1400px] mx-auto px-3 sm:px-6 h-[56px] flex items-center justify-between gap-2">

        <Link href="/ide" className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-panel bg-raised border border-line flex items-center justify-center p-1.5">
            <img src="/aionlabs.svg" alt="" className="w-full h-full object-contain" />
          </div>
          <span className="hidden lg:inline text-lg font-semibold text-fg tracking-tight">
            Archon
          </span>
        </Link>

        {/* Center Studio Switcher */}
        <nav aria-label="Studios" className="flex items-center p-1 bg-surface border border-line rounded-panel shadow-inner gap-0.5 sm:gap-1 min-w-0">
          {studios.map(({ href, label, Icon, activeClass }) => {
            const active = pathname === href || pathname.startsWith(`${href}/`);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? 'page' : undefined}
                title={label}
                className={`flex items-center gap-2 px-2 sm:px-3.5 py-1.5 rounded-panel text-sm font-mono font-semibold transition-all cursor-pointer ${
                  active ? activeClass : 'text-fg-subtle hover:text-fg-soft'
                }`}
              >
                <Icon />
                {/* Icons only on narrow screens; the label stays for screen readers */}
                <span className="sr-only md:not-sr-only">{label}</span>
                <NavPending label={label} />
              </Link>
            );
          })}
        </nav>

        <div className="flex items-center gap-1.5">
          <Link
            href="/discord"
            aria-current={pathname === '/discord' || pathname.startsWith('/discord/') ? 'page' : undefined}
            title={discordConnected ? 'Discord connected — open Discord portal' : 'Connect Discord bot or channel webhook'}
            className={`flex items-center gap-1.5 px-2.5 py-1 rounded-control border text-xs font-medium transition-colors ${
              pathname === '/discord' || pathname.startsWith('/discord/')
                ? 'bg-selected border-[#5865F2]/60 text-fg'
                : 'bg-surface border-line text-fg-muted hover:text-fg-soft hover:border-line-strong'
            }`}
          >
            <span className={`w-2 h-2 rounded-full ${discordConnected ? 'bg-success' : 'bg-[#5865F2]'}`} />
            <span className="hidden sm:inline">Discord</span>
            <NavPending label="Discord" />
          </Link>
          <button
            onClick={openPalette}
            title={`Command palette (${shortcut})`}
            aria-label={`Command palette (${shortcut})`}
            className="hidden sm:flex items-center gap-1.5 px-2 py-1 rounded-control border border-line bg-surface text-xs text-fg-muted hover:text-fg-soft hover:border-line-strong cursor-pointer"
          >
            <kbd className="font-mono text-fg-soft">{shortcut}</kbd>
          </button>
          <ServiceStatus appVersion={APP_VERSION} />
        </div>
      </div>
    </header>
  );
}
