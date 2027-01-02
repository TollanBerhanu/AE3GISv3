import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import * as api from '@/api/client';
import { newExercise } from '@/features/exercises/model';
import { useAppStore } from '@/store';
import { toast } from '@/ui';
import { deployTopology, discardEdits, loadTopology } from '../actions';
import { stopPolling } from '../statusPolling';
import { useStayCurrent } from '../useStayCurrent';

const S = () => useAppStore.getState();
const runtime = (over: object = {}) => ({
  topology_id: 't1', status: 'idle', version: 1, active_job: null, activity: [], nodes: [], saved: null, deployed_at: null, update_available: false, ...over,
}) as unknown as api.Runtime;

beforeEach(() => {
  S().newTopology('Lab');
  S().setBackendInfo({ id: 't1', name: 'Lab', status: 'idle', version: 1 });
});
afterEach(() => { stopPolling(); vi.restoreAllMocks(); S().clearBackend(); useAppStore.setState({ authStatus: 'unknown' }); });

describe('the open topology stays current', () => {
  it('looks when opened and when the window is used again, and learns of a deploy and an update elsewhere', async () => {
    const ask = vi.spyOn(api, 'getRuntime').mockResolvedValue(runtime());
    const { unmount } = renderHook(() => useStayCurrent('t1'));
    await vi.waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await act(async () => {});
    ask.mockResolvedValue(runtime({ status: 'deployed', update: { kind: 'text', parts: ['tutorials'], id: 'u1' } }));
    act(() => { window.dispatchEvent(new Event('focus')); });
    await vi.waitFor(() => expect([S().deployStatus, S().lessonUpdate?.id]).toEqual(['deployed', 'u1']));
    unmount();
  });

  it('a deploy someone else already started is shown, not an error', async () => {
    vi.spyOn(api, 'deployTopology').mockRejectedValue(new api.ApiError(409, 'Topology is deployed', 'bad_state'));
    vi.spyOn(api, 'getRuntime').mockResolvedValue(runtime({ status: 'deployed' }));
    const failed = vi.spyOn(toast, 'error');
    await deployTopology();
    await vi.waitFor(() => expect(S().deployStatus).toBe('deployed'));
    expect(failed).not.toHaveBeenCalled();
  });

  it('opening one while the server is away waits for it instead of leaving', async () => {
    vi.spyOn(api, 'getTopology').mockRejectedValue(new api.ApiError(0, 'x', 'unreachable'));
    expect(await loadTopology('t2')).toBeUndefined();
    expect(S().authStatus).toBe('unreachable');
    vi.spyOn(api, 'getTopology').mockRejectedValue(new api.ApiError(404, 'Not found', 'not_found'));
    expect(await loadTopology('t2')).toBeNull();
  });
});

describe('discarding edits', () => {
  it('goes back to the last save, an exercise being written included', () => {
    S().addSite({ name: 'Saved' });
    S().markClean();
    S().addSite({ name: 'Not wanted' });
    const value = newExercise();
    S().setExerciseDraft({ id: null, version: 0, value, opened: value });
    discardEdits();
    expect(S().topology.sites!.map((s) => s.name)).toEqual(['Saved']);
    expect([S().dirty, S().exerciseDraft]).toEqual([false, null]);
  });

  it('empties a draft that was never saved', () => {
    S().clearBackend();
    S().newTopology();
    S().addSite({ name: 'Not wanted' });
    discardEdits();
    expect([S().topology.sites!.length, S().dirty]).toEqual([0, false]);
  });
});
