import { afterEach, describe, expect, it } from 'vitest';
import { leavesTerminal, passesTerminal } from '../keyboard';

/** A key pressed in a terminal, or in a text field. */
function press(init: KeyboardEventInit, where = 'xterm'): KeyboardEvent {
  const host = document.createElement('div');
  host.className = where;
  const input = host.appendChild(document.createElement('textarea'));
  document.body.append(host);
  let seen: KeyboardEvent;
  window.addEventListener('keydown', (e) => { seen = e; }, { once: true });
  input.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, ...init }));
  return seen!;
}

describe('keys in a terminal', () => {
  afterEach(() => document.body.replaceChildren());

  it('leaves the app its ⌘ shortcuts on a Mac, and every Ctrl to the shell', () => {
    for (const key of ['k', 's', 'b', 'i']) {
      expect(passesTerminal(press({ key, metaKey: true }), true)).toBe(true);
      expect(passesTerminal(press({ key, ctrlKey: true }), true)).toBe(false);
      expect(passesTerminal(press({ key, ctrlKey: true }), false)).toBe(false);
    }
    // Copy and paste are the terminal's; undo and the like would act out of sight.
    for (const key of ['c', 'v', 'a', 'z', 'd']) expect(passesTerminal(press({ key, metaKey: true }), true)).toBe(false);
    expect(passesTerminal(press({ key: 'k', metaKey: true }, 'form'), true)).toBe(false);
  });

  it('is left with Ctrl+Shift+E, also where that key has another letter', () => {
    expect(leavesTerminal(press({ key: 'E', code: 'KeyE', ctrlKey: true, shiftKey: true }))).toBe(true);
    expect(leavesTerminal(press({ key: 'У', code: 'KeyE', ctrlKey: true, shiftKey: true }))).toBe(true);
    expect(leavesTerminal(press({ key: 'e', code: 'KeyE', ctrlKey: true }))).toBe(false); // end of line
    expect(leavesTerminal(press({ key: 'E', code: 'KeyE', shiftKey: true }))).toBe(false);
  });
});
