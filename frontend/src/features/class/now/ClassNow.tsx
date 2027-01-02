import { useEffect, useRef } from 'react';
import { Dialog as RDialog } from 'radix-ui';
import { Megaphone, Pause } from 'lucide-react';
import type { ClassNow as Now } from '@/api/client';
import { cn } from '@/lib/cn';
import { useIsStudent } from '@/lib/permissions';
import { ago } from '@/lib/time';
import { Button } from '@/ui';
import { LAYER } from '@/ui/layers';
import { signOut } from '@/features/auth/actions';
import { followClass, newsRead, useClassNow } from './listen';

const WHY_MS = 5 * 60_000;

/** What a student hears from their instructor on whatever page they are. */
export function ClassNow() {
  const student = useIsStudent();
  useEffect(() => (student ? followClass() : undefined), [student]);
  if (!student) return null;
  return (
    <>
      <News />
      <PausedScreen />
    </>
  );
}

/** Who stopped their lab, and what became of their work in it. */
function stoppedText({ name, saved, by_instructor }: Now['stopped'][number]): string {
  return `${by_instructor ? 'Your instructor' : 'An admin'} stopped your lab “${name}”. ${saved
    ? 'It was saved first: Resume goes on where you were.'
    : 'It was not saved, so what you did inside its devices since you started it is gone.'}`;
}

/** What they haven't read yet, over the page until they close it. */
function News() {
  const { messages, stopped, seen, stopsSeen } = useClassNow();
  const fresh = [
    ...messages.filter((m) => m.id > seen).map((m) => ({ id: m.id, text: m.text, from: `Your instructor${m.to_you ? ', to you' : ''}`, at: m.at })),
    ...stopped.filter((s) => s.at > stopsSeen).map((s) => ({ id: s.id, text: stoppedText(s), from: null, at: s.at })),
  ].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  return (
    <div role="status" className={cn('pointer-events-none fixed inset-x-0 top-14 flex justify-center px-4', LAYER.palette)}>
      {fresh.length ? (
        <div className="pointer-events-auto flex w-full max-w-md items-start gap-3 rounded-xl border border-accent/40 bg-elevated p-3 shadow-lg animate-pop">
          <Megaphone className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
          <div className="flex min-w-0 flex-1 flex-col gap-2">
            {fresh.map((m) => (
              <div key={m.id} className="min-w-0">
                <p className="whitespace-pre-wrap break-words text-[13px] text-fg">{m.text}</p>
                <p className="mt-0.5 text-2xs text-fg-muted">{m.from ? `${m.from} · ` : ''}{ago(m.at)}</p>
              </div>
            ))}
          </div>
          <Button size="xs" variant="secondary" onClick={newsRead}>Got it</Button>
        </div>
      ) : null}
    </div>
  );
}

/** Nothing can be done until the class goes on: what is on the screen is the instructor. */
function PausedScreen() {
  const pausedAt = useClassNow((s) => s.paused_at ?? null);
  const latest = useClassNow((s) => s.messages[0]);
  const screen = useRef<HTMLDivElement>(null);
  const stay = (e: Event) => e.preventDefault();
  // What they were told when it began, not something from hours ago.
  const why = pausedAt && latest && Date.parse(latest.at) > Date.parse(pausedAt) - WHY_MS ? latest : null;
  return (
    <RDialog.Root open={!!pausedAt}>
      <RDialog.Portal>
        <RDialog.Overlay className={cn('fixed inset-0 bg-app/85 backdrop-blur-sm animate-fade', LAYER.pause)} />
        <RDialog.Content
          ref={screen}
          tabIndex={-1}
          // Not on "Sign out": they may be typing in a terminal, and the next key is Enter.
          onOpenAutoFocus={(e) => { e.preventDefault(); screen.current?.focus(); }}
          onEscapeKeyDown={stay}
          onInteractOutside={stay}
          className={cn('fixed inset-0 flex flex-col items-center justify-center gap-3 px-6 text-center outline-none', LAYER.pause)}
        >
          <Pause className="size-8 text-accent" aria-hidden />
          <RDialog.Title className="text-lg font-semibold text-fg">Your instructor paused the class</RDialog.Title>
          <RDialog.Description className="max-w-sm text-[13px] text-fg-muted">
            Your lab and the clock of your exercise stand still, and nothing is lost. This goes away by itself when the class goes on.
          </RDialog.Description>
          {why ? <p className="mt-2 max-w-md whitespace-pre-wrap break-words rounded-lg border border-border bg-surface px-4 py-2 text-[13px] text-fg">{why.text}</p> : null}
          <Button size="sm" variant="ghost" className="mt-2" onClick={() => void signOut()}>Sign out</Button>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
