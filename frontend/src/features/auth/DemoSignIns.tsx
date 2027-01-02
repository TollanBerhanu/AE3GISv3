import { useState } from 'react';
import { useNavigate } from 'react-router';
import { ArrowRight, GraduationCap, Presentation, Settings2 } from 'lucide-react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { Spinner } from '@/ui';
import { signIn } from './actions';

const ROLES = {
  instructor: { label: 'An instructor', Icon: Presentation },
  student: { label: 'A student', Icon: GraduationCap },
  admin: { label: 'The admin', Icon: Settings2 },
};

/** The demo's sign-in: who to look around as, one click each. */
export function DemoSignIns({ next }: { next: string }) {
  const people = useAppStore((s) => s.demo);
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!people) return null;

  const enter = async (p: api.DemoSignIn) => {
    setBusy(p.username);
    setError(null);
    try {
      await signIn(p.username, p.password, false);
      void navigate(next, { replace: true });
    } catch (err) {
      setError(api.errorMessage(err, 'Could not sign in'));
      setBusy(null);
    }
  };

  return (
    <section aria-label="Look around" className="mb-6 flex flex-col gap-2 border-b border-border pb-6">
      <h1 className="text-base font-semibold">Look around</h1>
      <p className="mb-2 text-xs text-fg-muted">
        This is a demo with a small class under way. Labs are simulated, and everything starts afresh when the demo restarts.
      </p>
      {people.map((p) => {
        const { label, Icon } = ROLES[p.role];
        return (
          <button
            key={p.username}
            type="button"
            disabled={busy !== null}
            onClick={() => void enter(p)}
            className="group flex cursor-pointer items-center gap-3 rounded-lg border border-border bg-surface px-3 py-2.5 text-left outline-none hover:border-border-strong hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60"
          >
            <Icon className="size-4 shrink-0 text-accent" />
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{label}</span>
              <span className="block text-xs text-fg-muted">{p.about}</span>
            </span>
            {busy === p.username ? <Spinner /> : <ArrowRight className="size-4 shrink-0 text-fg-subtle group-hover:text-fg" />}
          </button>
        );
      })}
      {error ? <p role="alert" className="text-xs text-danger">{error}</p> : null}
    </section>
  );
}
