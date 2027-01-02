import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useAppStore } from '@/store';

vi.mock('@/api/client', async (orig) => {
  const real = await orig<typeof import('@/api/client')>();
  return { ...real, getRuntime: vi.fn(), getJob: vi.fn() };
});
vi.mock('../actions', () => ({ refreshFromServer: vi.fn() }));

import * as api from '@/api/client';
import { toast } from '@/ui';
import { refreshFromServer } from '../actions';
import { startPolling, stopPolling } from '../statusPolling';

const S = () => useAppStore.getState();

beforeEach(() => {
  vi.mocked(refreshFromServer).mockReset();
  S().setBackendInfo({ id: 'topo-1', name: 'Lab', status: 'deployed', version: 1 });
});
afterEach(() => { stopPolling(); vi.restoreAllMocks(); });

describe('status polling', () => {
  it('takes a newer saved version instead of just adopting its number', async () => {
    vi.mocked(api.getRuntime).mockResolvedValue({
      topology_id: 'topo-1',
      status: 'deployed',
      version: 2,
      active_job: null,
      activity: [],
      nodes: [],
      saved: null,
      deployed_at: null,
    } as unknown as api.Runtime);
    startPolling('topo-1');
    await vi.waitFor(() => expect(refreshFromServer).toHaveBeenCalledWith('topo-1'));
    // Our version stays until the record is actually taken, so a save with
    // unsaved edits still reports the conflict.
    expect(S().version).toBe(1);
  });

  it('calls a lab destroyed only to who did it: a student hears of the others from their class', async () => {
    const [success, info] = [vi.spyOn(toast, 'success'), vi.spyOn(toast, 'info')];
    const as = (role: 'student' | 'instructor') => useAppStore.setState({ user: { id: 'me', username: 'me', role, must_change_password: false, env_managed: false } });
    const destroyed = async (by: string) => {
      const job = { id: `d-${by}-${S().user?.role}`, kind: 'destroy', status: 'running', steps: [], params: { save: false, by } };
      const runtime = { topology_id: 'topo-1', status: 'destroying', version: 1, activity: [], nodes: [], saved: null, deployed_at: null };
      vi.mocked(api.getRuntime).mockResolvedValueOnce({ ...runtime, active_job: job } as unknown as api.Runtime);
      startPolling('topo-1');
      await vi.waitFor(() => expect(S().activeJob?.id).toBe(job.id));
      vi.mocked(api.getRuntime).mockResolvedValue({ ...runtime, status: 'idle', active_job: null } as unknown as api.Runtime);
      vi.mocked(api.getJob).mockResolvedValue({ ...job, status: 'succeeded' } as unknown as api.Job);
      startPolling('topo-1');
      await vi.waitFor(() => expect(S().lastJob?.id).toBe(job.id));
      await Promise.resolve();
    };
    as('student');
    await destroyed('tess');
    expect(success).not.toHaveBeenCalled();
    expect(info).not.toHaveBeenCalled();
    await destroyed('me');
    await vi.waitFor(() => expect(success).toHaveBeenCalledExactlyOnceWith('Destroyed', expect.anything()));
    as('instructor');
    await destroyed('root');
    await vi.waitFor(() => expect(info).toHaveBeenCalledExactlyOnceWith('Somebody else stopped this lab', { description: 'It was not saved.' }));
    useAppStore.setState({ user: null });
  });

  it('says nothing when a submitted lab was copied, and that it wasn’t when it wasn’t', async () => {
    const [success, warning] = [vi.spyOn(toast, 'success'), vi.spyOn(toast, 'warning')];
    const copy = async (status: string) => {
      const job = { id: `j-${status}`, kind: 'submission', status: 'running', steps: [] };
      const runtime = { topology_id: 'topo-1', status: 'deployed', version: 1, activity: [], nodes: [], saved: null, deployed_at: null };
      vi.mocked(api.getRuntime).mockResolvedValueOnce({ ...runtime, active_job: job } as unknown as api.Runtime);
      startPolling('topo-1');
      await vi.waitFor(() => expect(S().activeJob?.id).toBe(job.id));
      vi.mocked(api.getRuntime).mockResolvedValue({ ...runtime, active_job: null } as unknown as api.Runtime);
      vi.mocked(api.getJob).mockResolvedValue({ ...job, status, error: status === 'failed' ? 'disk full' : null } as unknown as api.Job);
      startPolling('topo-1');
      await vi.waitFor(() => expect(S().lastJob?.id).toBe(job.id));
    };
    await copy('succeeded');
    expect(success).not.toHaveBeenCalled();
    expect(warning).not.toHaveBeenCalled();
    await copy('failed');
    await vi.waitFor(() => expect(warning).toHaveBeenCalledWith(expect.stringContaining('didn’t get a copy'), expect.anything()));
  });
});
