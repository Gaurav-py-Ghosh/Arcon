/* Minimal procedural Web Audio synthesizer for subtle obsidian-gallery feedback.
 * Zero external audio assets, SSR-safe, auto-resumes on first gesture, and toggleable. */

const SOUND_STORAGE_KEY = 'archon.sound.enabled';

let audioCtx: AudioContext | null = null;
let lastClickMs = 0;
let lastRepelMs = 0;

function getCtx(): AudioContext | null {
  if (typeof window === 'undefined') return null;
  const Ctor =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return null;
  if (!audioCtx) {
    try {
      audioCtx = new Ctor();
    } catch {
      return null;
    }
  }
  if (audioCtx.state === 'suspended') {
    audioCtx.resume().catch(() => {});
  }
  return audioCtx;
}

/** Resume/initialize Web Audio on early user gestures so hover SFX never queue silently. */
export function unlockSound(): void {
  if (!isSoundEnabled()) return;
  getCtx();
}

export function isSoundEnabled(): boolean {
  if (typeof window === 'undefined') return true;
  try {
    const raw = localStorage.getItem(SOUND_STORAGE_KEY);
    return raw === null ? true : raw !== 'false';
  } catch {
    return true;
  }
}

export function setSoundEnabled(enabled: boolean): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.setItem(SOUND_STORAGE_KEY, enabled ? 'true' : 'false');
    window.dispatchEvent(new CustomEvent('archon:sound-changed', { detail: { enabled } }));
  } catch {}
}

export function toggleSound(): boolean {
  const next = !isSoundEnabled();
  setSoundEnabled(next);
  if (next) playToggleSound(true);
  return next;
}

// Quiet warm D-minor / pentatonic marble scale for landing-page ripples
const RIPPLE_NOTES_HZ = [293.66, 329.63, 392.0, 440.0, 523.25, 587.33, 659.25];

/** Resonant soft water-on-marble stone chime synced to click position on the canvas. */
export function playRippleSound(normX = 0.5, normY = 0.5): void {
  if (!isSoundEnabled()) return;
  const ctx = getCtx();
  if (!ctx) return;

  const now = ctx.currentTime;
  const xClamped = Math.max(0, Math.min(1, normX));
  const yClamped = Math.max(0, Math.min(1, normY));
  const noteIdx = Math.min(
    RIPPLE_NOTES_HZ.length - 1,
    Math.floor(xClamped * RIPPLE_NOTES_HZ.length),
  );
  const baseFreq = RIPPLE_NOTES_HZ[noteIdx] * (1 + (0.5 - yClamped) * 0.04);

  const filter = ctx.createBiquadFilter();
  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(1900, now);
  filter.frequency.exponentialRampToValueAtTime(420, now + 0.65);

  const master = ctx.createGain();
  master.gain.setValueAtTime(0.0001, now);
  master.gain.linearRampToValueAtTime(0.068, now + 0.012);
  master.gain.exponentialRampToValueAtTime(0.0001, now + 0.72);

  // Fundamental tone
  const osc1 = ctx.createOscillator();
  osc1.type = 'sine';
  osc1.frequency.setValueAtTime(baseFreq, now);

  // Subtle octave+fifth overtone for stone/glass bloom
  const osc2 = ctx.createOscillator();
  const overGain = ctx.createGain();
  osc2.type = 'triangle';
  osc2.frequency.setValueAtTime(baseFreq * 2, now);
  overGain.gain.setValueAtTime(0.18, now);
  overGain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);

  osc1.connect(filter);
  osc2.connect(overGain);
  overGain.connect(filter);
  filter.connect(master);
  master.connect(ctx.destination);

  osc1.start(now);
  osc2.start(now);
  osc1.stop(now + 0.75);
  osc2.stop(now + 0.75);
}

// Higher-register airy pentatonic scale for hover-repel glyph chimes
const REPEL_NOTES_HZ = [587.33, 659.25, 783.99, 880.0, 1046.5, 1174.66, 1318.51];

/** Soft crystalline pentatonic chime synced to pointer hover-repel across the sculpture. */
export function playRepelSound(normX = 0.5, normY = 0.5, speed = 0.4): void {
  if (!isSoundEnabled()) return;
  const nowMs = typeof performance !== 'undefined' ? performance.now() : Date.now();
  if (nowMs - lastRepelMs < 75) return;

  const ctx = getCtx();
  if (!ctx || ctx.state !== 'running') return;
  lastRepelMs = nowMs;

  const now = ctx.currentTime;
  const xClamped = Math.max(0, Math.min(1, normX));
  const yClamped = Math.max(0, Math.min(1, normY));
  const noteIdx = Math.min(
    REPEL_NOTES_HZ.length - 1,
    Math.floor(xClamped * REPEL_NOTES_HZ.length),
  );
  const baseFreq = REPEL_NOTES_HZ[noteIdx] * (1 + (0.5 - yClamped) * 0.03);
  const s = Math.max(0, Math.min(1, speed));
  const peakGain = 0.011 + s * 0.013;

  const filter = ctx.createBiquadFilter();
  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(2400, now);
  filter.frequency.exponentialRampToValueAtTime(820, now + 0.18);

  const master = ctx.createGain();
  master.gain.setValueAtTime(0.0001, now);
  master.gain.linearRampToValueAtTime(peakGain, now + 0.008);
  master.gain.exponentialRampToValueAtTime(0.0001, now + 0.19);

  const osc1 = ctx.createOscillator();
  osc1.type = 'sine';
  osc1.frequency.setValueAtTime(baseFreq, now);
  osc1.connect(filter);

  let osc2: OscillatorNode | null = null;
  if (s > 0.55) {
    osc2 = ctx.createOscillator();
    const shimmerGain = ctx.createGain();
    osc2.type = 'sine';
    osc2.frequency.setValueAtTime(baseFreq * 2, now);
    shimmerGain.gain.setValueAtTime(0.12, now);
    shimmerGain.gain.exponentialRampToValueAtTime(0.001, now + 0.09);
    osc2.connect(shimmerGain);
    shimmerGain.connect(filter);
  }

  filter.connect(master);
  master.connect(ctx.destination);

  osc1.start(now);
  osc1.stop(now + 0.21);
  if (osc2) {
    osc2.start(now);
    osc2.stop(now + 0.11);
  }
}

/** Crisp, whisper-quiet micro-tick (~14ms) for buttons, links, and tabs. */
export function playClickSound(): void {
  if (!isSoundEnabled()) return;
  const nowMs = typeof performance !== 'undefined' ? performance.now() : Date.now();
  if (nowMs - lastClickMs < 35) return;
  lastClickMs = nowMs;

  const ctx = getCtx();
  if (!ctx) return;

  const now = ctx.currentTime;
  const osc = ctx.createOscillator();
  const filter = ctx.createBiquadFilter();
  const gain = ctx.createGain();

  osc.type = 'sine';
  osc.frequency.setValueAtTime(760, now);
  osc.frequency.exponentialRampToValueAtTime(340, now + 0.016);

  filter.type = 'bandpass';
  filter.frequency.setValueAtTime(1100, now);
  filter.Q.setValueAtTime(1.4, now);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(0.026, now + 0.002);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.018);

  osc.connect(filter);
  filter.connect(gain);
  gain.connect(ctx.destination);

  osc.start(now);
  osc.stop(now + 0.022);
}

/** Soft ascending or descending tick for switches and checkboxes. */
export function playToggleSound(on: boolean): void {
  if (!isSoundEnabled()) return;
  const ctx = getCtx();
  if (!ctx) return;

  const now = ctx.currentTime;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();

  osc.type = 'sine';
  osc.frequency.setValueAtTime(on ? 520 : 680, now);
  osc.frequency.exponentialRampToValueAtTime(on ? 780 : 440, now + 0.04);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(0.03, now + 0.004);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.048);

  osc.connect(gain);
  gain.connect(ctx.destination);

  osc.start(now);
  osc.stop(now + 0.055);
}

/** Gentle two-note fifth interval when generation or audit completes. */
export function playCompleteSound(ok = true): void {
  if (!isSoundEnabled()) return;
  const ctx = getCtx();
  if (!ctx) return;

  const notes = ok ? [392.0, 587.33] : [329.63, 293.66];
  notes.forEach((freq, i) => {
    const start = ctx.currentTime + i * 0.09;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(freq, start);
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.linearRampToValueAtTime(0.04, start + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.34);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(start);
    osc.stop(start + 0.38);
  });
}
