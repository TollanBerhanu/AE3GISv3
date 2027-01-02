import { describe, expect, it } from 'vitest';
import type { ExerciseInput, ExerciseView, GoalView, StudentProgress } from '@/api/client';
import { atSubmit, checkProblem, cleaned, clock, countOf, draftDirty, fromFile, goalProblem, namelessIn, newExercise, newGoal, newValue, nextName, optionsSet, pausesTutor, problemsOf, span, toFile, tryClock, unread, valuesProblem, wayOf, withWay } from '../model';

const NODES = new Map([['ws', {}], ['plc', {}]]);
const T0 = Date.parse('2026-12-26T10:00:00Z');

const view = (over: Partial<ExerciseView> = {}): ExerciseView => ({
  id: 'e1', title: 'E', instructions: '', time_limit_min: null, tutor_allowed: false, needs_lab: true, has_setup: false,
  needs_setup_again: false, goals: [], current_try: null, busy: null, problem: null, now: '2026-12-26T10:00:00Z', ...over,
} as ExerciseView);

describe('time', () => {
  it('reads as a clock, and as how long something took', () => {
    expect([clock(0), clock(247), clock(3847)]).toEqual(['0:00', '4:07', '1:04:07']);
    expect([span(40), span(720), span(3600), span(3900)]).toEqual(['40 s', '12 min', '1 h', '1 h 5 min']);
  });

  it('runs from the start, stops at submit, and says how far over', () => {
    expect(tryClock(view(), T0)).toBeNull();
    const running = view({ time_limit_min: 10, current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 0 } });
    expect(tryClock(running, T0 + 60_000)).toEqual({ running: true, elapsed: 60, over: 0 });
    expect(tryClock(running, T0 + 660_000)).toEqual({ running: true, elapsed: 660, over: 60 });
    const done = view({ time_limit_min: 10, current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: '2026-12-26T10:12:00Z', over_by_s: 120, paused_s: 0 } });
    expect(tryClock(done, T0 + 9_999_000)).toEqual({ running: false, elapsed: 720, over: 120 });
  });

  it('stands still while the class is paused, and never counts a pause', () => {
    const t = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 120 };
    const now = Date.parse('2026-12-26T10:20:00Z');
    expect(tryClock(view({ time_limit_min: 10, current_try: { ...t, paused_at: '2026-12-26T10:11:00Z' } }), now)).toEqual({ running: true, elapsed: 540, over: 0 });
    expect(tryClock(view({ time_limit_min: 10, current_try: t }), now)).toEqual({ running: true, elapsed: 1080, over: 480 });
  });
});

describe('the tutor', () => {
  it('waits only while an exercise that leaves it out is in progress', () => {
    const now = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 0 };
    expect(pausesTutor([view()])).toBeNull();
    expect(pausesTutor([view({ current_try: now })])?.id).toBe('e1');
    expect(pausesTutor([view({ current_try: now, tutor_allowed: true })])).toBeNull();
    expect(pausesTutor([view({ current_try: { ...now, submitted_at: '2026-12-26T10:01:00Z' } })])).toBeNull();
  });
});

describe('what differs per student', () => {
  const port = newValue('port');
  const ex = (over: Partial<ExerciseInput> = {}): ExerciseInput => ({ ...newExercise(), title: 'E', per_student: [port], ...over });
  const reach = (to: number | string | null) => [{ ...newGoal(), title: 'G', check: { type: 'reach' as const, node: 'ws', to: 'plc', port: to, blocked: false } }];

  it('finds names nobody gave a value, wherever they are written', () => {
    expect(namelessIn(ex({
      instructions: 'Serve it on {{port}}, {{ not this }} or {{2nd}}.',
      goals: [{ ...newGoal(), title: '{{host}}', hint: '{{port}}', solution: [{ node: 'ws', command: 'echo {{flag}}' }] }],
      setup: { steps: [{ node: 'ws', command: 'echo {{word}} > /flag', keep: false }], traffic: [] },
    }))).toEqual(['host', 'flag', 'word']);
  });

  it('says what keeps them from being saved, as the server would', () => {
    expect(valuesProblem(ex())).toBeNull();
    expect(valuesProblem(ex({ per_student: [] , instructions: '{{x}}' }))).toBeNull(); // ordinary text
    expect(valuesProblem(ex({ per_student: [newValue('2nd')] }))).toMatch(/^A name is/);
    expect(valuesProblem(ex({ per_student: [port, port] }))).toBe('Two have the same name');
    expect(valuesProblem(ex({ per_student: [{ ...port, max: port.min }] }))).toMatch(/has to be above/);
    expect(valuesProblem(ex({ title: 'Port {{port}}' }))).toMatch(/title is the same for everyone/);
    expect(valuesProblem(ex({ instructions: '{{flag}}' }))).toBe('{{flag}} has no value');
    const pick = (options: string[]) => valuesProblem(ex({ per_student: [{ ...port, kind: 'pick', options }] }));
    expect(pick(['a', ' a ', ''])).toMatch(/at least two/);
    expect(pick(['a', 'b; reboot'])).toMatch(/“b; reboot”/);
    expect(pick(['10.0.0.1/24', 'zoë'])).toBeNull();
  });

  it('can be the port of a check, if it is a number that is one', () => {
    expect(checkProblem(reach('{{port}}')[0].check, NODES)).toBeNull();
    expect(checkProblem(reach('{{port')[0].check, NODES)).toMatch(/A port is a number/);
    expect(valuesProblem(ex({ goals: reach('{{port}}') }))).toBeNull();
    expect(valuesProblem(ex({ goals: reach('{{port}}'), per_student: [{ ...port, max: 70000 }] }))).toMatch(/is a port/);
    expect(valuesProblem(ex({ goals: reach('{{port}}'), per_student: [{ ...port, kind: 'code' }] }))).toMatch(/is a port/);
    expect(valuesProblem(ex({ goals: reach('{{port}}'), per_student: [] }))).toBe('{{port}} has no value');
  });

  it('is sent without the empty lines of a list, and survives a file', () => {
    const list = ex({ per_student: [port, { ...newValue('user'), kind: 'pick', options: [' ana ', '', 'bo'] }] });
    expect(cleaned(list).per_student).toEqual([port, { ...newValue('user'), kind: 'pick', options: ['ana', 'bo'] }]);
    expect(fromFile(toFile('T', [cleaned(list)]))[0].per_student).toEqual(cleaned(list).per_student);
    expect(optionsSet(list)).toMatch(/2 values per student/);
    expect([nextName([]), nextName([port]), nextName([port, newValue('value3')])]).toEqual(['port', 'value2', 'value4']);
  });
});

describe('writing one', () => {
  it('says what a goal is missing', () => {
    const goal = newGoal();
    expect(goalProblem(goal, NODES)).toBe('Say what the student should reach');
    const named = { ...goal, title: 'Block it' };
    expect(goalProblem(named, NODES)).toBe('Pick a device');
    expect(checkProblem({ type: 'reach', node: 'ws', to: 'gone', port: null, blocked: true }, NODES)).toMatch(/gone/);
    expect(checkProblem({ type: 'reach', node: 'ws', to: 'ws', port: null, blocked: true }, NODES)).toBe('Pick two different devices');
    expect(checkProblem({ type: 'reach', node: 'ws', to: 'plc', port: 502, blocked: true }, NODES)).toBeNull();
    expect(goalProblem({ ...named, kind: 'answer', answers: [' '] }, NODES)).toBe('Give at least one accepted answer');
    expect(goalProblem({ ...named, kind: 'written' }, NODES)).toBeNull();
    const choice = { ...named, kind: 'choice' as const, choices: ['a', ' '], answers: [] as string[] };
    expect(goalProblem(choice, NODES)).toBe('Give at least two choices');
    expect(goalProblem({ ...choice, choices: ['a b', 'A  b'] }, NODES)).toBe('Two choices are the same');
    expect(goalProblem({ ...choice, choices: ['a', 'b'], answers: ['gone'] }, NODES)).toBe('Tick the right choice');
    expect(goalProblem({ ...choice, choices: ['a', 'b'], answers: ['b'] }, NODES)).toBeNull();
    expect(goalProblem({ ...named, kind: 'written', solution: [{ node: '', command: 'id' }] }, NODES)).toBe('Solution: pick a device');
  });

  it('keeps the device when the check is asked another way', () => {
    const check = { type: 'reach', node: 'ws', to: 'plc', port: 502, blocked: false } as const;
    const goal = { ...newGoal(), check };
    expect(wayOf(goal)).toBe('reach');
    expect(withWay(goal, 'blocked').check).toEqual({ ...check, blocked: true });
    expect(withWay(goal, 'command').check).toEqual({ type: 'command', node: 'ws', command: '', contains: '' });
    // A look at a question and back loses nothing.
    expect(withWay(withWay(goal, 'answer'), 'reach')).toEqual(goal);
  });

  it('sends only what the kind of goal has, without the empty rows', () => {
    const ex: ExerciseInput = {
      ...newExercise(), title: ' E ',
      goals: [{ ...newGoal(), title: ' G ', kind: 'answer', hold: true, answers: ['502', ' ', ''], solution: [{ node: 'ws', command: ' ' }] }],
      setup: { steps: [{ node: '', command: '', keep: false }], traffic: [] },
    };
    const sent = cleaned(ex);
    expect(sent.title).toBe('E');
    expect(sent.goals[0]).toMatchObject({ title: 'G', check: null, hold: false, answers: ['502'], solution: [] });
    expect(sent.setup?.steps).toEqual([]);
    expect(problemsOf(ex, NODES)).toBeNull();
  });

  it('knows a changed draft from an opened one', () => {
    const value = newExercise();
    expect(draftDirty({ id: null, version: 0, value, opened: value })).toBe(false);
    expect(draftDirty({ id: null, version: 0, value: { ...value, title: 'x' }, opened: value })).toBe(true);
    // An empty row added and left is nothing.
    expect(draftDirty({ id: null, version: 0, value: { ...value, setup: { steps: [{ node: 'ws', command: '', keep: false }], traffic: [] } }, opened: value })).toBe(false);
  });

  it('names the options that are set, and nothing when none is', () => {
    const ex = newExercise();
    expect(optionsSet(ex)).toBe('');
    expect(optionsSet({ ...ex, time_limit_min: 30, tutor_allowed: true })).toBe('30 min · tutor on');
    expect(optionsSet({ ...ex, results_at_submit: true })).toBe('results after Submit');
  });

  it('comes back from its own file, and refuses others in words', () => {
    const ex = newExercise();
    expect(fromFile(toFile('T', [ex]))).toEqual([ex]);
    expect(() => fromFile('nope')).toThrow('not JSON');
    expect(() => fromFile('{"sites":[]}')).toThrow('holds no exercises');
  });
});

it('counts the answers waiting in every try', () => {
  const t = (to_read: boolean) => ({ goals: [{ id: 'g', to_read }] });
  expect(unread({ tries: [t(true), t(true), t(false), t(true)] } as unknown as StudentProgress)).toBe(3);
  expect(unread({ tries: [] } as unknown as StudentProgress)).toBe(0);
});

it('counts goals met, or questions answered while nobody is told what is met', () => {
  const g = (over: Partial<GoalView>) => ({ kind: 'check', met: false, answer: null, ...over }) as GoalView;
  const goals = [g({ met: true }), g({ kind: 'choice', answer: 'x' }), g({ kind: 'written' })];
  expect(countOf(view({ goals }))).toEqual({ done: 1, of: 3, says: '1 of 3 goals met' });
  const current_try = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0, paused_s: 0 };
  expect(countOf(view({ goals, current_try, results_at_submit: true }))).toEqual({ done: 1, of: 2, says: '1 of 2 questions answered' });
  expect(countOf(view({ goals: [g({})], current_try, results_at_submit: true }))).toBeNull();
  expect(countOf(view({ goals, current_try: { ...current_try, submitted_at: '2026-12-26T10:05:00Z' }, results_at_submit: true }))?.says).toBe('1 of 3 goals met');
  // A written answer waits for somebody to read it, where somebody does.
  const written = [g({ met: true }), g({ kind: 'written', answer: 'x' }), g({ kind: 'written', answer: 'y', reviewed: true })];
  expect(countOf(view({ goals: written }), true)?.says).toBe('1 of 3 goals met, 1 for your instructor to read');
  expect(countOf(view({ goals: written }))?.says).toBe('1 of 3 goals met');
});

it('knows what Submit has to tell when results come after it', () => {
  const g = (over: Partial<GoalView>) => ({ kind: 'check', met: false, hold: false, lost: false, ...over }) as GoalView;
  const said = atSubmit([g({ id: 'lab' }), g({ id: 'unseen', outcome: 'error' }), g({ id: 'done', kind: 'choice', answer: 'x' }), g({ id: 'open', kind: 'answer' })], true);
  const ids = (goals: GoalView[]) => goals.map((x) => x.id);
  expect([ids(said.lost), ids(said.unseen), ids(said.unmet), ids(said.held)]).toEqual([[], ['unseen'], ['open'], ['lab', 'unseen']]);
});

it('knows what Submit has to tell', () => {
  const g = (over: Partial<GoalView>) => ({ kind: 'check', met: false, hold: false, lost: false, ...over }) as GoalView;
  const said = atSubmit([
    g({ id: 'lost', hold: true, lost: true }),
    g({ id: 'unseen', hold: true, met: true, outcome: 'error' }),
    g({ id: 'fine', met: true }),
    g({ id: 'unmet' }),
    g({ id: 'handed in', kind: 'written', answer: 'x' }),
  ]);
  const ids = (goals: GoalView[]) => goals.map((x) => x.id);
  expect([ids(said.lost), ids(said.unseen), ids(said.unmet), ids(said.held)]).toEqual([['lost'], ['unseen'], ['unmet'], ['unseen']]);
});
