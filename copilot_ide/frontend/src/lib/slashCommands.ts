export interface SlashHint {
  cmd: string;
  args: string;
  label: string;
  desc: string;
}

export const SLASH_HINTS: SlashHint[] = [
  { cmd: '/gen', args: '[requirements]', label: 'Architect', desc: 'Synthesize architecture & ATAM tradeoffs' },
  { cmd: '/conf', args: '[path]', label: 'Conformance', desc: 'Audit dependency graph & self-heal drift' },
  { cmd: '/edit', args: '[file]', label: 'Editor', desc: 'Open code workspace & guarded agent' },
  { cmd: '/eval', args: '', label: 'Evaluation', desc: 'Open benchmark & evaluation dashboard' },
  { cmd: '/discord', args: '', label: 'Discord', desc: 'Bot setup & slash command bridge' },
];

export type SlashAction =
  | { kind: 'navigate'; href: string; arcgenPrompt?: string }
  | { kind: 'agent_prompt'; href: '/ide'; prompt: string };

export function resolveSlashInput(raw: string): SlashAction | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  if (!trimmed.startsWith('/')) {
    return { kind: 'agent_prompt', href: '/ide', prompt: trimmed };
  }

  const spaceIdx = trimmed.search(/\s/);
  const cmd = (spaceIdx === -1 ? trimmed : trimmed.slice(0, spaceIdx)).toLowerCase();
  const rest = spaceIdx === -1 ? '' : trimmed.slice(spaceIdx).trim();

  if (cmd === '/gen' || cmd === '/arc' || cmd === '/architect' || cmd === '/design') {
    return {
      kind: 'navigate',
      href: '/architect',
      arcgenPrompt: rest || undefined,
    };
  }

  if (cmd === '/conf' || cmd === '/conformance' || cmd === '/audit' || cmd === '/check') {
    return {
      kind: 'navigate',
      href: rest ? `/conformance?path=${encodeURIComponent(rest)}` : '/conformance',
    };
  }

  if (cmd === '/edit' || cmd === '/ide' || cmd === '/code' || cmd === '/editor') {
    const cleanFile = rest.replace(/^\/+/, '');
    return {
      kind: 'navigate',
      href: cleanFile ? `/ide?file=${encodeURIComponent(cleanFile)}` : '/ide',
    };
  }

  if (cmd === '/discord') {
    return { kind: 'navigate', href: '/discord' };
  }

  if (cmd === '/eval' || cmd === '/evaluation') {
    return { kind: 'navigate', href: '/evaluation?eval=1' };
  }

  if (cmd === '/ask') {
    return { kind: 'navigate', href: '/ask?eval=1' };
  }

  if (cmd === '/home') {
    return { kind: 'navigate', href: '/' };
  }

  return { kind: 'agent_prompt', href: '/ide', prompt: trimmed };
}

export function applySlashSideEffects(action: SlashAction): void {
  if (typeof window === 'undefined') return;
  try {
    if (action.kind === 'navigate' && action.arcgenPrompt) {
      window.sessionStorage.setItem('arcgen:prompt', JSON.stringify(action.arcgenPrompt));
    } else if (action.kind === 'agent_prompt') {
      window.sessionStorage.setItem('archon:pendingIdePrompt', action.prompt);
    }
  } catch {
    // storage blocked
  }
}
