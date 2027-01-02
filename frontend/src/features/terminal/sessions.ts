// Terminal sessions live here, not in the component that shows them. A dock
// remount (minimize, restore, leaving the editor) only detaches the view, so
// the shell — and whatever was started in it, e.g. an ssh — keeps running.
// The shell itself is the backend's (`services/terminals.py`): it outlives the
// connection, so a page reload, a lost connection or another browser tab finds it
// again, with what it printed. It ends when its dock tab is closed.
import { Terminal, type ITheme } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import { execWsPath, wsUrl } from '@/api/client';
import { useAppStore } from '@/store';
import { disposeSession, sessions } from './registry';

/** A new shell counts as ready once its first output has gone quiet for this long… */
const READY_QUIET_MS = 300;
/** …or this long after the socket opened, whichever comes first. */
const READY_MAX_MS = 5000;
/** A prompt counts as "the command is over" once no next command starts within
 *  this long (the lines of a multi-line command start one right after another). */
const IDLE_SETTLE_MS = 150;
/** The prompt markers our shells print (OSC 133): `C` = a command started,
 *  `D[;exit]` = the prompt is back, `P` = it waits for the rest of an unfinished
 *  command (a loop, a heredoc). See `engine/terminal.py`. */
const OSC_SHELL = 133;
/** What a shell reports for a command ended with Ctrl-C. */
const CTRL_C = 130;

/** Why the backend closed a terminal (`services/terminals.py`). */
const SHELL_ENDED = 4000;
const TAKEN_OVER = 4009;
/** A lost connection is tried again after 1, 2, 4… seconds, at most this long apart. */
const RETRY_MAX_MS = 15000;

/** What the backend says first: whether the shell was there already. If so, the next
 *  bytes are what it printed before, and the rest says how it stands after them. */
interface ShellHello {
  type: 'shell';
  resumed: boolean;
  markers: boolean;
  busy: boolean;
  exit: number | null;
}

/** How a command typed by `runTracked` ended: its exit code (null when the shell
 *  doesn't report one), or null when the session lost track of it (it closed). */
export type RunEnd = { exit: number | null } | null;

/** xterm draws its own cells, so it takes the theme's --terminal-* tokens as values. */
function terminalLook(): { theme: ITheme; fontFamily: string; fontSize: number } {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    theme: {
      background: v('--terminal-bg'),
      foreground: v('--terminal-fg'),
      cursor: v('--terminal-cursor'),
      selectionBackground: v('--terminal-selection'),
    },
    fontFamily: v('--terminal-font'),
    fontSize: parseFloat(v('--terminal-font-size')) || 13,
  };
}

/** Text to type so the shell runs `text` as one command, the way xterm pastes:
 *  newlines become CR, the body is bracketed when the foreground program asked
 *  for bracketed paste (a remote shell may, ours don't), then Enter. */
export function prepareCommand(text: string, bracketed: boolean): string {
  const body = text.replace(/\r?\n/g, '\r').replace(/\r+$/, '');
  return (bracketed ? `\x1b[200~${body}\x1b[201~` : body) + '\r';
}

/** What a session is built from; swapped for fakes in tests. */
export interface SessionDeps {
  createTerminal: (look: ReturnType<typeof terminalLook>) => Terminal;
  createFit: () => FitAddon;
  createSocket: (url: string) => WebSocket;
}

const defaultDeps: SessionDeps = {
  createTerminal: (look) => new Terminal({ cursorBlink: true, ...look, scrollback: 5000 }),
  createFit: () => new FitAddon(),
  createSocket: (url) => new WebSocket(url),
};

let deps = defaultDeps;

/** Test seam: replace xterm / WebSocket (null restores the real ones). */
export function setSessionDeps(next: Partial<SessionDeps> | null): void {
  deps = next ? { ...defaultDeps, ...next } : defaultDeps;
}

/** Programs that take the whole screen and have a shell on it. */
const MULTIPLEXER = /(?:^|[\s;&|(])(?:tmux|screen|byobu|zellij)(?:[\s;]|$)/;

export class TerminalSessionHandle {
  readonly tabId: string;
  readonly containerId: string;
  readonly term: Terminal;
  private readonly fitAddon: FitAddon;
  /** Persistent host for xterm: moved between views, opened once. */
  private readonly wrapper: HTMLDivElement;
  private opened = false;
  private ws: WebSocket | null = null;
  /** The store state (`deployedKey`) last synced to; undefined before the first sync. */
  private syncedKey: string | null | undefined = undefined;
  private ready = false;
  private quietTimer: ReturnType<typeof setTimeout> | null = null;
  private maxTimer: ReturnType<typeof setTimeout> | null = null;
  private waiters = new Set<(ok: boolean) => void>();
  private lookToken = 0;
  private disposed = false;
  /** What a shell found again printed comes next. */
  private hello: ShellHello | null = null;
  /** It is being written to the screen: none of it happens now. */
  private replaying = false;
  /** The connection was lost, and is tried again. */
  private lost = false;
  private retries = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private name = '';
  private hintId: string | undefined;
  /** The shell prints prompt markers (seen at least one). */
  private integrated = false;
  /** A command holds the shell (between a start and the prompt coming back). */
  private busy = false;
  /** What has the whole screen is a multiplexer: commands typed into it reach a shell. */
  private shellInside = false;
  private lastExit: number | null = null;
  private idleTimer: ReturnType<typeof setTimeout> | null = null;
  /** Lines of the tracked run still to type, each once the shell asks for it: typed
   *  together, a program that reads its input (nmap, ssh) swallows the next ones. */
  private pending: string[] = [];
  /** The tracked run waiting for the prompt, if any. */
  private onRunEnd: ((end: RunEnd) => void) | null = null;

  constructor(tabId: string, containerId: string) {
    this.tabId = tabId;
    this.containerId = containerId;
    this.term = deps.createTerminal(terminalLook());
    this.fitAddon = deps.createFit();
    this.term.loadAddon(this.fitAddon);
    this.wrapper = document.createElement('div');
    this.wrapper.style.height = '100%';
    this.wrapper.style.width = '100%';
    this.term.onData((d) => this.onInput(d));
    this.term.buffer?.onBufferChange?.((b) => { if (b.type === 'normal') this.shellInside = false; });
    this.term.onResize(() => this.sendResize());
    // Consumed here, so the markers are never drawn.
    this.term.parser?.registerOscHandler(OSC_SHELL, (data) => { this.onMarker(data); return true; });
    this.sync();
  }

  /** Show the terminal inside `host` (the dock body). */
  attach(host: HTMLElement): void {
    if (this.disposed) return;
    host.appendChild(this.wrapper);
    if (!this.opened) {
      this.term.open(this.wrapper);
      this.opened = true;
      this.labelInput();
    }
    this.fit();
  }

  /** What a screen reader says on entering it: its device, and how to leave. */
  describe(name: string, hintId?: string): void {
    this.name = name;
    this.hintId = hintId;
    this.labelInput();
  }

  private labelInput(): void {
    const input = this.term.textarea;
    if (!input) return;
    // Not on the way of Tab, which would end in here: one goes in from its dock tab.
    input.tabIndex = -1;
    if (this.name) input.setAttribute('aria-label', `Terminal on ${this.name}`);
    if (this.hintId) input.setAttribute('aria-describedby', this.hintId);
  }

  /** Put the keyboard in it. */
  focus(): void {
    this.term.focus();
  }

  /** Take the terminal off screen; the shell keeps running. */
  detach(): void {
    this.wrapper.remove();
  }

  /** Fit to the visible host and tell the PTY. False when hidden or not shown yet. */
  fit(): boolean {
    if (!this.opened || this.wrapper.offsetParent === null) return false;
    try { this.fitAddon.fit(); } catch { return false; }
    this.sendResize();
    return true;
  }

  /** Re-read the theme's terminal tokens (a font change loads the font, then re-fits). */
  applyLook(): void {
    const look = terminalLook();
    this.term.options.theme = look.theme;
    if (this.term.options.fontFamily === look.fontFamily && this.term.options.fontSize === look.fontSize) return;
    const token = ++this.lookToken;
    const apply = () => {
      if (token !== this.lookToken || this.disposed) return;
      this.term.options.fontFamily = look.fontFamily;
      this.term.options.fontSize = look.fontSize;
      this.fit();
    };
    if (document.fonts) document.fonts.load(`${look.fontSize}px ${look.fontFamily}`).then(apply, apply);
    else apply();
  }

  /** Type `text` into the shell and press Enter, as if the user had. False when not connected. */
  runCommand(text: string): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    if (!this.wholeScreen()) this.shellInside = MULTIPLEXER.test(text);
    this.term.input(prepareCommand(text, this.term.modes.bracketedPasteMode), true);
    return true;
  }

  /** `runCommand`, and tell `onEnd` when the prompt is back. 'tracked' when the
   *  shell will report it; 'sent' when it can't (no prompt markers, or the
   *  command went to whatever already holds the shell, e.g. an open ssh);
   *  'offline' when not connected; 'taken' when a program has the whole screen (vim, less):
   *  nothing is typed into it, unless it is one with a shell inside (tmux, which `anyway`
   *  says of one started by hand). `onEnd` is only called for 'tracked'. */
  runTracked(text: string, onEnd: (end: RunEnd) => void, { anyway = false } = {}): 'tracked' | 'sent' | 'offline' | 'taken' {
    if (this.wholeScreen()) {
      this.shellInside ||= anyway;
      if (!this.shellInside) return 'taken';
    }
    // The prompt is already back from the last command: don't wait out the settle.
    if (this.idleTimer) this.settleIdle();
    if (!this.integrated || this.busy) return this.runCommand(text) ? 'sent' : 'offline';
    const [first, ...rest] = text.replace(/\s+$/, '').split(/\r?\n/);
    if (!this.runCommand(first)) return 'offline';
    this.clearIdleTimer();
    this.onRunEnd = onEnd;
    this.setBusy(true);
    this.pending = rest;
    return 'tracked';
  }

  private wholeScreen(): boolean {
    return this.term.buffer?.active.type === 'alternate';
  }

  /** Type the tracked run's next line; false when that was all. */
  private typeNext(): boolean {
    const line = this.pending.shift();
    return line !== undefined && this.runCommand(line);
  }

  /** Press Ctrl-C in the shell. False when not connected. */
  interrupt(): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.pending = [];
    this.ws.send('\x03');
    return true;
  }

  /** A command holds the shell right now (as far as the prompt markers tell). */
  isBusy(): boolean {
    return this.busy;
  }

  /** Resolves true once the shell can take input: immediately for a running
   *  session, after its first output settles for a new one. A closed session (after
   *  `exit`, or taken over by another tab) is reopened first. False when there is no
   *  shell to reach. */
  whenReady(): Promise<boolean> {
    if (this.disposed || !this.deployedKey()) return Promise.resolve(false);
    const state = this.ws?.readyState;
    if (state !== WebSocket.OPEN && state !== WebSocket.CONNECTING) this.connect();
    if (this.ready) return Promise.resolve(true);
    return new Promise((resolve) => this.waiters.add(resolve));
  }

  /** Follow the store: (re)connect when the topology or its deploy status changed. */
  sync(): void {
    const key = this.deployedKey();
    if (key === this.syncedKey) return;
    const was = this.syncedKey;
    this.syncedKey = key;
    this.close();
    this.term.reset();
    if (!key) {
      // Who stopped it, if they didn't, is told over the page.
      this.term.writeln(`\x1b[33m${was ? 'The lab was stopped. Deploy it again' : 'The lab is not deployed. Deploy it'} to open a shell.\x1b[0m`);
      return;
    }
    this.connect();
  }

  /** `end`: the terminal was closed, so its shell ends too; else only this page lets go. */
  dispose(end = false): void {
    if (this.disposed) return;
    this.disposed = true;
    if (end) this.endShell();
    this.close();
    this.wrapper.remove();
    this.term.dispose();
  }

  private onMarker(data: string): void {
    if (this.replaying) return; // a command of back then: the backend says how it ended
    const [kind, code] = data.split(';');
    if (kind === 'C') {
      this.integrated = true;
      this.clearIdleTimer();
      this.setBusy(true);
    } else if (kind === 'P') {
      this.typeNext();
    } else if (kind === 'D') {
      this.integrated = true;
      const exit = code === undefined || code === '' ? null : Number(code);
      this.lastExit = exit !== null && Number.isFinite(exit) ? exit : null;
      this.clearIdleTimer();
      if (this.lastExit === CTRL_C) this.pending = [];
      this.idleTimer = setTimeout(() => this.settleIdle(), IDLE_SETTLE_MS);
    }
  }

  private settleIdle(): void {
    this.clearIdleTimer();
    if (this.typeNext()) return;
    this.setBusy(false);
    this.endRun({ exit: this.lastExit });
  }

  private setBusy(busy: boolean): void {
    if (this.busy === busy) return;
    this.busy = busy;
    useAppStore.getState().setTerminalBusy(this.containerId, busy);
  }

  private endRun(end: RunEnd): void {
    const cb = this.onRunEnd;
    this.onRunEnd = null;
    cb?.(end);
  }

  private clearIdleTimer(): void {
    if (this.idleTimer) clearTimeout(this.idleTimer);
    this.idleTimer = null;
  }

  private deployedKey(): string | null {
    const { backendId, deployStatus } = useAppStore.getState();
    return backendId && deployStatus === 'deployed' ? `${backendId}|deployed` : null;
  }

  private connect(): void {
    const backendId = useAppStore.getState().backendId;
    if (!this.deployedKey() || !backendId) return;
    this.close();
    const ws = deps.createSocket(wsUrl(execWsPath(backendId, this.containerId)));
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    ws.onopen = () => {
      if (!this.fit()) this.sendResize();
      this.maxTimer = setTimeout(() => this.markReady(), READY_MAX_MS);
    };
    ws.onmessage = (ev: MessageEvent<string | ArrayBuffer>) => {
      if (typeof ev.data === 'string') this.onText(ev.data);
      else this.onOutput(new Uint8Array(ev.data));
    };
    ws.onclose = (ev) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.clearTimers();
      this.ready = false;
      this.shellGone();
      this.onClosed(ev.code);
      this.settle(false);
    };
  }

  private onInput(data: string): void {
    // The terminal answers what programs ask it (where the cursor is). In a replay they
    // asked long ago, and the answer would be typed into the shell.
    if (this.replaying) return;
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(data);
    else if (!this.ws && data.includes('\r')) this.connect();
  }

  private onText(text: string): void {
    const hello = parseHello(text);
    if (!hello) {
      // A line from the backend ("Connecting to …", errors), not the shell.
      if (text !== '{"type":"ping"}') this.term.write(text);
      return;
    }
    if (hello.resumed) {
      this.term.reset(); // all of it comes again
      this.hello = hello;
    } else if (this.lost) this.notice('The shell from before has ended. This is a new one.');
    this.lost = false;
    this.retries = 0;
  }

  /** Raw PTY bytes: xterm decodes UTF-8 across chunk boundaries. */
  private onOutput(data: Uint8Array): void {
    const { hello, ws } = this;
    this.hello = null;
    if (hello) {
      this.replaying = true;
      this.term.write(data, () => {
        this.replaying = false;
        if (this.ws !== ws) return;
        this.integrated = hello.markers;
        this.lastExit = hello.exit;
        this.setBusy(hello.busy);
        this.markReady();
      });
      return;
    }
    this.term.write(data);
    if (!this.ready) {
      if (this.quietTimer) clearTimeout(this.quietTimer);
      this.quietTimer = setTimeout(() => this.markReady(), READY_QUIET_MS);
    }
  }

  private onClosed(code: number): void {
    if (code === SHELL_ENDED) this.notice('The shell ended. Press Enter for a new one.');
    else if (code === TAKEN_OVER) this.notice('This terminal is open in another tab now. Press Enter to bring it back here.');
    else if (code >= 4000) this.notice('Press Enter to try again.'); // why was said before
    else {
      if (!this.lost) this.notice('Connection lost. Trying again…');
      this.lost = true;
      this.retryTimer = setTimeout(() => this.connect(), Math.min(1000 * 2 ** this.retries++, RETRY_MAX_MS));
    }
  }

  /** A line of ours under what the shell printed (not on an editor's screen). */
  private notice(text: string): void {
    const leave = this.term.buffer?.active.type === 'alternate' ? '\x1b[?1049l' : '';
    this.term.write(`${leave}\x1b[0m\x1b[?25h\r\n\x1b[90m${text}\x1b[0m\r\n`);
  }

  private close(): void {
    const ws = this.ws;
    this.ws = null;
    this.hello = null;
    this.clearTimers();
    this.ready = false;
    this.shellGone();
    if (ws) {
      ws.onopen = ws.onmessage = ws.onclose = null;
      ws.close();
    }
    this.settle(false);
  }

  /** Tell the backend that nobody will come back to it. */
  private endShell(): void {
    const ws = this.ws;
    if (!ws) return; // another tab has it, or it is out of reach
    this.ws = null;
    ws.onmessage = ws.onclose = null;
    const end = () => {
      ws.send('{"type":"end"}');
      ws.close();
    };
    if (ws.readyState === WebSocket.OPEN) end();
    else ws.onopen = end;
  }

  /** The shell ended: nothing runs in it any more, and a tracked run is lost. */
  private shellGone(): void {
    this.clearIdleTimer();
    this.pending = [];
    this.integrated = false;
    this.lastExit = null;
    this.setBusy(false);
    this.endRun(null);
  }

  private markReady(): void {
    this.clearTimers();
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    this.ready = true;
    this.settle(true);
  }

  private settle(ok: boolean): void {
    const waiters = [...this.waiters];
    this.waiters.clear();
    for (const w of waiters) w(ok);
  }

  private clearTimers(): void {
    if (this.quietTimer) clearTimeout(this.quietTimer);
    if (this.maxTimer) clearTimeout(this.maxTimer);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.quietTimer = this.maxTimer = this.retryTimer = null;
  }

  private sendResize(): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: 'resize', cols: this.term.cols, rows: this.term.rows }));
    }
  }
}

function parseHello(text: string): ShellHello | null {
  return /^\{"type":\s*"shell"/.test(text) ? (JSON.parse(text) as ShellHello) : null;
}

let installed = false;

/** Follow the store once: a closed dock tab ends its session and its shell; a topology
 *  or deploy-status change reconnects every session. */
function install(): void {
  if (installed) return;
  installed = true;
  useAppStore.subscribe((s, prev) => {
    if (s.dockTabs !== prev.dockTabs) {
      const open = new Set(s.dockTabs.map((t) => t.id));
      for (const id of [...sessions.keys()]) if (!open.has(id)) disposeSession(id, true);
    }
    if (s.backendId !== prev.backendId || s.deployStatus !== prev.deployStatus) {
      for (const session of sessions.values()) session.sync();
    }
  });
}

/** The session for a terminal dock tab, created (and connected) on first use. */
export function acquireSession(tabId: string, containerId: string): TerminalSessionHandle {
  install();
  let session = sessions.get(tabId);
  if (!session) {
    session = new TerminalSessionHandle(tabId, containerId);
    sessions.set(tabId, session);
  }
  return session;
}

export function getSession(tabId: string): TerminalSessionHandle | undefined {
  return sessions.get(tabId);
}
