import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { Check, ChevronRight, CircleAlert, Download, Lightbulb, Minus, X } from 'lucide-react';
import type { ExerciseProgress, ProgressGoal, ProgressTry, StudentProgress } from '@/api/client';
import { clearExerciseProgress, errorMessage, getExerciseProgress, openSubmittedLab, reviewGoal } from '@/api/client';
import { cn } from '@/lib/cn';
import { fileName, saveFile } from '@/lib/download';
import { formatDate } from '@/lib/time';
import { useAppStore } from '@/store';
import { Badge, Button, Dialog, EmptyState, Select, Sheet, Spinner, toast } from '@/ui';
import { unsavedComments } from './answers';
import { GrowingText } from './GrowingText';
import { forAll, shownTry, span, toRead, unread } from './model';
import { resultsCsv } from './results';

const REFRESH_MS = 10_000;

export interface ResultsOf { id: string; title: string; to_read?: number }

/** The class on a lesson's exercises, one at a time: which goals each student met and
 *  how long they took; opening a student shows their tries, with their answers and where
 *  to reply. `start`: the exercise shown first, and `student`, whose work is open (`number`:
 *  on that try). */
export function ProgressSheet({ exercises, start, student, number, onClose }: { exercises: ResultsOf[]; start?: string; student?: string; number?: number; onClose: () => void }) {
  const [exerciseId, setExerciseId] = useState(start ?? exercises[0].id);
  const [loaded, setData] = useState<ExerciseProgress | null>(null);
  const data = loaded?.id === exerciseId ? loaded : null; // not the last one's while the next loads
  const [failed, setFailed] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(student ?? null);
  // Starting over is practice: what counts, unless they ask for the other, is the first try.
  const [latest, setLatest] = useState(false);
  // The try of the open student to read, when it isn't the one their row shows.
  const [picked, setPicked] = useState<number | null>(number ?? null);
  const [clearing, setClearing] = useState<StudentProgress | null>(null);

  /** Opening someone whose unread answers are all in later tries shows the first of those,
   *  unless the instructor asked for the latest. */
  const showUnread = useCallback((s: StudentProgress) => {
    const waits = latest || toRead(s.tries[0] ?? null) ? undefined : s.tries.find((t) => toRead(t));
    setPicked(waits?.number ?? null);
  }, [latest]);
  const cameFor = useRef(number ? undefined : student);
  const load = useCallback(async () => {
    try {
      const found = await getExerciseProgress(exerciseId);
      setData(found);
      const them = found.students.find((s) => s.id === cameFor.current);
      if (them) showUnread(them);
      cameFor.current = undefined; // once: a refresh leaves the try they picked
      setFailed(null);
    } catch (err) { setFailed(errorMessage(err)); }
  }, [exerciseId, showUnread]);
  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => { clearTimeout(first); clearInterval(timer); };
  }, [load]);

  const clear = async (s: StudentProgress) => {
    setClearing(null);
    try {
      await clearExerciseProgress(exerciseId, s.id);
      await load();
    } catch (err) { toast.error("Couldn't clear their work", { description: errorMessage(err) }); }
  };

  const students = data?.students ?? [];
  const started = students.filter((s) => s.tries.length).length;
  const submitted = students.filter((s) => s.tries[0]?.submitted_at).length;
  const again = students.some((s) => s.tries.length > 1);
  const title = exercises.find((e) => e.id === exerciseId)?.title ?? data?.title ?? 'Results';
  return (
    <Sheet
      open
      onOpenChange={(open) => { if (!open) onClose(); }}
      title={title}
      description={data ? `${students.length} student${students.length === 1 ? '' : 's'} · ${started} started · ${submitted} submitted` : 'Your class'}
      size="860px"
      flush
      headerAction={data && started ? (
        <Button size="sm" variant="ghost" title="Every try, with a column per goal: a CSV file for a spreadsheet" onClick={() => saveFile(`${fileName(title)}-results.csv`, resultsCsv(data), 'text/csv;charset=utf-8')}>
          <Download /> Download
        </Button>
      ) : undefined}
    >
      {exercises.length > 1 || again ? (
        <div className="sticky top-0 z-20 flex h-10 items-center gap-2 border-b border-border bg-surface px-4 text-2xs text-fg-muted">
          {exercises.length > 1 ? (
            <Select
              size="sm"
              className="w-64"
              aria-label="Exercise"
              value={exerciseId}
              onValueChange={(id) => { setExerciseId(id); setOpenId(null); setLatest(false); }}
              options={exercises.map((e) => ({ value: e.id, label: e.to_read ? `${e.title} · ${e.to_read} to read` : e.title }))}
            />
          ) : null}
          {again ? (
            <>
              <span className="flex rounded-md border border-border p-0.5" role="group" aria-label="Which try">
                {[false, true].map((v) => (
                  <button key={String(v)} type="button" aria-pressed={latest === v} onClick={() => { setLatest(v); setPicked(null); }} className={cn('rounded px-2 py-0.5', latest === v ? 'bg-active text-fg' : 'text-fg-muted hover:text-fg')}>
                    {v ? 'Latest try' : 'First try'}
                  </button>
                ))}
              </span>
              <span className="truncate">{latest ? 'The table shows the latest try of whoever started over.' : 'The table shows everyone’s first try.'}</span>
            </>
          ) : null}
        </div>
      ) : null}
      {!data ? (
        failed ? <p role="alert" className="p-4 text-xs text-danger">{failed}</p> : <div className="flex h-40 items-center justify-center"><Spinner /></div>
      ) : !students.length ? (
        <EmptyState title="No students yet" description="Students of your class show up here once they join." />
      ) : (
        <table className="w-full text-xs">
          <thead className={cn('sticky z-10 bg-surface text-2xs text-fg-subtle', exercises.length > 1 || again ? 'top-10' : 'top-0')}>
            <tr className="border-b border-border">
              <th scope="col" className="py-2 pl-4 pr-2 text-left font-medium">Student</th>
              {data.goals.map((g, i) => <th key={g.id} scope="col" title={forAll(g.title)} className="w-8 cursor-help px-1 py-2 text-center font-medium">{i + 1}</th>)}
              <th scope="col" className="px-2 py-2 text-right font-medium">Goals met</th>
              <th scope="col" className="px-2 py-2 pr-4 text-right font-medium">Time</th>
            </tr>
          </thead>
          <tbody>
            {students.map((s) => (
              <StudentRows
                key={s.id}
                exerciseId={exerciseId}
                student={s}
                goals={data.goals}
                latest={latest}
                picked={openId === s.id ? picked : null}
                onPick={setPicked}
                open={openId === s.id}
                cameFor={student === s.id}
                onToggle={() => { if (openId !== s.id) showUnread(s); setOpenId(openId === s.id ? null : s.id); }}
                onChanged={load}
                onClear={() => setClearing(s)}
                onLeave={onClose}
              />
            ))}
          </tbody>
          {started ? (
            <tfoot>
              <tr className="text-2xs text-fg-subtle">
                <th scope="row" className="py-2 pl-4 pr-2 text-left font-medium">Met it</th>
                {data.goals.map((g) => (
                  <td key={g.id} className="px-1 py-2 text-center tabular-nums">{students.filter((s) => shownTry(s, latest)?.goals.find((x) => x.id === g.id)?.met).length}</td>
                ))}
                <td colSpan={2} />
              </tr>
            </tfoot>
          ) : null}
        </table>
      )}
      <Dialog
        open={!!clearing}
        onOpenChange={(open) => { if (!open) setClearing(null); }}
        title={`Clear ${clearing?.username}’s work?`}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setClearing(null)}>Cancel</Button>
            <Button variant="danger" onClick={() => clearing && void clear(clearing)}>Clear</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">{clearing && clearing.tries.length > 1 ? `All ${clearing.tries.at(-1)?.number} of their tries` : 'Their try'} at this exercise, the answers, the labs they submitted and your comments go, and their next start counts as the first. This can’t be undone.</p>
      </Dialog>
    </Sheet>
  );
}

function StudentRows({ exerciseId, student, goals, latest, picked, onPick, open, cameFor, onToggle, onChanged, onClear, onLeave }: {
  exerciseId: string;
  student: StudentProgress;
  goals: ExerciseProgress['goals'];
  latest: boolean;
  picked: number | null;
  onPick: (number: number) => void;
  open: boolean;
  /** The sheet was opened to look at this student. */
  cameFor: boolean;
  onToggle: () => void;
  onChanged: () => Promise<void>;
  onClear: () => void;
  /** Their lab opens in the editor. */
  onLeave: () => void;
}) {
  const { tries } = student;
  const first = tries[0] ?? null;
  const t = shownTry(student, latest);
  const reading = tries.find((x) => x.number === picked) ?? t;
  const waiting = unread(student);
  const last = tries.at(-1);
  const made = last?.number ?? 0;
  const row = useRef<HTMLTableRowElement>(null);
  useEffect(() => { if (cameFor) row.current?.scrollIntoView?.({ block: 'start' }); }, [cameFor]);
  return (
    <>
      <tr ref={row} className={cn('scroll-mt-20 border-b border-border/60', first && 'cursor-pointer hover:bg-hover', open && 'bg-surface-2/60')} onClick={first ? onToggle : undefined}>
        <th scope="row" className="py-1.5 pl-2 pr-2 text-left font-normal">
          <span className="flex items-center gap-1.5">
            <button type="button" disabled={!first} aria-expanded={open} aria-label={`${student.username}’s work`} className={cn('rounded p-0.5 text-fg-subtle focus-visible:outline-2 focus-visible:outline-ring', !first && 'invisible')} onClick={(e) => { e.stopPropagation(); onToggle(); }}>
              <ChevronRight className={cn('size-3.5 transition-transform', open && 'rotate-90')} aria-hidden />
            </button>
            <span className={cn('truncate', first ? 'text-fg' : 'text-fg-subtle')}>{student.username}</span>
            {made > 1 ? <Badge tone="outline" title={`They started over. ${made > tries.length ? `The first and the latest ${tries.length - 1} tries are kept.` : 'Open their row to read any of their tries.'}`}>{made} tries</Badge> : null}
            {waiting ? <Badge tone="accent">{waiting} to read</Badge> : null}
          </span>
        </th>
        {goals.map((g) => <td key={g.id} className="px-1 py-1.5 text-center"><GoalMark goal={t?.goals.find((x) => x.id === g.id)} title={forAll(g.title)} /></td>)}
        <td className="px-2 py-1.5 text-right tabular-nums whitespace-nowrap text-fg-muted">
          {t ? `${t.met} of ${t.total}` : 'Not started'}
          {t && last && last !== t && last.met !== t.met ? <span className="text-fg-subtle" title="In their latest try"> · now {last.met}</span> : null}
        </td>
        <td className="px-2 py-1.5 pr-4 text-right tabular-nums text-fg-muted">{t ? <TryTime t={t} /> : null}</td>
      </tr>
      {open && reading ? (
        <tr className="border-b border-border bg-surface-2/30">
          <td colSpan={goals.length + 3} className="px-4 pb-3 pt-2">
            <div className="mb-2 flex items-center gap-2 text-2xs text-fg-muted">
              {tries.length > 1 ? (
                <Select
                  size="sm"
                  className="w-52 shrink-0"
                  aria-label={`Which of ${student.username}’s tries`}
                  value={String(reading.number)}
                  onValueChange={(n) => onPick(Number(n))}
                  options={tries.map((x) => ({ value: String(x.number), label: `Try ${x.number} · ${x.met} of ${x.total} met${toRead(x) ? ` · ${toRead(x)} to read` : ''}` }))}
                />
              ) : null}
              <span>Started {formatDate(reading.started_at)}{reading.submitted_at ? ` · submitted ${formatDate(reading.submitted_at)}` : ' · still working'}</span>
              <span className="ml-auto flex items-center gap-1.5">
                <SubmittedLab key={reading.number} exerciseId={exerciseId} userId={student.id} t={reading} onOpened={onLeave} />
                <Button size="xs" variant="ghost" onClick={onClear}>Clear…</Button>
              </span>
            </div>
            {Object.keys(reading.values ?? {}).length ? (
              <dl className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-2xs text-fg-muted" title="Different for each student: what this one has" aria-label={`What is ${student.username}’s own`}>
                {Object.entries(reading.values ?? {}).map(([name, value]) => (
                  <div key={name} className="flex min-w-0 gap-1"><dt>{name}</dt><dd className="break-all font-mono text-fg">{value}</dd></div>
                ))}
              </dl>
            ) : null}
            <ol className="space-y-1.5">
              {reading.goals.map((g, i) => <GoalDetail key={`${reading.number}/${g.id}`} exerciseId={exerciseId} userId={student.id} t={reading} goal={g} number={i + 1} onChanged={onChanged} />)}
            </ol>
          </td>
        </tr>
      ) : null}
    </>
  );
}

/** The lab as it was handed in, or why there is none. */
function SubmittedLab({ exerciseId, userId, t, onOpened }: { exerciseId: string; userId: string; t: ProgressTry; onOpened: () => void }) {
  const navigate = useNavigate();
  const [opening, setOpening] = useState(false);
  const { lab } = t;
  if (!lab) return null;
  if (lab.status !== 'saved') {
    const says = { saving: 'Saving their lab…', none: 'No lab was running', failed: 'Their lab couldn’t be saved', dropped: 'This lab isn’t kept' }[lab.status];
    return <span title={lab.status === 'dropped' ? 'Of a student’s tries, the first and the latest keep their lab.' : lab.error ?? undefined}>{says}</span>;
  }
  const open = async () => {
    setOpening(true);
    try {
      const topo = await openSubmittedLab(exerciseId, userId, t.number);
      // The one on screen, destroyed without saving: it has their lab to resume again.
      const st = useAppStore.getState();
      if (st.backendId === topo.id) st.setSavedState(topo.saved ?? null);
      onOpened();
      void navigate(`/t/${encodeURIComponent(topo.id)}`);
    } catch (err) { toast.error("Couldn't open their lab", { description: errorMessage(err) }); } finally { setOpening(false); }
  };
  return (
    <Button size="xs" variant="secondary" loading={opening} title="A copy of their lab as they submitted it: files and settings, not running programs. Nothing you do in it reaches them." onClick={() => void open()}>
      Open lab
    </Button>
  );
}

function TryTime({ t }: { t: ProgressTry }) {
  return (
    <>
      {t.submitted_at ? span(t.time_s ?? 0) : <span className="text-accent">working</span>}
      {t.over_by_s > 0 ? <span className="text-warning" title={`${span(t.over_by_s)} past the time limit`}> · {span(t.over_by_s)} over</span> : null}
    </>
  );
}

function GoalMark({ goal, title }: { goal: ProgressGoal | undefined; title: string }) {
  if (!goal) return <span className="text-fg-subtle">·</span>;
  const [Icon, tone, label] = goal.met
    ? [Check, 'text-success', 'met'] as const
    : goal.held === 'no'
      ? [CircleAlert, 'text-warning', 'met earlier, not at Submit'] as const
    : goal.to_read
      ? [Minus, 'text-accent', 'answered, to read'] as const
      : goal.tries || goal.answer ? [X, 'text-fg-muted', 'tried, not met'] as const
        : [Minus, 'text-fg-subtle/50', goal.outcome === 'error' ? 'couldn’t be checked' : 'not met'] as const;
  return <Icon className={cn('mx-auto size-3.5', tone)} role="img" aria-label={`${title}: ${label}`} />;
}

const QUIET = '-my-1 text-fg-subtle hover:text-fg';

function GoalDetail({ exerciseId, userId, t, goal, number, onChanged }: { exerciseId: string; userId: string; t: ProgressTry; goal: ProgressGoal; number: number; onChanged: () => Promise<void> }) {
  const key = `${exerciseId}/${userId}/${t.number}/${goal.id}`;
  const written = goal.kind === 'written' && !!goal.answer;
  const [comment, setComment] = useState(() => unsavedComments.get(key) ?? goal.comment ?? '');
  // On a written answer there is always a box; on the rest when they ask for one.
  const [replying, setReplying] = useState(() => unsavedComments.has(key));
  const [saving, setSaving] = useState(false);
  const write = (text: string) => {
    setComment(text);
    if (text.trim() === (goal.comment ?? '')) unsavedComments.delete(key);
    else unsavedComments.set(key, text);
  };
  const review = async (body: { met?: boolean; comment?: string }) => {
    setSaving(true);
    try {
      await reviewGoal(exerciseId, userId, goal.id, { number: t.number, ...body });
      unsavedComments.delete(key);
      await onChanged();
      setReplying(false);
    } catch (err) { toast.error("Couldn't save that", { description: errorMessage(err) }); } finally { setSaving(false); }
  };
  const box = written || replying;
  const said = box ? { comment: comment.trim() } : {};
  const changed = comment.trim() !== (goal.comment ?? '');
  const unsaved = box && changed ? <span className="mr-auto self-center text-2xs text-warning">Comment not saved yet</span> : null;
  const facts = [
    goal.took_s ? `took ${span(goal.took_s)}` : null,
    goal.tries > 1 || (goal.tries === 1 && !goal.met) ? `${goal.kind === 'check' ? 'checked' : 'answered'} ${goal.tries === 1 ? 'once' : goal.tries === 2 ? 'twice' : `${goal.tries} times`}` : null,
    goal.met && goal.met_by === 'instructor' && goal.kind !== 'written' ? 'marked by you' : null,
    goal.held === 'no' ? 'met earlier, not true at Submit' : goal.held === 'error' ? 'couldn’t be checked again at Submit' : null,
    goal.outcome === 'error' ? 'last check couldn’t run' : null,
  ].filter(Boolean);

  return (
    <li className="rounded-md border border-border bg-surface px-2.5 py-2">
      <div className="flex items-start gap-2">
        <span className="mt-0.5 shrink-0"><GoalMark goal={goal} title={goal.title} /></span>
        <div className="min-w-0 flex-1 space-y-1">
          <p className="wrap-anywhere text-xs text-fg">{number}. {goal.title}</p>
          {facts.length || goal.hint_at ? (
            <p className="flex flex-wrap items-center gap-x-2 text-2xs text-fg-muted">
              {facts.map((f, i) => <Fragment key={i}>{i ? <span aria-hidden>·</span> : null}<span>{f}</span></Fragment>)}
              {goal.hint_at ? <span className="flex items-center gap-0.5"><Lightbulb className="size-3" aria-hidden /> opened the hint</span> : null}
            </p>
          ) : null}
          {goal.answer ? <p className="whitespace-pre-wrap wrap-anywhere rounded bg-surface-2 px-2 py-1.5 text-xs text-fg">{goal.answer}</p> : null}
          {box ? (
            <GrowingText value={comment} maxLength={2000} autoFocus={!written} onValueChange={write} placeholder="A comment for the student (optional)" aria-label={`Comment on goal ${number}`} />
          ) : goal.comment ? <p className="wrap-anywhere text-2xs text-fg-muted">Your comment: {goal.comment}</p> : null}
        </div>
        {goal.kind !== 'check' && !goal.answer && !goal.met ? <span className="text-2xs text-fg-subtle">No answer</span> : null}
        {!box ? <Button size="xs" variant="ghost" className={QUIET} onClick={() => setReplying(true)}>{goal.comment ? 'Edit comment' : 'Comment'}</Button> : null}
        {goal.kind !== 'written' && !goal.met ? <Button size="xs" variant="ghost" className={QUIET} disabled={saving} title="They got there and the check missed it" onClick={() => void review({ met: true, ...said })}>Mark met</Button> : null}
        {goal.kind !== 'written' && goal.met && (goal.met_by === 'instructor' || t.submitted_at) ? (
          <Button size="xs" variant="ghost" className={QUIET} disabled={saving} title={goal.met_by === 'instructor' ? undefined : 'The check took it, but they didn’t get there'} onClick={() => void review({ met: false, ...said })}>
            {goal.met_by === 'instructor' ? 'Undo' : 'Mark not met'}
          </Button>
        ) : null}
      </div>
      {!written && replying ? (
        <div className="mt-1.5 flex justify-end gap-1.5">
          {unsaved}
          <Button size="xs" variant="ghost" onClick={() => { write(goal.comment ?? ''); setReplying(false); }}>Cancel</Button>
          <Button size="xs" variant="secondary" disabled={saving || !changed} onClick={() => void review(said)}>Save comment</Button>
        </div>
      ) : null}
      {written ? (
        <div className="mt-1.5 flex justify-end gap-1.5">
          {unsaved}
          {changed && !goal.to_read ? <Button size="xs" variant="secondary" disabled={saving} onClick={() => void review(said)}>Save comment</Button> : null}
          {goal.met ? (
            <Button size="xs" variant="ghost" disabled={saving} onClick={() => void review({ met: false, comment: comment.trim() })}>Not met after all</Button>
          ) : (
            <>
              {goal.to_read ? <Button size="xs" variant="secondary" disabled={saving} onClick={() => void review({ met: false, comment: comment.trim() })}>Not yet</Button> : null}
              <Button size="xs" variant="primary" disabled={saving} onClick={() => void review({ met: true, comment: comment.trim() })}><Check /> Met</Button>
            </>
          )}
        </div>
      ) : null}
    </li>
  );
}
