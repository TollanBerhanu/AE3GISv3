import { useRef, useState } from 'react';
import { Check, FolderOpen, Hand, MessageSquare, Pause, Play, Send, Square, Undo2, Users, X } from 'lucide-react';
import type { LiveExercise, LiveStudent } from '@/api/client';
import { cn } from '@/lib/cn';
import { ago } from '@/lib/time';
import { Badge, Button, Checkbox, Dialog, EmptyState, IconButton, Input, Spinner, Tooltip } from '@/ui';
import { ProgressSheet } from '@/features/exercises/ProgressSheet';
import { StatusBadge } from '@/features/library/TopologyCard';
import { byNeed, doing, inShort, onTheClock, TONE } from './model';
import { useLiveClass, type LiveClassState } from './useLiveClass';

type To = { id: string; username: string } | null;

/** The class at work: who is here, what each is at and who needs their instructor, with a
 *  word to everybody (or one of them) and a pause. */
export function LiveClass({ instructor, q, howToJoin, onStudent, onLab }: {
  /** An admin: another staff member's class. */
  instructor: string | null;
  q: string;
  /** To an empty class: how students get in. */
  howToJoin: string | undefined;
  onStudent: (id: string) => void;
  onLab: (topologyId: string) => void;
}) {
  const live = useLiveClass(instructor);
  const [to, setTo] = useState<To>(null);
  const box = useRef<HTMLInputElement>(null);
  // A student's work on the exercise they are at.
  const [work, setWork] = useState<{ student: string; exercise: Pick<LiveExercise, 'id' | 'title' | 'number'> } | null>(null);
  const { data } = live;

  if (!data) return <div className="flex justify-center py-10"><Spinner /></div>;
  if (!data.students.length) {
    return <EmptyState icon={<Users />} title="No students yet" description={howToJoin} className="rounded-xl border border-dashed border-border" />;
  }
  const pausedMin = data.paused_at ? Math.floor((Date.parse(data.now) - Date.parse(data.paused_at)) / 60_000) : 0;
  const rows = byNeed(data.students).filter((s) => s.username.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Composer live={live} to={to} onTo={setTo} box={box} />
        <div className="ml-auto flex items-center gap-1.5">
          <StopLabs live={live} />
          {data.paused_at ? null : (
            <Tooltip content="Labs and exercise clocks stand still and students can't work, until you resume. Connections in a lab may drop in a long pause.">
              <Button size="sm" variant="secondary" loading={live.busy === 'pause'} onClick={() => void live.pause(true)}><Pause /> Pause class</Button>
            </Tooltip>
          )}
        </div>
      </div>
      {data.paused_at ? (
        <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-warning-soft px-3 py-2 text-xs text-warning">
          <Pause className="size-4 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1"><b className="font-semibold">The class is paused{pausedMin ? `, ${pausedMin} min so far` : ''}.</b> Labs and clocks stand still. Connections in a lab may drop in a long pause.</span>
          <Button size="sm" variant="primary" loading={live.busy === 'pause'} onClick={() => void live.pause(false)}><Play /> Resume</Button>
        </div>
      ) : null}
      <Said live={live} />
      <p className="text-xs text-fg-muted" role="status">{inShort(data.students)}</p>
      <div className="overflow-x-auto rounded-xl border border-border bg-surface">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-border text-left text-2xs uppercase tracking-wide text-fg-subtle">
              <th className="px-3 py-2 font-medium">Student</th>
              <th className="px-3 py-2 font-medium">Needs you</th>
              <th className="px-3 py-2 font-medium">Working on</th>
              <th className="px-3 py-2 font-medium">Lab</th>
              <th className="px-3 py-2"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((s) => (
              <tr key={s.id} data-student={s.username} className={cn('hover:bg-hover/40', !s.here && 'text-fg-muted')}>
                <td className="px-3 py-1.5">
                  <span className="flex items-center gap-2">
                    <Tooltip content={s.here ? 'Here now' : `Seen ${ago(s.last_seen_at, Date.parse(data.now))}`}>
                      <span tabIndex={0} role="img" aria-label={s.here ? 'Here' : 'Away'} className={cn('size-2 shrink-0 rounded-full', s.here ? 'bg-success' : 'border border-border-strong')} />
                    </Tooltip>
                    <button type="button" className="text-[13px] font-medium hover:text-accent" onClick={() => onStudent(s.id)}>{s.username}</button>
                  </span>
                </td>
                <td className="px-3 py-1.5">
                  {s.attention ? <Badge tone={TONE[s.attention.kind]} className="max-w-64">{s.attention.kind === 'help' ? <Hand className="size-3 shrink-0" aria-hidden /> : null}<span className="truncate" title={s.attention.text}>{s.attention.text}</span></Badge> : null}
                </td>
                <td className="px-3 py-1.5">
                  <span className="flex min-w-0 items-center gap-2">
                    <Doing student={s} now={data.now} onOpen={(exercise) => setWork({ student: s.id, exercise })} />
                    {s.to_read ? (
                      <button type="button" className="shrink-0 rounded hover:brightness-110" title={`Read what they handed in: “${s.to_read.title}”`} onClick={() => setWork({ student: s.id, exercise: s.to_read! })}>
                        <Badge tone="accent">{s.to_read.answers} to read</Badge>
                      </button>
                    ) : null}
                  </span>
                </td>
                <td className="px-3 py-1.5">
                  {s.lab ? <span className="flex min-w-0 items-center gap-2"><StatusBadge status={data.paused_at && s.lab.status === 'deployed' ? 'paused' : s.lab.status} /><span className="max-w-40 truncate" title={s.lab.name}>{s.lab.name}</span></span> : <span className="text-fg-subtle">—</span>}
                </td>
                <td className="px-3 py-1">
                  <div className="flex items-center justify-end gap-0.5">
                    {s.help_at ? <IconButton label={`${s.username} has been helped`} size="icon-sm" onClick={() => void live.helped(s.id)}><Check /></IconButton> : null}
                    <IconButton label={`Write to ${s.username}`} size="icon-sm" onClick={() => { setTo(s); box.current?.focus(); }}><MessageSquare /></IconButton>
                    <IconButton label={`Open ${s.username}'s lab`} size="icon-sm" disabled={!s.lab} onClick={() => onLab(s.lab!.id)}><FolderOpen /></IconButton>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length ? null : <p className="px-3 py-6 text-center text-xs text-fg-muted">Nobody matches “{q}”.</p>}
      </div>
      {work ? <ProgressSheet exercises={[{ id: work.exercise.id, title: work.exercise.title }]} student={work.student} number={work.exercise.number} onClose={() => setWork(null)} /> : null}
    </div>
  );
}

function Doing({ student, now, onOpen }: { student: LiveStudent; now: string; onOpen: (e: LiveExercise) => void }) {
  const at = doing(student, now);
  if (!at) return <span className="text-fg-subtle">—</span>;
  if (at.kind === 'tutorial') {
    const { title, run, total } = at.tutorial;
    return <span className="flex min-w-0 items-center gap-2"><span className="max-w-52 truncate" title={title}>{title}</span><span className="tabular shrink-0 text-fg-muted">tutorial, step {run} of {total}</span></span>;
  }
  const e = at.exercise;
  return (
    <button type="button" className="flex min-w-0 items-center gap-2 text-left hover:text-accent" onClick={() => onOpen(e)} title="See their answers">
      <span className="max-w-52 truncate">{e.title}</span>
      <span className="flex shrink-0 items-center gap-0.5" role="img" aria-label={`${e.met} of ${e.total} goals met`}>
        {e.goals.map((g) => (
          <span key={g.id} title={`${g.title}: ${g.met ? 'met' : g.tries ? `not yet, ${g.tries} ${g.tries === 1 ? 'try' : 'tries'}` : 'not yet'}`} className={cn('size-2 rounded-[2px]', g.met ? 'bg-success' : g.tries ? 'bg-warning' : 'bg-border-strong')} />
        ))}
      </span>
      <span className="tabular shrink-0 text-fg-muted">{e.met} of {e.total} · {e.submitted_at ? 'handed in' : onTheClock(e)}</span>
    </button>
  );
}

function Composer({ live, to, onTo, box }: { live: LiveClassState; to: To; onTo: (to: To) => void; box: React.RefObject<HTMLInputElement | null> }) {
  const [text, setText] = useState('');
  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim() || !(await live.say(text.trim(), to?.id ?? null))) return;
    setText('');
    onTo(null);
  };
  return (
    <form onSubmit={(e) => void send(e)} className="flex min-w-64 max-w-xl flex-1 items-center gap-1.5">
      <div className="min-w-0 flex-1">
        <Input
          ref={box}
          value={text}
          maxLength={500}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Escape' && to) onTo(null); }}
          aria-label={to ? `Message to ${to.username}` : 'Message to the class'}
          placeholder={to ? 'They see it in a few seconds' : 'Tell the whole class something'}
          leading={<MessageSquare />}
        />
      </div>
      {to ? <Badge tone="accent" className="h-6 shrink-0 gap-1">To {to.username}<button type="button" aria-label="Write to the whole class instead" onClick={() => onTo(null)}><X className="size-3" /></button></Badge> : null}
      <Button type="submit" size="sm" variant="primary" disabled={!text.trim()} loading={live.busy === 'say'}><Send /> Send</Button>
    </form>
  );
}

/** What was said lately; the last of it in sight, the rest on request. */
function Said({ live }: { live: LiveClassState }) {
  const [all, setAll] = useState(false);
  const messages = live.data?.messages ?? [];
  if (!messages.length) return null;
  const now = Date.parse(live.data!.now);
  return (
    <div className="flex flex-col gap-1 text-xs">
      {(all ? messages : messages.slice(0, 1)).map((m) => (
        <div key={m.id} className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 text-fg-subtle">{m.to ? `To ${m.to}` : 'To everyone'}, {ago(m.at, now)}</span>
          <span className="min-w-0 truncate" title={m.text}>{m.text}</span>
          <IconButton label="Take it back" size="icon-xs" onClick={() => void live.takeBack(m.id)}><Undo2 /></IconButton>
        </div>
      ))}
      {messages.length > 1 ? <button type="button" className="self-start text-2xs text-fg-muted underline-offset-2 hover:text-fg hover:underline" onClick={() => setAll(!all)}>{all ? 'Show only the last' : `${messages.length - 1} earlier`}</button> : null}
    </div>
  );
}

function StopLabs({ live }: { live: LiveClassState }) {
  const [open, setOpen] = useState(false);
  const [save, setSave] = useState(true);
  const n = live.running;
  const working = live.data?.students.filter((s) => s.here && s.exercise && !s.exercise.submitted_at).length ?? 0;
  return (
    <>
      <Button size="sm" variant="ghost" disabled={!n} loading={live.busy === 'stop'} onClick={() => setOpen(true)}><Square /> Stop labs…</Button>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title={`Stop ${n === 1 ? 'the one lab' : `all ${n} labs`} of this class?`}
        size="sm"
        footer={(
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="danger" onClick={() => { setOpen(false); void live.stopLabs(save); }}>Stop labs</Button>
          </>
        )}
      >
        <label className="flex cursor-pointer items-start gap-2.5">
          <Checkbox checked={save} onCheckedChange={(v) => setSave(v === true)} aria-label="Save what they did" className="mt-0.5" />
          <span>
            <span className="block text-[13px] font-medium text-fg">Save what they did</span>
            <span className="text-xs text-fg-muted">{save ? 'Files, services and firewall rules are there when they deploy again. Takes longer.' : 'Everything they did inside their labs is lost. Answers and submitted labs are kept.'}</span>
          </span>
        </label>
        {working ? (
          <p className="mt-3 text-xs text-fg-muted">
            {working === 1 ? '1 student is' : `${working} students are`} in the middle of an exercise. Nobody is warned: write to the class first if they should finish something. Their clocks go on, unless you pause the class.
          </p>
        ) : null}
      </Dialog>
    </>
  );
}
