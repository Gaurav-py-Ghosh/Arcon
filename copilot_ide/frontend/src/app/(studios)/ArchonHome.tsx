"use client";

import React, { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ARCHON_ASCII_ART } from './ide/editorText';
import { ServiceStatus } from './ServiceStatus';
import { SoundToggle } from './SoundProvider';
import { usePaletteShortcut } from './CommandPalette';
import { useOpenCommandPalette } from '../components/workspace/commandsContext';
import { useAuth } from './AuthContext';
import { API_BASE } from '@/lib/api';
import { SLASH_HINTS, applySlashSideEffects, resolveSlashInput } from '@/lib/slashCommands';
import { playRepelSound, playRippleSound } from '@/lib/soundEngine';

interface Ripple {
  x: number;
  y: number;
  born: number;
}

const ASCII_LINES = ARCHON_ASCII_ART.split('\n');
const GRID_ROWS = ASCII_LINES.length;
const GRID_COLS = Math.max(...ASCII_LINES.map(l => l.length));
const RIPPLE_CHARS = ['·', ':', '-', '=', '+'];

function glyphStyle(ch: string): { r: number; g: number; b: number; baseAlpha: number } {
  if (ch === '@' || ch === '%' || ch === '#') {
    return { r: 245, g: 240, b: 230, baseAlpha: 0.96 }; // Carrara marble ivory
  }
  if (ch === '*' || ch === '+' || ch === '=') {
    return { r: 208, g: 196, b: 174, baseAlpha: 0.84 }; // Warm limestone
  }
  return { r: 144, g: 136, b: 122, baseAlpha: 0.64 }; // Carved relief shadow
}

function formatClock(now: Date): string {
  return now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}

export function ArchonHome() {
  const router = useRouter();
  const { user, authRequired, isBypass, memory, logout } = useAuth();
  const openPalette = useOpenCommandPalette();
  const paletteShortcut = usePaletteShortcut();

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const pointerRef = useRef<{ x: number; y: number; active: boolean }>({ x: -9999, y: -9999, active: false });
  const ripplesRef = useRef<Ripple[]>([]);
  const artBoundsRef = useRef<{ x: number; y: number; w: number; h: number }>({ x: 0, y: 0, w: 0, h: 0 });
  const lastHoverAudioRef = useRef<{ x: number; y: number; time: number }>({ x: -9999, y: -9999, time: 0 });

  const [query, setQuery] = useState('');
  const [focused, setFocused] = useState(false);
  const [projectName, setProjectName] = useState<string>('');
  const [clock, setClock] = useState<string>('');

  // Fetch active workspace name once (optional, quiet fallback if backend offline)
  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE}/api/workspace/projects`)
      .then(r => (r.ok ? r.json() : null))
      .then(data => {
        if (!cancelled && data?.current_project) {
          setProjectName(String(data.current_project));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // Client-only clock so static export hydration matches
  useEffect(() => {
    setClock(formatClock(new Date()));
    const id = setInterval(() => setClock(formatClock(new Date())), 30_000);
    return () => clearInterval(id);
  }, []);

  // Auto-focus prompt on desktop viewports only
  useEffect(() => {
    if (typeof window !== 'undefined' && window.innerWidth >= 768) {
      inputRef.current?.focus();
    }
  }, []);

  // Interactive ASCII David sculpture canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    const stage = stageRef.current;
    if (!canvas || !stage) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let rafId = 0;
    let width = 0;
    let height = 0;
    let dpr = 1;

    const measure = () => {
      const rect = stage.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, Math.floor(rect.width));
      height = Math.max(1, Math.floor(rect.height));
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
    };

    const drawFrame = (nowMs: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      // Fit 33 rows x ~55 cols comfortably inside stage on both 390px mobile and 1440px desktop
      const maxByWidth = (width * 0.88) / (GRID_COLS * 0.62);
      const maxByHeight = (height * 0.84) / (GRID_ROWS * 1.18);
      const fontSize = Math.max(7.5, Math.min(13.5, maxByWidth, maxByHeight));
      const charW = fontSize * 0.62;
      const lineH = fontSize * 1.18;
      const artW = GRID_COLS * charW;
      const artH = GRID_ROWS * lineH;
      const originX = (width - artW) / 2;
      const originY = Math.max(12, (height - artH) * 0.54);
      artBoundsRef.current = { x: originX, y: originY, w: artW, h: artH };

      ctx.font = `500 ${fontSize}px ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace`;
      ctx.textBaseline = 'middle';
      ctx.textAlign = 'center';

      const reduced = reduceMotion.matches;
      const t = reduced ? 0 : nowMs * 0.001;
      const ptr = pointerRef.current;

      // Prune finished ripples (>1.15s)
      const ripples = ripplesRef.current.filter(r => nowMs - r.born < 1150);
      ripplesRef.current = ripples;

      // Subtle expanding ambient ASCII ripples where clicked
      if (!reduced) {
        for (const rip of ripples) {
          const age = (nowMs - rip.born) / 1150;
          const radius = 14 + age * 140;
          const alpha = (1 - age) * 0.45;
          const steps = 20;
          ctx.fillStyle = `rgba(232, 202, 148, ${alpha.toFixed(3)})`;
          for (let s = 0; s < steps; s++) {
            const ang = (s / steps) * Math.PI * 2 + age * 0.6;
            const rx = rip.x + Math.cos(ang) * radius;
            const ry = rip.y + Math.sin(ang) * radius;
            const glyph = RIPPLE_CHARS[Math.min(RIPPLE_CHARS.length - 1, Math.floor(age * RIPPLE_CHARS.length))];
            ctx.fillText(glyph, rx, ry);
          }
        }
      }

      // Draw David sculpture glyph by glyph
      for (let r = 0; r < ASCII_LINES.length; r++) {
        const line = ASCII_LINES[r];
        for (let c = 0; c < line.length; c++) {
          const ch = line[c];
          if (ch === ' ') continue;

          const baseX = originX + c * charW + charW * 0.5;
          const baseY = originY + r * lineH + lineH * 0.5;

          const style = glyphStyle(ch);
          // Slow ambient raking daylight drift across the marble
          const drift = reduced ? 0 : Math.sin(t * 0.85 + c * 0.11 - r * 0.09);
          let alpha = style.baseAlpha + drift * 0.09;
          let dx = 0;
          let dy = reduced ? 0 : Math.sin(t * 0.9 + c * 0.14) * 0.7;

          // Pointer light + gentle spring parting within 90px
          if (!reduced && ptr.active) {
            const vx = baseX - ptr.x;
            const vy = baseY - ptr.y;
            const dist = Math.hypot(vx, vy);
            if (dist < 90) {
              const falloff = 1 - dist / 90;
              alpha = Math.min(1, alpha + falloff * 0.28);
              if (dist > 0.5) {
                const push = falloff * falloff * 3.2;
                dx += (vx / dist) * push;
                dy += (vy / dist) * push;
              }
            }
          }

          // Click ripple shimmer over sculpture
          if (!reduced && ripples.length > 0) {
            for (const rip of ripples) {
              const age = (nowMs - rip.born) / 1150;
              const radius = 14 + age * 140;
              const d = Math.hypot(baseX - rip.x, baseY - rip.y);
              const band = Math.abs(d - radius);
              if (band < 22) {
                const hit = (1 - band / 22) * (1 - age);
                alpha = Math.min(1, alpha + hit * 0.35);
                dy -= hit * 1.8;
              }
            }
          }

          ctx.fillStyle = `rgba(${style.r}, ${style.g}, ${style.b}, ${Math.max(0.15, Math.min(1, alpha)).toFixed(3)})`;
          ctx.fillText(ch, baseX + dx, baseY + dy);
        }
      }
    };

    measure();
    drawFrame(performance.now());

    const loop = (now: number) => {
      if (document.visibilityState === 'visible' && !reduceMotion.matches) {
        drawFrame(now);
        rafId = window.requestAnimationFrame(loop);
      }
    };

    const startOrStatic = () => {
      window.cancelAnimationFrame(rafId);
      if (reduceMotion.matches || document.visibilityState !== 'visible') {
        drawFrame(performance.now());
      } else {
        rafId = window.requestAnimationFrame(loop);
      }
    };

    startOrStatic();

    const ro = new ResizeObserver(() => {
      measure();
      drawFrame(performance.now());
    });
    ro.observe(stage);
    document.addEventListener('visibilitychange', startOrStatic);
    reduceMotion.addEventListener('change', startOrStatic);

    return () => {
      window.cancelAnimationFrame(rafId);
      ro.disconnect();
      document.removeEventListener('visibilitychange', startOrStatic);
      reduceMotion.removeEventListener('change', startOrStatic);
    };
  }, []);

  const filteredHints = useMemo(() => {
    const trimmed = query.trimStart().toLowerCase();
    if (!trimmed.startsWith('/')) return SLASH_HINTS;
    const token = trimmed.split(/\s+/)[0];
    const matches = SLASH_HINTS.filter(h => h.cmd.startsWith(token));
    return matches.length > 0 ? matches : SLASH_HINTS;
  }, [query]);

  const showHints = focused || query.trimStart().startsWith('/');

  const submitQuery = (override?: string) => {
    const raw = override !== undefined ? override : query;
    const action = resolveSlashInput(raw);
    if (!action) return;
    applySlashSideEffects(action);
    router.push(action.href);
  };

  const handleStagePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return;
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    pointerRef.current = { x, y, active: true };

    const b = artBoundsRef.current;
    const pad = 65;
    if (
      b.w > 0 &&
      b.h > 0 &&
      x >= b.x - pad &&
      x <= b.x + b.w + pad &&
      y >= b.y - pad &&
      y <= b.y + b.h + pad &&
      !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      const now = performance.now();
      const prev = lastHoverAudioRef.current;
      const dist = Math.hypot(x - prev.x, y - prev.y);
      const dt = now - prev.time;
      if (dt >= 75 && dist >= 26) {
        const speed = prev.time === 0 ? 0.35 : Math.min(1, dist / Math.max(16, dt) / 1.4);
        lastHoverAudioRef.current = { x, y, time: now };
        playRepelSound((x - b.x) / Math.max(1, b.w), (y - b.y) / Math.max(1, b.h), speed);
      }
    }
  };

  const handleStageClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('a, button, input, form')) return;
    const rect = stageRef.current?.getBoundingClientRect();
    if (!rect) return;
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    ripplesRef.current = [...ripplesRef.current.slice(-5), { x, y, born: performance.now() }];
    playRippleSound(x / Math.max(1, rect.width), y / Math.max(1, rect.height));
  };

  return (
    <div
      className="h-dvh min-h-[540px] bg-canvas text-fg relative overflow-hidden flex flex-col justify-between select-none"
      onClick={handleStageClick}
    >
      {/* Screen-reader text alternative for the ASCII David sculpture */}
      <pre className="sr-only">{ARCHON_ASCII_ART}</pre>

      {/* Single-hue warm studio sweep behind the sculpture */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background: [
            'radial-gradient(54% 44% at 50% 40%, rgba(238, 229, 212, 0.075) 0%, rgba(214, 184, 135, 0.04) 32%, rgba(150, 136, 114, 0.016) 58%, rgba(40, 38, 33, 0.005) 78%, transparent 100%)',
            'radial-gradient(44% 20% at 50% 88%, rgba(214, 184, 135, 0.038) 0%, transparent 100%)',
          ].join(', '),
        }}
      />

      {/* Ambient Top Strip (borderless) */}
      <header className="relative z-20 w-full px-5 sm:px-8 pt-4 pb-2 flex items-center justify-between text-xs font-mono text-fg-muted">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="text-fg-strong font-medium tracking-tight font-sans text-sm">Archon</span>
          {projectName && (
            <>
              <span className="text-fg-subtle">/</span>
              <span className="truncate max-w-[44vw] text-fg-subtle">{projectName}</span>
            </>
          )}
        </div>
        <div className="flex items-center gap-3 flex-shrink-0">
          {clock && <span className="tabular-nums text-fg-subtle">{clock}</span>}
          {authRequired && user && (
            <div className="flex items-center gap-2">
              <span className="hidden sm:inline text-fg-muted font-mono">
                {isBypass ? 'local' : `@${user.username}`}
              </span>
              {!isBypass && (
                <button
                  type="button"
                  onClick={() => void logout()}
                  className="text-fg-subtle hover:text-fg-strong transition-colors cursor-pointer"
                >
                  Sign out
                </button>
              )}
            </div>
          )}
          <SoundToggle />
          <ServiceStatus appVersion="v1.0" />
        </div>
      </header>

      {/* Living ASCII David Canvas Stage */}
      <div
        ref={stageRef}
        onPointerMove={handleStagePointerMove}
        onPointerLeave={() => {
          pointerRef.current.active = false;
          lastHoverAudioRef.current = { x: -9999, y: -9999, time: 0 };
        }}
        className="relative flex-1 w-full min-h-[220px] sm:min-h-[300px] flex items-center justify-center cursor-default"
        aria-hidden="true"
      >
        <canvas ref={canvasRef} className="block w-full h-full pointer-events-none" />
      </div>

      {/* Foreground Clean Prompt Box & Quiet Navigation */}
      <main className="relative z-20 w-full max-w-[540px] mx-auto px-4 pb-6 sm:pb-10">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submitQuery();
          }}
          className="bg-[#151513]/82 backdrop-blur-md border border-white/[0.09] focus-within:border-accent/55 rounded-[8px] shadow-[0_20px_50px_-20px_rgba(0,0,0,0.85)] transition-colors"
        >
          <div className="flex items-center gap-2.5 px-3.5 py-2.5">
            <span className="text-accent-fg font-mono text-sm flex-shrink-0" aria-hidden="true">❯</span>
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onFocus={() => setFocused(true)}
              onBlur={() => setTimeout(() => setFocused(false), 120)}
              onKeyDown={(e) => {
                if (e.key === 'Tab' && query.trimStart().startsWith('/') && !query.includes(' ')) {
                  e.preventDefault();
                  const first = filteredHints[0];
                  if (first) setQuery(`${first.cmd} `);
                }
              }}
              aria-label="Ask Archon or enter a slash command"
              placeholder="Ask Archon, or type /gen, /conf, /edit…"
              className="w-full bg-transparent text-fg-strong placeholder-fg-subtle text-sm font-mono focus:outline-none focus-visible:outline-none py-1 select-text"
            />
            {query.trim() && (
              <button
                type="submit"
                aria-label="Submit"
                className="text-xs font-mono text-fg-strong hover:text-accent-fg px-1.5 py-0.5 cursor-pointer transition-colors flex-shrink-0"
              >
                ↵
              </button>
            )}
          </div>

          {showHints && (
            <div className="border-t border-white/[0.06] px-3 py-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-mono">
              {filteredHints.map(hint => (
                <button
                  key={hint.cmd}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    if (hint.args) {
                      setQuery(`${hint.cmd} `);
                      inputRef.current?.focus();
                    } else {
                      submitQuery(hint.cmd);
                    }
                  }}
                  title={hint.desc}
                  className="text-fg-muted hover:text-accent-fg transition-colors cursor-pointer flex items-center gap-1"
                >
                  <span className="text-accent-fg">{hint.cmd}</span>
                  <span className="text-fg-subtle">{hint.label}</span>
                </button>
              ))}
            </div>
          )}
        </form>

        {memory?.last_project_name && (
          <div className="mt-2.5 flex justify-center">
            <Link
              href="/ide"
              className="text-xs font-mono text-accent-fg/85 hover:text-accent-fg transition-colors"
            >
              Resume {memory.last_project_name} →
            </Link>
          </div>
        )}

        {/* Quiet typographic navigation */}
        <nav aria-label="Studios" className="mt-3 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-xs text-fg-muted">
          <Link href="/ide" className="py-1.5 px-1 hover:text-fg-strong transition-colors">Editor</Link>
          <Link href="/architect" className="py-1.5 px-1 hover:text-fg-strong transition-colors">Architect</Link>
          <Link href="/conformance" className="py-1.5 px-1 hover:text-fg-strong transition-colors">Conformance</Link>
          <Link href="/evaluation" className="py-1.5 px-1 hover:text-fg-strong transition-colors">Evaluation</Link>
          <Link href="/discord" className="py-1.5 px-1 hover:text-fg-strong transition-colors">Discord</Link>
          <button
            type="button"
            onClick={openPalette}
            className="py-1.5 px-1.5 font-mono text-fg-subtle hover:text-fg-strong transition-colors cursor-pointer"
          >
            {paletteShortcut}
          </button>
        </nav>
      </main>
    </div>
  );
}
