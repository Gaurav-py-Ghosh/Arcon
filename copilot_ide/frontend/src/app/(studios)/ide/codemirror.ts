"use client";
import { Compartment, EditorState, Extension, StateEffect, StateField, type Range, type Text } from '@codemirror/state';
import {
  EditorView, keymap, lineNumbers, highlightActiveLineGutter, highlightActiveLine,
  drawSelection, dropCursor, rectangularSelection, crosshairCursor,
  scrollPastEnd, highlightWhitespace, highlightSpecialChars,
  Decoration, type DecorationSet, WidgetType,
} from '@codemirror/view';
import {
  defaultKeymap, history, historyKeymap, indentWithTab,
  toggleComment, moveLineUp, moveLineDown, copyLineUp, copyLineDown, deleteLine,
} from '@codemirror/commands';
import { searchKeymap, highlightSelectionMatches, selectNextOccurrence, gotoLine } from '@codemirror/search';
import {
  HighlightStyle, syntaxHighlighting, foldGutter, foldKeymap, indentOnInput, bracketMatching, indentUnit,
} from '@codemirror/language';
import { closeBrackets, closeBracketsKeymap, autocompletion, completionKeymap } from '@codemirror/autocomplete';
import { tags as t } from '@lezer/highlight';
import { python } from '@codemirror/lang-python';
import { javascript } from '@codemirror/lang-javascript';
import { json } from '@codemirror/lang-json';
import { markdown } from '@codemirror/lang-markdown';
import { html } from '@codemirror/lang-html';
import { css } from '@codemirror/lang-css';
import { DEFAULT_EDITOR_PREFS, type EditorPrefs } from './editorPrefs';

/* -- Editor theme, built from the design tokens in globals.css ---- */
const tint = (token: string, pct: number) => `color-mix(in oklab, var(--color-${token}) ${pct}%, transparent)`;
const squiggleSvg = (hex: string) =>
  `url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='6' height='4' viewBox='0 0 6 4'%3E%3Cpath d='M0 3.2 L1.5 0.8 L3 3.2 L4.5 0.8 L6 3.2' fill='none' stroke='%23${hex}' stroke-width='1.15' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")`;

const archonTheme = EditorView.theme({
  '&': {
    height: '100%',
    backgroundColor: 'var(--color-canvas)',
    color: 'var(--color-fg-soft)',
    fontSize: 'var(--text-base)',
  },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '20px' },
  '.cm-content': { caretColor: 'var(--color-accent-fg)', padding: '12px 0' },
  '.cm-content:focus-visible': { outline: 'none' },
  '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'var(--color-accent-fg)' },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
    backgroundColor: tint('accent', 30),
  },
  '.cm-activeLine': { backgroundColor: tint('selected', 25) },
  '.cm-gutters': {
    backgroundColor: 'var(--color-canvas)',
    color: 'var(--color-fg-subtle)',
    borderRight: '1px solid var(--color-line-subtle)',
  },
  '.cm-activeLineGutter': { backgroundColor: 'transparent', color: 'var(--color-accent-fg)' },
  '.cm-foldPlaceholder': {
    backgroundColor: tint('selected', 60),
    border: '1px solid ' + tint('accent', 30),
    color: 'var(--color-accent-fg)',
  },
  '.cm-matchingBracket': { backgroundColor: tint('accent', 25), outline: '1px solid ' + tint('accent', 50) },
  '.cm-searchMatch': { backgroundColor: tint('warning', 25) },
  '.cm-searchMatch.cm-searchMatch-selected': { backgroundColor: tint('warning', 45) },
  '.cm-selectionMatch': { backgroundColor: tint('accent', 15) },
  '.cm-panels': { backgroundColor: 'var(--color-surface)', color: 'var(--color-fg)' },
  '.cm-panels.cm-panels-top': { borderBottom: '1px solid var(--color-line)' },
  '.cm-panels.cm-panels-bottom': { borderTop: '1px solid var(--color-line)' },
  '.cm-textfield': {
    backgroundColor: 'var(--color-raised)',
    border: '1px solid var(--color-line)',
    color: 'var(--color-fg)',
    borderRadius: '6px',
  },
  '.cm-button': {
    backgroundImage: 'none',
    backgroundColor: 'var(--color-raised)',
    border: '1px solid var(--color-line)',
    color: 'var(--color-fg-soft)',
    borderRadius: '6px',
  },
  '.cm-tooltip': { backgroundColor: 'var(--color-raised)', border: '1px solid var(--color-line)' },

  // Diff review (@codemirror/merge unified view)
  '.cm-changedLine': { backgroundColor: tint('success', 10) },
  '.cm-changedText': { backgroundColor: tint('success', 30) },
  '.cm-insertedLine': { backgroundColor: tint('success', 12) },
  '.cm-deletedChunk': { backgroundColor: tint('danger', 12) },
  '.cm-deletedChunk .cm-deletedText': { backgroundColor: tint('danger', 30) },
  '.cm-changeGutter': { width: '3px', paddingLeft: '1px' },
  '.cm-changedLineGutter, .cm-insertedLineGutter': { backgroundColor: 'var(--color-success)' },
  '.cm-deletedLineGutter': { backgroundColor: 'var(--color-danger)' },
  '.cm-chunkButtons button': {
    border: 'none',
    borderRadius: '6px',
    padding: '1px 8px',
    marginLeft: '4px',
    fontFamily: 'var(--font-sans)',
    fontSize: 'var(--text-xs)',
    cursor: 'pointer',
  },
  '.cm-chunkButtons button[name=accept]': { backgroundColor: 'var(--color-success)', color: 'var(--color-canvas)' },
  '.cm-chunkButtons button[name=reject]': { backgroundColor: 'var(--color-danger)', color: 'var(--color-fg-strong)' },

  // Conformance architectural violation & cycle highlights: jagged squiggle under offending code + inline note
  '.cm-violation-line': {
    backgroundColor: 'rgba(239, 68, 68, 0.08)',
  },
  '.cm-violation-squiggle': {
    backgroundImage: squiggleSvg('ef4444'),
    backgroundRepeat: 'repeat-x',
    backgroundPosition: 'left bottom',
    paddingBottom: '2px',
  },
  '.cm-cycle-line': {
    backgroundColor: 'rgba(192, 38, 255, 0.08)',
  },
  '.cm-cycle-squiggle': {
    backgroundImage: squiggleSvg('c026ff'),
    backgroundRepeat: 'repeat-x',
    backgroundPosition: 'left bottom',
    paddingBottom: '2px',
  },
  '.cm-both-squiggle': {
    backgroundImage: `${squiggleSvg('ef4444')}, ${squiggleSvg('c026ff')}`,
    backgroundRepeat: 'repeat-x, repeat-x',
    backgroundPosition: 'left bottom, 2px bottom',
    paddingBottom: '2px',
  },
  '.cm-violation-widget': {
    display: 'inline-block',
    marginLeft: '24px',
    fontSize: '11px',
    fontStyle: 'italic',
    color: 'rgba(248, 113, 113, 0.82)',
    userSelect: 'none',
    pointerEvents: 'none',
  },
  '.cm-cycle-widget': {
    display: 'inline-block',
    marginLeft: '20px',
    fontSize: '11px',
    fontStyle: 'italic',
    color: 'rgba(216, 180, 254, 0.88)',
    userSelect: 'none',
    pointerEvents: 'none',
  },
}, { dark: true });

const archonHighlight = HighlightStyle.define([
  { tag: t.comment, color: 'var(--color-fg-subtle)', fontStyle: 'italic' },
  { tag: [t.string, t.special(t.string), t.regexp], color: 'var(--color-syntax-string)' },
  { tag: [t.keyword, t.controlKeyword, t.definitionKeyword, t.moduleKeyword, t.operatorKeyword, t.modifier], color: 'var(--color-syntax-keyword)', fontWeight: '600' },
  { tag: [t.bool, t.null, t.number, t.atom, t.self, t.attributeName], color: 'var(--color-syntax-constant)' },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.function(t.definition(t.variableName))], color: 'var(--color-syntax-function)' },
  { tag: [t.standard(t.variableName), t.typeName, t.className, t.namespace], color: 'var(--color-syntax-builtin)' },
  { tag: [t.punctuation, t.operator, t.bracket, t.separator], color: 'var(--color-syntax-punct)' },
  { tag: [t.variableName, t.propertyName], color: 'var(--color-fg-soft)' },
  { tag: t.tagName, color: 'var(--color-danger-fg)' },
  { tag: t.heading, color: 'var(--color-accent-fg)', fontWeight: '700' },
  { tag: t.link, color: 'var(--color-info)', textDecoration: 'underline' },
  { tag: t.emphasis, fontStyle: 'italic' },
  { tag: t.strong, fontWeight: '700' },
  { tag: t.invalid, color: 'var(--color-danger)' },
]);

/* -- Language support by file extension ---------------------------- */
export function languageFor(path: string): Extension {
  switch (path.split('.').pop()?.toLowerCase()) {
    case 'py': case 'pyi': return python();
    case 'js': case 'mjs': case 'cjs': return javascript();
    case 'jsx': return javascript({ jsx: true });
    case 'ts': case 'mts': case 'cts': return javascript({ typescript: true });
    case 'tsx': return javascript({ jsx: true, typescript: true });
    case 'json': return json();
    case 'md': case 'markdown': return markdown();
    case 'html': case 'htm': return html();
    case 'css': case 'scss': return css();
    default: return [];
  }
}

export function languageLabelFor(path: string): string {
  switch (path.split('.').pop()?.toLowerCase()) {
    case 'py': case 'pyi': return 'Python';
    case 'ts': case 'mts': case 'cts': return 'TypeScript';
    case 'tsx': return 'TypeScript React';
    case 'js': case 'mjs': case 'cjs': return 'JavaScript';
    case 'jsx': return 'JavaScript React';
    case 'json': return 'JSON';
    case 'md': case 'markdown': return 'Markdown';
    case 'html': case 'htm': return 'HTML';
    case 'css': case 'scss': return 'CSS';
    case 'yaml': case 'yml': return 'YAML';
    case 'sh': case 'bash': case 'zsh': return 'Shell';
    case 'sql': return 'SQL';
    case 'rs': return 'Rust';
    case 'go': return 'Go';
    default: return 'Plain Text';
  }
}

export interface EditorCompartments {
  wordWrap: Compartment;
  tabSize: Compartment;
  fontSize: Compartment;
  whitespace: Compartment;
}

export function createEditorCompartments(): EditorCompartments {
  return {
    wordWrap: new Compartment(),
    tabSize: new Compartment(),
    fontSize: new Compartment(),
    whitespace: new Compartment(),
  };
}

function fontSizeTheme(fontSize: number): Extension {
  return EditorView.theme({
    '&': { fontSize: `${fontSize}px` },
  });
}

function tabSizeExt(tabSize: 2 | 4): Extension {
  return [EditorState.tabSize.of(tabSize), indentUnit.of(' '.repeat(tabSize))];
}

export function reconfigureEditorPrefs(
  view: EditorView,
  compartments: EditorCompartments,
  prefs: EditorPrefs,
): void {
  view.dispatch({
    effects: [
      compartments.wordWrap.reconfigure(prefs.wordWrap ? EditorView.lineWrapping : []),
      compartments.tabSize.reconfigure(tabSizeExt(prefs.tabSize)),
      compartments.fontSize.reconfigure(fontSizeTheme(prefs.fontSize)),
      compartments.whitespace.reconfigure(prefs.showWhitespace ? highlightWhitespace() : []),
    ],
  });
}

/* -- Architectural Conformance Violations & Cycles (jagged squiggles & inline notes) -- */
export interface LineAnnotation {
  kind: 'violation' | 'cycle';
  text: string;
}

class ViolationWidget extends WidgetType {
  constructor(readonly items: LineAnnotation[]) {
    super();
  }
  toDOM() {
    const wrap = document.createElement('span');
    wrap.style.userSelect = 'none';
    wrap.style.pointerEvents = 'none';
    for (const item of this.items) {
      const tag = document.createElement('span');
      tag.className = item.kind === 'cycle' ? 'cm-cycle-widget' : 'cm-violation-widget';
      tag.textContent = `● ${item.text}`;
      wrap.appendChild(tag);
    }
    return wrap;
  }
  ignoreEvent() {
    return true;
  }
}

const lineDecos = {
  violation: Decoration.line({ attributes: { class: 'cm-violation-line' } }),
  cycle: Decoration.line({ attributes: { class: 'cm-cycle-line' } }),
};

const squiggleDecos = {
  violation: Decoration.mark({ class: 'cm-violation-squiggle' }),
  cycle: Decoration.mark({ class: 'cm-cycle-squiggle' }),
  both: Decoration.mark({ class: 'cm-both-squiggle' }),
};

export const setViolationsEffect = StateEffect.define<Map<number, LineAnnotation[]>>();

function buildViolationDecorations(doc: Text, markers: Map<number, LineAnnotation[]>): DecorationSet {
  const ranges: Range<Decoration>[] = [];
  for (let lineNo = 1; lineNo <= doc.lines; lineNo++) {
    const items = markers.get(lineNo);
    if (!items || items.length === 0) continue;
    const hasV = items.some(x => x.kind === 'violation');
    const hasC = items.some(x => x.kind === 'cycle');
    const line = doc.line(lineNo);
    ranges.push((hasC && !hasV ? lineDecos.cycle : lineDecos.violation).range(line.from));
    const trimmedStart = line.text.search(/\S/);
    const trimmedEnd = line.text.trimEnd().length;
    if (trimmedStart >= 0 && trimmedEnd > trimmedStart) {
      const sq = hasV && hasC ? squiggleDecos.both : hasC ? squiggleDecos.cycle : squiggleDecos.violation;
      ranges.push(sq.range(line.from + trimmedStart, line.from + trimmedEnd));
    }
    ranges.push(Decoration.widget({
      widget: new ViolationWidget(items),
      side: 1,
    }).range(line.to));
  }
  return Decoration.set(ranges, true);
}

export const violationExtension = StateField.define<DecorationSet>({
  create() {
    return Decoration.none;
  },
  update(decorations, tr) {
    for (const e of tr.effects) {
      if (e.is(setViolationsEffect)) {
        return buildViolationDecorations(tr.state.doc, e.value);
      }
    }
    return decorations.map(tr.changes);
  },
  provide: f => EditorView.decorations.from(f),
});

/* -- Everything an IDE editor needs: gutters, folding, search, history, keys - */
export function editorExtensions({
  path,
  onSave,
  prefs = DEFAULT_EDITOR_PREFS,
  compartments,
  onToggleWordWrap,
}: {
  path: string;
  onSave: () => void;
  prefs?: EditorPrefs;
  compartments?: EditorCompartments;
  onToggleWordWrap?: () => void;
}): Extension[] {
  const c = compartments ?? createEditorCompartments();
  return [
    lineNumbers(),
    highlightActiveLineGutter(),
    highlightSpecialChars(),
    foldGutter(),
    drawSelection(),
    dropCursor(),
    scrollPastEnd(),
    EditorState.allowMultipleSelections.of(true),
    indentOnInput(),
    bracketMatching(),
    closeBrackets(),
    autocompletion(),
    rectangularSelection(),
    crosshairCursor(),
    highlightActiveLine(),
    highlightSelectionMatches(),
    history(),
    c.wordWrap.of(prefs.wordWrap ? EditorView.lineWrapping : []),
    c.tabSize.of(tabSizeExt(prefs.tabSize)),
    c.fontSize.of(fontSizeTheme(prefs.fontSize)),
    c.whitespace.of(prefs.showWhitespace ? highlightWhitespace() : []),
    keymap.of([
      { key: 'Mod-s', preventDefault: true, run: () => { onSave(); return true; } },
      { key: 'Alt-z', preventDefault: true, run: () => { onToggleWordWrap?.(); return Boolean(onToggleWordWrap); } },
      { key: 'Mod-d', preventDefault: true, run: selectNextOccurrence },
      { key: 'Mod-g', preventDefault: true, run: gotoLine },
      { key: 'Mod-/', preventDefault: true, run: toggleComment },
      { key: 'Alt-ArrowUp', preventDefault: true, run: moveLineUp },
      { key: 'Alt-ArrowDown', preventDefault: true, run: moveLineDown },
      { key: 'Shift-Alt-ArrowUp', preventDefault: true, run: copyLineUp },
      { key: 'Shift-Alt-ArrowDown', preventDefault: true, run: copyLineDown },
      { key: 'Mod-Shift-k', preventDefault: true, run: deleteLine },
      indentWithTab,
      ...closeBracketsKeymap,
      ...completionKeymap,
      ...defaultKeymap,
      ...searchKeymap,
      ...historyKeymap,
      ...foldKeymap,
    ]),
    syntaxHighlighting(archonHighlight),
    languageFor(path),
    archonTheme,
    violationExtension,
  ];
}
