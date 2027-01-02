import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import type { ClassNow as Now } from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { ClassNow } from '../now/ClassNow';
import { InstructorButton } from '../now/InstructorButton';

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  getClassNow: vi.fn(),
  askForHelp: vi.fn(),
  listExercises: vi.fn().mockResolvedValue([]),
}));
const api = await import('@/api/client');

const AT = new Date().toISOString();
const now = (over: Partial<Now> = {}): Now => ({ paused_at: null, help_at: null, messages: [], stopped: [], ...over });
const msg = (id: number, text: string, to_you = false) => ({ id, text, at: AT, to_you });
const user = (id: string, role: 'student' | 'instructor') => ({ id, username: id, role, must_change_password: false, env_managed: false });

const page = async () => {
  const view = render(<TooltipProvider><input aria-label="terminal" /><InstructorButton /><ClassNow /></TooltipProvider>);
  await act(async () => {});
  return view;
};
const poll = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(5000); }); };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(api.getClassNow).mockResolvedValue(now());
  useAppStore.setState({ authRequired: true, user: user('ana', 'student'), backendId: null });
});
afterEach(() => vi.useRealTimers());

describe('what a student hears', () => {
  it('shows a message until it was read, also after a reload, and to each user', async () => {
    const view = await page();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ messages: [msg(8, 'Well done', true), msg(7, 'Ten more minutes')] }));
    await poll();
    expect(screen.getByText('Ten more minutes')).toBeInTheDocument();
    expect(screen.getByText(/Your instructor, to you/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Got it' }));
    expect(screen.queryByText('Ten more minutes')).toBeNull();
    view.unmount();
    const again = await page();
    expect(screen.queryByText('Ten more minutes')).toBeNull();
    again.unmount();
    useAppStore.setState({ user: user('ben', 'student') });
    await page();
    expect(screen.getByText('Ten more minutes')).toBeInTheDocument();
  });

  it('says who stopped their lab and what became of their work, until they read it', async () => {
    const stop = (id: string, minute: number, over: Partial<Now['stopped'][number]> = {}) => ({ id, name: 'Two subnets', at: `2027-01-01T10:0${minute}:00Z`, saved: false, by_instructor: true, ...over });
    const view = await page();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ stopped: [stop('j1', 1)] }));
    await poll();
    expect(screen.getByRole('status')).toHaveTextContent(/Your instructor stopped your lab “Two subnets”. It was not saved/);
    fireEvent.click(screen.getByRole('button', { name: 'Got it' }));
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    view.unmount();
    await page(); // the same news is no news
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ stopped: [stop('j2', 2, { saved: true, by_instructor: false }), stop('j1', 1)] }));
    await poll();
    expect(screen.getByRole('status')).toHaveTextContent(/An admin stopped your lab “Two subnets”. It was saved first/);
    expect(screen.getByRole('status')).not.toHaveTextContent(/not saved/);
  });

  it('covers everything while the class is paused, and goes by itself', async () => {
    await page();
    screen.getByLabelText('terminal').focus();
    const old = { ...msg(3, 'Good morning'), at: new Date(Date.now() - 3_600_000).toISOString() };
    vi.mocked(api.getClassNow).mockResolvedValue(now({ paused_at: AT, messages: [old] }));
    await poll();
    const over = screen.getByRole('dialog', { name: 'Your instructor paused the class' });
    expect(over).toHaveFocus(); // not "Sign out": the next key may be Enter
    expect(over).not.toHaveTextContent('Good morning');
    fireEvent.keyDown(over, { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ paused_at: AT, messages: [msg(4, 'Eyes here'), old] }));
    await poll();
    expect(screen.getByRole('dialog')).toHaveTextContent('Eyes here');
    vi.mocked(api.getClassNow).mockResolvedValue(now());
    await poll();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('asks for help and takes it back', async () => {
    vi.mocked(api.askForHelp).mockImplementation(async (asking) => now({ help_at: asking ? AT : null }));
    await page();
    fireEvent.click(screen.getByRole('button', { name: 'Ask your instructor for help' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Ask for help' })); });
    expect(api.askForHelp).toHaveBeenLastCalledWith(true);
    expect(screen.getByText('Your instructor sees that you need help.')).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Never mind' })); });
    expect(api.askForHelp).toHaveBeenLastCalledWith(false);
  });

  it('is nothing to staff, and stops with the sign-out', async () => {
    useAppStore.setState({ user: user('tess', 'instructor') });
    const staff = await page();
    await poll();
    expect(api.getClassNow).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /help/ })).toBeNull();
    staff.unmount();
    useAppStore.setState({ user: user('ana', 'student') });
    await page();
    await act(async () => { useAppStore.setState({ user: null }); });
    const asked = vi.mocked(api.getClassNow).mock.calls.length;
    await poll();
    expect(vi.mocked(api.getClassNow).mock.calls.length).toBe(asked);
  });
});
