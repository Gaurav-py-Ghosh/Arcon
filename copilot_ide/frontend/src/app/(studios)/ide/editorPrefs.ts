/* -- Persistent editor preferences (VS Code-style toggles & zoom) ---- */

export interface EditorPrefs {
  wordWrap: boolean;
  tabSize: 2 | 4;
  fontSize: number;
  autoSave: boolean;
  showWhitespace: boolean;
}

export const EDITOR_PREFS_KEY = 'archon.ide.editorPrefs';

export const DEFAULT_EDITOR_PREFS: EditorPrefs = {
  wordWrap: false,
  tabSize: 2,
  fontSize: 13,
  autoSave: false,
  showWhitespace: false,
};

export function clampFontSize(value: unknown): number {
  const num = Number(value);
  if (!Number.isFinite(num)) return DEFAULT_EDITOR_PREFS.fontSize;
  return Math.max(10, Math.min(24, Math.round(num)));
}

export function readEditorPrefs(): EditorPrefs {
  if (typeof window === 'undefined') return DEFAULT_EDITOR_PREFS;
  try {
    const raw = window.localStorage.getItem(EDITOR_PREFS_KEY);
    if (!raw) return DEFAULT_EDITOR_PREFS;
    const parsed = JSON.parse(raw) as Partial<EditorPrefs>;
    return {
      wordWrap: typeof parsed.wordWrap === 'boolean' ? parsed.wordWrap : DEFAULT_EDITOR_PREFS.wordWrap,
      tabSize: parsed.tabSize === 4 ? 4 : 2,
      fontSize: clampFontSize(parsed.fontSize ?? DEFAULT_EDITOR_PREFS.fontSize),
      autoSave: typeof parsed.autoSave === 'boolean' ? parsed.autoSave : DEFAULT_EDITOR_PREFS.autoSave,
      showWhitespace: typeof parsed.showWhitespace === 'boolean' ? parsed.showWhitespace : DEFAULT_EDITOR_PREFS.showWhitespace,
    };
  } catch {
    return DEFAULT_EDITOR_PREFS;
  }
}

export function writeEditorPrefs(prefs: EditorPrefs): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(
      EDITOR_PREFS_KEY,
      JSON.stringify({ ...prefs, fontSize: clampFontSize(prefs.fontSize) }),
    );
  } catch {
    // storage blocked
  }
}
