import { useId, useRef, useState } from 'react';
import { Check, CircleAlert, Lightbulb, MessageSquare, Network, ShieldCheck, X } from 'lucide-react';
import type { GoalView } from '@/api/client';
import { cn } from '@/lib/cn';
import { Markdown } from '@/features/tutorials/Markdown';
import { Button, IconButton, Input, Spinner, Textarea, Tooltip } from '@/ui';
import { answerGoal, openHint } from './actions';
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
}

/** A goal: its number (a tick once met), what to do about it, its hint on
 *  request, and where to answer it. */
export function GoalCard({ exerciseId, goal, number, phase, sealed, locked, checking, accounts }: GoalCardProps) {
  const running = phase === 'running';
  const answering = running && !locked && !goal.met && goal.kind !== 'check';
  const [hintShown, setHintShown] = useState(false);
  const showHint = goal.hint && (hintShown || phase === 'submitted');
  const toggleHint = () => {
    if (goal.hint) { setHintShown(!hintShown); return; }
    setHintShown(true);
    void openHint(exerciseId, goal.id);
  };
  const missed = phase === 'submitted' && !goal.met && !goal.lost && goal.outcome !== 'error' && goal.kind !== 'written';
  const waiting = phase === 'submitted' && accounts && goal.kind === 'written' && !!goal.answer && !goal.met && !goal.comment;

  return (
    <li className={cn('rounded-md border px-2.5 py-2', goal.met ? 'border-success/40 bg-success-soft/40' : 'border-border bg-surface-2/40')} data-goal-met={goal.met || undefined}>
      <div className="flex items-start gap-2">
        <Mark goal={goal} number={number} missed={missed} checking={checking && goal.kind === 'check' && (!goal.met || goal.hold)} />
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[13px] leading-snug text-fg"><span className="sr-only">Goal {number}: </span>{goal.title}</p>
        {goal.hold && phase !== 'submitted' ? (
          <Tooltip content="Checked again when you submit">
            <span className="mt-0.5 shrink-0 text-fg-subtle" role="img" aria-label="Checked again when you submit"><ShieldCheck className="size-3.5" /></span>
          </Tooltip>
        ) : null}
        {goal.has_hint && running && !locked ? (
          <IconButton label={showHint ? 'Hide the hint' : 'Show a hint'} size="icon-xs" className="-my-0.5 -mr-1" variant={showHint ? 'secondary' : 'ghost'} aria-expanded={!!showHint} onClick={toggleHint}><Lightbulb /></IconButton>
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
        {goal.comment ? <Note icon={<MessageSquare />} text={goal.comment} label="From your instructor" /> : null}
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

function Note({ icon, text, label }: { icon: React.ReactNode; text: string; label?: string }) {
  return (
    <div className="flex items-start gap-1.5 text-fg-muted [&>svg]:mt-0.5 [&>svg]:size-3.5 [&>svg]:shrink-0" aria-label={label}>
      {icon}
      <Markdown source={text} className="flex-1 text-xs" />
    </div>
  );
}

const linesOf = (answer: string | null | undefined) => (answer ?? '').split('\n').filter(Boolean);

/** Sends one answer at a time, so the one given last is the one that is kept. */
function useSend(exerciseId: string, goalId: string) {
  const [sending, setSending] = useState(false);
  const busy = useRef(false);
  const next = useRef<string | null>(null);
  const send = async (text: string) => {
    next.current = text;
    if (busy.current) return;
    busy.current = true;
    setSending(true);
    try {
      while (next.current !== null) {
        const now: string = next.current;
        next.current = null;
        await answerGoal(exerciseId, goalId, now);
      }
    } finally {
      busy.current = false;
      setSending(false);
    }
  };
  return { sending, send };
}

function SaveState({ sending, saved }: { sending: boolean; saved: boolean }) {
  return <p className="text-2xs text-fg-subtle" role="status">{sending ? 'Saving…' : saved ? 'Saved' : 'Not saved yet'}</p>;
}

/** Where to answer. An answer that is compared right away is sent with a
 *  button; one nobody judges yet saves by itself and can be changed. */
function Question({ exerciseId, goal, sealed, accounts }: { exerciseId: string; goal: GoalView; sealed: boolean; accounts: boolean }) {
  if (goal.kind === 'choice') return <Choice exerciseId={exerciseId} goal={goal} sealed={sealed} />;
  if (goal.kind === 'answer' && !sealed) return <ShortAnswer exerciseId={exerciseId} goal={goal} />;
  return <SavedAnswer exerciseId={exerciseId} goal={goal} placeholder={goal.kind === 'answer' ? 'Your answer' : accounts ? 'Write your answer. Your instructor reads it.' : 'Write your answer'} />;
}

function NotQuite() {
  return <p role="status" className="flex items-center gap-1 text-2xs text-danger"><X className="size-3" aria-hidden /> Not quite. Try again.</p>;
}

function Choice({ exerciseId, goal, sealed }: { exerciseId: string; goal: GoalView; sealed: boolean }) {
  const name = useId();
  const [picks, setPicks] = useState(() => linesOf(goal.answer));
  const { sending, send } = useSend(exerciseId, goal.id);
  const choices = goal.choices ?? [];
  const answer = choices.filter((c) => picks.includes(c)).join('\n');
  // "Not quite" is about what was sent, not what is ticked since.
  const wrong = goal.outcome === 'unmet' && answer === goal.answer;
  const pick = (choice: string, on: boolean) => {
    const next = goal.pick_many ? [...picks.filter((c) => c !== choice), ...(on ? [choice] : [])] : [choice];
    setPicks(next);
    if (sealed) void send(choices.filter((c) => next.includes(c)).join('\n'));
  };
  return (
    <form className="space-y-1.5" onSubmit={(e) => { e.preventDefault(); if (answer && !wrong && !sending) void send(answer); }}>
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
      {sealed ? (
        answer || goal.answer ? <SaveState sending={sending} saved={answer === (goal.answer ?? '')} /> : null
      ) : (
        <div className="flex items-center gap-2">
          <Button size="sm" type="submit" variant="secondary" disabled={!answer || wrong} loading={sending}>Answer</Button>
          {wrong ? <NotQuite /> : null}
        </div>
      )}
    </form>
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

function ShortAnswer({ exerciseId, goal }: { exerciseId: string; goal: GoalView }) {
  const [text, setText] = useState(goal.answer ?? '');
  const { sending, send } = useSend(exerciseId, goal.id);
  // "Not quite" is about what was sent, not what is being typed.
  const wrong = goal.outcome === 'unmet' && text.trim() === goal.answer;
  return (
    <form className="space-y-1" onSubmit={(e) => { e.preventDefault(); if (text.trim() && !sending && !wrong) void send(text); }}>
      <div className="flex items-center gap-1.5">
        <Input className="h-7 text-xs" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="Your answer" aria-label={`Answer: ${goal.title}`} aria-invalid={wrong || undefined} />
        <Button size="sm" type="submit" variant="secondary" disabled={!text.trim() || wrong} loading={sending}>Answer</Button>
      </div>
      {wrong ? <NotQuite /> : null}
    </form>
  );
}

/** Saved when they leave the box, so submitting never loses what was written;
 *  emptied, the answer is taken back. */
function SavedAnswer({ exerciseId, goal, placeholder }: { exerciseId: string; goal: GoalView; placeholder: string }) {
  const [text, setText] = useState(goal.answer ?? '');
  const { sending, send } = useSend(exerciseId, goal.id);
  const unsaved = text.trim() !== (goal.answer ?? '');
  const save = () => { if (unsaved || sending) void send(text); };
  const box = { value: text, onBlur: save, placeholder, 'aria-label': `Answer: ${goal.title}` };
  return (
    <div className="space-y-1">
      {goal.kind === 'answer'
        ? <Input className="h-7 text-xs" maxLength={500} {...box} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') save(); }} />
        : <Textarea className="min-h-20 text-xs" maxLength={8000} {...box} onChange={(e) => setText(e.target.value)} />}
      {text.trim() || unsaved ? <SaveState sending={sending} saved={!unsaved} /> : null}
    </div>
  );
}
