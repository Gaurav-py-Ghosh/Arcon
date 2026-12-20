"use client";
import React, { useEffect, useRef } from 'react';
import { EditorState } from '@codemirror/state';
import { EditorView } from '@codemirror/view';
import { isolateHistory } from '@codemirror/commands';
import { foldAll, unfoldAll } from '@codemirror/language';
import { openSearchPanel, gotoLine } from '@codemirror/search';
import {
  createEditorCompartments,
  editorExtensions,
  reconfigureEditorPrefs,
  setViolationsEffect,
  type EditorCompartments,
  type LineAnnotation,
} from './codemirror';
import type { EditorPrefs } from './editorPrefs';
import { minimalChange } from '@/lib/textChange';
import type { ViolationMarker } from './useIdeStore';
import { pathHits } from './violationUtils';

/* -- CodeMirror 6 editor for the active tab -------------------------
 * One EditorState per tab lives in `states`, so undo history, folds and the
 * cursor survive tab switches. Text changed outside the editor (agent edits,
 * reverts) arrives through `value` and is applied as a single undo step.
 */
export function CodeEditor({
  path,
  value,
  states,
  prefs,
  onChange,
  onCursor,
  onSelectionChange,
  onSave,
  onToggleWordWrap,
  revealLine,
  onRevealed,
  violationMarkers = [],
}: {
  path: string;
  value: string;
  states: React.RefObject<Map<string, EditorState>>;
  prefs: EditorPrefs;
  onChange: (value: string) => void;
  onCursor: (line: number, col: number) => void;
  onSelectionChange?: (selectedChars: number, selections: number) => void;
  onSave: () => void;
  onToggleWordWrap?: () => void;
  /** Move the cursor to this line (1-based) and scroll it into view, then call onRevealed */
  revealLine?: number;
  onRevealed?: () => void;
  violationMarkers?: ViolationMarker[];
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const pathRef = useRef(path);
  const compartmentsMapRef = useRef(new Map<string, EditorCompartments>());
  const prefsRef = useRef(prefs);

  // The editor outlives renders; it always calls the latest handlers through this ref
  const handlers = useRef({ onChange, onCursor, onSelectionChange, onSave, onToggleWordWrap, onRevealed });
  useEffect(() => {
    handlers.current = { onChange, onCursor, onSelectionChange, onSave, onToggleWordWrap, onRevealed };
  });
  useEffect(() => {
    prefsRef.current = prefs;
  }, [prefs]);

  const getCompartments = (statePath: string): EditorCompartments => {
    let comp = compartmentsMapRef.current.get(statePath);
    if (!comp) {
      comp = createEditorCompartments();
      compartmentsMapRef.current.set(statePath, comp);
    }
    return comp;
  };

  const createState = (statePath: string, doc: string) => {
    const compartments = createEditorCompartments();
    compartmentsMapRef.current.set(statePath, compartments);
    return EditorState.create({
      doc,
      extensions: [
        editorExtensions({
          path: statePath,
          onSave: () => handlers.current.onSave(),
          prefs: prefsRef.current,
          compartments,
          onToggleWordWrap: () => handlers.current.onToggleWordWrap?.(),
        }),
        EditorView.updateListener.of(update => {
          if (update.docChanged) handlers.current.onChange(update.state.doc.toString());
          if (update.docChanged || update.selectionSet) {
            const head = update.state.selection.main.head;
            const line = update.state.doc.lineAt(head);
            handlers.current.onCursor(line.number, head - line.from + 1);
            if (handlers.current.onSelectionChange) {
              const ranges = update.state.selection.ranges;
              let chars = 0;
              for (const r of ranges) chars += Math.abs(r.to - r.from);
              handlers.current.onSelectionChange(chars, ranges.length);
            }
          }
        }),
      ],
    });
  };

  // Mount once
  useEffect(() => {
    const cache = states.current;
    const cached = cache.get(pathRef.current);
    const initialState = cached ?? createState(pathRef.current, value);
    const view = new EditorView({
      parent: hostRef.current!,
      state: initialState,
    });
    viewRef.current = view;
    if (cached && compartmentsMapRef.current.has(pathRef.current)) {
      reconfigureEditorPrefs(view, getCompartments(pathRef.current), prefsRef.current);
    }
    return () => {
      cache.set(pathRef.current, view.state);
      view.destroy();
      viewRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Listen to VS Code-style editor actions dispatched by menus, palette, or status bar
  useEffect(() => {
    const onEditorAction = (ev: Event) => {
      const view = viewRef.current;
      if (!view) return;
      const action = (ev as CustomEvent<{ action?: string }>).detail?.action;
      if (action === 'find') {
        openSearchPanel(view);
      } else if (action === 'gotoLine') {
        gotoLine(view);
      } else if (action === 'foldAll') {
        foldAll(view);
      } else if (action === 'unfoldAll') {
        unfoldAll(view);
      } else {
        return;
      }
      view.focus();
    };
    window.addEventListener('archon:editor-action', onEditorAction);
    return () => window.removeEventListener('archon:editor-action', onEditorAction);
  }, []);

  // Switch tabs, then take in any outside change to the text
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    if (pathRef.current !== path) {
      states.current.set(pathRef.current, view.state);
      const cached = states.current.get(path);
      view.setState(cached ?? createState(path, value));
      pathRef.current = path;
      if (cached && compartmentsMapRef.current.has(path)) {
        reconfigureEditorPrefs(view, getCompartments(path), prefsRef.current);
      }
    }
    const doc = view.state.doc.toString();
    if (doc !== value) {
      view.dispatch({ changes: minimalChange(doc, value), annotations: isolateHistory.of('full') });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, value]);

  // Apply live editor preference updates (word wrap, tab size, font size, whitespace)
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const comp = compartmentsMapRef.current.get(pathRef.current);
    if (comp) {
      reconfigureEditorPrefs(view, comp, prefs);
    }
  }, [prefs]);

  // Synchronize architectural violation & cycle squiggles + inline annotations
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const lineMarkers = new Map<number, LineAnnotation[]>();
    if (violationMarkers && violationMarkers.length > 0) {
      for (const m of violationMarkers) {
        if (m.line && pathHits(path, m.path)) {
          const list = lineMarkers.get(m.line) ?? [];
          list.push({ kind: m.kind === 'cycle' ? 'cycle' : 'violation', text: m.message });
          lineMarkers.set(m.line, list);
        }
      }
    }
    view.dispatch({ effects: setViolationsEffect.of(lineMarkers) });
  }, [path, value, violationMarkers]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view || !revealLine) return;
    const line = view.state.doc.line(Math.min(revealLine, view.state.doc.lines));
    view.dispatch({ selection: { anchor: line.from }, effects: EditorView.scrollIntoView(line.from, { y: 'center' }) });
    view.focus();
    handlers.current.onRevealed?.();
  }, [path, revealLine]);

  return <div ref={hostRef} className="absolute inset-0" />;
}
