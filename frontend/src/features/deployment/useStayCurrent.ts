// Keeps the open topology current while nothing polls it: an idle one may be
// deployed, edited or updated from another tab, by staff or by the agent.
import { useEffect } from 'react';
import { checkOnce } from './statusPolling';

const IDLE_MS = 15_000;

export function useStayCurrent(backendId: string | null): void {
  useEffect(() => {
    if (!backendId) return;
    const look = () => { if (document.visibilityState === 'visible') checkOnce(backendId); };
    look(); // reopened from the library, it may have changed meanwhile
    const timer = setInterval(look, IDLE_MS);
    window.addEventListener('focus', look);
    document.addEventListener('visibilitychange', look);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', look);
      document.removeEventListener('visibilitychange', look);
    };
  }, [backendId]);
}
