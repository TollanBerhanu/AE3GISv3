import { beforeEach, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useAppStore } from '@/store';
import type { TopologyData } from '@/types/topology';
import { useTutorialProgress } from '../useTutorialProgress';

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  followTutorial: vi.fn().mockResolvedValue(undefined),
}));
const { followTutorial } = await import('@/api/client');

const cell = (id: string) => ({ id, kind: 'command' as const, containerId: 'a', command: 'ls' });
const topology = { name: 'T', sites: [], tutorials: [{ id: 't1', title: 'First steps', cells: [cell('c1'), cell('c2')] }] } as unknown as TopologyData;
const UP = '2027-01-01T10:00:00Z';

/** A tab on this lab, as it starts: nothing run yet. */
function tab(deployedAt: string | null, role: 'student' | 'instructor' = 'student') {
  useAppStore.setState({ topology, backendId: 'lab', deployedAt: null, tutorialProgress: {}, authRequired: true, user: { id: 'ana', username: 'ana', role, must_change_password: false, env_managed: false } });
  const view = renderHook(() => useTutorialProgress());
  act(() => useAppStore.setState({ deployedAt })); // known a moment later
  return view;
}
const run = (id: string) => act(() => useAppStore.getState().markCellRun('t1', id));
const ran = () => Object.keys(useAppStore.getState().tutorialProgress.t1 ?? {});

beforeEach(() => { localStorage.clear(); vi.clearAllMocks(); });

it('is still there in a new tab on the same lab, and gone with the lab', () => {
  const first = tab(UP);
  run('c1');
  first.unmount();
  const second = tab(UP);
  expect(ran()).toEqual(['c1']);
  act(() => useAppStore.getState().resetTutorialProgress('t1')); // "Start over"
  second.unmount();
  tab(UP).unmount();
  expect(ran()).toEqual([]);
  const third = tab(UP);
  run('c2');
  third.unmount();
  tab('2027-01-02T10:00:00Z');
  expect(ran()).toEqual([]);
});

it("tells a student's instructor how far they are", () => {
  const view = tab(UP);
  expect(followTutorial).not.toHaveBeenCalled();
  run('c1');
  expect(followTutorial).toHaveBeenLastCalledWith('First steps', 1, 2);
  view.unmount();
  vi.clearAllMocks();
  tab(UP, 'instructor');
  run('c2');
  expect(followTutorial).not.toHaveBeenCalled();
});

it('remembers over a reload how steps ended and which tutorial was open', () => {
  sessionStorage.clear();
  act(() => useAppStore.getState().resetTutorialSession());
  const before = tab(UP);
  const s = useAppStore.getState;
  act(() => s().openTutorial('t1'));
  run('c1');
  act(() => s().setCellStatus('t1', 'c1', { state: 'done', exit: 0 }));
  run('c2');
  act(() => s().setCellStatus('t1', 'c2', { state: 'running' }));
  before.unmount();
  act(() => { useAppStore.setState({ backendId: null, tutorialsOpen: false }); s().resetTutorialSession(); });
  tab(UP);
  expect([s().activeTutorialId, s().openTutorialIds, s().tutorialsOpen]).toEqual(['t1', ['t1'], true]);
  expect(s().cellStatus).toEqual({ t1: { c1: { state: 'done', exit: 0 } } }); // nobody hears the end of c2
  expect(ran()).toEqual(['c1', 'c2']);
});
