import { useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { Dialog as RDialog } from 'radix-ui';
import { CircleStop, ClipboardCheck, Hand, Megaphone, Pause } from 'lucide-react';
import type { ClassNow as Now, Feedback } from '@/api/client';
import { cn } from '@/lib/cn';
import { useIsStudent } from '@/lib/permissions';
import { ago } from '@/lib/time';
import { Button } from '@/ui';
import { LAYER } from '@/ui/layers';
import { useReturnFocus } from '@/ui/returnFocus';
import { signOut } from '@/features/auth/actions';
import { loadExercises, openExercisesPanel } from '@/features/exercises/actions';
import { useAppStore } from '@/store';
import { feedbackRead, followClass, handsRead, messagesRead, stopsRead, useClassNow } from './listen';

const WHY_MS = 5 * 60_000;
const STAFF_POLL_MS = 15_000;

/** What a student hears from their instructor on whatever page they are; staff that one of
 *  theirs asks for help, and that an admin stopped their lab. */
export function ClassNow() {
  const student = useIsStudent();
  const staff = useAppStore((s) => s.authRequired === true && !!s.user && s.user.role !== 'student');
  useEffect(() => (student ? followClass() : staff ? followClass(STAFF_POLL_MS) : undefined), [student, staff]);
  if (!student && !staff) return null;
  return (
    <>
      <div role="status" className={cn('pointer-events-none fixed inset-x-0 top-14 flex flex-col items-center gap-2 px-4', LAYER.palette)}>
        <NewMessages />
        <StoppedLabs />
        <RaisedHands />
        <NewFeedback />
      </div>
      <PausedScreen />
    </>
  );
}

/** Over the page until they close it. */
function News({ icon, onRead, children }: { icon: React.ReactNode; onRead: () => void; children: React.ReactNode }) {
  return (
    <div
      onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); onRead(); } }}
      className="pointer-events-auto flex w-full max-w-md items-start gap-3 rounded-xl border border-accent/40 bg-elevated p-3 shadow-lg animate-pop [&>svg]:mt-0.5 [&>svg]:size-4 [&>svg]:shrink-0 [&>svg]:text-accent"
    >
      {icon}
      <div className="flex min-w-0 flex-1 flex-col gap-2">{children}</div>
      <Button size="xs" variant="secondary" onClick={onRead}>Got it</Button>
    </div>
  );
}

/** What they haven't read yet. */
function NewMessages() {
  const messages = useClassNow((s) => s.messages);
  const seen = useClassNow((s) => s.seen);
  const fresh = messages.filter((m) => m.id > seen).reverse();
  if (!fresh.length) return null;
  return (
    <News icon={<Megaphone aria-hidden />} onRead={messagesRead}>
      {fresh.map((m) => (
        <div key={m.id} className="min-w-0">
          <p className="whitespace-pre-wrap break-words text-[13px] text-fg">{m.text}</p>
          <p className="mt-0.5 text-2xs text-fg-muted">Your instructor{m.to_you ? ', to you' : ''} · {ago(m.at)}</p>
        </div>
      ))}
    </News>
  );
}

/** Who stopped their lab, and what became of their work in it. */
function stoppedText({ name, saved, by_instructor }: Now['stopped'][number]): string {
  return `${by_instructor ? 'Your instructor' : 'An admin'} stopped your lab “${name}”. ${saved
    ? 'It was saved first: Resume goes on where you were.'
    : 'It was not saved, so what you did inside its devices since you started it is gone.'}`;
}

/** Their labs that somebody else stopped. */
function StoppedLabs() {
  const stopped = useClassNow((s) => s.stopped);
  const seen = useClassNow((s) => s.stopsSeen);
  const fresh = stopped.filter((s) => s.at > seen).reverse();
  if (!fresh.length) return null;
  return (
    <News icon={<CircleStop aria-hidden />} onRead={stopsRead}>
      {fresh.map((s) => (
        <div key={s.id} className="min-w-0">
          <p className="break-words text-[13px] text-fg">{stoppedText(s)}</p>
          <p className="mt-0.5 text-2xs text-fg-muted">{ago(s.at)}</p>
        </div>
      ))}
    </News>
  );
}

/** To their instructor, wherever they are but on the page that says it anyway. */
function RaisedHands() {
  const hands = useClassNow((s) => s.hands ?? NOBODY);
  const seen = useClassNow((s) => s.handsSeen);
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const live = pathname === '/' && new URLSearchParams(search).get('live') === '1';
  const fresh = hands.filter((h) => h.at > seen);
  if (!fresh.length || live) return null;
  return (
    <News icon={<Hand aria-hidden />} onRead={handsRead}>
      <p className="break-words text-[13px] text-fg">{fresh.map((h) => h.username).join(', ')} ask{fresh.length === 1 ? 's' : ''} for your help.</p>
      <p className="flex items-center gap-2 text-2xs text-fg-muted">
        {ago(fresh[0].at)}
        <Button size="xs" variant="ghost" className="text-accent" onClick={() => { handsRead(); void navigate('/?s=students&live=1'); }}>Show</Button>
      </p>
    </News>
  );
}
const NOBODY: NonNullable<Now['hands']> = [];

const SHOWN = 3;

/** Their instructor went through something they handed in. */
function NewFeedback() {
  const feedback = useClassNow((s) => s.feedback);
  const navigate = useNavigate();
  const inEditor = useLocation().pathname.startsWith('/t/');
  if (!feedback.length) return null;
  const show = async (f: Feedback) => {
    const { backendId, sourceId } = useAppStore.getState();
    // Leaving the editor doesn't forget what was open in it.
    if (!inEditor || !backendId || sourceId !== f.topology_id) { // their copy of it opens on what is new
      void navigate(`/t/${encodeURIComponent(f.topology_id)}`);
      return;
    }
    await loadExercises(backendId); // with what was said
    openExercisesPanel(f.exercise_id);
    useClassNow.setState({ showing: { exerciseId: f.exercise_id, number: f.number } });
    void feedbackRead([f]);
  };
  return (
    <News icon={<ClipboardCheck aria-hidden />} onRead={() => void feedbackRead(feedback)}>
      {feedback.slice(0, SHOWN).map((f) => (
        <div key={`${f.exercise_id}/${f.number}`} className="min-w-0">
          <p className="break-words text-[13px] text-fg">Your instructor looked at your work on “{f.title}”{f.number > 1 || feedback.some((x) => x !== f && x.exercise_id === f.exercise_id) ? `, try ${f.number}` : ''}.</p>
          <p className="mt-0.5 flex items-center gap-2 text-2xs text-fg-muted">
            {[f.met != null ? `${f.met} of ${f.total} goals met` : null, f.comments ? `${f.comments} comment${f.comments === 1 ? '' : 's'}` : null, ago(f.at)].filter(Boolean).join(' · ')}
            <Button size="xs" variant="ghost" className="text-accent" onClick={() => void show(f)}>Show</Button>
          </p>
        </div>
      ))}
      {feedback.length > SHOWN ? <p className="text-2xs text-fg-muted">And {feedback.length - SHOWN} more in your lessons.</p> : null}
    </News>
  );
}

/** Nothing can be done until the class goes on: what is on the screen is the instructor. */
function PausedScreen() {
  const pausedAt = useClassNow((s) => s.paused_at ?? null);
  const latest = useClassNow((s) => s.messages[0]);
  const screen = useRef<HTMLDivElement>(null);
  const focus = useReturnFocus();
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
          onOpenAutoFocus={(e) => { focus.remember(); e.preventDefault(); screen.current?.focus(); }}
          onCloseAutoFocus={focus.giveBack}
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
