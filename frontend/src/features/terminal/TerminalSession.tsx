import { useEffect, useRef } from 'react';
import '@xterm/xterm/css/xterm.css';
import { useResolvedTheme } from '@/app/theme';
import { leavesTerminal } from '@/lib/keyboard';
import { useAppStore } from '@/store';
import { acquireSession, getSession } from './sessions';

export interface TerminalSessionProps {
  tabId: string;
  containerId: string;
  /** Its device's name. */
  name: string;
  active: boolean;
  /** The element that says how to leave it with the keyboard. */
  hintId: string;
  /** The keyboard goes back to the dock's tabs. */
  onLeave: () => void;
}

/** The view of a container's terminal session (see `sessions.ts`). Unmounting
 *  only detaches it: the shell lives until its dock tab is closed. */
export function TerminalSession({ tabId, containerId, name, active, hintId, onLeave }: TerminalSessionProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const theme = useResolvedTheme().id;
  const focus = useAppStore((s) => s.terminalToFocus === tabId);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const session = acquireSession(tabId, containerId);
    session.attach(host);
    const schedule = () => requestAnimationFrame(() => session.fit());
    schedule();
    const ro = new ResizeObserver(schedule);
    ro.observe(host);
    window.addEventListener('resize', schedule);
    document.fonts?.ready.then(schedule).catch(() => {});
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', schedule);
      session.detach();
    };
  }, [tabId, containerId]);

  useEffect(() => { getSession(tabId)?.describe(name, hintId); }, [tabId, name, hintId]);

  useEffect(() => { getSession(tabId)?.applyLook(); }, [theme, tabId]);

  useEffect(() => {
    if (!active) return;
    const ids = [0, 60, 180].map((ms) => window.setTimeout(() => getSession(tabId)?.fit(), ms));
    return () => ids.forEach(clearTimeout);
  }, [active, tabId]);

  useEffect(() => {
    if (!active || !focus) return;
    // After the menu it was opened from, which gives the keyboard back as it closes.
    const id = window.setTimeout(() => {
      getSession(tabId)?.focus();
      useAppStore.getState().terminalFocused();
    }, 30);
    return () => clearTimeout(id);
  }, [active, focus, tabId]);

  return (
    <div
      className={active ? 'flex h-full min-h-0 flex-1 p-1' : 'hidden'}
      onKeyDownCapture={(e) => {
        if (!leavesTerminal(e)) return;
        e.preventDefault();
        e.stopPropagation();
        onLeave();
      }}
    >
      <div ref={hostRef} className="min-h-0 flex-1" />
    </div>
  );
}
