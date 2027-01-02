import { useRef } from 'react';

/** On a section that takes the keyboard when the button a dialog came from is gone. */
export const FOCUS_HOME = { 'data-focus-home': '', tabIndex: -1 } as const;

/** What a dialog opened by state (no Radix trigger) needs to hand the keyboard back:
 *  Radix only knows its own trigger and would leave it at the top of the page. */
export function useReturnFocus(): { remember: () => void; giveBack: (e: Event) => void } {
  const from = useRef<HTMLElement | null>(null);
  const home = useRef<HTMLElement | null>(null);
  return {
    remember: () => {
      const at = document.activeElement as HTMLElement | null;
      // A menu is gone by then: the button it belongs to isn't.
      const menu = at?.closest('[role="menu"]')?.getAttribute('aria-labelledby');
      from.current = menu ? document.getElementById(menu) : at;
      home.current = from.current?.closest<HTMLElement>('[data-focus-home]') ?? null;
    },
    giveBack: (e) => {
      const to = [from.current, home.current].find((el) => el?.isConnected);
      if (e.defaultPrevented || !to) return;
      e.preventDefault();
      to.focus({ preventScroll: to === home.current });
    },
  };
}
