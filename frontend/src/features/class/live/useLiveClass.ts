import { useCallback, useEffect, useRef, useState } from 'react';
import * as api from '@/api/client';
import { toast } from '@/ui';
import { labsUp } from './model';

const POLL_MS = 5000;

/** The class at work, looked at every few seconds while it is on screen, and what its
 *  instructor can do for all of it at once. */
export function useLiveClass(instructor: string | null) {
  const [loaded, setData] = useState<{ of: string | null; data: api.LiveClass } | null>(null);
  const [busy, setBusy] = useState<'pause' | 'say' | 'stop' | null>(null);
  const failed = useRef(false); // one toast per outage
  const asked = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++asked.current;
    try {
      const data = await api.getLiveClass(instructor);
      // A slower, older answer must not undo what was done since.
      if (mine === asked.current) setData({ of: instructor, data });
      failed.current = false;
    } catch (err) {
      if (!failed.current) toast.error('Could not load the class', { description: api.errorMessage(err) });
      failed.current = true;
    }
  }, [instructor]);

  useEffect(() => {
    const look = () => { if (!document.hidden) void refresh(); };
    look();
    const timer = setInterval(look, POLL_MS);
    document.addEventListener('visibilitychange', look);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', look); };
  }, [refresh]);

  const act = async (what: typeof busy, fn: () => Promise<void>, failure: string): Promise<boolean> => {
    setBusy(what);
    try {
      await fn();
      return true;
    } catch (err) {
      toast.error(failure, { description: api.errorMessage(err) });
      return false;
    } finally {
      setBusy(null);
      void refresh();
    }
  };

  return {
    data: loaded && loaded.of === instructor ? loaded.data : null,
    busy,
    say: (text: string, student: string | null) =>
      act('say', async () => { await api.sayToClass(text, student, instructor); }, 'Could not send it'),
    takeBack: (id: number) => act(null, () => api.takeBackMessage(id, instructor), 'Could not take it back'),
    helped: (student: string) => act(null, () => api.markHelped(student, instructor), 'Could not change it'),
    pause: (paused: boolean) =>
      act('pause', async () => {
        const { problems } = await api.pauseClass(paused, instructor);
        if (problems.length) {
          toast.warning(paused ? 'Some labs are still running' : 'Some labs did not go on', { description: `${problems.join(', ')}. ${paused ? 'Their students can’t work in them.' : 'Destroy and deploy them again.'}` });
        }
      }, paused ? 'Could not pause the class' : 'Could not let the class go on'),
    stopLabs: (save: boolean) =>
      act('stop', async () => {
        const { stopping: labs } = await api.stopClassLabs(save, instructor);
        toast.success(labs ? `Stopping ${labs} lab${labs === 1 ? '' : 's'}` : 'No labs to stop', { description: labs ? 'A few at a time; the list shows which are left.' : undefined });
      }, 'Could not stop the labs'),
    running: loaded ? labsUp(loaded.data) : 0,
  };
}

export type LiveClassState = ReturnType<typeof useLiveClass>;
