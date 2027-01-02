import { beforeEach, describe, expect, it } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import type { ExerciseView } from '@/api/client';
import { useAppStore } from '@/store';
import { useLessonStart } from '../useLessonStart';

const S = () => useAppStore.getState();
const NOW = '2026-12-26T10:00:00Z';
const exercise = (running: boolean) => ({
  id: 'e1', title: 'E', goals: [], current_try: running ? { number: 1, started_at: NOW, submitted_at: null, over_by_s: 0, paused_s: 0 } : null,
}) as unknown as ExerciseView;
type Who = { id: string; username: string; role: 'student' | 'instructor' };
const ANA = { id: 'u2', username: 'ana', role: 'student' as const };
const TESS = { id: 'u1', username: 'tess', role: 'instructor' as const };

/** The topology opens, then its exercises arrive. */
function open({ user = ANA, owner, tutorials = 0, exercises = [] }: { user?: Who; owner?: Who; tutorials?: number; exercises?: ExerciseView[] } = {}) {
  S().newTopology('T');
  useAppStore.setState({
    topology: { ...S().topology, tutorials: Array.from({ length: tutorials }, (_, i) => ({ id: `t${i}`, title: 'T', cells: [] })) } as never,
    authRequired: true, user: user as never, owner: (owner ?? user) as never, backendId: 't1', exercises: [], exercisesFor: null,
    tutorialsOpen: false, exercisesOpen: false, datasetsOpen: false,
  });
  const hook = renderHook(() => useLessonStart());
  act(() => S().setExercises('t1', exercises));
  return hook;
}
const shown = () => (S().tutorialsOpen ? 'tutorials' : S().exercisesOpen ? 'exercises' : null);

beforeEach(() => S().resetExerciseSession());

describe('opening a topology', () => {
  it('shows a student its tutorials, or else its exercises', () => {
    open({ tutorials: 1, exercises: [exercise(false)] });
    expect(shown()).toBe('tutorials');
    open({ exercises: [exercise(false)] });
    expect(shown()).toBe('exercises');
    open();
    expect(shown()).toBeNull();
  });

  it('goes back to the exercise whose clock is running', () => {
    open({ tutorials: 1, exercises: [exercise(true)] });
    expect(shown()).toBe('exercises');
  });

  it('stays closed once closed', () => {
    open({ tutorials: 1 });
    act(() => S().setTutorialsOpen(false));
    act(() => S().setExercises('t1', [exercise(false)]));
    expect(shown()).toBeNull();
  });

  it('leaves the author of a lesson, and staff reading a student’s, to what they came for', () => {
    open({ user: TESS, tutorials: 1, exercises: [exercise(false)] });
    expect(shown()).toBeNull();
    open({ user: TESS, owner: ANA, tutorials: 1, exercises: [exercise(true)] });
    expect(shown()).toBeNull();
  });
});
