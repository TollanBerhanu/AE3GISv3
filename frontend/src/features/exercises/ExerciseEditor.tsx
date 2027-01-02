import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, ChevronRight, FlaskConical, Plus, Trash2, TriangleAlert } from 'lucide-react';
import type { ExerciseInput, ExerciseTest, ExerciseTraffic } from '@/api/client';
import { errorMessage, getExerciseTest, testExercise } from '@/api/client';
import { cn } from '@/lib/cn';
import { AgentMark } from '@/features/agent/AgentMark';
import { nodesOf } from '@/features/monitor/selection';
import { PACES, paceHint, SERVICES } from '@/features/traffic/everyday';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { Button, Dialog, Field, IconButton, Input, MultiSelect, Select, Switch, toast, type SelectOption } from '@/ui';
import { saveExerciseDraft } from './actions';
import { CommandRows } from './CommandRows';
import { GoalEditor } from './GoalEditor';
import { GrowingText } from './GrowingText';
import { cleaned, draftDirty, namelessIn, newGoal, newValue, optionsSet, placeOf, problemsOf } from './model';
import { PerStudent } from './PerStudent';

const TEST_MS = 1000;
const RESULTS: SelectOption<'now' | 'submit'>[] = [
  { value: 'now', label: 'While they work' },
  { value: 'submit', label: 'After Submit' },
];

/** Writing an exercise. What is typed lives in the store until it is saved, so
 *  looking at something else in the editor loses nothing. */
export function ExerciseEditor() {
  const { draft, topology, topologyId, deployed } = useAppShallow((s) => ({
    draft: s.exerciseDraft!,
    topology: s.topology,
    topologyId: s.backendId ?? '',
    deployed: s.deployStatus === 'deployed',
  }));
  const ex = draft.value;
  const edit = useAppStore((s) => s.editExerciseDraft);
  const nodes = useMemo(() => new Map(nodesOf(topology).map((n) => [n.id, n])), [topology]);
  const options = useMemo(() => [...nodes.values()].map((n) => ({ value: n.id, label: n.ip ? `${n.name} · ${n.ip}` : n.name })), [nodes]);
  const [asked, setAsked] = useState(false);
  const [saving, setSaving] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const problems = problemsOf(ex, nodes);
  const shown = asked ? problems : null;
  const { test, tested, forget, run } = useTest(topologyId, ex);

  const close = () => useAppStore.getState().setExerciseDraft(null);
  const checked = (then: () => void) => {
    setAsked(true);
    if (!problems) then();
  };
  const save = async () => {
    setSaving(true);
    if (!(await saveExerciseDraft())) setSaving(false);
  };
  const testing = !!test?.running;
  const amiss = test?.goals.filter((g) => tested(g.id) && g.status !== 'ok') ?? [];

  return (
    <>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
        {draft.byAgent ? (
          <p role="status" className="flex items-start gap-1.5 rounded-md bg-info-soft px-2.5 py-2 text-xs text-info">
            <AgentMark className="mt-px size-3.5 shrink-0" /> The agent wrote this. Nothing is saved yet: read it, test it, then save it.
          </p>
        ) : null}
        <div className="space-y-1.5">
          <Input className="h-7 text-sm font-semibold" value={ex.title} maxLength={200} autoFocus={!draft.id && !draft.byAgent} onChange={(e) => edit((x) => { x.title = e.target.value; })} placeholder="Title" aria-label="Title" aria-invalid={!!shown?.title || undefined} />
          {shown?.title ? <p role="alert" className="text-2xs text-danger">{shown.title}</p> : null}
          <GrowingText className="text-[13px]" value={ex.instructions ?? ''} maxLength={20000} onValueChange={(v) => edit((x) => { x.instructions = v; })} placeholder="Instructions (optional, Markdown)" aria-label="Instructions" />
        </div>

        <ol className="space-y-2">
          {ex.goals.map((g, i) => (
            <GoalEditor
              key={g.id}
              goal={g}
              number={i + 1}
              first={i === 0}
              last={i === ex.goals.length - 1}
              nodes={options}
              nodeIds={nodes}
              perStudent={ex.per_student ?? []}
              topologyId={topologyId}
              deployed={deployed}
              problem={shown?.goals[g.id] ?? null}
              test={tested(g.id)}
              onTry={() => forget(g.id)}
              onChange={(goal) => edit((x) => { x.goals[i] = goal; })}
              onMove={(by) => edit((x) => { const [goal] = x.goals.splice(i, 1); x.goals.splice(i + by, 0, goal); })}
              onDelete={ex.goals.length > 1 ? () => edit((x) => { x.goals.splice(i, 1); }) : null}
            />
          ))}
        </ol>
        <div className="flex items-center gap-1.5">
          <div className="h-px flex-1 bg-border" />
          <Button size="xs" variant="outline" disabled={ex.goals.length >= 40} onClick={() => edit((x) => { x.goals.push(newGoal()); })}><Plus /> Goal</Button>
          <div className="h-px flex-1 bg-border" />
        </div>
        <Nameless ex={ex} />
        <Options ex={ex} options={options} known={nodes} problem={shown?.setup ?? null} valuesProblem={shown?.values ?? null} />
      </div>

      <footer className="shrink-0 space-y-1.5 border-t border-border px-3 py-2">
        {test?.problem ? <p role="alert" className="flex items-start gap-1 text-2xs text-danger"><TriangleAlert className="mt-px size-3 shrink-0" aria-hidden /> {test.problem}</p> : null}
        {draft.working && draftDirty(draft) ? (
          <p role="status" className="text-2xs text-warning">
            {draft.working === 1 ? '1 student is' : `${draft.working} students are`} working on it. They get the new words and goals as soon as you save, and keep their lab and the values they started with.
          </p>
        ) : null}
        {test && !testing && amiss.length ? (
          <button type="button" className="text-left text-2xs text-danger underline-offset-2 hover:underline" onClick={() => document.getElementById(`goal-${amiss[0].id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' })}>
            {amiss.length} of {test.goals.length} goals need a look
          </button>
        ) : null}
        {test?.again ? <p className="text-2xs text-fg-muted">This lab still has what your last test did in it. Deploy it again for a clean test.</p> : null}
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="primary" loading={saving} onClick={() => checked(() => void save())}>Save</Button>
          <Button size="sm" variant="ghost" onClick={() => (draftDirty(draft) ? setLeaving(true) : close())}>Cancel</Button>
          <Button
            size="sm"
            variant="secondary"
            className="ml-auto"
            aria-label="Test this exercise"
            disabled={!deployed}
            loading={testing}
            title={deployed ? 'Runs your solutions on your lab, then checks every goal. Make a checkpoint first to go back.' : 'Deploy the lab first'}
            onClick={() => checked(() => void run())}
          >
            {testing ? 'Testing…' : <><FlaskConical /> Test</>}
          </Button>
        </div>
      </footer>

      <Dialog
        open={leaving}
        onOpenChange={setLeaving}
        title="Discard your changes?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setLeaving(false)}>Keep writing</Button>
            <Button variant="danger" onClick={close}>Discard</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">{draft.id ? 'The exercise stays as it was last saved.' : 'This exercise was never saved.'}</p>
      </Dialog>
    </>
  );
}

/** The test on the author's lab. A goal's result shows while that goal is as it was tested. */
function useTest(topologyId: string, ex: ExerciseInput) {
  const [test, setTest] = useState<ExerciseTest | null>(null);
  const [of, setOf] = useState<Record<string, string>>({});
  const running = !!test?.running;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      getExerciseTest(topologyId).then((t) => setTest(t), () => { /* the next look tells */ });
    }, TEST_MS);
    return () => clearInterval(timer);
  }, [running, topologyId]);

  const print = (goals: ExerciseInput['goals']) => Object.fromEntries(goals.map((g) => [g.id, JSON.stringify([g.kind, g.check, g.hold, g.answers, g.choices, g.solution, ex.per_student])]));
  const now = print(ex.goals);
  return {
    test,
    tested: (id: string) => (of[id] === now[id] ? test?.goals.find((g) => g.id === id) : undefined),
    forget: (id: string) => setOf((was) => Object.fromEntries(Object.entries(was).filter(([k]) => k !== id))),
    run: async () => {
      setOf(now);
      try {
        setTest(await testExercise(topologyId, cleaned(ex)));
      } catch (err) {
        toast.error("Couldn't test the exercise", { description: errorMessage(err) });
      }
    },
  };
}

/** `{{port}}` is written somewhere, and nothing says what it is. */
function Nameless({ ex }: { ex: ExerciseInput }) {
  const edit = useAppStore((s) => s.editExerciseDraft);
  const [name] = namelessIn(ex);
  if (!name) return null;
  return (
    <p role="status" className="flex items-center gap-2 rounded-md bg-warning-soft px-2.5 py-1.5 text-xs text-warning">
      <span className="min-w-0 flex-1 break-words">Students would read <code className="font-mono">{placeOf(name)}</code> as it is.</span>
      <Button size="xs" variant="secondary" onClick={() => edit((x) => { x.per_student = [...(x.per_student ?? []), newValue(name)]; })}>One per student</Button>
    </p>
  );
}

/** What most exercises don't need: a time limit, the tutor, when results show, what happens in a
 *  student's lab when they press Start, and what differs per student. Closed, it says what is set. */
function Options({ ex, options, known, problem, valuesProblem }: { ex: ExerciseInput; options: SelectOption<string>[]; known: { has(id: string): boolean }; problem: string | null; valuesProblem: string | null }) {
  const edit = useAppStore((s) => s.editExerciseDraft);
  const [opened, setOpen] = useState(false);
  const open = opened || !!problem || !!valuesProblem;
  const steps = ex.setup?.steps ?? [];
  const traffic = ex.setup?.traffic ?? [];
  const setup = (recipe: (s: { steps: typeof steps; traffic: ExerciseTraffic[] }) => void) => edit((x) => {
    const s = { steps: x.setup?.steps ?? [], traffic: x.setup?.traffic ?? [] };
    recipe(s);
    x.setup = s;
  });
  const picks = options.map((o) => ({ value: o.value, label: String(o.label) }));

  return (
    <section aria-label="More options" className="rounded-md border border-border bg-surface-2/40">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-1.5 px-2.5 py-2 text-left text-xs outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
      >
        <ChevronRight className={cn('size-3.5 shrink-0 text-fg-subtle transition-transform', open && 'rotate-90')} aria-hidden />
        <span className="font-medium text-fg">More options</span>
        <span className="min-w-0 truncate text-2xs text-fg-muted">{optionsSet(ex)}</span>
      </button>
      {open ? (
        <div className="space-y-2.5 border-t border-border/70 px-2.5 pb-2.5 pt-2">
          <Field inline label="Time limit">
            {(ctl) => (
              <span className="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
                <Input
                  {...ctl}
                  className="h-6 w-14 shrink-0 px-1.5 text-xs"
                  inputMode="numeric"
                  value={ex.time_limit_min ?? ''}
                  onChange={(e) => {
                    const digits = e.target.value.replace(/\D/g, '');
                    edit((x) => { x.time_limit_min = digits ? Math.min(Number(digits), 1440) || null : null; });
                  }}
                  placeholder="None"
                />
                min{ex.time_limit_min ? <span className="min-w-0 text-2xs">Going over is marked, nothing locks</span> : null}
              </span>
            )}
          </Field>
          <Field inline label="AI tutor while they work">
            {(ctl) => <Switch {...ctl} checked={!!ex.tutor_allowed} onCheckedChange={(on) => edit((x) => { x.tutor_allowed = on; })} />}
          </Field>
          <Field inline label="Show results">
            {(ctl) => (
              <span title="After Submit: until then nothing tells them what is right, and they can change every answer">
                <Select
                  {...ctl}
                  size="sm"
                  className="h-6 w-auto text-xs"
                  value={ex.results_at_submit ? 'submit' : 'now'}
                  onValueChange={(when) => edit((x) => { x.results_at_submit = when === 'submit'; })}
                  options={RESULTS}
                />
              </span>
            )}
          </Field>
          <div className="space-y-1.5">
            <p className="text-xs font-medium text-fg-muted" title="Runs in the student’s lab, without showing them">Prepare the lab when they start</p>
            {traffic.map((row, i) => {
              const set = (patch: Partial<ExerciseTraffic>) => setup((s) => { s.traffic = s.traffic.map((t, j) => (j === i ? { ...t, ...patch } : t)); });
              return (
                <div key={i} className="space-y-1.5 rounded-md border border-border bg-surface p-1.5">
                  <div className="flex items-center gap-1.5" title={paceHint(row.service, row.pace)}>
                    <Select size="sm" className="h-6 w-32 text-xs" value={row.service} onValueChange={(service) => set({ service })} options={SERVICES} aria-label="What is asked" />
                    <Select size="sm" className="h-6 w-20 text-xs" value={row.pace} onValueChange={(pace) => set({ pace })} options={PACES} aria-label="Pace" />
                    <IconButton label="Delete traffic" tooltip="Delete" size="icon-xs" className="ml-auto" onClick={() => setup((s) => { s.traffic = s.traffic.filter((_, j) => j !== i); })}><Trash2 /></IconButton>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <MultiSelect size="sm" className="min-w-0 flex-1" value={row.senders.filter((id) => known.has(id))} onValueChange={(senders) => set({ senders })} options={picks} placeholder="From…" aria-label="Senders" />
                    <ArrowRight className="size-3.5 shrink-0 text-fg-subtle" aria-hidden />
                    <MultiSelect size="sm" className="min-w-0 flex-1" value={row.receivers.filter((id) => known.has(id))} onValueChange={(receivers) => set({ receivers })} options={picks} placeholder="To…" aria-label="Receivers" />
                  </div>
                </div>
              );
            })}
            <CommandRows
              rows={steps}
              onChange={(rows) => setup((s) => { s.steps = rows; })}
              nodes={options}
              placeholder="e.g. ip route del default"
              keep
              more={(
                <Button size="xs" variant="outline" title="Ordinary traffic, which students can see" onClick={() => setup((s) => { s.traffic = [...s.traffic, { service: 'web', pace: 'normal', senders: [], receivers: [] }]; })}><Plus /> Everyday traffic</Button>
              )}
            />
            {problem ? <p role="alert" className="text-2xs text-danger">{problem}</p> : null}
          </div>
          <PerStudent values={ex.per_student ?? []} problem={valuesProblem} onChange={(values) => edit((x) => { x.per_student = values; })} />
        </div>
      ) : null}
    </section>
  );
}
