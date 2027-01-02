import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router';
import { act, fireEvent, render, screen } from '@testing-library/react';
import * as api from '@/api/client';
import type { ExerciseView, GoalView } from '@/api/client';
import { setPulseSocket } from '@/features/pulse/pulse';
import { useAppStore } from '@/store';
import { TooltipProvider, toast } from '@/ui';
import { loadExercises, startExercise, submitExercise } from '../actions';
import { forgetAnswers } from '../answers';
import { ExercisesSection } from '../ExercisesSection';
import { useExercises } from '../useExercises';

const S = () => useAppStore.getState();
const WHY: GoalView = {
  id: 'g1', title: 'Why?', kind: 'written', has_hint: false, hint: null, explanation: null, met: false, met_at: null, hold: false, lost: false,
  outcome: null, problem: null, answer: null, choices: [], pick_many: false, comment: null, reviewed: false, new: false,
};
const answered = (answer: string | null, over: Partial<ExerciseView> = {}): ExerciseView => ({
  id: 'e1', version: 1, title: 'Explain', instructions: '', time_limit_min: null, tutor_allowed: false, results_at_submit: false, needs_lab: false, has_setup: false,
  needs_setup_again: false, goals: [{ ...WHY, answer }], current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 0 },
  busy: null, problem: null, now: '2026-12-26T10:12:31Z', ...over,
});
const AWAY = new api.ApiError(0, 'x', 'unreachable');

/** What the server has, and the page with the exercise open. */
let kept: string | null;
const send = () => vi.mocked(api.answerGoal);
const box = () => screen.getByRole('textbox', { name: 'Answer: Why?' });
const type = (value: string) => fireEvent.change(box(), { target: { value } });
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const Page = () => { useExercises(); return <ExercisesSection onSave={vi.fn()} />; };
const open = async () => {
  const page = render(<MemoryRouter><TooltipProvider><Page /></TooltipProvider></MemoryRouter>);
  await pass(0);
  act(() => S().setActiveExercise('e1'));
  return page;
};

beforeEach(() => {
  vi.useFakeTimers();
  setPulseSocket(() => ({ close: vi.fn() }) as unknown as WebSocket);
  kept = null;
  S().resetExerciseSession();
  useAppStore.setState({ backendId: 't1', deployStatus: 'idle', authRequired: false, user: null, owner: null, sourceId: null, exercisesOpen: true });
  vi.spyOn(api, 'listExercises').mockImplementation(async () => [answered(kept)]);
  vi.spyOn(api, 'answerGoal').mockImplementation(async (_t, _e, _g, text) => { kept = text.trim() || null; return answered(kept); });
});
afterEach(() => { forgetAnswers(); setPulseSocket(null); vi.useRealTimers(); vi.restoreAllMocks(); });

it('saves when they pause, without touching what they type', async () => {
  await open();
  type('Because');
  await pass(500);
  type('Because of ');
  await pass(900);
  expect(send()).not.toHaveBeenCalled();
  await pass(200);
  expect(kept).toBe('Because of');
  expect(box()).toHaveValue('Because of ');
  expect(screen.getByText('Saved')).toBeInTheDocument();
  fireEvent.blur(box());
  await pass(0);
  expect(send()).toHaveBeenCalledTimes(1);
});

it('saves on a reload, even in the middle of a word', async () => {
  await open();
  type('Beca');
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(send()).toHaveBeenCalledWith('t1', 'e1', 'g1', 'Beca', true);
});

it('saves when the exercise closes', async () => {
  const page = await open();
  type('Because');
  page.unmount();
  await pass(0);
  expect(kept).toBe('Because');
});

it('says when it can’t be saved, tries again quietly, and keeps the text', async () => {
  const shout = vi.spyOn(toast, 'error');
  await open();
  send().mockRejectedValueOnce(AWAY).mockRejectedValueOnce(AWAY);
  type('Because');
  fireEvent.blur(box());
  await pass(0);
  expect(screen.getByText(/can’t reach the server/)).toBeInTheDocument();
  const leave = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(leave);
  expect(leave.defaultPrevented).toBe(true); // the browser asks first
  await pass(3000);
  expect([kept, (box() as HTMLTextAreaElement).value]).toEqual([null, 'Because']);
  // Back online: at once, not at the next try.
  act(() => { window.dispatchEvent(new Event('online')); });
  await pass(0);
  expect(kept).toBe('Because');
  expect(screen.getByText('Saved')).toBeInTheDocument();
  expect(shout).not.toHaveBeenCalled();
});

it('a refused answer is said out loud, and the exercise looked at again', async () => {
  const shout = vi.spyOn(toast, 'error');
  await open();
  send().mockRejectedValueOnce(new api.ApiError(409, 'This try was submitted', 'try_over'));
  vi.mocked(api.listExercises).mockResolvedValue([answered('Old', { current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: '2026-12-26T10:10:00Z', over_by_s: 0, paused_s: 0 } })]);
  type('Because');
  fireEvent.blur(box());
  await pass(0);
  expect(shout).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ description: 'This try was submitted' }));
  expect(screen.getByText(/submitted/)).toBeInTheDocument();
});

it('shows what was written in another tab, unless this one holds something newer', async () => {
  await open();
  kept = 'From the other tab';
  act(() => { window.dispatchEvent(new Event('focus')); });
  await pass(0);
  expect(box()).toHaveValue('From the other tab');
  type('From this one');
  act(() => { window.dispatchEvent(new Event('focus')); });
  await pass(0);
  expect(box()).toHaveValue('From this one');
});

it('a list read before an answer was saved doesn’t take it back', async () => {
  await open();
  let arrive: (found: ExerciseView[]) => void = () => {};
  vi.mocked(api.listExercises).mockImplementationOnce(() => new Promise((done) => { arrive = done; }));
  const loading = loadExercises('t1');
  type('Because');
  fireEvent.blur(box());
  await pass(0);
  arrive([answered(null)]);
  await act(async () => { await loading; });
  expect(box()).toHaveValue('Because');
});

it('submits only once everything written is saved', async () => {
  await open();
  const submit = vi.spyOn(api, 'submitExercise').mockImplementation(async () => answered(kept));
  type('Because');
  await act(async () => { await submitExercise('e1', false); });
  expect([kept, submit.mock.calls.length]).toEqual(['Because', 1]);
  send().mockRejectedValue(AWAY);
  type('Because of the firewall');
  let result: boolean | null = true;
  await act(async () => { result = await submitExercise('e1', false); });
  expect([result, submit.mock.calls.length]).toEqual([null, 1]);
});

it('a new try starts with an empty box', async () => {
  await open();
  const over = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: '2026-12-26T10:10:00Z', over_by_s: 0, paused_s: 0 };
  type('Because');
  await pass(1000); // saved, and they never left the box
  act(() => S().setExercises('t1', [answered('Because', { current_try: over })]));
  vi.spyOn(api, 'startExercise').mockImplementation(async () => { kept = null; return answered(null, { current_try: { ...over, number: 2, submitted_at: null } }); });
  await act(async () => { await startExercise('e1'); });
  expect(box()).toHaveValue('');
});
