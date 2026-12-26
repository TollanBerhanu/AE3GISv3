import { describe, expect, it } from 'vitest';
import type { ExerciseInput, ExerciseView, StudentProgress } from '@/api/client';
import { checkProblem, cleaned, clock, draftDirty, fromFile, goalProblem, newExercise, newGoal, pausesTutor, problemsOf, span, toFile, tryClock, unread, withChoice } from '../model';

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
    const running = view({ time_limit_min: 10, current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0 } });
    expect(tryClock(running, T0 + 60_000)).toEqual({ running: true, elapsed: 60, over: 0 });
    expect(tryClock(running, T0 + 660_000)).toEqual({ running: true, elapsed: 660, over: 60 });
    const done = view({ time_limit_min: 10, current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: '2026-12-26T10:12:00Z', over_by_s: 120 } });
    expect(tryClock(done, T0 + 9_999_000)).toEqual({ running: false, elapsed: 720, over: 120 });
  });
});

describe('the tutor', () => {
  it('waits only while an exercise that leaves it out is in progress', () => {
    const now = { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null, over_by_s: 0 };
    expect(pausesTutor([view()])).toBeNull();
    expect(pausesTutor([view({ current_try: now })])?.id).toBe('e1');
    expect(pausesTutor([view({ current_try: now, tutor_allowed: true })])).toBeNull();
    expect(pausesTutor([view({ current_try: { ...now, submitted_at: '2026-12-26T10:01:00Z' } })])).toBeNull();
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
    expect(goalProblem({ ...named, kind: 'written', solution: [{ node: '', command: 'id' }] }, NODES)).toBe('Solution: pick a device');
  });

  it('keeps the device when the check is asked another way', () => {
    const reach = { type: 'reach', node: 'ws', to: 'plc', port: 502, blocked: false } as const;
    expect(withChoice(reach, 'blocked')).toEqual({ ...reach, blocked: true });
    expect(withChoice(reach, 'command')).toEqual({ type: 'command', node: 'ws', command: '', contains: '' });
  });

  it('sends only what the kind of goal has, without the empty rows', () => {
    const ex: ExerciseInput = {
      ...newExercise(), title: ' E ',
      goals: [{ ...newGoal(), title: ' G ', kind: 'answer', answers: ['502', ' ', ''], solution: [{ node: 'ws', command: ' ' }] }],
      setup: { steps: [{ node: '', command: '', keep: false }], traffic: [] },
    };
    const sent = cleaned(ex);
    expect(sent.title).toBe('E');
    expect(sent.goals[0]).toMatchObject({ title: 'G', check: null, answers: ['502'], solution: [] });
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

  it('comes back from its own file, and refuses others in words', () => {
    const ex = newExercise();
    expect(fromFile(toFile('T', [ex]))).toEqual([ex]);
    expect(() => fromFile('nope')).toThrow('not JSON');
    expect(() => fromFile('{"sites":[]}')).toThrow('holds no exercises');
  });
});

it('counts the answers waiting in both tries', () => {
  const t = (to_read: boolean) => ({ goals: [{ id: 'g', to_read }] });
  expect(unread({ first: t(true), latest: t(true) } as unknown as StudentProgress)).toBe(2);
  expect(unread({ first: t(true), latest: null } as unknown as StudentProgress)).toBe(1);
  expect(unread({ first: null, latest: null } as unknown as StudentProgress)).toBe(0);
});
