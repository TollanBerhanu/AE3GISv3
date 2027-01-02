/** True when a key event originates from a text-editing element or an open overlay. */
export function isEditableTarget(e: KeyboardEvent): boolean {
  const el = e.target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable) return true;
  if (el.closest('[role="dialog"], [role="menu"], [cmdk-root]')) return true;
  return false;
}

/** On a panel whose plain keys (Delete, letters) are never for the canvas. */
export const OWN_KEYS = 'data-own-keys';

export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

/** Platform-aware modifier label for tooltips. */
export const MOD = isMac ? '⌘' : 'Ctrl';

export function hasMod(e: KeyboardEvent | React.KeyboardEvent): boolean {
  return isMac ? e.metaKey : e.ctrlKey;
}

/** The app's shortcuts that also work while typing in a terminal, where there is a ⌘: no
 *  shell ever sees it. Elsewhere Ctrl+K and the like are the shell's. Left out is what
 *  acts on the canvas (⌘Z, ⌘D…), which is not where one is looking, and what the
 *  terminal does itself (⌘C, ⌘V, ⌘A). */
const ALSO_IN_TERMINAL = new Set(['k', 's', 'b', 'i']);

export function passesTerminal(e: KeyboardEvent, mac = isMac): boolean {
  return mac && e.metaKey && ALSO_IN_TERMINAL.has(e.key.toLowerCase()) && !!(e.target as HTMLElement | null)?.closest?.('.xterm');
}

/** The way out of a terminal, which takes every other key. Nothing in a shell waits for
 *  this one: a terminal has no Ctrl+Shift with a letter, only Ctrl. */
export const LEAVE_TERMINAL = isMac ? '⌃⇧E' : 'Ctrl+Shift+E';

export function leavesTerminal(e: KeyboardEvent | React.KeyboardEvent): boolean {
  // By its place too, for other alphabets.
  return e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && (e.key.toLowerCase() === 'e' || e.code === 'KeyE');
}
