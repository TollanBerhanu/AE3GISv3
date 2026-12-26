import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, ChevronRight, FlaskConical, Plus, Trash2, TriangleAlert } from 'lucide-react';
import type { ExerciseInput, ExerciseTest, ExerciseTraffic } from '@/api/client';
import { errorMessage, getExerciseTest, testExercise } from '@/api/client';
import { cn } from '@/lib/cn';
import { nodesOf } from '@/features/monitor/selection';
import { PACES, paceHint, SERVICES } from '@/features/traffic/everyday';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { Button, Dialog, Field, IconButton, Input, MultiSelect, Select, Switch, toast, type SelectOption } from '@/ui';
import { saveExerciseDraft } from './actions';
import { CommandRows } from './CommandRows';
import { GoalEditor } from './GoalEditor';
import { GrowingText } from './GrowingText';
import { cleaned, draftDirty, newGoal, problemsOf } from './model';

const TEST_MS = 1000;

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
  const { test, tested, run } = useTest(topologyId, ex);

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

  return (
    <>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
        <Field label="Title" error={shown?.title}>
          {(ctl) => <Input {...ctl} value={ex.title} maxLength={200} autoFocus={!draft.id} onChange={(e) => edit((x) => { x.title = e.target.value; })} placeholder="e.g. Keep the laptop out of the plant network" />}
        </Field>
        <Field label="Instructions">
          {(ctl) => <GrowingText {...ctl} className="min-h-14" value={ex.instructions ?? ''} maxLength={20000} onValueChange={(v) => edit((x) => { x.instructions = v; })} placeholder="The situation, and what you want. Markdown works." />}
        </Field>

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
              topologyId={topologyId}
              deployed={deployed}
              problem={shown?.goals[g.id] ?? null}
              test={tested(g.id)}
              onChange={(goal) => edit((x) => { x.goals[i] = goal; })}
              onMove={(by) => edit((x) => { const [goal] = x.goals.splice(i, 1); x.goals.splice(i + by, 0, goal); })}
              onDelete={ex.goals.length > 1 ? () => edit((x) => { x.goals.splice(i, 1); }) : null}
            />
          ))}
        </ol>
        <Button size="sm" variant="outline" disabled={ex.goals.length >= 40} onClick={() => edit((x) => { x.goals.push(newGoal()); })}><Plus /> Goal</Button>

        <div className="space-y-2.5 border-t border-border pt-3">
          <Field inline label="Time limit" hint={undefined}>
            {(ctl) => (
              <span className="flex items-center gap-1.5 text-xs text-fg-muted" title="Going over is marked. Nothing locks.">
                <Input
                  {...ctl}
                  className="h-7 w-20 text-xs"
                  inputMode="numeric"
                  value={ex.time_limit_min ?? ''}
                  onChange={(e) => {
                    const digits = e.target.value.replace(/\D/g, '');
                    edit((x) => { x.time_limit_min = digits ? Math.min(Number(digits), 1440) || null : null; });
                  }}
                  placeholder="None"
                />
                min
              </span>
            )}
          </Field>
          <Field inline label="AI tutor while they work">
            {(ctl) => <Switch {...ctl} checked={!!ex.tutor_allowed} onCheckedChange={(on) => edit((x) => { x.tutor_allowed = on; })} />}
          </Field>
        </div>
        <LabPreparation ex={ex} options={options} known={nodes} problem={shown?.setup ?? null} />
      </div>

      <footer className="shrink-0 space-y-1.5 border-t border-border px-3 py-2">
        {test?.problem ? <p role="alert" className="flex items-start gap-1 text-2xs text-danger"><TriangleAlert className="mt-px size-3 shrink-0" aria-hidden /> {test.problem}</p> : null}
        {shown ? <p role="alert" className="text-2xs text-danger">Something is missing above.</p> : null}
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="primary" loading={saving} onClick={() => checked(() => void save())}>Save</Button>
          <Button size="sm" variant="ghost" onClick={() => (draftDirty(draft) ? setLeaving(true) : close())}>Cancel</Button>
          <Button
            size="sm"
            variant="secondary"
            className="ml-auto"
            disabled={!deployed}
            loading={testing}
            title={deployed ? 'Prepares your lab, runs your solutions and checks every goal. It changes the lab: make a checkpoint first to go back.' : 'Deploy the lab first'}
            onClick={() => checked(() => void run())}
          >
            {testing ? 'Testing…' : <><FlaskConical /> Test this exercise</>}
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

  const print = (goals: ExerciseInput['goals']) => Object.fromEntries(goals.map((g) => [g.id, JSON.stringify([g.kind, g.check, g.answers, g.solution])]));
  const now = print(ex.goals);
  return {
    test,
    tested: (id: string) => (of[id] === now[id] ? test?.goals.find((g) => g.id === id) : undefined),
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

/** What happens in a student's lab when they press Start, without them seeing it. */
function LabPreparation({ ex, options, known, problem }: { ex: ExerciseInput; options: SelectOption<string>[]; known: { has(id: string): boolean }; problem: string | null }) {
  const edit = useAppStore((s) => s.editExerciseDraft);
  const steps = ex.setup?.steps ?? [];
  const traffic = ex.setup?.traffic ?? [];
  const count = steps.length + traffic.length;
  const [opened, setOpen] = useState(count > 0);
  const open = opened || !!problem;
  const setup = (recipe: (s: { steps: typeof steps; traffic: ExerciseTraffic[] }) => void) => edit((x) => {
    const s = { steps: x.setup?.steps ?? [], traffic: x.setup?.traffic ?? [] };
    recipe(s);
    x.setup = s;
  });
  const picks = options.map((o) => ({ value: o.value, label: String(o.label) }));

  return (
    <section aria-label="Prepare the lab" className="rounded-md border border-border bg-surface-2/40">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-1.5 px-2.5 py-2 text-left text-xs outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
      >
        <ChevronRight className={cn('size-3.5 shrink-0 text-fg-subtle transition-transform', open && 'rotate-90')} aria-hidden />
        <span className="font-medium text-fg">Prepare the lab</span>
        <span className="min-w-0 truncate text-2xs text-fg-muted">{count ? `${count} step${count === 1 ? '' : 's'}` : 'optional: a fault or an attack, when they start'}</span>
      </button>
      {open ? (
        <div className="space-y-3 border-t border-border/70 px-2.5 pb-2.5 pt-2">
          <p className="text-2xs text-fg-muted">Runs in the student’s lab when they start, without showing them.</p>
          <CommandRows rows={steps} onChange={(rows) => setup((s) => { s.steps = rows; })} nodes={options} noun="Command" placeholder="e.g. ip route del default" keep />
          <div className="space-y-1.5">
            {traffic.map((row, i) => {
              const set = (patch: Partial<ExerciseTraffic>) => setup((s) => { s.traffic = s.traffic.map((t, j) => (j === i ? { ...t, ...patch } : t)); });
              return (
                <div key={i} className="space-y-1.5 rounded-md border border-border bg-surface p-1.5">
                  <div className="flex items-center gap-1.5">
                    <Select size="sm" className="h-6 w-32 text-xs" value={row.service} onValueChange={(service) => set({ service })} options={SERVICES} aria-label="What is asked" />
                    <Select size="sm" className="h-6 w-20 text-xs" value={row.pace} onValueChange={(pace) => set({ pace })} options={PACES} aria-label="Pace" />
                    <IconButton label="Delete traffic" tooltip="Delete" size="icon-xs" className="ml-auto" onClick={() => setup((s) => { s.traffic = s.traffic.filter((_, j) => j !== i); })}><Trash2 /></IconButton>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <MultiSelect size="sm" className="min-w-0 flex-1" value={row.senders.filter((id) => known.has(id))} onValueChange={(senders) => set({ senders })} options={picks} placeholder="From…" aria-label="Senders" />
                    <ArrowRight className="size-3.5 shrink-0 text-fg-subtle" aria-hidden />
                    <MultiSelect size="sm" className="min-w-0 flex-1" value={row.receivers.filter((id) => known.has(id))} onValueChange={(receivers) => set({ receivers })} options={picks} placeholder="To…" aria-label="Receivers" />
                  </div>
                  <p className="text-2xs text-fg-subtle">{paceHint(row.service, row.pace)}. Students see this one: it is ordinary traffic.</p>
                </div>
              );
            })}
            <Button size="xs" variant="outline" onClick={() => setup((s) => { s.traffic = [...s.traffic, { service: 'web', pace: 'normal', senders: [], receivers: [] }]; })}><Plus /> Everyday traffic</Button>
          </div>
          {problem ? <p role="alert" className="text-2xs text-danger">{problem}</p> : null}
        </div>
      ) : null}
    </section>
  );
}
