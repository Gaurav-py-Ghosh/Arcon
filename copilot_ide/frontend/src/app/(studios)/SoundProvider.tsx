"use client";

import React, { useEffect, useState } from 'react';
import {
  isSoundEnabled,
  playClickSound,
  playToggleSound,
  toggleSound,
  unlockSound,
} from '@/lib/soundEngine';

const CLICKABLE_SELECTOR =
  'button, a[href], [role="button"], [role="tab"], [role="switch"], select, summary, input[type="checkbox"], input[type="radio"]';

export function SoundProvider({ children }: { children: React.ReactNode }) {
  useEffect(() => {
    const onPointerDown = (e: PointerEvent) => {
      unlockSound();
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      const target = e.target as HTMLElement | null;
      if (!target) return;
      const el = target.closest(CLICKABLE_SELECTOR) as HTMLElement | null;
      if (!el || el.dataset.noSound !== undefined) return;
      if ((el as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true') return;

      const role = el.getAttribute('role');
      if (role === 'switch') {
        const cur = el.getAttribute('aria-checked') === 'true';
        playToggleSound(!cur);
        return;
      }
      if (el.tagName === 'INPUT') {
        const inp = el as HTMLInputElement;
        if (inp.type === 'checkbox' || inp.type === 'radio') {
          playToggleSound(!inp.checked);
          return;
        }
      }
      playClickSound();
    };

    const onKeyDown = () => unlockSound();

    document.addEventListener('pointerdown', onPointerDown, { passive: true, capture: true });
    document.addEventListener('keydown', onKeyDown, { passive: true, capture: true });
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('keydown', onKeyDown, true);
    };
  }, []);

  return <>{children}</>;
}

export function SoundToggle({ className = '' }: { className?: string }) {
  const [enabled, setEnabled] = useState(true);

  useEffect(() => {
    setEnabled(isSoundEnabled());
    const onChanged = (ev: Event) => {
      const detail = (ev as CustomEvent<{ enabled?: boolean }>).detail;
      if (typeof detail?.enabled === 'boolean') {
        setEnabled(detail.enabled);
      } else {
        setEnabled(isSoundEnabled());
      }
    };
    window.addEventListener('archon:sound-changed', onChanged);
    return () => window.removeEventListener('archon:sound-changed', onChanged);
  }, []);

  return (
    <button
      type="button"
      data-no-sound=""
      onClick={() => setEnabled(toggleSound())}
      title={enabled ? 'Sound feedback on (click to mute)' : 'Sound feedback muted (click to enable)'}
      aria-label={enabled ? 'Mute UI sound effects' : 'Enable UI sound effects'}
      aria-pressed={enabled}
      className={`inline-flex items-center gap-1 px-1.5 py-1 rounded-control text-xs font-mono transition-colors cursor-pointer ${
        enabled ? 'text-fg-muted hover:text-fg-strong' : 'text-fg-subtle opacity-70 hover:opacity-100'
      } ${className}`}
    >
      {enabled ? (
        <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
          <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
          <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
        </svg>
      ) : (
        <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
          <line x1="23" y1="9" x2="17" y2="15" />
          <line x1="17" y1="9" x2="23" y2="15" />
        </svg>
      )}
    </button>
  );
}
