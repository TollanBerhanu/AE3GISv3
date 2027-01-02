// The terminals that are open, apart from `sessions.ts`: this is loaded with the app,
// xterm (~300 kB) only with the first terminal.
import type { TerminalSessionHandle } from './sessions';

/** By dock tab. */
export const sessions = new Map<string, TerminalSessionHandle>();

/** `end`: its terminal was closed, so its shell ends too. */
export function disposeSession(tabId: string, end: boolean): void {
  sessions.get(tabId)?.dispose(end);
  sessions.delete(tabId);
}

/** Let go of every terminal: signing out, or another topology opens. Their shells stay
 *  for a while, for who comes back. Before the dock's tabs close, which would end them. */
export function disposeAllSessions(): void {
  for (const id of [...sessions.keys()]) disposeSession(id, false);
}
