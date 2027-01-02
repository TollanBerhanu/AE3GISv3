import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router';
import { act, fireEvent, render, screen } from '@testing-library/react';
import type { ClassNow as Now, Feedback } from '@/api/client';
import { useAppStore } from '@/store';
import { useClassNow } from '../now/listen';
import { TooltipProvider } from '@/ui';
import { ClassNow } from '../now/ClassNow';
import { InstructorButton } from '../now/InstructorButton';

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  getClassNow: vi.fn(),
  askForHelp: vi.fn(),
  readFeedback: vi.fn(),
  listExercises: vi.fn().mockResolvedValue([]),
}));
const api = await import('@/api/client');

const AT = new Date().toISOString();
const now = (over: Partial<Now> = {}): Now => ({ paused_at: null, help_at: null, messages: [], stopped: [], feedback: [], hands: [], visits: [], ...over });
const msg = (id: number, text: string, to_you = false) => ({ id, text, at: AT, to_you });
const user = (id: string, role: 'student' | 'instructor') => ({ id, username: id, role, must_change_password: false, env_managed: false });

const Where = () => { const { pathname, search } = useLocation(); return <output data-testid="where">{pathname}{search}</output>; };
const page = async () => {
  const view = render(<MemoryRouter><TooltipProvider><input aria-label="terminal" /><InstructorButton /><ClassNow /><Where /></TooltipProvider></MemoryRouter>);
  await act(async () => {});
  return view;
};
const poll = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(5000); }); };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(api.getClassNow).mockResolvedValue(now());
  useAppStore.setState({ authRequired: true, user: user('ana', 'student'), backendId: null, sourceId: null });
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
    vi.mocked(api.getClassNow).mockResolvedValue(now({ stopped: [stop('j1', 1)], messages: [msg(7, 'Ten more minutes')] }));
    await poll();
    expect(screen.getByText(/^Your instructor stopped your lab “Two subnets”. It was not saved/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Got it' })[1]);
    expect(screen.queryByText(/stopped your lab/)).toBeNull();
    expect(screen.getByText('Ten more minutes')).toBeInTheDocument(); // closed on its own
    view.unmount();
    await page(); // the same news is no news
    expect(screen.queryByText(/stopped your lab/)).toBeNull();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ stopped: [stop('j2', 2, { saved: true, by_instructor: false }), stop('j1', 1)] }));
    await poll();
    expect(screen.getByText(/stopped your lab/)).toHaveTextContent(/^An admin stopped your lab “Two subnets”. It was saved first/);
  });

  it('tells them that their work was looked at, and leads there', async () => {
    const said = (number: number, over: Partial<Feedback> = {}): Feedback => ({ exercise_id: 'e1', title: 'Share a page', topology_id: 'lesson', number, at: AT, met: 5, total: 6, comments: 2, ...over });
    vi.mocked(api.getClassNow).mockResolvedValue(now({ feedback: [said(2), said(1, { met: null, comments: 0 })] }));
    vi.mocked(api.readFeedback).mockImplementation(async (f) => now({ feedback: f.number === 2 ? [said(1)] : [] }));
    await page();
    expect(screen.getByText('Your instructor looked at your work on “Share a page”, try 2.')).toBeInTheDocument();
    expect(screen.getByText(/^5 of 6 goals met · 2 comments · /)).toBeInTheDocument();
    // Elsewhere: to the lesson, which opens on what is new and marks it read there. Also
    // when it is the one they were in last.
    act(() => useAppStore.setState({ backendId: 'copy', sourceId: 'lesson', exercisesOpen: false }));
    fireEvent.click(screen.getAllByRole('button', { name: 'Show' })[0]);
    expect(screen.getByTestId('where')).toHaveTextContent('/t/lesson');
    expect(api.readFeedback).not.toHaveBeenCalled();
    // In it: the exercise opens beside what they are doing.
    act(() => useAppStore.setState({ backendId: 'copy', sourceId: 'lesson', exercisesOpen: false }));
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Show' })[0]); });
    expect(useAppStore.getState()).toMatchObject({ exercisesOpen: true, activeExerciseId: 'e1' });
    expect(useClassNow.getState().showing).toEqual({ exerciseId: 'e1', number: 2 });
    expect(api.readFeedback).toHaveBeenCalledExactlyOnceWith(said(2));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Got it' })); });
    expect(screen.queryByText(/looked at your work/)).toBeNull();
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

  it('tells staff who asks for help, wherever they are, until they say so', async () => {
    useAppStore.setState({ user: user('tess', 'instructor') });
    const hand = (username: string, at: string) => ({ id: username, username, at });
    vi.mocked(api.getClassNow).mockResolvedValue(now({ hands: [hand('lena', '2027-01-02T10:00:00Z')] }));
    await page();
    expect(screen.getByText('lena asks for your help.')).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('button', { name: 'Got it' }), { key: 'Escape' });
    expect(screen.queryByText(/your help/)).toBeNull();
    vi.mocked(api.getClassNow).mockResolvedValue(now({ hands: [hand('lena', '2027-01-02T10:00:00Z'), hand('omar', '2027-01-02T10:05:00Z')] }));
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    expect(screen.getByText('omar asks for your help.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(screen.getByTestId('where')).toHaveTextContent('/?s=students&live=1');
    expect(screen.queryByText(/your help/)).toBeNull();
  });

  it('tells staff only that an admin stopped their lab, asks seldom, and stops with the sign-out', async () => {
    useAppStore.setState({ user: user('tess', 'instructor') });
    vi.mocked(api.getClassNow).mockResolvedValue(now({ stopped: [{ id: 'j1', name: 'Mine', at: '2026-12-26T10:00:00Z', saved: false, by_instructor: false }] }));
    const staff = await page();
    await poll();
    expect(api.getClassNow).toHaveBeenCalledOnce();
    expect(screen.getByText(/stopped your lab/)).toHaveTextContent(/^An admin stopped your lab “Mine”. It was not saved/);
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
