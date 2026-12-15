import { useCallback, useEffect, useState } from 'react';
import * as api from '@/api/client';
import { useAppShallow } from '@/store/selectors';

/** The open topology's recordings (newest first, each with its latest build),
 *  refreshed when something starts or ends on it. */
export function useRecordings(): { recordings: api.DatasetRecording[] | null; error: string | null; refresh: () => void } {
  const { backendId, activityKey } = useAppShallow((s) => ({
    backendId: s.backendId,
    activityKey: s.activity.map((a) => `${a.job_id}:${a.status}`).join(','),
  }));
  const [data, setData] = useState<{ key: string; value: api.DatasetRecording[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    if (!backendId) return;
    let live = true;
    api.listRecordings(backendId).then(
      (value) => { if (live) { setData({ key: backendId, value }); setError(null); } },
      (err: unknown) => { if (live) setError(api.errorMessage(err)); },
    );
    return () => { live = false; };
  }, [backendId, activityKey, tick]);

  const recordings = backendId && data?.key === backendId ? data.value : null;
  return { recordings, error, refresh };
}
