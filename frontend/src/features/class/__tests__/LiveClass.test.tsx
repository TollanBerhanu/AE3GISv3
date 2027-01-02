import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { LiveClass as Live, LiveExercise, LiveStudent } from '@/api/client';
import { TooltipProvider } from '@/ui';
import { LiveClass } from '../live/LiveClass';
import { byNeed, doing, inShort } from '../live/model';

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  getLiveClass: vi.fn(),
  pauseClass: vi.fn(),
  sayToClass: vi.fn(),
  markHelped: vi.fn(),
  stopClassLabs: vi.fn(),
}));
const api = await import('@/api/client');

const NOW = '2027-01-01T10:00:00Z';
const student = (username: string, over: Partial<LiveStudent> = {}): LiveStudent => ({ id: username, username, here: true, last_seen_at: NOW, ...over });
const exercise = (over: Partial<LiveExercise> = {}): LiveExercise => ({
  id: 'e1', title: 'Close telnet', topology_id: 'l1', number: 1, started_at: NOW, elapsed_s: 750, time_limit_min: 30, over_by_s: 0, quiet_s: 60, met: 1, total: 2,
  goals: [
    { id: 'g1', title: 'Open the page', kind: 'check', met: true, tries: 1, to_read: false },
    { id: 'g2', title: 'Close the port', kind: 'check', met: false, tries: 4, to_read: false },
  ], ...over,
});
const lab = { id: 't1', name: 'Two subnets', status: 'deployed', lesson_id: 'l1' };
const ANA = student('ana', { exercise: exercise(), lab, attention: { kind: 'tries', text: '4 tries at “Close the port”' } });
const BEN = student('ben', { help_at: NOW, attention: { kind: 'help', text: 'Asked for help' }, tutorial: { title: 'First steps', run: 2, total: 5, at: NOW } });
const CAT = student('cat', { here: false, last_seen_at: '2027-01-01T08:00:00Z' });
const room = (over: Partial<Live> = {}): Live => ({ instructor_id: 'tess', now: NOW, paused_at: null, students: [ANA, BEN, CAT], messages: [], ...over });

async function open(data: Live = room(), instructor: string | null = null) {
  vi.mocked(api.getLiveClass).mockResolvedValue(data);
  const onLab = vi.fn();
  render(<TooltipProvider><LiveClass instructor={instructor} q="" howToJoin="Share the join code" onStudent={vi.fn()} onLab={onLab} /></TooltipProvider>);
  await act(async () => {});
  return { onLab };
}
const press = async (name: RegExp | string) => { await act(async () => { fireEvent.click(screen.getByRole('button', { name })); }); };
const names = () => screen.getAllByRole('row').slice(1).map((r) => r.getAttribute('data-student'));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.pauseClass).mockResolvedValue({ labs: 1, problems: [] });
  vi.mocked(api.sayToClass).mockResolvedValue(room());
  vi.mocked(api.stopClassLabs).mockResolvedValue({ stopping: 1 });
});

describe('who comes first', () => {
  it('puts a raised hand over somebody stuck, and who is away last', () => {
    expect(byNeed([CAT, student('dan'), ANA, BEN]).map((s) => s.username)).toEqual(['ben', 'ana', 'dan', 'cat']);
    expect(inShort([CAT, ANA, BEN, student('dan', { exercise: exercise({ submitted_at: NOW }) })])).toBe('3 of 4 here · 2 may need you · 1 handed in today');
  });

  it('says what a student did last', () => {
    const at = (minutes: number) => new Date(Date.parse(NOW) - minutes * 60_000).toISOString();
    const both = (tutorial: number) => student('dan', { exercise: exercise({ quiet_s: 300 }), tutorial: { title: 'T', run: 1, total: 2, at: at(tutorial) } });
    expect(doing(both(1), NOW)?.kind).toBe('tutorial');
    expect(doing(both(10), NOW)?.kind).toBe('exercise');
    expect(doing(CAT, NOW)).toBeNull();
  });
});

describe('the live class', () => {
  it('shows what everybody is at and opens a lab', async () => {
    const { onLab } = await open();
    expect(names()).toEqual(['ben', 'ana', 'cat']);
    expect(screen.getByText('1 of 2 · 12 of 30 min')).toBeInTheDocument();
    expect(screen.getByText('tutorial, step 2 of 5')).toBeInTheDocument();
    await press("Open ana's lab");
    expect(onLab).toHaveBeenCalledWith('t1');
    expect(screen.getByRole('button', { name: "Open cat's lab" })).toBeDisabled();
  });

  it('tells the class something, or one student', async () => {
    await open(room(), 'other');
    fireEvent.change(screen.getByLabelText('Message to the class'), { target: { value: ' Ten more minutes ' } });
    await press('Send');
    expect(api.sayToClass).toHaveBeenLastCalledWith('Ten more minutes', null, 'other');
    await press('Write to ben');
    expect(screen.getByLabelText('Message to ben')).toHaveFocus();
    fireEvent.change(screen.getByLabelText('Message to ben'), { target: { value: 'Coming' } });
    await press('Send');
    expect(api.sayToClass).toHaveBeenLastCalledWith('Coming', 'ben', 'other');
    expect(screen.getByLabelText('Message to the class')).toHaveValue(''); // back to everybody
  });

  it('keeps the words when they could not be sent', async () => {
    vi.mocked(api.sayToClass).mockRejectedValue(new Error('offline'));
    await open();
    fireEvent.change(screen.getByLabelText('Message to the class'), { target: { value: 'Stop' } });
    await press('Send');
    expect(screen.getByLabelText('Message to the class')).toHaveValue('Stop');
  });

  it('pauses the class and lets it go on', async () => {
    await open();
    await press('Pause class');
    expect(api.pauseClass).toHaveBeenCalledWith(true, null);
    vi.mocked(api.getLiveClass).mockResolvedValue(room({ paused_at: NOW }));
    await press('Pause class'); // what it loads next says so
    const ana = screen.getAllByRole('row').find((r) => r.getAttribute('data-student') === 'ana')!;
    expect(within(ana).getByText('paused')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pause class' })).toBeNull();
    await press('Resume');
    expect(api.pauseClass).toHaveBeenLastCalledWith(false, null);
  });

  it('asks before it stops the labs, and saves them unless told not to', async () => {
    await open();
    await press('Stop labs…');
    expect(api.stopClassLabs).not.toHaveBeenCalled();
    await press('Stop labs');
    expect(api.stopClassLabs).toHaveBeenLastCalledWith(true, null);
    await press('Stop labs…');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Save what they did' }));
    expect(screen.getByText(/inside their labs is lost/)).toBeInTheDocument();
    await press('Stop labs');
    expect(api.stopClassLabs).toHaveBeenLastCalledWith(false, null);
  });

  it('puts a hand down once they have been helped', async () => {
    await open();
    await press('ben has been helped');
    expect(api.markHelped).toHaveBeenCalledWith('ben', null);
  });
});
