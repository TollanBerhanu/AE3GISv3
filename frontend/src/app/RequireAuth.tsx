import { useEffect } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router';
import { useAppStore } from '@/store';
import { restoreSession } from '@/features/auth/actions';
import { ChoosePasswordScreen } from '@/features/auth/ChoosePasswordScreen';
import { installImageRefresh } from '@/features/images/imagePolling';
import { AgentFrame } from '@/features/agent/AgentFrame';
import { ClassNow } from '@/features/class/now/ClassNow';
import { Spinner } from '@/ui';

const RETRY_MS = 3000;

/** Every route but /login: finds out who this tab is signed in as, sends a
 *  signed-out tab to the login page (and back after), asks for a new password
 *  after a temporary one, and only then starts the app-wide refreshers that
 *  call the API. With accounts off it passes straight through. */
export function RequireAuth() {
  const status = useAppStore((s) => s.authStatus);
  const mustChangePassword = useAppStore((s) => !!s.user?.must_change_password);
  const location = useLocation();

  useEffect(() => {
    if (status === 'unknown') void restoreSession();
    if (status !== 'unreachable') return;
    const timer = setInterval(() => void restoreSession(), RETRY_MS);
    return () => clearInterval(timer);
  }, [status]);

  // Image build statuses (palette dots, inspector, Images sheet) stay fresh
  // from one app-wide refresher, once requests can authenticate.
  const ready = status === 'signedIn' && !mustChangePassword;
  useEffect(() => {
    if (ready) installImageRefresh();
  }, [ready]);

  if (status === 'unknown') {
    return (
      <div className="flex h-full items-center justify-center bg-app">
        <Spinner />
      </div>
    );
  }
  if (status === 'unreachable') {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 bg-app px-6 text-center" role="status">
        <Spinner />
        <p className="text-sm font-medium text-fg">Can’t reach the AE3GIS server</p>
        <p className="max-w-sm text-xs text-fg-muted">Your work and running labs are safe. This page comes back by itself once the server answers.</p>
      </div>
    );
  }
  if (status === 'signedOut') {
    const next = `${location.pathname}${location.search}`;
    return <Navigate to={next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`} replace />;
  }
  // A temporary password: the backend refuses everything until it is replaced.
  if (mustChangePassword) return <ChoosePasswordScreen />;
  return (
    <AgentFrame>
      {/* First, so that Tab from the top of the page comes to it first. */}
      <ClassNow />
      <Outlet />
    </AgentFrame>
  );
}
