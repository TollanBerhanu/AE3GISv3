import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import * as api from '@/api/client';
import type { ExerciseProgress, ProgressGoal, ProgressTry } from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { forgetAnswers } from '../answers';
import { ProgressSheet } from '../ProgressSheet';
import { resultsCsv } from '../results';
import { SubmissionBanner } from '../SubmissionBanner';

const S = () => useAppStore.getState();
const at = (time: string) => new Date(`2026-12-26T${time}:00`).toISOString(); // here, as the file has it
const g = (id: string, over: Partial<ProgressGoal> = {}): ProgressGoal => ({
  id, title: id === 'g1' ? 'Serve the page' : 'Why?', kind: id === 'g1' ? 'check' : 'written', met: false, met_at: null, met_by: null, held: null, outcome: null, problem: null,
  tries: 0, hint_at: null, answer: null, answered_at: null, comment: null, to_read: false, took_s: null, ...over,
});
const aTry = (number: number, goals: ProgressGoal[], over: Partial<ProgressTry> = {}): ProgressTry => ({
  number, started_at: at('10:00'), submitted_at: at('10:12'), over_by_s: 0, time_s: 750, met: goals.filter((x) => x.met).length, total: goals.length, goals, lab: null, ...over,
});
const progress = (id = 'e1'): ExerciseProgress => ({
  id, title: id === 'e1' ? 'Share a page' : 'Second', time_limit_min: 10,
  goals: [{ id: 'g1', title: 'Serve the page', kind: 'check' }, { id: 'g2', title: 'Why?', kind: 'written' }],
  students: id !== 'e1' ? [] : [
    {
      id: 'u1', username: 'dana',
      tries: [
        aTry(1, [g('g1', { tries: 3 }), g('g2', { answer: 'z'.repeat(400), to_read: true })], { over_by_s: 90 }),
        aTry(2, [g('g1'), g('g2', { answer: 'Second thoughts', comment: 'Warmer' })]),
        aTry(3, [g('g1', { met: true, met_by: 'check', tries: 1 }), g('g2', { met: true, met_by: 'instructor', answer: 'No encryption' })]),
      ],
    },
    { id: 'u2', username: 'eli', tries: [aTry(1, [g('g1'), g('g2')], { submitted_at: null })] },
    { id: 'u3', username: 'farah', tries: [] },
  ],
});

const sheet = (ui: React.ReactNode) => render(<MemoryRouter><TooltipProvider>{ui}</TooltipProvider></MemoryRouter>);
const tried = (name: string) => screen.getByRole('combobox', { name: `Which of ${name}’s tries` });
const open = (name: string) => fireEvent.click(screen.getByRole('button', { name: `${name}’s work` }));

beforeEach(() => { vi.spyOn(api, 'getExerciseProgress').mockImplementation(async (id) => progress(id)); });
afterEach(() => { forgetAnswers(); S().clearBackend(); vi.restoreAllMocks(); });

describe('the class’s results', () => {
  it('say which try they show, and show the latest when asked', async () => {
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} onClose={vi.fn()} />);
    expect(await screen.findByText('The table shows everyone’s first try.')).toBeInTheDocument();
    const row = () => screen.getByRole('button', { name: 'dana’s work' }).closest('tr')!;
    expect(within(row()).getByText('3 tries')).toHaveAttribute('title', expect.stringContaining('Open their row to read any of their tries'));
    expect(within(row()).getByText(/^0 of 2/)).toHaveTextContent('0 of 2 · now 2');
    const metIt = () => within(screen.getByRole('rowheader', { name: 'Met it' }).closest('tr')!).getAllByRole('cell').slice(0, 2).map((c) => c.textContent);
    expect(metIt()).toEqual(['0', '0']);
    fireEvent.click(screen.getByRole('button', { name: 'Latest try' }));
    expect(within(row()).getByText('2 of 2')).not.toHaveTextContent('now');
    expect(metIt()).toEqual(['1', '1']);
    open('dana');
    expect(tried('dana')).toHaveTextContent('Try 3 · 2 of 2 met');
  });

  it('open someone on the try that has an answer to read, and leave it there', async () => {
    const waiting = { ...progress(), students: [
      { id: 'u1', username: 'dana', tries: [aTry(1, [g('g1'), g('g2')]), aTry(2, [g('g1'), g('g2', { answer: 'It looks it up', to_read: true })]), aTry(3, [g('g1'), g('g2')])] },
    ] };
    vi.mocked(api.getExerciseProgress).mockResolvedValue(waiting);
    const first = sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} onClose={vi.fn()} />);
    await screen.findByText('The table shows everyone’s first try.');
    open('dana');
    expect(tried('dana')).toHaveTextContent('Try 2 · 0 of 2 met · 1 to read');
    expect(screen.getByText('It looks it up')).toBeInTheDocument();
    first.unmount();
    // Opened for this student: the same, and their pick is kept.
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" onClose={vi.fn()} />);
    expect(await screen.findByText('It looks it up')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'First try' }));
    expect(tried('dana')).toHaveTextContent('Try 1');
  });

  it('keep a comment that isn’t saved yet when looking at another try or student', async () => {
    const review = vi.spyOn(api, 'reviewGoal').mockResolvedValue(undefined);
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" onClose={vi.fn()} />);
    const box = () => screen.getByRole('textbox', { name: 'Comment on goal 2' });
    fireEvent.change(await screen.findByRole('textbox', { name: 'Comment on goal 2' }), { target: { value: 'Say who can' } });
    fireEvent.click(screen.getByRole('button', { name: 'Latest try' }));
    expect(box()).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: 'First try' }));
    expect(box()).toHaveValue('Say who can');
    open('dana');
    open('dana');
    expect(box()).toHaveValue('Say who can');
    fireEvent.click(screen.getByRole('button', { name: 'Not yet' }));
    expect(review).toHaveBeenCalledWith('e1', 'u1', 'g2', { number: 1, met: false, comment: 'Say who can' });
    await waitFor(() => expect(api.getExerciseProgress).toHaveBeenCalledTimes(2));
    open('dana');
    open('dana');
    expect(box()).toHaveValue(''); // saved: what the server says counts again
  });

  it('say that a comment isn’t saved yet, and keep it over a reload', async () => {
    const review = vi.spyOn(api, 'reviewGoal').mockResolvedValue(undefined);
    const at2 = <ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" number={2} onClose={vi.fn()} />;
    const first = sheet(at2);
    const box = await screen.findByRole('textbox', { name: 'Comment on goal 2' });
    expect(screen.queryByText('Comment not saved yet')).toBeNull();
    fireEvent.change(box, { target: { value: 'Warmer still' } });
    expect(screen.getByText('Comment not saved yet')).toBeInTheDocument();
    first.unmount();
    vi.resetModules(); // as a new page would
    expect((await import('../answers')).unsavedComments.get('e1/u1/2/g2')).toBe('Warmer still');
    sheet(at2);
    expect(await screen.findByRole('textbox', { name: 'Comment on goal 2' })).toHaveValue('Warmer still');
    // They said "not yet" before: the word alone can be changed.
    expect(screen.queryByRole('button', { name: 'Not yet' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Save comment' }));
    expect(review).toHaveBeenCalledWith('e1', 'u1', 'g2', { number: 2, comment: 'Warmer still' });
  });

  it('let a lab goal be given with a word on why', async () => {
    const review = vi.spyOn(api, 'reviewGoal').mockResolvedValue(undefined);
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" onClose={vi.fn()} />);
    expect(await screen.findByText('checked 3 times')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Comment' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Comment on goal 1' }), { target: { value: 'It worked in your lab' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark met' }));
    expect(review).toHaveBeenCalledWith('e1', 'u1', 'g1', { number: 1, met: true, comment: 'It worked in your lab' });
  });

  it('let what the check took be taken back once it is handed in', async () => {
    const review = vi.spyOn(api, 'reviewGoal').mockResolvedValue(undefined);
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" number={3} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Mark not met' }));
    expect(review).toHaveBeenCalledWith('e1', 'u1', 'g1', { number: 3, met: false });
  });

  it('break an answer without spaces instead of pushing the table wide', async () => {
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} student="u1" onClose={vi.fn()} />);
    expect(await screen.findByText('z'.repeat(400))).toHaveClass('wrap-anywhere');
  });

  it('go through a lesson’s exercises', async () => {
    sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page', to_read: 2 }, { id: 'e2', title: 'Second' }]} start="e2" onClose={vi.fn()} />);
    expect(await screen.findByText('No students yet')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Exercise' })).toHaveTextContent('Second');
  });
});

it('a spreadsheet gets every kept try, a column per goal, and nothing it would run', () => {
  const data = progress();
  data.goals[0].title = '=HYPERLINK("x"), on {{port}}';
  data.students[0].tries[2].goals[1].comment = 'Well put';
  const lines = resultsCsv(data).replace('\uFEFF', '').trimEnd().split('\r\n');
  expect(lines).toEqual([
    'Student,Try,Started,Submitted,Minutes,Minutes over the limit,Goals met,Of,"1. =HYPERLINK(""x""), on (port)",2. Why?,Comments',
    'dana,1,2026-12-26 10:00,2026-12-26 10:12,12.5,1.5,0,2,not met,to read,',
    'dana,2,2026-12-26 10:00,2026-12-26 10:12,12.5,0,0,2,not tried,not met,2. Warmer',
    'dana,3,2026-12-26 10:00,2026-12-26 10:12,12.5,0,2,2,met,met,2. Well put',
    'eli,1,2026-12-26 10:00,still working,,0,0,2,not tried,not tried,',
    'farah,not started,,,,,0,2,,,',
  ]);
  // Submitted without a lab: nobody could look, which is not idleness.
  Object.assign(data.students[0].tries[2].goals[0], { met: false, tries: 0, outcome: 'error' });
  expect(resultsCsv(data)).toContain(',2,2,not checked,met,');
  data.students[2].username = '=cmd';
  expect(resultsCsv(data)).toContain("\r\n'=cmd,not started");
});

it('shows what is a student’s own, in their work and in the file', async () => {
  const data = progress();
  data.students[0].tries[2].values = { port: '8123', flag: 'k7mzq2xw' };
  const lines = resultsCsv(data).split('\r\n');
  expect(lines[0]).toMatch(/,2\. Why\?,port,flag,Comments$/);
  expect([lines[2], lines[3]].map((l) => l.split(',').slice(-3, -1))).toEqual([['', ''], ['8123', 'k7mzq2xw']]);
  vi.mocked(api.getExerciseProgress).mockResolvedValue(data);
  sheet(<ProgressSheet exercises={[{ id: 'e1', title: 'Share a page' }]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'dana’s work' }));
  fireEvent.click(tried('dana'));
  fireEvent.click(await screen.findByRole('option', { name: /Try 3/ }));
  expect(screen.getByLabelText('What is dana’s own')).toHaveTextContent('port8123flagk7mzq2xw');
});

describe('an opened lab', () => {
  const of = { topology_id: 'l1', exercise_id: 'e1', title: 'Share a page', user_id: 'u1', username: 'dana', number: 3 };

  it('says whose it is and what isn’t running, and leads back to their results', async () => {
    useAppStore.setState({ backendId: 't9', submission: of, deployStatus: 'deployed', savedState: null });
    sheet(<SubmissionBanner />);
    expect(screen.getByText(/^dana’s lab as submitted \(try 3\)\. Programs they had started.*aren’t running/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back to results' }));
    await screen.findByRole('button', { name: 'dana’s work' });
    expect(tried('dana')).toHaveTextContent('Try 3'); // their work is open, on the try it was
  });

  it('says how to get it back once it was destroyed without saving, and takes it from there', async () => {
    useAppStore.setState({ backendId: 't9', submission: of, deployStatus: 'idle', savedState: null });
    const data = progress();
    data.students[0].tries[2].lab = { status: 'saved', saved_at: at('10:12'), error: null };
    vi.mocked(api.getExerciseProgress).mockResolvedValue(data);
    const saved = { created_at: at('10:12'), nodes: 6 };
    vi.spyOn(api, 'openSubmittedLab').mockResolvedValue({ id: 't9', saved } as never);
    sheet(<SubmissionBanner />);
    expect(screen.getByText(/destroyed here without saving/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back to results' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Open lab' }));
    await waitFor(() => expect(S().savedState).toEqual(saved));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText(/lab as submitted/)).toBeInTheDocument();
  });

  it('is nobody’s on an ordinary topology', () => {
    sheet(<SubmissionBanner />);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
