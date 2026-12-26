import { useState } from 'react';
import { Check, Circle, CircleAlert, Lightbulb, MessageSquare, ShieldCheck, X } from 'lucide-react';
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
  /** Someone else's work: to read only. */
  locked: boolean;
  checking: boolean;
  /** Someone reads written answers (accounts on). */
  accounts: boolean;
}

/** A goal: whether it is met, its hint on request, and where to answer it. */
export function GoalCard({ exerciseId, goal, number, phase, locked, checking, accounts }: GoalCardProps) {
  const running = phase === 'running';
  const answering = running && !locked && !goal.met && goal.kind !== 'check';
  const [hintShown, setHintShown] = useState(false);
  const showHint = goal.hint && (hintShown || phase === 'submitted');
  const toggleHint = () => {
    if (goal.hint) { setHintShown(!hintShown); return; }
    setHintShown(true);
    void openHint(exerciseId, goal.id);
  };
  const waiting = phase === 'submitted' && accounts && goal.kind === 'written' && !!goal.answer && !goal.met && !goal.comment;

  return (
    <li className={cn('rounded-md border px-2.5 py-2', goal.met ? 'border-success/40 bg-success-soft/40' : 'border-border bg-surface-2/40')} data-goal-met={goal.met || undefined}>
      <div className="flex items-start gap-2">
        <Mark goal={goal} checking={checking && goal.kind === 'check' && (!goal.met || goal.hold)} />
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

      <div className="space-y-2 pl-6 empty:hidden [&>*:first-child]:mt-1.5">
        {goal.outcome === 'error' && goal.problem ? <p className="text-2xs text-warning">Couldn’t check this{goal.met ? ' again' : ''}: {goal.problem}.</p> : null}
        {goal.lost ? <p className="text-2xs text-warning">You had this one, but it isn’t true any more.</p> : null}
        {goal.outcome === 'unmet' && !goal.met && !goal.lost && goal.kind === 'check' ? <p className="text-2xs text-fg-muted">Not met yet.</p> : null}
        {showHint ? <Note icon={<Lightbulb />} text={goal.hint!} /> : null}
        {answering ? (
          goal.kind === 'answer' ? <ShortAnswer exerciseId={exerciseId} goal={goal} /> : <WrittenAnswer exerciseId={exerciseId} goal={goal} accounts={accounts} />
        ) : goal.answer ? (
          <p className="whitespace-pre-wrap break-words text-xs text-fg-muted"><span className="text-fg-subtle">Answer: </span>{goal.answer}</p>
        ) : null}
        {waiting ? <p className="text-2xs text-fg-muted">Your instructor reads this one.</p> : null}
        {goal.comment ? <Note icon={<MessageSquare />} text={goal.comment} label="From your instructor" /> : null}
        {goal.explanation ? <div className="border-t border-border/70 pt-2"><Markdown source={goal.explanation} className="text-xs" /></div> : null}
      </div>
    </li>
  );
}

function Mark({ goal, checking }: { goal: GoalView; checking: boolean }) {
  if (checking) return <Spinner className="mt-0.5 size-4 shrink-0" />;
  if (goal.lost) return <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-label="No longer met" />;
  if (goal.met) return <Check className="mt-0.5 size-4 shrink-0 text-success" aria-label="Met" />;
  return <Circle className="mt-0.5 size-4 shrink-0 text-fg-subtle" aria-label="Not met" />;
}

function Note({ icon, text, label }: { icon: React.ReactNode; text: string; label?: string }) {
  return (
    <div className="flex items-start gap-1.5 text-fg-muted [&>svg]:mt-0.5 [&>svg]:size-3.5 [&>svg]:shrink-0" aria-label={label}>
      {icon}
      <Markdown source={text} className="flex-1 text-xs" />
    </div>
  );
}

function ShortAnswer({ exerciseId, goal }: { exerciseId: string; goal: GoalView }) {
  const [text, setText] = useState(goal.answer ?? '');
  const [sending, setSending] = useState(false);
  // "Not quite" is about what was sent, not what is being typed.
  const wrong = goal.outcome === 'unmet' && text.trim() === goal.answer;
  const send = async () => {
    if (!text.trim() || sending || wrong) return;
    setSending(true);
    try { await answerGoal(exerciseId, goal.id, text); } finally { setSending(false); }
  };
  return (
    <form className="space-y-1" onSubmit={(e) => { e.preventDefault(); void send(); }}>
      <div className="flex items-center gap-1.5">
        <Input className="h-7 text-xs" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="Your answer" aria-label={`Answer: ${goal.title}`} aria-invalid={wrong || undefined} />
        <Button size="sm" type="submit" variant="secondary" disabled={!text.trim() || wrong} loading={sending}>Answer</Button>
      </div>
      {wrong ? <p role="status" className="flex items-center gap-1 text-2xs text-danger"><X className="size-3" aria-hidden /> Not quite. Try again.</p> : null}
    </form>
  );
}

/** Saved when they leave the box, so submitting never loses what was written. */
function WrittenAnswer({ exerciseId, goal, accounts }: { exerciseId: string; goal: GoalView; accounts: boolean }) {
  const [text, setText] = useState(goal.answer ?? '');
  const [sending, setSending] = useState(false);
  const unsaved = !!text.trim() && text.trim() !== (goal.answer ?? '');
  const send = async () => {
    if (!unsaved || sending) return;
    setSending(true);
    try { await answerGoal(exerciseId, goal.id, text); } finally { setSending(false); }
  };
  return (
    <div className="space-y-1">
      <Textarea className="min-h-20 text-xs" value={text} maxLength={8000} onChange={(e) => setText(e.target.value)} onBlur={() => void send()} placeholder={accounts ? 'Write your answer. Your instructor reads it.' : 'Write your answer'} aria-label={`Answer: ${goal.title}`} />
      {text.trim() ? <p className="text-2xs text-fg-subtle" role="status">{sending ? 'Saving…' : unsaved ? 'Not saved yet' : 'Saved'}</p> : null}
    </div>
  );
}
