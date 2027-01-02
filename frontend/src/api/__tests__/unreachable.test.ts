import { afterEach, describe, expect, it, vi } from 'vitest';
import { errorMessage, getMe, isUnreachable } from '../client';

const answer = (status: number, body: string) => vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status })));
const failure = () => getMe().then(() => null, (err: unknown) => ({ away: isUnreachable(err), says: errorMessage(err) }));

afterEach(() => vi.unstubAllGlobals());

describe('a request nobody answered', () => {
  it('is told apart from the server saying no', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    expect(await failure()).toEqual({ away: true, says: "Can't reach the server. Check your connection" });
    // nginx and vite answer for a backend that is down.
    answer(502, '<html><h1>502 Bad Gateway</h1></html>');
    expect(await failure()).toEqual({ away: true, says: "The server isn't answering right now" });
    answer(500, '');
    expect((await failure())?.away).toBe(true);
    answer(503, JSON.stringify({ detail: 'Docker is away', code: 'engine_unavailable' }));
    expect(await failure()).toEqual({ away: false, says: 'Docker is away' });
  });

  it('never shows a page of HTML as the message', async () => {
    answer(500, '<html>traceback</html>');
    expect(await failure()).toEqual({ away: false, says: 'The server had a problem (500)' });
  });
});
