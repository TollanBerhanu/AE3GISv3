import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('@/api/client', async (orig) => {
  const real = await orig<typeof import('@/api/client')>();
  return {
    ...real,
    takeLessonText: vi.fn(), resetTopology: vi.fn(), destroyTopology: vi.fn(), updateTopology: vi.fn(),
    getRuntime: vi.fn(), getJob: vi.fn(), getTopology: vi.fn(),
  };
});

import * as api from '@/api/client';
import { startPolling, stopPolling } from '@/features/deployment/statusPolling';
import { saveTopology } from '@/features/deployment/actions';
import { redo, undo, useAppStore } from '@/store';
import { TooltipProvider, toast } from '@/ui';
import { SourceBanner } from '../SourceBanner';

const S = () => useAppStore.getState();
const site = (name: string) => ({ id: 'a', name, location: '', position: { x: 0, y: 0 }, subnets: [], subnetConnections: [] });
const tutorial = (title: string) => ({ id: 't', title, cells: [] });
const WORDS: api.LessonUpdate = { kind: 'text', parts: ['tutorials'], id: 'u1' };
const LAB: api.LessonUpdate = { kind: 'lab', parts: [], id: 'u2' };

const record = (version: number, { siteName = 'A', title = 'Old', update = null as api.LessonUpdate | null, status = 'deployed' } = {}) => ({
  id: 'c1', name: 'Lesson', status, version, source_id: 'l1', update,
  data: { name: 'Lesson', sites: [site(siteName)], siteConnections: [], tutorials: [tutorial(title)] },
}) as unknown as api.TopologyRecord;
const RESET = { id: 'j1', kind: 'destroy', status: 'running', steps: [], params: { save: false, reset: true } } as unknown as api.Job;
const runtime = (over: object = {}) => vi.mocked(api.getRuntime).mockResolvedValue({
  topology_id: 'c1', status: 'deployed', version: 1, active_job: null, activity: [], nodes: [], saved: null, deployed_at: null, update: S().lessonUpdate, ...over,
} as unknown as api.Runtime);

/** Alex's copy of a lesson that has this to take, open in the editor. */
function open(update: api.LessonUpdate | null, status = 'deployed') {
  const rec = record(1);
  S().loadTopology(rec.data);
  S().setBackendInfo({ id: 'c1', name: 'Lesson', status, version: 1 });
  S().setRecordMeta({ owner: { id: 'alex', username: 'alex', role: 'student' }, sourceId: 'l1', lessonUpdate: update });
}
const show = () => render(<TooltipProvider><SourceBanner /></TooltipProvider>);
const bar = () => screen.queryByRole('status');

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  S().clearBackend();
  S().setSavedState(null);
  S().resetExerciseSession();
  useAppStore.setState({ user: { id: 'alex', username: 'alex', role: 'student', must_change_password: false, env_managed: false }, exercisesOpen: false, tutorialsOpen: false });
});
afterEach(() => { stopPolling(); vi.restoreAllMocks(); useAppStore.setState({ user: null }); });

describe('a lesson that changed', () => {
  it('says so to its student only, and nothing when there is nothing to take', () => {
    open(null);
    show();
    expect(bar()).toBeNull();
    act(() => S().setRecordMeta({ lessonUpdate: WORDS }));
    expect(bar()).toHaveTextContent('Your instructor changed the tutorial.');
    act(() => S().setRecordMeta({ lessonUpdate: { kind: 'text', parts: ['description'], id: 'u9' } }));
    expect(bar()).toHaveTextContent('changed this lesson’s text');
    act(() => useAppStore.setState({ user: { ...S().user!, id: 'tess', role: 'instructor' } }));
    expect(bar()).toBeNull();
  });

  it('stays closed, after a reload too, until the lesson changes again', () => {
    open(LAB);
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(bar()).toBeNull();
    cleanup();
    show();
    expect(bar()).toBeNull();
    act(() => S().setRecordMeta({ lessonUpdate: { ...LAB, id: 'u3' } }));
    expect(bar()).not.toBeNull();
  });

  it('is news again when an older checkpoint brings it back after it was taken', () => {
    open(LAB);
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    act(() => S().setRecordMeta({ lessonUpdate: null }));
    act(() => S().setRecordMeta({ lessonUpdate: LAB }));
    expect(bar()).not.toBeNull();
  });
});

describe('new words', () => {
  it('come in one click under a running lab, unsaved edits and undo', async () => {
    open(WORDS);
    S().updateSite('a', { name: 'Mine, unsaved' });
    vi.mocked(api.takeLessonText).mockResolvedValue(record(2, { title: 'New' }));
    const warned = vi.spyOn(toast, 'warning');
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Show the new text' }));
    await waitFor(() => expect(S().topology.tutorials![0].title).toBe('New'));
    expect(S().topology.sites[0].name).toBe('Mine, unsaved');
    expect([S().version, S().dirty, S().deployStatus, S().lessonUpdate]).toEqual([2, true, 'deployed', null]);
    expect(bar()).toBeNull();
    await waitFor(() => expect(S().tutorialsOpen).toBe(true));

    // The next look finds the version this made: nothing was changed elsewhere.
    runtime({ version: 2 });
    startPolling('c1');
    await waitFor(() => expect(api.getRuntime).toHaveBeenCalled());
    expect(warned).not.toHaveBeenCalled();

    undo();
    expect([S().topology.sites[0].name, S().topology.tutorials![0].title, S().dirty]).toEqual(['A', 'New', false]);
    redo();
    expect([S().topology.sites[0].name, S().topology.tutorials![0].title, S().dirty]).toEqual(['Mine, unsaved', 'New', true]);
  });

  it('open the tutorial where it changed, with what is new marked', async () => {
    open(WORDS);
    const note = (id: string, source: string) => ({ id, kind: 'markdown' as const, source });
    const cells = [note('n1', 'Hello'), note('n2', 'Ping it')];
    act(() => useAppStore.setState({ topology: { ...S().topology, tutorials: [{ ...tutorial('Old'), cells }] } }));
    const rec = record(2);
    (rec.data as unknown as { tutorials: unknown[] }).tutorials = [{ ...tutorial('Old'), cells: [cells[0], note('n2', 'Ping it twice'), note('n3', 'And again')] }];
    vi.mocked(api.takeLessonText).mockResolvedValue(rec);
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Show the new text' }));
    await waitFor(() => expect(S().activeTutorialId).toBe('t'));
    expect(S().rewrittenCells).toEqual({ n2: 'changed', n3: 'new' });
    act(() => S().setTutorialsOpen(false));
    expect(S().rewrittenCells).toEqual({});
  });

  it('are no edit of an untouched copy, and leave an exercise whose clock runs open', async () => {
    open(WORDS);
    useAppStore.setState({ exercisesOpen: true, exercises: [{ id: 'e1', title: 'E', goals: [], current_try: { number: 1, started_at: '2026-12-26T10:00:00Z', submitted_at: null } }] as unknown as api.ExerciseView[] });
    vi.mocked(api.takeLessonText).mockResolvedValue(record(2, { title: 'New' }));
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Show the new text' }));
    await waitFor(() => expect(S().topology.tutorials![0].title).toBe('New'));
    expect([S().dirty, S().exercisesOpen, S().tutorialsOpen]).toEqual([false, true, false]);
    expect(useAppStore.temporal.getState().pastStates).toHaveLength(0);
  });

  it('keep a name typed since the last save', async () => {
    open(WORDS);
    S().setTopologyMeta({ name: 'My lab' });
    vi.mocked(api.takeLessonText).mockResolvedValue(record(2, { title: 'New' }));
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Show the new text' }));
    await waitFor(() => expect(S().topology.tutorials![0].title).toBe('New'));
    expect([S().topology.name, S().dirty]).toEqual(['My lab', true]);
  });
});

describe('a new version of the lab', () => {
  const ask = () => fireEvent.click(screen.getByRole('button', { name: 'Get it…' }));

  it('stops the lab and opens it in one go, unsaved edits or not', async () => {
    open(LAB);
    S().updateSite('a', { name: 'Mine, unsaved' });
    vi.mocked(api.destroyTopology).mockResolvedValue(RESET);
    vi.mocked(api.getTopology).mockResolvedValue(record(2, { siteName: 'New site', status: 'idle' }));
    vi.mocked(api.getJob).mockResolvedValue({ ...RESET, status: 'succeeded' } as api.Job);
    const warned = vi.spyOn(toast, 'warning');
    // The copy is the new one already while its job ends.
    runtime({ status: 'idle', version: 2, active_job: RESET, update: null });
    show();
    expect(bar()).toHaveTextContent('your answers, results, comments and checkpoints stay');
    ask();
    expect(screen.getByRole('dialog')).toHaveTextContent('stops your lab');
    fireEvent.click(screen.getByRole('button', { name: 'Stop the lab and get it' }));
    await waitFor(() => expect(api.destroyTopology).toHaveBeenCalledWith('c1', { reset: true }));
    await waitFor(() => expect(S().activeJob?.id).toBe('j1'));
    expect(bar()).toBeNull();
    expect(S().topology.sites[0].name).toBe('Mine, unsaved');
    runtime({ status: 'idle', version: 2, update: null });
    await waitFor(() => expect(S().topology.sites[0].name).toBe('New site'), { timeout: 4000 });
    expect([S().dirty, S().deployStatus, S().version]).toEqual([false, 'idle', 2]);
    expect(warned).not.toHaveBeenCalled();
    expect(api.resetTopology).not.toHaveBeenCalled();
  });

  it('with the lab off names what goes, and needs no lab to be stopped', async () => {
    open(LAB, 'idle');
    S().setSavedState({ created_at: '2026-12-25T10:00:00Z', nodes: 3 });
    vi.mocked(api.resetTopology).mockResolvedValue(record(2, { siteName: 'New site', status: 'idle' }));
    show();
    ask();
    expect(screen.getByRole('dialog')).toHaveTextContent('the lab you saved are not kept');
    fireEvent.click(screen.getByRole('button', { name: 'Get the new version' }));
    await waitFor(() => expect(S().topology.sites[0].name).toBe('New site'));
    expect(api.destroyTopology).not.toHaveBeenCalled();
  });

  it('stops a lab that turns out to be up after all', async () => {
    open(LAB, 'error');
    vi.mocked(api.resetTopology).mockRejectedValue(new api.ApiError(409, 'Destroy the lab before resetting it', 'bad_state'));
    vi.mocked(api.destroyTopology).mockResolvedValue(RESET);
    runtime({ status: 'destroying', active_job: RESET });
    show();
    ask();
    fireEvent.click(screen.getByRole('button', { name: 'Get the new version' }));
    await waitFor(() => expect(api.destroyTopology).toHaveBeenCalledWith('c1', { reset: true }));
  });

  it('warns whoever is in the middle of an exercise', () => {
    open(LAB);
    S().setExercises('c1', [{ id: 'e1', title: 'Firewall', now: '2026-12-25T10:00:00Z', goals: [], current_try: { started_at: '2026-12-25T09:50:00Z' } }] as unknown as api.ExerciseView[]);
    show();
    ask();
    expect(screen.getByRole('dialog')).toHaveTextContent('You haven’t submitted “Firewall” yet');
  });
});

describe('the instructor saving a lesson', () => {
  const save = async (behind: number | null) => {
    open(null, 'idle');
    const said = vi.spyOn(toast, 'success');
    vi.mocked(api.updateTopology).mockResolvedValue({ ...record(2, { status: 'idle' }), copies_behind: behind } as api.TopologyRecord);
    await saveTopology();
    return String(said.mock.calls.at(-1)![1]!.description);
  };

  it('hears how many students have an older one, if any', async () => {
    expect(await save(12)).toContain('12 students have a copy and keep it as it is until they take the new version');
    expect(await save(1)).toContain('1 student has a copy and keeps it');
    expect(await save(0)).toBe('Lesson');
    expect(await save(null)).toBe('Lesson');
  });
});
