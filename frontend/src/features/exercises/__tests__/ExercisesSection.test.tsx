import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import * as api from '@/api/client';
import type { ExerciseDetail, ExerciseView, GoalView } from '@/api/client';
import { applyCatalog } from '@/catalog/catalog';
import { useAgentStore } from '@/features/agent/agentStore';
import { setPulseSocket } from '@/features/pulse/pulse';
import { useClassNow } from '@/features/class/now/listen';
import { useAppStore } from '@/store';
import { CATALOG } from '@/test/catalogFixture';
import { TooltipProvider, toast } from '@/ui';
import { checkWork, importExercises, loadExercises, openExercisesPanel } from '../actions';
import { forgetAnswers } from '../answers';
import { ExercisesSection } from '../ExercisesSection';
import { newExercise, toFile, withWay } from '../model';

const S = () => useAppStore.getState();
const INSTRUCTOR = { id: 'u1', username: 'teach', role: 'instructor' as const };
const STUDENT = { id: 'u2', username: 'ana', role: 'student' as const };

const goal = (over: Partial<GoalView> = {}): GoalView => ({
  id: 'g1', title: 'Block the PLC', kind: 'check', has_hint: false, hint: null, explanation: null, met: false, met_at: null, hold: false, lost: false,
  outcome: null, problem: null, answer: null, choices: [], pick_many: false, comment: null, reviewed: false, new: false, ...over,
});
const NOW = '2026-12-26T10:12:31Z';
const TRY = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 0 };
const view = (over: Partial<ExerciseView> = {}): ExerciseView => ({
  id: 'e1', version: 1, title: 'Segment it', instructions: 'Keep the **laptop** out.', time_limit_min: null, tutor_allowed: false, results_at_submit: false, needs_lab: true,
  has_setup: false, needs_setup_again: false, goals: [goal()], current_try: null, busy: null, problem: null, now: NOW, ...over,
});

function show(exercises: ExerciseView[], open: string | null = null) {
  vi.spyOn(api, 'listExercises').mockResolvedValue(exercises);
  act(() => { S().setExercises('t1', exercises); S().setActiveExercise(open); });
  return render(<MemoryRouter><TooltipProvider><ExercisesSection onSave={vi.fn()} /><Where /></TooltipProvider></MemoryRouter>);
}
const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
const as = (user: typeof INSTRUCTOR | typeof STUDENT, over: object = {}) => useAppStore.setState({
  authRequired: true, user: user as never, owner: user as never, sourceId: user.role === 'student' ? 'src' : null, ...over,
});

// The panel turns the live lab view on; no backend to connect to here.
const socket = vi.fn<(url: string) => WebSocket>(() => ({ close: vi.fn() }) as unknown as WebSocket);

beforeEach(() => {
  socket.mockClear();
  setPulseSocket(socket);
  applyCatalog(CATALOG);
  S().newTopology('Test');
  S().resetExerciseSession();
  forgetAnswers();
  useAppStore.setState({ catalog: CATALOG, catalogStatus: 'ready', backendId: 't1', deployStatus: 'deployed', authRequired: false, user: null, owner: null, sourceId: null });
});
afterEach(() => { setPulseSocket(null); vi.restoreAllMocks(); });

it('shows the lab live on the canvas while the panel is open, as a tutorial does', () => {
  const { unmount } = show([view()]);
  expect(socket).toHaveBeenCalledOnce();
  expect(socket.mock.calls[0][0]).toContain('/topologies/ws/t1/pulse');
  expect(S().pulseState).toBe('connecting');
  unmount();
  expect(S().pulseState).toBe('off');
});

describe('a student', () => {
  beforeEach(() => as(STUDENT));

  it('is told when what they are in the middle of was changed or removed, and only then', async () => {
    const said = vi.spyOn(toast, 'info').mockReturnValue('x');
    const mine = view({ current_try: TRY });
    show([mine, view({ id: 'e2', title: 'Not begun' })]);
    await act(async () => { await loadExercises('t1'); });
    expect(said).not.toHaveBeenCalled();
    vi.mocked(api.listExercises).mockResolvedValue([{ ...mine, version: 2 }, view({ id: 'e2', title: 'Not begun', version: 2 })]);
    await act(async () => { await loadExercises('t1'); });
    expect(said).toHaveBeenCalledExactlyOnceWith('Your instructor changed “Segment it”', expect.anything());
    vi.mocked(api.listExercises).mockResolvedValue([]);
    await act(async () => { await loadExercises('t1'); });
    expect(said).toHaveBeenLastCalledWith('Your instructor removed “Segment it”', expect.anything());
    expect(said).toHaveBeenCalledTimes(2);
  });

  it('is told too when the change arrives with an answer of theirs', async () => {
    const said = vi.spyOn(toast, 'info').mockReturnValue('x');
    const mine = view({ current_try: TRY });
    show([mine]);
    vi.spyOn(api, 'checkExercise').mockResolvedValue({ ...mine, version: 2 });
    await act(async () => { await checkWork('e1'); });
    vi.mocked(api.listExercises).mockResolvedValue([{ ...mine, version: 2 }]);
    await act(async () => { await loadExercises('t1'); });
    expect(said).toHaveBeenCalledExactlyOnceWith('Your instructor changed “Segment it”', expect.anything());
  });

  it('finds the exercises, reads the goals before starting, and starts the clock', async () => {
    show([view({ time_limit_min: 30, goals: [goal(), goal({ id: 'g2', title: 'Which port?', kind: 'answer' })] })]);
    expect(screen.queryByRole('button', { name: 'New exercise' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Segment it/ }));
    expect(screen.getByText('Block the PLC')).toBeInTheDocument();
    // Nothing to answer before the clock runs, and nothing to edit at all.
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Edit/ })).not.toBeInTheDocument();
    const start = vi.spyOn(api, 'startExercise').mockResolvedValue(view({ current_try: TRY }));
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    expect(start).toHaveBeenCalledWith('t1', 'e1');
    expect(await screen.findByRole('timer')).toHaveTextContent(/12:3[01]/);
  });

  it('gets back to the exercise in progress when opening the section', () => {
    act(() => { S().setExercises('t1', [view({ id: 'e0' }), view({ current_try: TRY })]); S().setExercisesOpen(false); });
    act(() => openExercisesPanel());
    expect([S().exercisesOpen, S().activeExerciseId]).toEqual([true, 'e1']);
    // Already open: whatever is being read stays.
    act(() => { S().setActiveExercise('e0'); openExercisesPanel(); });
    expect(S().activeExerciseId).toBe('e0');
  });

  it('has the tutor at hand while working, where the exercise allows it', () => {
    useAgentStore.setState({ status: { mode: 'tutor' } as never });
    try {
      const { unmount } = show([view({ current_try: TRY, tutor_allowed: true })], 'e1');
      fireEvent.click(screen.getByRole('button', { name: 'Ask the tutor' }));
      expect(S().agentOpen).toBe(true);
      expect(screen.queryByRole('button', { name: 'Ask the tutor' })).not.toBeInTheDocument();
      unmount();
      act(() => S().setAgentOpen(false));
      show([view({ current_try: TRY })], 'e1'); // this one leaves the tutor out
      expect(screen.queryByRole('button', { name: 'Ask the tutor' })).not.toBeInTheDocument();
    } finally { useAgentStore.setState({ status: null }); S().setAgentOpen(false); }
  });

  it('reads what their instructor said, and the tries before this one', async () => {
    const done = { ...TRY, number: 2, submitted_at: NOW };
    const earlier = { number: 1, started_at: TRY.started_at, submitted_at: NOW, met: 1, total: 2, goals: [
      { id: 'g1', title: 'Block the PLC', kind: 'check' as const, met: true, answer: null, comment: null, new: false },
      { id: 'g2', title: 'Why?', kind: 'written' as const, met: false, answer: 'To be safe', comment: 'Safe from **whom**?', new: false },
    ] };
    const goals = [
      goal({ id: 'g2', title: 'Why?', kind: 'written', answer: 'The laptop is not trusted', met: true, comment: 'Exactly', reviewed: true, new: true }),
      goal({ id: 'g3', title: 'And then?', kind: 'written', answer: 'Hm', reviewed: true }),
      goal({ id: 'g4', title: 'Who else?', kind: 'written', answer: 'Nobody' }),
    ];
    show([view({ current_try: done, goals, earlier: [earlier] })], 'e1');
    const card = (title: string) => within(screen.getByText(title).closest('li')!);
    expect(card('Why?').getByText('From your instructor')).toBeInTheDocument();
    expect(card('Why?').getByText('New')).toBeInTheDocument();
    expect(card('And then?').getByText('They read this. It isn’t there yet.')).toBeInTheDocument();
    expect(card('Who else?').getByText('Your instructor reads this one.')).toBeInTheDocument();
    // Read, the next look at the server has it old: here it stays marked while it is open.
    act(() => S().putExercise('t1', view({ current_try: done, goals: goals.map((g) => ({ ...g, new: false })), earlier: [earlier] })));
    expect(card('Why?').getByText('New')).toBeInTheDocument();

    expect(screen.queryByText('To be safe')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Try 1 · 1 of 2 goals met/ }));
    expect(screen.getByText('To be safe')).toBeInTheDocument();
    expect(screen.getByText('whom')).toBeInTheDocument();
  });

  it('hears before submitting which questions are empty and which are wrong', () => {
    const goals = [goal({ id: 'g1', kind: 'answer', answer: '23', outcome: 'unmet' }), goal({ id: 'g2', kind: 'answer', title: 'Which host?' }), goal({ id: 'g3', kind: 'answer', title: 'When?' })];
    show([view({ current_try: TRY, needs_lab: false, goals })], 'e1');
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByText('1 answer isn’t right yet.')).toBeInTheDocument();
    expect(dialog.getByText('2 questions aren’t answered.')).toBeInTheDocument();
  });

  it('needs a deployed lab only when a goal is checked there', () => {
    act(() => { useAppStore.setState({ deployStatus: 'idle' }); });
    const { unmount } = show([view()], 'e1');
    expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled();
    unmount();
    show([view({ needs_lab: false, goals: [goal({ kind: 'written' })] })], 'e1');
    expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled();
  });

  it('checks the work and says what is not met, and what could not be checked', async () => {
    show([view({ current_try: TRY, goals: [goal(), goal({ id: 'g2', title: 'Ping the HMI' }), goal({ id: 'g3', title: 'Log it' })] })], 'e1');
    vi.spyOn(api, 'checkExercise').mockResolvedValue(view({
      current_try: TRY,
      goals: [
        goal({ met: true, explanation: 'Because of the firewall.' }),
        goal({ id: 'g2', title: 'Ping the HMI', outcome: 'unmet' }),
        goal({ id: 'g3', title: 'Log it', outcome: 'error', problem: 'a device it needs isn’t running' }),
      ],
    }));
    fireEvent.click(screen.getByRole('button', { name: /Check my work/ }));
    expect(await screen.findByText('1 of 3 goals met')).toBeInTheDocument();
    expect(screen.getByText('Because of the firewall.')).toBeInTheDocument();
    expect(screen.getByText(/^Not met yet/)).toBeInTheDocument();
    expect(screen.getByText(/Couldn’t check this: a device it needs/)).toBeInTheDocument();
  });

  it('answers, and is told a wrong one until it is changed', async () => {
    show([view({ current_try: TRY, goals: [goal({ kind: 'answer', title: 'Which port?' })] })], 'e1');
    const send = vi.spyOn(api, 'answerGoal').mockResolvedValue(view({ current_try: TRY, goals: [goal({ kind: 'answer', title: 'Which port?', answer: '80', outcome: 'unmet' })] }));
    const box = screen.getByRole('textbox', { name: 'Answer: Which port?' });
    fireEvent.change(box, { target: { value: '80' } });
    fireEvent.click(screen.getByRole('button', { name: 'Answer' }));
    expect(send).toHaveBeenCalledWith('t1', 'e1', 'g1', '80');
    expect(await screen.findByText(/Not quite/)).toBeInTheDocument();
    fireEvent.change(box, { target: { value: '502' } });
    expect(screen.queryByText(/Not quite/)).not.toBeInTheDocument();
  });

  it('sees each goal’s number and what to do about it, never something that looks clickable', () => {
    show([view({ current_try: TRY, goals: [goal(), goal({ id: 'g2', title: 'Which port?', kind: 'answer' }), goal({ id: 'g3', title: 'Log it', met: true })] })], 'e1');
    const [lab, question, met] = screen.getAllByRole('listitem');
    expect(within(lab).getByText('1.')).toBeInTheDocument();
    expect(within(lab).getByText('Do this in the lab, then press Check my work.')).toBeInTheDocument();
    expect(within(question).getByText('2.')).toBeInTheDocument();
    expect(within(met).getByLabelText('Met')).toBeInTheDocument();
    expect(within(met).queryByText('3.')).not.toBeInTheDocument();
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    expect(screen.getByText('Work on these in any order.')).toBeInTheDocument();
  });

  it('picks one choice, or all that apply', async () => {
    const one = goal({ kind: 'choice', title: 'Which is encrypted?', choices: ['Telnet', 'SSH'] });
    const many = goal({ id: 'g2', kind: 'choice', title: 'Which are routers?', choices: ['r1', 'ws', 'r2'], pick_many: true });
    show([view({ current_try: TRY, needs_lab: false, goals: [one, many] })], 'e1');
    const send = vi.spyOn(api, 'answerGoal').mockResolvedValue(view({ current_try: TRY, goals: [{ ...one, answer: 'Telnet', outcome: 'unmet' }, many] }));
    const [first, second] = screen.getAllByRole('listitem').filter((li) => within(li).queryByRole('group'));
    expect(within(first).getByRole('button', { name: 'Answer' })).toBeDisabled();
    fireEvent.click(within(first).getByRole('radio', { name: 'Telnet' }));
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(within(first).getByRole('button', { name: 'Answer' }));
    expect(send).toHaveBeenLastCalledWith('t1', 'e1', 'g1', 'Telnet');
    expect(await within(first).findByText(/Not quite/)).toBeInTheDocument();
    fireEvent.click(within(first).getByRole('radio', { name: 'SSH' }));
    expect(within(first).getByRole('radio', { name: 'Telnet' })).not.toBeChecked();
    expect(within(first).queryByText(/Not quite/)).not.toBeInTheDocument();

    expect(within(second).getByText('Pick all that apply')).toBeInTheDocument();
    fireEvent.click(within(second).getByRole('checkbox', { name: 'r2' }));
    fireEvent.click(within(second).getByRole('checkbox', { name: 'r1' }));
    fireEvent.click(within(second).getByRole('button', { name: 'Answer' }));
    // In the question's order, however they were ticked.
    expect(send).toHaveBeenLastCalledWith('t1', 'e1', 'g2', 'r1\nr2');
  });

  it('is told nothing before Submit when results come after it, and can change every answer', async () => {
    const pick = goal({ kind: 'choice', title: 'Which is encrypted?', choices: ['Telnet', 'SSH'] });
    const port = goal({ id: 'g2', kind: 'answer', title: 'Which port?' });
    const lab = goal({ id: 'g3' });
    const sealed = (goals: GoalView[], over: Partial<ExerciseView> = {}) => view({ results_at_submit: true, current_try: TRY, goals, ...over });
    show([sealed([pick, port, lab])], 'e1');
    expect(screen.getByText('0 of 2 questions answered')).toBeInTheDocument();
    expect(screen.getByText(/You see your results after you submit/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Check my work/ })).not.toBeInTheDocument();
    expect(screen.getByText('Do this in the lab. It’s checked when you submit.')).toBeInTheDocument();
    // Answers save by themselves, and stay open to change.
    const send = vi.spyOn(api, 'answerGoal').mockResolvedValue(sealed([{ ...pick, answer: 'Telnet' }, port, lab]));
    fireEvent.click(screen.getByRole('radio', { name: 'Telnet' }));
    expect(send).toHaveBeenLastCalledWith('t1', 'e1', 'g1', 'Telnet', false);
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(screen.getByText('1 of 2 questions answered')).toBeInTheDocument();
    expect(screen.queryByText(/Not quite|Not right|goals met/)).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'SSH' })).toBeEnabled();
    const box = screen.getByRole('textbox', { name: 'Answer: Which port?' });
    fireEvent.change(box, { target: { value: '22' } });
    fireEvent.blur(box);
    expect(send).toHaveBeenLastCalledWith('t1', 'e1', 'g2', '22', false);

    const submit = vi.spyOn(api, 'submitExercise').mockResolvedValue(sealed(
      [{ ...pick, answer: 'Telnet', outcome: 'unmet' }, { ...port, answer: '22', met: true }, { ...lab, met: true }],
      { current_try: { ...TRY, submitted_at: NOW } },
    ));
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('shows your results');
    expect(dialog).toHaveTextContent('1 question isn’t answered.');
    fireEvent.click(within(dialog).getByRole('button', { name: /Submit/ }));
    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(await screen.findByText(/2 of 3 goals met/)).toBeInTheDocument();
    expect(screen.getByText('Not right')).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'Choices' })).getByText('Telnet')).toHaveTextContent('(your answer)');
  });

  it('keeps the last of several quick picks, however long the first takes to save', async () => {
    const many = goal({ kind: 'choice', title: 'Which are routers?', choices: ['r1', 'ws', 'r2'], pick_many: true });
    const sealed = (g: GoalView) => view({ results_at_submit: true, needs_lab: false, current_try: TRY, goals: [g] });
    show([sealed(many)], 'e1');
    let saved = () => {};
    const send = vi.spyOn(api, 'answerGoal')
      .mockImplementationOnce((_t, _e, _g, answer) => new Promise((done) => { saved = () => done(sealed({ ...many, answer })); }))
      .mockImplementation(async (_t, _e, _g, answer) => sealed({ ...many, answer }));
    for (const name of ['r1', 'ws', 'r2']) fireEvent.click(screen.getByRole('checkbox', { name }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'ws' }));
    expect(send).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Saving…')).toBeInTheDocument();
    await act(async () => saved());
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(send.mock.calls.map((c) => c[3])).toEqual(['r1', 'r1\nr2']);
  });

  it('saves a written answer when they leave the box', async () => {
    show([view({ current_try: TRY, needs_lab: false, goals: [goal({ kind: 'written', title: 'Why?' })] })], 'e1');
    const send = vi.spyOn(api, 'answerGoal').mockResolvedValue(view({ current_try: TRY, goals: [goal({ kind: 'written', title: 'Why?', answer: 'Because' })] }));
    const box = screen.getByRole('textbox', { name: 'Answer: Why?' });
    fireEvent.change(box, { target: { value: 'Because' } });
    expect(screen.getByText('Not saved yet')).toBeInTheDocument();
    fireEvent.blur(box);
    expect(send).toHaveBeenCalledWith('t1', 'e1', 'g1', 'Because', false);
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    fireEvent.blur(box);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('opens a hint only when asked', async () => {
    show([view({ current_try: TRY, goals: [goal({ has_hint: true })] })], 'e1');
    vi.spyOn(api, 'openGoalHint').mockResolvedValue(view({ current_try: TRY, goals: [goal({ has_hint: true, hint: 'Look at the firewall' })] }));
    fireEvent.click(screen.getByRole('button', { name: /^Show a hint/ }));
    expect(await screen.findByText('Look at the firewall')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Hide the hint' }));
    expect(screen.queryByText('Look at the firewall')).not.toBeInTheDocument();
  });

  it('submits, sees the explanations and can start over', async () => {
    show([view({ current_try: TRY, goals: [goal({ met: true })] })], 'e1');
    const submit = vi.spyOn(api, 'submitExercise').mockResolvedValue(view({ current_try: { ...TRY, submitted_at: NOW }, goals: [goal({ met: true, explanation: 'Why' })] }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Submit' }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith('t1', 'e1', false));
    expect(await screen.findByText(/submitted/)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByText('Why')).toBeInTheDocument();
    const again = vi.spyOn(api, 'startExercise').mockResolvedValue(view({ current_try: { ...TRY, number: 2 } }));
    fireEvent.click(screen.getByRole('button', { name: 'Start over' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Start over' }));
    expect(again).toHaveBeenCalled();
    expect(await screen.findByText(/try 2, for practice/)).toBeInTheDocument();
  });

  it('is told at Submit which goal broke, and can go back or submit anyway', async () => {
    const kept = goal({ title: 'The HMI reaches the PLC', hold: true, met: true });
    show([view({ current_try: TRY, goals: [kept, goal({ id: 'g2' })] })], 'e1');
    expect(screen.getByRole('img', { name: 'Checked again when you submit' })).toBeInTheDocument();
    const broken = { ...kept, met: false, lost: true };
    const submit = vi.spyOn(api, 'submitExercise').mockResolvedValue(view({ current_try: TRY, goals: [broken, goal({ id: 'g2', outcome: 'unmet' })] }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Submit' }));
    expect(await within(dialog).findByText(/“The HMI reaches the PLC” was met, but isn’t true any more/)).toBeInTheDocument();
    expect(within(dialog).getByText('1 goal isn’t met.')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Submit anyway' }));
    await waitFor(() => expect(submit).toHaveBeenLastCalledWith('t1', 'e1', true));
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep working' }));
    expect(screen.getByText(/isn’t true any more/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Check my work/ })).toBeEnabled();
  });

  it('knows before pressing Submit that a goal can’t be checked again', async () => {
    act(() => { useAppStore.setState({ deployStatus: 'idle' }); });
    show([view({ current_try: TRY, goals: [goal({ hold: true, met: true })] })], 'e1');
    const submit = vi.spyOn(api, 'submitExercise').mockResolvedValue(view({ current_try: { ...TRY, submitted_at: NOW } }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Your lab isn’t deployed, so a goal can’t be checked again. Your instructor will see that/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Submit anyway' }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith('t1', 'e1', true));
  });

  it('knows whether the instructor gets a copy of the lab', async () => {
    const ask = async (over: object) => {
      act(() => { useAppStore.setState({ deployStatus: 'deployed', savedState: null, ...over }); });
      const { unmount } = show([view({ current_try: TRY, goals: [goal({ met: true })] })], 'e1');
      fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
      const text = (await screen.findByRole('dialog')).textContent;
      unmount();
      return text;
    };
    expect(await ask({})).toContain('Your instructor gets a copy of your lab.');
    // Saved and destroyed: that is the lab they hand in.
    expect(await ask({ deployStatus: 'idle', savedState: { created_at: NOW, nodes: 3 } })).toContain('gets a copy');
    expect(await ask({ deployStatus: 'idle' })).toContain('so your instructor gets no copy of it');
    // Practising on one's own: nobody to hand it to.
    expect(await ask({ authRequired: false, user: null, owner: null })).not.toContain('instructor');
  });

  it('sees at once that the exercise they left needs its lab prepared again', async () => {
    const left = view({ id: 'e0', title: 'Left', current_try: TRY, has_setup: true });
    const next = view({ has_setup: true });
    show([left, next], 'e1');
    vi.spyOn(api, 'startExercise').mockResolvedValue({ ...next, current_try: TRY });
    vi.spyOn(api, 'listExercises').mockResolvedValue([{ ...left, needs_setup_again: true }, { ...next, current_try: TRY }]);
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    await waitFor(() => expect(S().exercises[0].needs_setup_again).toBe(true));
  });

  it('is told the lab has to be prepared again', () => {
    show([view({ current_try: TRY, needs_setup_again: true })], 'e1');
    expect(screen.getByText(/what this exercise puts in it is missing/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Prepare lab' })).toBeEnabled();
  });

  it('can look again at what has to hold, and nothing else, once the lab’s goals are met', () => {
    const met = goal({ met: true });
    const { unmount } = show([view({ current_try: TRY, goals: [met] })], 'e1');
    expect(screen.queryByRole('button', { name: /Check my work/ })).not.toBeInTheDocument();
    unmount();
    show([view({ current_try: TRY, goals: [{ ...met, hold: true }] })], 'e1');
    expect(screen.getByRole('button', { name: /Check my work/ })).toBeEnabled();
  });

  it('is told before the first Submit that it is the one that counts, and why nothing can be pressed', () => {
    const { unmount } = show([view({ current_try: TRY })], 'e1');
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Your instructor goes by this try, your first.');
    unmount();
    const again = show([view({ current_try: { ...TRY, number: 2 } })], 'e1');
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    expect(screen.getByRole('dialog')).not.toHaveTextContent('goes by this try');
    again.unmount();
    act(() => useAppStore.setState({ deployStatus: 'idle' }));
    const open = show([view({ current_try: TRY })], 'e1');
    expect(screen.getByText('Deploy the lab to check your work.')).toBeInTheDocument();
    open.unmount();
    show([view({ current_try: { ...TRY, submitted_at: NOW } })], 'e1');
    expect(screen.getByRole('button', { name: 'Start over' })).toBeDisabled();
    expect(screen.getByText('Deploy the lab first.')).toBeInTheDocument();
  });

  it('finds an answer that was never sent where it was, after a reload too, until it is sent', async () => {
    const port = goal({ id: 'g2', title: 'Which port?', kind: 'answer' });
    const { unmount } = show([view({ current_try: TRY, goals: [port] })], 'e1');
    fireEvent.change(screen.getByLabelText('Answer: Which port?'), { target: { value: '8885' } });
    unmount();
    show([view({ current_try: TRY, goals: [port] })], 'e1');
    expect(screen.getByLabelText('Answer: Which port?')).toHaveValue('8885');
    vi.spyOn(api, 'answerGoal').mockResolvedValue(view({ current_try: TRY, goals: [{ ...port, answer: '8885', outcome: 'unmet' }] }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Answer' })); });
    expect(sessionStorage.getItem('ae3gis.answers')).toBe('{}');
  });

  it('is brought to what their instructor said, also in an exercise that is open', () => {
    const was = { number: 1, started_at: NOW, submitted_at: NOW, met: 1, total: 1, goals: [{ id: 'g1', title: 'Block the PLC', kind: 'check' as const, met: true, answer: null, comment: null, new: false }] };
    show([view({ current_try: { ...TRY, number: 2 }, earlier: [was] })], 'e1');
    act(() => S().setExercises('t1', [view({ current_try: { ...TRY, number: 2 }, earlier: [{ ...was, goals: [{ ...was.goals[0], comment: 'Well done', new: true }] }] })]));
    expect(screen.getByText('Well done')).toBeInTheDocument(); // the earlier try opened by itself
    act(() => useClassNow.setState({ showing: { exerciseId: 'e1', number: 1 } }));
    expect(document.activeElement).toHaveTextContent('Well done');
  });
});

it('someone reading a student’s copy changes nothing in it', () => {
  as(INSTRUCTOR, { owner: STUDENT, sourceId: 'src' });
  show([view({ current_try: TRY, goals: [goal({ kind: 'answer', title: 'Which port?', answer: '80' })] })], 'e1');
  expect(screen.getByText('ana’s')).toBeInTheDocument();
  expect(screen.getByText('80')).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Submit' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New exercise' })).not.toBeInTheDocument();
});

describe('the author', () => {
  beforeEach(() => {
    as(INSTRUCTOR);
    const siteId = S().addSite({ name: 'S' });
    const sn = S().addSubnet({ siteId, name: 'IT', cidr: '10.0.5.0/24', autoInfra: false })!;
    S().addContainer({ subnetId: sn, type: 'workstation', name: 'ws', ip: '10.0.5.10' });
  });

  it('writes one: what is missing shows on Save, nothing before', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    expect(await screen.findByLabelText('Title')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const create = vi.spyOn(api, 'createExercise').mockResolvedValue({ id: 'e9' } as ExerciseDetail);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(create).not.toHaveBeenCalled();
    expect(screen.getByText('Give the exercise a title')).toBeInTheDocument();
    expect(screen.getByText('Say what the student should reach')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Find the port' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Goal 1' }), { target: { value: 'Which port?' } });
    act(() => S().editExerciseDraft((x) => { x.goals[0].kind = 'answer'; }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Goal 1: accepted answers' }), { target: { value: '502\ntcp/502\n' } });
    expect(screen.queryByLabelText('Time limit')).not.toBeInTheDocument(); // out of the way until wanted
    fireEvent.click(screen.getByRole('button', { name: /More options/ }));
    fireEvent.change(screen.getByLabelText('Time limit'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][1]).toMatchObject({ title: 'Find the port', time_limit_min: 30, tutor_allowed: false, goals: [{ title: 'Which port?', kind: 'answer', answers: ['502', 'tcp/502'], check: null }] });
    await waitFor(() => expect(S().exerciseDraft).toBeNull());
    expect(S().activeExerciseId).toBe('e9');
  });

  it('writes a multiple choice question: the right ones ticked, a reworded one stays right', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'E' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Goal 1' }), { target: { value: 'Which is encrypted?' } });
    act(() => S().editExerciseDraft((x) => { x.goals[0] = withWay(x.goals[0], 'choice'); }));
    const create = vi.spyOn(api, 'createExercise').mockResolvedValue({ id: 'e9' } as ExerciseDetail);
    const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    save();
    expect(screen.getByText('Give at least two choices')).toBeInTheDocument();
    const box = (n: number) => screen.getByRole('textbox', { name: `Goal 1: choice ${n}` });
    const tick = (n: number) => screen.getByRole('checkbox', { name: `Goal 1: choice ${n} is right` });
    expect(tick(1)).toBeDisabled(); // nothing written there yet
    fireEvent.change(box(1), { target: { value: 'Telnet' } });
    fireEvent.keyDown(box(1), { key: 'Enter' }); // adds a third, left empty
    fireEvent.change(box(2), { target: { value: 'SSH' } });
    save();
    expect(screen.getByText('Tick the right choice')).toBeInTheDocument();
    fireEvent.click(tick(2));
    fireEvent.change(box(2), { target: { value: 'SSH v2' } });
    expect(tick(2)).toBeChecked();
    fireEvent.click(tick(1));
    expect(screen.getByText('Students pick all that apply')).toBeInTheDocument();
    fireEvent.click(tick(1));
    fireEvent.click(screen.getByRole('button', { name: /More options/ }));
    act(() => S().editExerciseDraft((x) => { x.results_at_submit = true; }));
    expect(screen.getByRole('combobox', { name: 'Show results' })).toHaveTextContent('After Submit');
    save();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][1]).toMatchObject({ results_at_submit: true, goals: [{ kind: 'choice', choices: ['Telnet', 'SSH v2'], answers: ['SSH v2'], check: null }] });
  });

  it('shows a goal’s extras only once there, and switches on the check at Submit', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    await screen.findByLabelText('Title');
    // A new exercise: title, instructions, one goal and its port.
    expect(screen.getAllByRole('textbox')).toHaveLength(4);
    const hold = screen.getByRole('button', { name: 'Check again at Submit' });
    expect(hold).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(hold);
    expect(S().exerciseDraft!.value.goals[0].hold).toBe(true);
    fireEvent.keyDown(screen.getByRole('button', { name: 'Goal 1: more' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Add a hint' }));
    fireEvent.change(await screen.findByRole('textbox', { name: 'Goal 1: hint' }), { target: { value: 'Look at the firewall' } });
    expect(S().exerciseDraft!.value.goals[0].hint).toBe('Look at the firewall');
    // A question isn't checked in the lab: no switch, no trial.
    act(() => S().editExerciseDraft((x) => { x.goals[0].kind = 'written'; }));
    expect(screen.queryByRole('button', { name: 'Check again at Submit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try it now' })).not.toBeInTheDocument();
  });

  it('tries one check on the lab as it is; editing the check takes the result away', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    await screen.findByLabelText('Title');
    const ws = S().topology.sites![0].subnets![0].containers![0].id;
    act(() => S().editExerciseDraft((x) => { x.goals[0].check = { type: 'command', node: ws, command: 'nft list ruleset', contains: 'drop' }; }));
    const tryIt = vi.spyOn(api, 'tryGoal').mockResolvedValue({ status: 'unmet', output: 'table inet filter', detail: '', reason: '', exit_code: 0 });
    fireEvent.click(screen.getByRole('button', { name: /Try it now/ }));
    expect(tryIt).toHaveBeenCalledWith('t1', expect.objectContaining({ title: 'Untitled' }), []);
    expect(await screen.findByText('Not met right now')).toBeInTheDocument();
    expect(screen.getByText('table inet filter')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: 'Goal 1: command' }), { target: { value: 'true' } });
    expect(screen.queryByText('Not met right now')).not.toBeInTheDocument();
  });

  it('makes a name written in a text a value that differs per student', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    await screen.findByLabelText('Title');
    const ws = S().topology.sites![0].subnets![0].containers![0].id;
    act(() => S().editExerciseDraft((x) => { x.goals[0].check = { type: 'reach', node: ws, to: ws, port: null, blocked: false }; }));
    const port = screen.getByRole('textbox', { name: 'Goal 1: TCP port, empty to ping' });
    fireEvent.change(port, { target: { value: '80a8' } });
    expect(port).toHaveValue('808');
    fireEvent.change(port, { target: { value: '{{web}}' } });
    expect(S().exerciseDraft!.value.goals[0].check).toMatchObject({ port: '{{web}}' });
    expect(screen.getByText(/Students would read/)).toHaveTextContent('{{web}}');
    fireEvent.click(screen.getByRole('button', { name: 'One per student' }));
    expect(screen.queryByText(/Students would read/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /More options/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'web: lowest' }), { target: { value: '9000' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'web: highest' }), { target: { value: '9100x' } });
    const tryIt = vi.spyOn(api, 'tryGoal').mockResolvedValue({ status: 'met', output: '', detail: '', reason: '', exit_code: null });
    act(() => S().editExerciseDraft((x) => { x.goals[0].check = { type: 'command', node: ws, command: 'echo {{web}}', contains: '' }; }));
    fireEvent.click(screen.getByRole('button', { name: /Try it now/ }));
    expect(tryIt).toHaveBeenCalledWith('t1', expect.anything(), [expect.objectContaining({ name: 'web', kind: 'number', min: 9000, max: 9100 })]);
    expect(await screen.findByText(/Met right now/)).toBeInTheDocument();
    // Another range, another port: that result is about the old one.
    fireEvent.change(screen.getByRole('textbox', { name: 'web: highest' }), { target: { value: '9200' } });
    expect(screen.queryByText(/Met right now/)).not.toBeInTheDocument();
  });

  it('tests the whole exercise and shows a result on each goal', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    await screen.findByLabelText('Title');
    act(() => S().editExerciseDraft((x) => { x.title = 'E'; x.goals = [{ ...x.goals[0], id: 'g1', title: 'A', kind: 'written' }]; }));
    vi.spyOn(api, 'testExercise').mockResolvedValue({ running: false, again: true, started_at: NOW, finished_at: NOW, problem: null, goals: [{ id: 'g1', status: 'already', message: 'Met before the solution ran', output: '' }] });
    fireEvent.click(screen.getByRole('button', { name: /Test this exercise/ }));
    expect(await screen.findByText('Already met')).toBeInTheDocument();
    expect(screen.getByText('Met before the solution ran')).toBeInTheDocument();
    expect(screen.getByText(/still has what your last test did/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '1 of 1 goals need a look' })).toBeInTheDocument();
  });

  it('shows only the newest of a test’s result and a try’s', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    await screen.findByLabelText('Title');
    const ws = S().topology.sites![0].subnets![0].containers![0].id;
    act(() => S().editExerciseDraft((x) => { x.title = 'E'; x.goals = [{ ...x.goals[0], id: 'g1', title: 'A', check: { type: 'command', node: ws, command: 'true', contains: '' } }]; }));
    vi.spyOn(api, 'tryGoal').mockResolvedValue({ status: 'unmet', output: '', detail: '', reason: '', exit_code: 1 });
    vi.spyOn(api, 'testExercise').mockResolvedValue({ running: false, again: false, started_at: NOW, finished_at: NOW, problem: null, goals: [{ id: 'g1', status: 'ok', message: '', output: '' }] });
    fireEvent.click(screen.getByRole('button', { name: /Try it now/ }));
    expect(await screen.findByText('Not met right now')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Test this exercise/ }));
    expect(await screen.findByText('Works')).toBeInTheDocument();
    expect(screen.queryByText('Not met right now')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Try it now/ }));
    expect(await screen.findByText('Not met right now')).toBeInTheDocument();
    expect(screen.queryByText('Works')).not.toBeInTheDocument();
  });

  it('says when an imported exercise names devices that aren’t here', async () => {
    const create = vi.spyOn(api, 'createExercise').mockResolvedValue({ id: 'e9' } as ExerciseDetail);
    const [fine, warn] = [vi.spyOn(toast, 'success'), vi.spyOn(toast, 'warning')];
    show([]);
    const ws = S().topology.sites![0].subnets![0].containers![0].id;
    const file = (node: string) => {
      const ex = { ...newExercise(), title: 'E', goals: [{ ...newExercise().goals[0], title: 'A', check: { type: 'command' as const, node, command: 'true', contains: '' } }] };
      return Object.assign(new File([], 'x.json'), { text: async () => toFile('T', [ex]) });
    };
    await importExercises(file(ws));
    expect([create.mock.calls.length, fine.mock.calls.length, warn.mock.calls.length]).toEqual([1, 1, 0]);
    await importExercises(file('elsewhere'));
    expect(warn).toHaveBeenCalledWith('Added 1 exercise', expect.objectContaining({ description: expect.stringContaining('devices this topology doesn’t have') }));
  });

  it('asks before losing what was written', async () => {
    show([]);
    fireEvent.click(screen.getAllByRole('button', { name: /New exercise/ }).at(-1)!);
    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(S().exerciseDraft).not.toBeNull();
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Discard' }));
    expect(S().exerciseDraft).toBeNull();
  });

  it('sees the class: goals met, times, and answers to read and reply to', async () => {
    const g = { id: 'g1', title: 'Why?', kind: 'written' as const, met: false, met_at: null, met_by: null, outcome: null, problem: null, tries: 0, hint_at: NOW, answer: 'Because', answered_at: NOW, comment: null, to_read: true, took_s: 90 };
    const progress = (over: object = {}) => ({
      id: 'e1', title: 'Segment it', time_limit_min: 10, goals: [{ id: 'g1', title: 'Why?', kind: 'written' as const }, { id: 'g2', title: 'Keep it', kind: 'check' as const }],
      students: [
        { id: 'u2', username: 'ana', tries: [{ number: 1, started_at: TRY.started_at, submitted_at: NOW, over_by_s: 151, time_s: 751, met: 0, total: 1, goals: [{ ...g, ...over }, { ...g, id: 'g2', title: 'Keep it', kind: 'check' as const, held: 'no' as const, answer: null, hint_at: null, to_read: false }] }] },
        { id: 'u3', username: 'bo', tries: [] },
      ],
    });
    const get = vi.spyOn(api, 'getExerciseProgress').mockResolvedValue(progress());
    const review = vi.spyOn(api, 'reviewGoal').mockResolvedValue(undefined);
    show([view({ goals: [goal({ kind: 'written', title: 'Why?' })] })], 'e1');
    fireEvent.click(screen.getByRole('button', { name: 'Class' }));
    const sheet = await screen.findByRole('dialog');
    expect(await within(sheet).findByText('2 students · 1 started · 1 submitted')).toBeInTheDocument();
    expect(within(sheet).getByText('0 of 1')).toBeInTheDocument();
    expect(within(sheet).getByText(/3 min over/)).toBeInTheDocument();
    expect(within(sheet).getByText('Not started')).toBeInTheDocument();
    expect(within(sheet).getByRole('img', { name: 'Keep it: met earlier, not at Submit' })).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole('button', { name: 'ana’s work' }));
    expect(within(sheet).getByText('Because')).toBeInTheDocument();
    expect(within(sheet).getByText('opened the hint')).toBeInTheDocument();
    fireEvent.change(within(sheet).getByRole('textbox', { name: 'Comment on goal 1' }), { target: { value: 'Good' } });
    get.mockResolvedValue(progress({ met: true, met_by: 'instructor', to_read: false, comment: 'Good' }));
    fireEvent.click(within(sheet).getByRole('button', { name: 'Met' }));
    expect(review).toHaveBeenCalledWith('e1', 'u2', 'g1', { number: 1, met: true, comment: 'Good' });
    await waitFor(() => expect(within(sheet).queryByText('1 to read')).not.toBeInTheDocument());
  });
});

it('the class shows what a student picked, one choice per line', async () => {
  as(INSTRUCTOR);
  const g = { id: 'g1', title: 'Which are routers?', kind: 'choice' as const, met: true, met_at: NOW, met_by: 'answer' as const, outcome: null, problem: null, tries: 1, hint_at: null, answer: 'r1\nr2', answered_at: NOW, comment: null, to_read: false, took_s: 30 };
  vi.spyOn(api, 'getExerciseProgress').mockResolvedValue({
    id: 'e1', title: 'Segment it', time_limit_min: null, goals: [{ id: 'g1', title: g.title, kind: 'choice' }],
    students: [{ id: 'u2', username: 'ana', tries: [{ number: 1, started_at: TRY.started_at, submitted_at: NOW, over_by_s: 0, time_s: 60, met: 1, total: 1, goals: [g] }] }],
  });
  show([view()], 'e1');
  fireEvent.click(screen.getByRole('button', { name: 'Class' }));
  const sheet = await screen.findByRole('dialog');
  fireEvent.click(await within(sheet).findByRole('button', { name: 'ana’s work' }));
  expect(within(sheet).getByText(/^r1\s+r2$/)).toHaveClass('whitespace-pre-wrap');
  expect(within(sheet).queryByRole('textbox')).not.toBeInTheDocument(); // nothing to grade by hand
});

it('the class opens a lab as it was submitted, or sees why there is none', async () => {
  as(INSTRUCTOR);
  const done = (lab: object | null) => ({ number: 1, started_at: TRY.started_at, submitted_at: NOW, over_by_s: 0, time_s: 60, met: 0, total: 0, goals: [], lab: lab as never });
  const student = (id: string, lab: object | null) => ({ id, username: id, tries: [done(lab)] });
  vi.spyOn(api, 'getExerciseProgress').mockResolvedValue({
    id: 'e1', title: 'Segment it', time_limit_min: null, goals: [],
    students: [student('ana', { status: 'saved', saved_at: NOW }), student('bob', { status: 'none' }), student('cy1', { status: 'saving' }), student('dan', { status: 'failed', error: 'disk full' }), student('dot', { status: 'dropped' }), student('eve', null)],
  });
  const open = vi.spyOn(api, 'openSubmittedLab').mockResolvedValue({ id: 't9' } as never);
  show([view()], 'e1');
  fireEvent.click(screen.getByRole('button', { name: 'Class' }));
  const sheet = await screen.findByRole('dialog');
  const look = async (name: string) => { fireEvent.click(await within(sheet).findByRole('button', { name: `${name}’s work` })); };
  await look('bob');
  expect(within(sheet).getByText('No lab was running')).toBeInTheDocument();
  await look('cy1');
  expect(within(sheet).getByText('Saving their lab…')).toBeInTheDocument();
  await look('dan');
  expect(within(sheet).getByText('Their lab couldn’t be saved')).toHaveAttribute('title', 'disk full');
  await look('dot');
  expect(within(sheet).getByText('This lab isn’t kept')).toBeInTheDocument();
  await look('eve');
  expect(within(sheet).queryByRole('button', { name: 'Open lab' })).not.toBeInTheDocument();
  await look('ana');
  fireEvent.click(within(sheet).getByRole('button', { name: 'Open lab' }));
  await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/t/t9'));
  expect(open).toHaveBeenCalledWith('e1', 'ana', 1);
});

it('needs a saved topology', () => {
  useAppStore.setState({ backendId: null });
  render(<TooltipProvider><ExercisesSection onSave={vi.fn()} /></TooltipProvider>);
  expect(screen.getByText('Save the topology first')).toBeInTheDocument();
});
