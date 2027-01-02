import { useRef } from 'react';

/** What a dialog opened by state (no Radix trigger) needs to hand the keyboard back:
 *  Radix only knows its own trigger and would leave it at the top of the page. */
export function useReturnFocus(): { remember: () => void; giveBack: (e: Event) => void } {
  const from = useRef<HTMLElement | null>(null);
  return {
    remember: () => {
      const at = document.activeElement as HTMLElement | null;
      // A menu is gone by then: the button it belongs to isn't.
      const menu = at?.closest('[role="menu"]')?.getAttribute('aria-labelledby');
      from.current = menu ? document.getElementById(menu) : at;
    },
    giveBack: (e) => {
      if (e.defaultPrevented || !from.current?.isConnected) return;
      e.preventDefault();
      from.current.focus();
    },
  };
}
