import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Terminal } from '@xterm/xterm';
import type { FitAddon } from '@xterm/addon-fit';
import { useAppStore } from '@/store';
import { acquireSession, getSession, prepareCommand, setSessionDeps } from '../sessions';
import { disposeAllSessions } from '../registry';

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState: number = WebSocket.CONNECTING;
  binaryType = 'blob';
  sent: string[] = [];
  onopen: ((ev: unknown) => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  readonly url: string;
  constructor(url: string) { this.url = url; FakeSocket.all.push(this); }
  send(d: string) { this.sent.push(d); }
  close() { this.readyState = WebSocket.CLOSED; }
  // Server side:
  accept() { this.readyState = WebSocket.OPEN; this.onopen?.({}); }
  output(text: string) { this.onmessage?.({ data: new TextEncoder().encode(text).buffer }); }
  /** The backend's first message: a new shell, or one that was there already. */
  hello(more: object = {}) { this.onmessage?.({ data: JSON.stringify({ type: 'shell', resumed: false, markers: false, busy: false, exit: null, ...more }) }); }
  /** What was typed, without the messages about the terminal. */
  get typed() { return this.sent.filter((m) => !m.startsWith('{')); }
  drop(code = 1006) { this.readyState = WebSocket.CLOSED; this.onclose?.({ code }); }
}

function fakeTerminal() {
  const onData: ((d: string) => void)[] = [];
  const term = {
    written: [] as string[],
    modes: { bracketedPasteMode: false },
    options: {} as Record<string, unknown>,
    cols: 100,
    rows: 30,
    loadAddon: () => {},
    open: vi.fn(),
    reset: vi.fn(),
    dispose: vi.fn(),
    /** What the screen does while it is written to: answer a question, meet a marker. */
    onWrite: null as (() => void) | null,
    write(d: string | Uint8Array, done?: () => void) {
      this.written.push(typeof d === 'string' ? d : new TextDecoder().decode(d));
      this.onWrite?.();
      done?.();
    },
    textarea: document.createElement('textarea'),
    focus: vi.fn(),
    writeln(d: string) { this.written.push(`${d}\n`); },
    onData(cb: (d: string) => void) { onData.push(cb); return { dispose: () => {} }; },
    onResize() { return { dispose: () => {} }; },
    input(d: string) { onData.forEach((cb) => cb(d)); },
    // The shell's prompt markers (OSC 133), as xterm's parser would hand them over.
    oscHandlers: new Map<number, (data: string) => boolean>(),
    parser: {
      registerOscHandler(id: number, cb: (data: string) => boolean) { handlers().set(id, cb); return { dispose: () => {} }; },
    },
    marker(data: string) { this.oscHandlers.get(133)?.(data); },
  };
  function handlers() { return term.oscHandlers; }
  return term;
}

let terms: ReturnType<typeof fakeTerminal>[] = [];
const last = () => FakeSocket.all[FakeSocket.all.length - 1];

beforeEach(() => {
  FakeSocket.all = [];
  terms = [];
  setSessionDeps({
    createTerminal: () => { const t = fakeTerminal(); terms.push(t); return t as unknown as Terminal; },
    createFit: () => ({ fit: () => {}, activate: () => {}, dispose: () => {} }) as unknown as FitAddon,
    createSocket: (url) => new FakeSocket(url) as unknown as WebSocket,
  });
  useAppStore.setState({
    backendId: 'topo1',
    deployStatus: 'deployed',
    dockTabs: [{ kind: 'terminal', id: 'term:h1', containerId: 'h1', name: 'h1' }],
  });
});

afterEach(() => {
  vi.useRealTimers();
  disposeAllSessions();
  setSessionDeps(null);
  useAppStore.setState({ backendId: null, deployStatus: 'idle', dockTabs: [] });
});

describe('prepareCommand', () => {
  it('types one line and presses Enter', () => {
    expect(prepareCommand('ls -la', false)).toBe('ls -la\r');
  });
  it('turns newlines into CR and drops trailing ones', () => {
    expect(prepareCommand('cat <<EOF\nhi\r\nEOF\n\n', false)).toBe('cat <<EOF\rhi\rEOF\r');
  });
  it('brackets the body when the program asked for bracketed paste', () => {
    expect(prepareCommand('a\nb', true)).toBe('\x1b[200~a\rb\x1b[201~\r');
  });
});

describe('terminal sessions', () => {
  it('connects once and survives the view detaching and re-attaching', () => {
    const s = acquireSession('term:h1', 'h1');
    expect(FakeSocket.all).toHaveLength(1);
    expect(last().url).toContain('/topologies/ws/topo1/exec/h1');
    expect(last().binaryType).toBe('arraybuffer');
    const a = document.createElement('div');
    const b = document.createElement('div');
    s.attach(a);
    s.detach();
    s.attach(b);
    expect(acquireSession('term:h1', 'h1')).toBe(s);
    expect(FakeSocket.all).toHaveLength(1);
    expect(terms[0].open).toHaveBeenCalledTimes(1);
    expect(b.childElementCount).toBe(1);
    expect(a.childElementCount).toBe(0);
  });

  it('writes PTY bytes to the terminal and types commands into the socket', () => {
    const s = acquireSession('term:h1', 'h1');
    expect(s.runCommand('whoami')).toBe(false); // not open yet
    last().accept();
    last().output('root@h1:~# ');
    expect(terms[0].written.join('')).toContain('root@h1:~# ');
    expect(s.runCommand('ssh root@10.0.5.20')).toBe(true);
    terms[0].modes.bracketedPasteMode = true;
    s.runCommand('ls');
    expect(last().sent.filter((m) => !m.startsWith('{'))).toEqual(['ssh root@10.0.5.20\r', '\x1b[200~ls\x1b[201~\r']);
  });

  it('is ready after a new shell’s first output settles, at once when already running', async () => {
    vi.useFakeTimers();
    const s = acquireSession('term:h1', 'h1');
    let ready: boolean | null = null;
    void s.whenReady().then((ok) => { ready = ok; });
    last().accept();
    last().output('Welcome\r\n');
    await vi.advanceTimersByTimeAsync(200);
    expect(ready).toBeNull();
    last().output('root@h1:~# ');
    await vi.advanceTimersByTimeAsync(300);
    expect(ready).toBe(true);
    await expect(s.whenReady()).resolves.toBe(true);
  });

  it('gives up on a socket that closes, and reopens a closed shell on demand', async () => {
    const s = acquireSession('term:h1', 'h1');
    const pending = s.whenReady();
    last().drop(4004);
    await expect(pending).resolves.toBe(false);
    expect(terms[0].written.join('')).toContain('Press Enter to try again');
    void s.whenReady();
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('ends the shell when its dock tab closes, also one still connecting', () => {
    for (const connected of [true, false]) {
      useAppStore.getState().openTerminal({ id: 'h1', name: 'h1' });
      acquireSession('term:h1', 'h1');
      const ws = last();
      if (connected) ws.accept();
      useAppStore.getState().closeTerminal('h1');
      expect(getSession('term:h1')).toBeUndefined();
      if (!connected) ws.accept();
      expect(ws.sent.at(-1)).toBe('{"type":"end"}');
      expect(ws.readyState).toBe(WebSocket.CLOSED);
      expect(terms.at(-1)!.dispose).toHaveBeenCalled();
    }
  });

  it('leaves the shells alone when another topology opens or someone signs out', () => {
    acquireSession('term:h1', 'h1');
    const ws = last();
    ws.accept();
    disposeAllSessions();
    useAppStore.getState().closeAllDockTabs();
    expect(ws.readyState).toBe(WebSocket.CLOSED);
    expect(ws.sent.join('')).not.toContain('end');
  });

  it('is not on the way of Tab, and says whose terminal it is and how to leave', () => {
    const s = acquireSession('term:h1', 'h1');
    s.attach(document.createElement('div'));
    s.describe('Host A', 'hint');
    expect(terms[0].textarea.tabIndex).toBe(-1);
    expect(terms[0].textarea.getAttribute('aria-label')).toBe('Terminal on Host A');
    expect(terms[0].textarea.getAttribute('aria-describedby')).toBe('hint');
  });

  it('follows the deploy status: closes when the lab goes away, reconnects when it is back', () => {
    acquireSession('term:h1', 'h1');
    const first = last();
    useAppStore.setState({ deployStatus: 'destroying' });
    expect(first.readyState).toBe(WebSocket.CLOSED);
    expect(terms[0].written.join('')).toContain('The lab was stopped');
    useAppStore.setState({ deployStatus: 'idle' });
    expect(FakeSocket.all).toHaveLength(1);
    useAppStore.setState({ deployStatus: 'deployed' });
    expect(FakeSocket.all).toHaveLength(2);
  });
});

describe('prompt markers', () => {
  const open = () => {
    const s = acquireSession('term:h1', 'h1');
    last().accept();
    return s;
  };
  const busy = () => !!useAppStore.getState().busyTerminals.h1;

  it('types no step into an editor that has the screen', () => {
    const s = acquireSession('term:a', 'a');
    last().accept();
    terms[0].marker('D;0');
    terms[0].marker('C');
    Object.assign(terms[0], { buffer: { active: { type: 'alternate' } } });
    expect(s.runTracked('ls', vi.fn())).toBe('taken');
    expect(last().typed).toEqual([]);
    // Said to be tmux, started by hand: it has a shell inside.
    expect(s.runTracked('ls', vi.fn(), { anyway: true })).toBe('sent');
    expect(s.runTracked('pwd', vi.fn())).toBe('sent');
  });

  it('types on into a tmux that a step started', () => {
    const s = acquireSession('term:a', 'a');
    last().accept();
    terms[0].marker('D;0');
    expect(s.runTracked('tmux new -s class', vi.fn())).toBe('tracked');
    Object.assign(terms[0], { buffer: { active: { type: 'alternate' } } });
    expect(s.runTracked('ping 10.0.1.2', vi.fn())).toBe('sent');
    Object.assign(terms[0], { buffer: { active: { type: 'normal' } } });
    s.runCommand('vim notes');
    Object.assign(terms[0], { buffer: { active: { type: 'alternate' } } });
    expect(s.runTracked('ls', vi.fn())).toBe('taken');
  });

  it('tracks a run from the typed command to the prompt, with its exit code', async () => {
    vi.useFakeTimers();
    const s = open();
    terms[0].marker('D;0'); // the first prompt: the shell prints markers
    await vi.advanceTimersByTimeAsync(200);
    const ends: unknown[] = [];
    expect(s.runTracked('false', (end) => ends.push(end))).toBe('tracked');
    expect(busy()).toBe(true);
    terms[0].marker('C');
    terms[0].marker('D;1');
    expect(ends).toEqual([]); // not before the prompt settles
    await vi.advanceTimersByTimeAsync(200);
    expect(ends).toEqual([{ exit: 1 }]);
    expect(busy()).toBe(false);
    expect(s.isBusy()).toBe(false);
  });

  it('only sends when the shell prints no markers, or something already holds it', async () => {
    vi.useFakeTimers();
    const s = open();
    const onEnd = vi.fn();
    expect(s.runTracked('ls', onEnd)).toBe('sent'); // no marker seen yet
    terms[0].marker('D');
    await vi.advanceTimersByTimeAsync(200);
    expect(s.runTracked('ssh root@10.0.5.20', onEnd)).toBe('tracked');
    expect(s.runTracked('hostname', onEnd)).toBe('sent'); // typed into the ssh
    expect(onEnd).not.toHaveBeenCalled();
    expect(busy()).toBe(true);
  });

  it('takes a run typed right after the prompt came back', () => {
    vi.useFakeTimers();
    const s = open();
    terms[0].marker('D;0');
    const first = vi.fn();
    expect(s.runTracked('one', first)).toBe('tracked');
    terms[0].marker('C');
    terms[0].marker('D;0');
    expect(s.runTracked('two', vi.fn())).toBe('tracked'); // within the settle window
    expect(first).toHaveBeenCalledWith({ exit: 0 });
  });

  it('loses track of a run when the shell closes, and interrupts with Ctrl-C', async () => {
    vi.useFakeTimers();
    const s = open();
    terms[0].marker('D;0');
    await vi.advanceTimersByTimeAsync(200);
    const ends: unknown[] = [];
    s.runTracked('sleep 100', (end) => ends.push(end));
    expect(s.interrupt()).toBe(true);
    expect(last().sent).toContain('\x03');
    last().drop();
    expect(ends).toEqual([null]);
    expect(busy()).toBe(false);
    expect(s.interrupt()).toBe(false);
  });
});

describe('coming back to a shell', () => {
  const busy = () => !!useAppStore.getState().busyTerminals.h1;
  const back = (more: object = {}) => {
    const s = acquireSession('term:h1', 'h1');
    last().accept();
    last().hello({ resumed: true, markers: true, exit: 0, ...more });
    return s;
  };

  it('starts over with what was printed before, and can take a command at once', async () => {
    const s = back();
    expect(terms[0].reset).toHaveBeenCalledTimes(2); // the first when it was made
    last().output('root@h1:~# ping 10.0.2.5\r\n…');
    await expect(s.whenReady()).resolves.toBe(true);
    expect(s.runTracked('ls', vi.fn())).toBe('tracked');
  });

  it('neither starts nor ends a step with a marker from back then', async () => {
    vi.useFakeTimers();
    const s = back({ busy: true });
    terms[0].onWrite = () => { terms[0].marker('C'); terms[0].marker('D;0'); };
    last().output('an old command');
    terms[0].onWrite = null;
    await vi.advanceTimersByTimeAsync(1000);
    expect(busy()).toBe(true); // the one running now, as the backend says
    const onEnd = vi.fn();
    expect(s.runTracked('hostname', onEnd)).toBe('sent');
    terms[0].marker('D;0');
    await vi.advanceTimersByTimeAsync(200);
    expect(busy()).toBe(false);
    expect(onEnd).not.toHaveBeenCalled();
  });

  it('does not type the answers to what a program asked back then', () => {
    back();
    terms[0].onWrite = () => terms[0].input('\x1b[1;5R'); // where the cursor is
    last().output('/ # \x1b[6n');
    expect(last().typed).toEqual([]);
    terms[0].input('ls\r');
    last().output('/ # \x1b[6n');
    expect(last().typed).toEqual(['ls\r', '\x1b[1;5R']);
  });

  it('tries again when the connection is lost, and says so once', async () => {
    vi.useFakeTimers();
    acquireSession('term:h1', 'h1');
    last().accept();
    last().hello();
    last().drop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.all).toHaveLength(2);
    last().drop();
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.all).toHaveLength(2); // longer apart each time
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.all).toHaveLength(3);
    expect(terms[0].written.join('').match(/Connection lost/g)).toHaveLength(1);
    last().accept();
    last().hello(); // the backend was restarted
    expect(terms[0].written.join('')).toContain('This is a new one');
    useAppStore.setState({ deployStatus: 'idle' });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeSocket.all).toHaveLength(3);
  });

  it.each([[4009, 'open in another tab'], [4000, 'The shell ended']])('stays closed on %i until Enter is pressed', async (code, says) => {
    vi.useFakeTimers();
    acquireSession('term:h1', 'h1');
    last().accept();
    last().drop(code);
    expect(terms[0].written.join('')).toContain(says);
    await vi.advanceTimersByTimeAsync(60_000);
    terms[0].input('x');
    expect(FakeSocket.all).toHaveLength(1);
    terms[0].input('\r');
    expect(FakeSocket.all).toHaveLength(2);
  });
});

describe('a step of several lines', () => {
  const start = async (text: string) => {
    vi.useFakeTimers();
    const s = acquireSession('term:h1', 'h1');
    last().accept();
    terms[0].marker('D;0'); // the first prompt
    await vi.advanceTimersByTimeAsync(400);
    const ends: unknown[] = [];
    expect(s.runTracked(text, (end) => ends.push(end))).toBe('tracked');
    return { s, ends, typed: () => last().sent.filter((m) => !m.startsWith('{')) };
  };
  const promptBack = async (exit = 0) => {
    terms[0].marker(`D;${exit}`);
    await vi.advanceTimersByTimeAsync(200);
  };

  it('types each line once the prompt is back, and ends with the last one', async () => {
    const { ends, typed } = await start('nmap 10.0.0.0/24\r\necho done\n');
    terms[0].marker('C');
    await vi.advanceTimersByTimeAsync(60_000); // however long it takes
    expect(typed()).toEqual(['nmap 10.0.0.0/24\r']);
    await promptBack();
    expect(typed()).toEqual(['nmap 10.0.0.0/24\r', 'echo done\r']);
    expect(ends).toEqual([]);
    terms[0].marker('C');
    await promptBack(3);
    expect(ends).toEqual([{ exit: 3 }]);
  });

  it('types the rest of a loop as the shell asks for it', async () => {
    const { ends, typed } = await start('for i in 1 2; do\n  echo $i\ndone');
    terms[0].marker('P;k=s');
    terms[0].marker('P;k=s');
    expect(typed()).toEqual(['for i in 1 2; do\r', '  echo $i\r', 'done\r']);
    terms[0].marker('C');
    await promptBack();
    expect(ends).toEqual([{ exit: 0 }]);
  });

  it.each(['Stop', 'Ctrl-C in the terminal', 'the shell closing'])('drops the lines left on %s', async (how) => {
    const { s, ends, typed } = await start('sleep 100\necho never');
    terms[0].marker('C');
    if (how === 'Stop') s.interrupt();
    if (how === 'the shell closing') last().drop();
    else await promptBack(130);
    await vi.advanceTimersByTimeAsync(2000);
    expect(typed().join('')).not.toContain('never');
    expect(ends).toEqual([how === 'the shell closing' ? null : { exit: 130 }]);
  });
});
