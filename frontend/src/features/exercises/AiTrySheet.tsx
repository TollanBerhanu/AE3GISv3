import { useEffect, useRef, useState } from 'react';
import { Check, ChevronRight, CircleHelp, Minus, Play, RotateCcw, Square, TriangleAlert, X } from 'lucide-react';
import type { AiTry, ExerciseView } from '@/api/client';
import { cn } from '@/lib/cn';
import { ago } from '@/lib/time';
import { useAppStore } from '@/store';
import { AgentMark } from '@/features/agent/AgentMark';
import { askAgent } from '@/features/agent/actions';
import { Badge, Button, Sheet, Spinner } from '@/ui';
import { closeAiTry, startAiTry, stopAiTry, useAiTry } from './aiTry';
import { span } from './model';

type Goal = AiTry['goals'][number];
type Step = AiTry['steps'][number];

const STAGE: Record<AiTry['stage'], string> = {
  deploy: 'Deploying a lab for it…',
  setup: 'Preparing its lab for the exercise…',
  work: 'Working on the exercise…',
  submit: 'Handing in…',
  done: '',
};
/** How it ended, unless it handed in by itself. */
const ENDED: Partial<Record<NonNullable<AiTry['ended']>, string>> = {
  limit: 'It ran out of time or steps, so its work was handed in as it was.',
  silent: 'It stopped before it reported back, so its work was handed in as it was.',
  stopped: 'You stopped it. This is how far it got.',
};

/** An AI with a student's view tries the exercise in a lab of its own, and tells its author
 *  which goals it met and which words left it guessing. */
export function AiTrySheet({ view }: { view: ExerciseView }) {
  const known = useAiTry((s) => view.id in s.byId);
  const t = useAiTry((s) => s.byId[view.id] ?? null);
  const dirty = useAppStore((s) => s.dirty);
  const [starting, setStarting] = useState(false);
  const start = async () => {
    setStarting(true);
    await startAiTry(view.id, view.title);
    setStarting(false);
  };
  const begin = (again: boolean) => (
    <Button size="sm" variant={again ? 'secondary' : 'primary'} loading={starting} onClick={() => void start()}>
      {again ? <><RotateCcw /> Try again</> : <><Play /> Start</>}
    </Button>
  );
  return (
    <Sheet
      open
      onOpenChange={(open) => { if (!open) closeAiTry(); }}
      title="AI student"
      description={view.title}
      size="560px"
      headerAction={t?.running
        ? <Button size="sm" variant="secondary" onClick={() => void stopAiTry(view.id)}><Square /> Stop</Button>
        : t ? begin(true) : null}
    >
      {!known ? <div className="flex h-40 items-center justify-center"><Spinner /></div> : (
        <div className="space-y-4">
          {dirty && !t?.running ? <p className="rounded-md bg-info-soft px-2.5 py-1.5 text-xs text-info">You have unsaved changes. It works with what is saved.</p> : null}
          {!t ? (
            <div className="space-y-3 text-sm text-fg-muted">
              <p>An AI works through this exercise as one of your students would, in a lab of its own that is deployed for this and removed afterwards. It sees the instructions, the goals and the tutorials, never your checks, answers or unopened hints.</p>
              <p>You then read which goals it met, where it got stuck and which words left it guessing. It often takes only a minute or two, and you can go on working meanwhile.</p>
              <p className="text-xs">It reads more patiently than most students do: what confuses it will confuse them too, but they may also stumble where it didn’t.</p>
              {begin(false)}
            </div>
          ) : t.running ? <AtWork t={t} /> : (
            <>
              <Report t={t} />
              {t.goals.some((g) => (g.verdict && g.verdict !== 'clear') || (!g.met && !awaitsReading(g))) ? (
                <Button size="sm" variant="secondary" onClick={() => { closeAiTry(); askAgent(`Read what the AI student said about the exercise “${view.title}” and draft a clearer version of it`); }}>
                  <AgentMark /> Improve it with the agent…
                </Button>
              ) : null}
            </>
          )}
        </div>
      )}
    </Sheet>
  );
}

function AtWork({ t }: { t: AiTry }) {
  const end = useRef<HTMLDivElement>(null);
  const count = t.steps.length;
  useEffect(() => { if (count) end.current?.scrollIntoView?.({ block: 'nearest' }); }, [count]);
  return (
    <>
      <p role="status" className="flex items-center gap-2 text-sm text-fg"><Spinner /> {STAGE[t.stage]}</p>
      <Steps steps={t.steps} />
      <div ref={end} />
      <p className="text-2xs text-fg-subtle">You can close this. You’ll hear when it is done.</p>
    </>
  );
}

function Report({ t }: { t: AiTry }) {
  const [shown, setShown] = useState(false);
  const toRead = t.goals.filter(awaitsReading).length;
  const unclear = t.goals.filter((g) => g.verdict && g.verdict !== 'clear').length;
  const tokens = Object.values(t.usage ?? {}).reduce((a, b) => a + b, 0);
  return (
    <>
      <div className="space-y-1.5">
        {t.ended === 'problem' ? (
          <p role="alert" className="flex items-start gap-1.5 rounded-md bg-warning-soft px-2.5 py-2 text-xs text-warning">
            <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {t.problem}
          </p>
        ) : null}
        {t.goals.length ? (
          <p className="text-sm font-medium text-fg">
            Met {t.met} of {t.total} goals{t.time_s != null ? ` in ${span(t.time_s)}` : ''}{toRead ? ` · ${toRead} answer${toRead === 1 ? '' : 's'} for you to read` : ''}{unclear ? ` · ${unclear} unclear` : ''}
          </p>
        ) : null}
        {t.ended && ENDED[t.ended] ? <p className="text-xs text-fg-muted">{ENDED[t.ended]}</p> : null}
        {t.outdated ? <p className="text-xs text-warning">You changed the exercise since.</p> : null}
        {t.overall ? <p className="whitespace-pre-wrap text-sm text-fg-muted">{t.overall}</p> : null}
      </div>
      {t.goals.length ? <ol className="space-y-1.5">{t.goals.map((g, i) => <GoalReport key={g.id} goal={g} number={i + 1} />)}</ol> : null}
      {t.steps.length ? (
        <section aria-label="What it did">
          <button type="button" aria-expanded={shown} onClick={() => setShown(!shown)} className="flex items-center gap-1 rounded text-xs text-fg-muted outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/40">
            <ChevronRight className={cn('size-3.5 transition-transform', shown && 'rotate-90')} aria-hidden /> What it did, step by step ({t.steps.length})
          </button>
          {shown ? <div className="mt-2"><Steps steps={t.steps} /></div> : null}
        </section>
      ) : null}
      <p className="text-2xs text-fg-subtle">
        {[ago(t.finished_at ?? t.started_at), t.model, tokens ? `${tokens.toLocaleString()} tokens` : null].filter(Boolean).join(' · ')}
      </p>
    </>
  );
}

/** A written answer is for the instructor to judge: neither met nor missed. */
const awaitsReading = (g: Goal) => g.kind === 'written' && !!g.answer && !g.met;

function GoalReport({ goal: g, number }: { goal: Goal; number: number }) {
  const open = awaitsReading(g);
  const [Icon, tone, label] = g.met ? [Check, 'text-success', 'met'] as const
    : open ? [Minus, 'text-accent', 'answered, for you to read'] as const
      : [X, 'text-fg-muted', 'not met'] as const;
  const facts = [
    g.tries > 1 ? `${g.kind === 'check' ? 'checked' : 'answered'} ${g.tries === 2 ? 'twice' : `${g.tries} times`}` : null,
    g.hint ? 'opened the hint' : null,
  ].filter(Boolean);
  return (
    <li className="rounded-md border border-border px-2.5 py-2">
      <div className="flex items-start gap-2 text-xs">
        <Icon className={cn('mt-px size-3.5 shrink-0', tone)} role="img" aria-label={label} />
        <span className="min-w-0 flex-1 text-fg"><span className="text-fg-subtle">{number}.</span> {g.title}</span>
        {g.verdict === 'unclear' ? <Badge tone="warning"><CircleHelp className="size-3" aria-hidden /> Unclear</Badge> : null}
        {g.verdict === 'stuck' ? <Badge tone="danger">Stuck</Badge> : null}
      </div>
      {g.note || g.answer || facts.length ? (
        <div className="mt-1 space-y-1 pl-5.5 text-xs text-fg-muted">
          {g.note ? <p className={cn('whitespace-pre-wrap', g.verdict !== 'clear' && 'text-fg')}>{g.note}</p> : null}
          {g.answer ? <p className="whitespace-pre-wrap break-words">Its answer: “{g.answer}”</p> : null}
          {facts.length ? <p className="text-2xs text-fg-subtle">{facts.join(' · ')}</p> : null}
        </div>
      ) : null}
    </li>
  );
}

const KIND: Partial<Record<Step['kind'], string>> = { read: 'Read', check: 'Checked its work:', answer: 'Answered', hint: 'Opened the hint of' };

function Steps({ steps }: { steps: Step[] }) {
  return <ol className="space-y-1.5">{steps.map((s, i) => <StepRow key={i} step={s} />)}</ol>;
}

function StepRow({ step: s }: { step: Step }) {
  if (s.kind === 'say') return <li className="whitespace-pre-wrap text-xs text-fg-muted">{s.text}</li>;
  if (s.kind !== 'command') {
    return (
      <li className="text-xs text-fg">
        <span className="text-fg-subtle">{KIND[s.kind]}</span> {s.kind === 'answer' ? <>“{s.text}” <span className="text-fg-subtle">to</span> {s.where}</> : s.text}
        {s.kind === 'answer' && s.ok !== null ? <span className={s.ok ? 'text-success' : 'text-fg-subtle'}> · {s.ok ? 'right' : 'not right'}</span> : null}
      </li>
    );
  }
  return (
    <li className="overflow-hidden rounded-md border border-border bg-surface-2/50 font-mono text-2xs">
      <div className="flex items-start gap-2 px-2 py-1">
        <span className="shrink-0 text-fg-subtle">{s.where}</span>
        <code className="min-w-0 flex-1 whitespace-pre-wrap break-all text-fg">{s.text}</code>
        {s.ok === false ? <span className="shrink-0 font-sans text-fg-subtle">failed</span> : null}
      </div>
      {s.output ? <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all border-t border-border/60 px-2 py-1 text-fg-muted">{s.output}</pre> : null}
    </li>
  );
}
