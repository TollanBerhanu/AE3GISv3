import { useEffect, useId, useRef, useState } from 'react';
import { Check, CircleAlert, Lightbulb, MessageSquare, Network, ShieldCheck, X } from 'lucide-react';
import type { GoalView } from '@/api/client';
import { cn } from '@/lib/cn';
import { Markdown } from '@/features/tutorials/Markdown';
import { Badge, Button, IconButton, Input, Spinner, Textarea, Tooltip } from '@/ui';
import { useAppStore } from '@/store';
import { answerGoal, openHint } from './actions';
import { leaveAnswer, unsentAnswers, useWrittenAnswer, writeAnswer, type AnswerState } from './answers';
import type { Phase } from './model';

export interface GoalCardProps {
  exerciseId: string;
  goal: GoalView;
  number: number;
  phase: Phase;
  /** Nothing says whether it is met until the exercise is submitted. */
  sealed: boolean;
  /** Someone else's work: to read only. */
  locked: boolean;
  checking: boolean;
  /** Someone reads written answers (accounts on). */
  accounts: boolean;
  /** The try in which their instructor said something about it that they haven't read before. */
  news?: number;
}

/** A goal: its number (a tick once met), what to do about it, its hint on
 *  request, and where to answer it. */
export function GoalCard({ exerciseId, goal, number, phase, sealed, locked, checking, accounts, news }: GoalCardProps) {
  const running = phase === 'running';
  const answering = running && !locked && !goal.met && goal.kind !== 'check';
  const [hintShown, setHintShown] = useState(false);
  const showHint = goal.hint && (hintShown || phase === 'submitted');
  const toggleHint = () => {
    if (goal.hint) { setHintShown(!hintShown); return; }
    setHintShown(true);
    void openHint(exerciseId, goal.id);
  };
  // Answered right, its box goes and would take the keyboard with it.
  const card = useRef<HTMLLIElement>(null);
  const wasMet = useRef(goal.met);
  useEffect(() => {
    if (goal.met && !wasMet.current && goal.kind !== 'check' && document.activeElement === document.body) card.current?.focus({ preventScroll: true });
    wasMet.current = goal.met;
  }, [goal.met, goal.kind]);
  const missed = phase === 'submitted' && !goal.met && !goal.lost && goal.outcome !== 'error' && goal.kind !== 'written';
  const waiting = phase === 'submitted' && accounts && goal.kind === 'written' && !!goal.answer && !goal.met && !goal.reviewed;

  return (
    <li ref={card} tabIndex={-1} className={cn('rounded-md border px-2.5 py-2 outline-none focus-visible:ring-2 focus-visible:ring-accent/40', goal.met ? 'border-success/40 bg-success-soft/40' : 'border-border bg-surface-2/40')} data-goal-met={goal.met || undefined} data-news={news}>
      <div className="flex items-start gap-2">
        <Mark goal={goal} number={number} missed={missed} checking={checking && goal.kind === 'check' && (!goal.met || goal.hold)} />
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[13px] leading-snug text-fg"><span className="sr-only">Goal {number}: </span>{goal.title}</p>
        {goal.hold && phase !== 'submitted' ? (
          <Tooltip content="Checked again when you submit">
            <span className="mt-0.5 shrink-0 text-fg-subtle" role="img" aria-label="Checked again when you submit"><ShieldCheck className="size-3.5" /></span>
          </Tooltip>
        ) : null}
        {goal.has_hint && running && !locked ? (
          <IconButton label={showHint ? 'Hide the hint' : goal.hint ? 'Show the hint' : accounts ? 'Show a hint (it costs nothing; your instructor sees that you opened it)' : 'Show a hint (it costs nothing)'} size="icon-xs" className="-my-0.5 -mr-1" variant={showHint ? 'secondary' : 'ghost'} aria-expanded={!!showHint} onClick={toggleHint}><Lightbulb /></IconButton>
        ) : null}
      </div>

      <div className="space-y-2 pl-7 empty:hidden [&>*:first-child]:mt-1.5">
        {goal.kind === 'check' && phase !== 'submitted' && !goal.met && !goal.lost ? <InTheLab goal={goal} sealed={sealed} /> : null}
        {goal.outcome === 'error' && goal.problem ? <p className="text-2xs text-warning">Couldn’t check this{goal.met ? ' again' : ''}: {goal.problem}.</p> : null}
        {goal.lost ? <p className="text-2xs text-warning">You had this one, but it isn’t true any more.</p> : null}
        {missed ? <p className="text-2xs text-fg-muted">{goal.kind === 'check' ? 'Not met' : goal.answer ? 'Not right' : 'Not answered'}</p> : null}
        {showHint ? <Note icon={<Lightbulb />} text={goal.hint!} /> : null}
        {answering ? <Question exerciseId={exerciseId} goal={goal} sealed={sealed} accounts={accounts} /> : goal.kind === 'choice' && goal.choices?.length ? <Picks goal={goal} /> : goal.answer ? (
          <p className="whitespace-pre-wrap break-words text-xs text-fg-muted"><span className="text-fg-subtle">Answer: </span>{goal.answer}</p>
        ) : null}
        {waiting ? <p className="text-2xs text-fg-muted">Your instructor reads this one.</p> : null}
        <FromInstructor goal={goal} news={!!news} />
        {goal.explanation ? <div className="border-t border-border/70 pt-2"><Markdown source={goal.explanation} className="text-xs" /></div> : null}
      </div>
    </li>
  );
}

/** Its number, until there is something to say about it. Never a circle or a
 *  box: nothing here is for clicking. */
function Mark({ goal, number, missed, checking }: { goal: GoalView; number: number; missed: boolean; checking: boolean }) {
  const icon = 'mt-0.5 size-4 shrink-0';
  return (
    <span className="flex w-5 shrink-0 justify-center">
      {checking ? <Spinner className={icon} />
        : goal.lost ? <CircleAlert className={cn(icon, 'text-warning')} aria-label="No longer met" />
          : goal.met ? <Check className={cn(icon, 'text-success')} aria-label="Met" />
            : missed ? <X className={cn(icon, 'text-danger')} aria-hidden />
              : <span className="text-[13px] font-semibold leading-snug tabular-nums text-fg-subtle" aria-hidden>{number}.</span>}
    </span>
  );
}

/** A goal with nothing to fill in says where it is met, and how it went. */
function InTheLab({ goal, sealed }: { goal: GoalView; sealed: boolean }) {
  return (
    <p className="flex items-start gap-1.5 text-2xs text-fg-muted">
      <Network className="mt-px size-3 shrink-0" aria-hidden />
      {goal.outcome === 'unmet' ? 'Not met yet. Keep going in the lab, then check again.' : sealed ? 'Do this in the lab. It’s checked when you submit.' : 'Do this in the lab, then press Check my work.'}
    </p>
  );
}

function Note({ icon, text }: { icon: React.ReactNode; text: string }) {
  return (
    <div className="flex items-start gap-1.5 text-fg-muted [&>svg]:mt-0.5 [&>svg]:size-3.5 [&>svg]:shrink-0">
      {icon}
      <Markdown source={text} className="flex-1 text-xs" />
    </div>
  );
}

/** What their instructor said about a goal, or, without a word, decided. */
export function FromInstructor({ goal, news }: { goal: Pick<GoalView, 'kind' | 'met' | 'comment'> & { reviewed?: boolean }; news?: boolean }) {
  const unsaid = goal.comment ? null
    : goal.met ? (news ? 'They marked this met.' : null)
      : goal.kind === 'written' ? (goal.reviewed || news ? 'They read this. It isn’t there yet.' : null)
        : news ? 'They marked this not met.' : null;
  if (!goal.comment && !unsaid) return null;
  return (
    <div className="rounded-md border-l-2 border-accent bg-accent-soft/50 px-2 py-1.5">
      <p className="flex items-center gap-1.5 text-2xs font-medium text-fg-muted">
        <MessageSquare className="size-3 shrink-0" aria-hidden /> From your instructor {news ? <Badge tone="accent">New</Badge> : null}
      </p>
      {goal.comment ? <Markdown source={goal.comment} className="mt-0.5 text-xs" /> : <p className="mt-0.5 text-xs text-fg">{unsaid}</p>}
    </div>
  );
}

const linesOf = (answer: string | null | undefined) => (answer ?? '').split('\n').filter(Boolean);

/** An answer that saves by itself: what is in the box, and what became of it. */
function useSaved(exerciseId: string, goal: GoalView) {
  const topologyId = useAppStore((s) => s.backendId) ?? '';
  const written = useWrittenAnswer(topologyId, exerciseId, goal.id);
  const goalId = goal.id;
  // The box closes (another exercise, the panel): that is leaving it too.
  useEffect(() => () => leaveAnswer(topologyId, exerciseId, goalId), [topologyId, exerciseId, goalId]);
  return {
    text: written?.text ?? goal.answer ?? '',
    state: written?.state ?? 'saved' as const,
    write: (text: string) => writeAnswer(topologyId, exerciseId, goalId, text),
    leave: () => leaveAnswer(topologyId, exerciseId, goalId),
  };
}

const SAYS: Record<AnswerState, string> = {
  typing: 'Not saved yet',
  sending: 'Saving…',
  saved: 'Saved',
  waiting: 'Not saved: can’t reach the server. Trying again…',
  failed: 'Not saved',
};
function SaveState({ state }: { state: AnswerState }) {
  return <p className={cn('text-2xs', state === 'waiting' || state === 'failed' ? 'text-warning' : 'text-fg-subtle')} role="status">{SAYS[state]}</p>;
}

/** Where to answer. An answer that is compared right away is sent with a
 *  button; one nobody judges yet saves by itself and can be changed. */
function Question({ exerciseId, goal, sealed, accounts }: { exerciseId: string; goal: GoalView; sealed: boolean; accounts: boolean }) {
  if (goal.kind === 'choice') return sealed ? <SavedChoice exerciseId={exerciseId} goal={goal} /> : <Choice exerciseId={exerciseId} goal={goal} />;
  if (goal.kind === 'answer' && !sealed) return <ShortAnswer exerciseId={exerciseId} goal={goal} />;
  return <SavedAnswer exerciseId={exerciseId} goal={goal} placeholder={goal.kind === 'answer' ? 'Your answer' : accounts ? 'Write your answer. Your instructor reads it.' : 'Write your answer'} />;
}

function NotQuite() {
  return <p role="status" className="flex items-center gap-1 text-2xs text-danger"><X className="size-3" aria-hidden /> Not quite. Try again.</p>;
}

function Choices({ goal, picks, onPick }: { goal: GoalView; picks: string[]; onPick: (answer: string) => void }) {
  const name = useId();
  const choices = goal.choices ?? [];
  const pick = (choice: string, on: boolean) => {
    const next = goal.pick_many ? [...picks.filter((c) => c !== choice), ...(on ? [choice] : [])] : [choice];
    onPick(choices.filter((c) => next.includes(c)).join('\n'));
  };
  return (
    <fieldset className="space-y-1">
      <legend className={goal.pick_many ? 'pb-1 text-2xs text-fg-muted' : 'sr-only'}>{goal.pick_many ? 'Pick all that apply' : goal.title}</legend>
      {choices.map((c) => (
        <label key={c} className="flex cursor-pointer items-start gap-2 rounded px-1.5 py-1 text-xs text-fg hover:bg-hover has-[:checked]:bg-active">
          <input
            type={goal.pick_many ? 'checkbox' : 'radio'}
            name={name}
            className="mt-px size-3.5 shrink-0 accent-[var(--accent)]"
            checked={picks.includes(c)}
            onChange={(e) => pick(c, e.target.checked)}
          />
          <span className="min-w-0 break-words">{c}</span>
        </label>
      ))}
    </fieldset>
  );
}

/** Compared right away, so it is sent with a button. */
function Choice({ exerciseId, goal }: { exerciseId: string; goal: GoalView }) {
  const { text, setText, wrong, sending, submit } = useTyped(exerciseId, goal);
  return (
    <form className="space-y-1.5" onSubmit={submit}>
      <Choices goal={goal} picks={linesOf(text)} onPick={setText} />
      <div className="flex items-center gap-2">
        <Button size="sm" type="submit" variant="secondary" disabled={!text || wrong} loading={sending}>Answer</Button>
        {wrong ? <NotQuite /> : null}
      </div>
    </form>
  );
}

/** Saved as it is picked. */
function SavedChoice({ exerciseId, goal }: { exerciseId: string; goal: GoalView }) {
  const { text, state, write, leave } = useSaved(exerciseId, goal);
  return (
    <div className="space-y-1.5">
      <Choices goal={goal} picks={linesOf(text)} onPick={(answer) => { write(answer); leave(); }} />
      {text || state !== 'saved' ? <SaveState state={state} /> : null}
    </div>
  );
}

/** What they picked, among what there was. */
function Picks({ goal }: { goal: GoalView }) {
  const picks = linesOf(goal.answer);
  return (
    <ul className="space-y-0.5 text-xs" aria-label="Choices">
      {goal.choices!.map((c) => (
        <li key={c} className={cn('flex items-start gap-1.5', picks.includes(c) ? 'text-fg' : 'text-fg-subtle')}>
          <span className="w-3.5 shrink-0" aria-hidden>{picks.includes(c) ? '›' : ''}</span>
          <span className="min-w-0 break-words">{c}{picks.includes(c) ? <span className="text-fg-subtle"> (your answer)</span> : null}</span>
        </li>
      ))}
    </ul>
  );
}

/** An answer sent with a button: what they typed, until it is sent. */
function useTyped(exerciseId: string, goal: GoalView) {
  const key = `${useAppStore.getState().backendId ?? ''}/${exerciseId}/${goal.id}`;
  const [typed, hold] = useState<string | null>(() => unsentAnswers.get(key) ?? null);
  const setTyped = (text: string) => { hold(text); unsentAnswers.set(key, text); }; // a reload leaves it
  const [sending, setSending] = useState(false);
  const text = typed ?? goal.answer ?? '';
  // "Not quite" is about what was sent, not what is being typed.
  const wrong = goal.outcome === 'unmet' && text.trim() === goal.answer;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim() || wrong || sending) return;
    setSending(true);
    if (await answerGoal(exerciseId, goal.id, text)) {
      if (unsentAnswers.get(key) === text) unsentAnswers.delete(key);
      hold((now) => (now === text ? null : now));
    }
    setSending(false);
  };
  return { text, setText: setTyped, wrong, sending, submit: (e: React.FormEvent) => void submit(e) };
}

function ShortAnswer({ exerciseId, goal }: { exerciseId: string; goal: GoalView }) {
  const { text, setText, wrong, sending, submit } = useTyped(exerciseId, goal);
  return (
    <form className="space-y-1" onSubmit={submit}>
      <div className="flex items-center gap-1.5">
        <Input className="h-7 text-xs" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="Your answer" aria-label={`Answer: ${goal.title}`} aria-invalid={wrong || undefined} />
        <Button size="sm" type="submit" variant="secondary" disabled={!text.trim() || wrong} loading={sending}>Answer</Button>
      </div>
      {wrong ? <NotQuite /> : null}
    </form>
  );
}

/** Saved when they pause and when they leave the box; emptied, the answer is taken back. */
function SavedAnswer({ exerciseId, goal, placeholder }: { exerciseId: string; goal: GoalView; placeholder: string }) {
  const { text, state, write, leave } = useSaved(exerciseId, goal);
  const box = { value: text, onBlur: leave, placeholder, 'aria-label': `Answer: ${goal.title}` };
  return (
    <div className="space-y-1">
      {goal.kind === 'answer'
        ? <Input className="h-7 text-xs" maxLength={500} {...box} onChange={(e) => write(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') leave(); }} />
        : <Textarea className="min-h-20 text-xs" maxLength={8000} {...box} onChange={(e) => write(e.target.value)} />}
      {text.trim() || state !== 'saved' ? <SaveState state={state} /> : null}
    </div>
  );
}
