/* ── Evaluation & Ask Studio Visibility Preference ───────────────
 * Lets users opt in or out of showing the Ask and Evaluation tabs
 * (and ArcGen's Qualitative Analysis tab) persistently in the browser.
 */

export const EVAL_PREF_KEY = 'archon.showEvalTabs';
export const EVAL_PREF_EVENT = 'archon:eval-pref';

export function readEvalPref(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(EVAL_PREF_KEY) === '1';
  } catch {
    return false;
  }
}

export function writeEvalPref(enabled: boolean): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(EVAL_PREF_KEY, enabled ? '1' : '0');
  } catch {
    // storage blocked
  }
  try {
    window.dispatchEvent(new CustomEvent(EVAL_PREF_EVENT, { detail: { enabled } }));
  } catch {
    // event dispatch blocked
  }
}
