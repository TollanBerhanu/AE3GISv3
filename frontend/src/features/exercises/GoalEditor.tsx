import { useState } from 'react';
import { ArrowRight, ChevronDown, ChevronUp, FlaskConical, Plus, Trash2 } from 'lucide-react';
import type { CheckResult, ExerciseGoal, ExerciseTest, GoalCheck } from '@/api/client';
import { errorMessage, tryGoal } from '@/api/client';
import { cn } from '@/lib/cn';
import { Badge, Button, IconButton, Input, Select, Spinner, type SelectOption } from '@/ui';
import { CommandRows, DeviceSelect } from './CommandRows';
import { GrowingText } from './GrowingText';
import { checkChoice, checkProblem, newCheck, withChoice, type CheckChoice } from './model';

const KINDS: SelectOption<ExerciseGoal['kind']>[] = [
  { value: 'check', label: 'Checked in the lab' },
  { value: 'answer', label: 'Short answer' },
  { value: 'written', label: 'Written answer, you read it' },
];
const CHOICES: SelectOption<CheckChoice>[] = [
  { value: 'reach', label: 'Can reach' },
  { value: 'blocked', label: 'Can’t reach' },
  { value: 'command', label: 'Command' },
];
type TestGoal = ExerciseTest['goals'][number];
const TEST_BADGE: Record<TestGoal['status'], { tone: 'neutral' | 'success' | 'warning' | 'danger'; label: string }> = {
  waiting: { tone: 'neutral', label: 'Waiting' },
  running: { tone: 'neutral', label: 'Testing…' },
  ok: { tone: 'success', label: 'Works' },
  already: { tone: 'warning', label: 'Already met' },
  failed: { tone: 'danger', label: 'Not met' },
  error: { tone: 'danger', label: 'Couldn’t check' },
  skipped: { tone: 'neutral', label: 'Not tested' },
};

export interface GoalEditorProps {
  goal: ExerciseGoal;
  number: number;
  first: boolean;
  last: boolean;
  nodes: SelectOption[];
  nodeIds: { has(id: string): boolean };
  topologyId: string;
  deployed: boolean;
  problem: string | null;
  test: TestGoal | undefined;
  onChange: (goal: ExerciseGoal) => void;
  onMove: (by: -1 | 1) => void;
  onDelete: (() => void) | null;
}

/** One goal: what to reach, how it is found out, and the help a student gets. */
export function GoalEditor({ goal, number, first, last, nodes, nodeIds, topologyId, deployed, problem, test, onChange, onMove, onDelete }: GoalEditorProps) {
  const set = (patch: Partial<ExerciseGoal>) => onChange({ ...goal, ...patch });
  const [opened, setOpened] = useState<{ hint?: boolean; explanation?: boolean; solution?: boolean }>({});
  const has = {
    hint: !!goal.hint || !!opened.hint,
    explanation: !!goal.explanation || !!opened.explanation,
    solution: !!goal.solution?.length || !!opened.solution,
  };
  const badge = test ? TEST_BADGE[test.status] : null;

  return (
    <li className={cn('group/goal rounded-md border bg-surface-2/40', problem ? 'border-danger/60' : 'border-border')}>
      <div className="flex items-center gap-1.5 border-b border-border/70 py-1 pl-2.5 pr-1">
        <span className="text-xs font-medium text-fg-muted">Goal {number}</span>
        <Select size="sm" className="h-6 w-auto max-w-[65%] text-xs" value={goal.kind} onValueChange={(kind) => set({ kind, check: kind === 'check' ? goal.check ?? newCheck() : goal.check })} options={KINDS} aria-label={`Goal ${number}: how it is met`} />
        {badge ? <Badge tone={badge.tone}>{test!.status === 'running' ? <Spinner className="size-2.5" /> : null}{badge.label}</Badge> : null}
        <span className="ml-auto flex shrink-0 opacity-0 transition-opacity group-focus-within/goal:opacity-100 group-hover/goal:opacity-100">
          <IconButton label="Move up" size="icon-xs" disabled={first} onClick={() => onMove(-1)}><ChevronUp /></IconButton>
          <IconButton label="Move down" size="icon-xs" disabled={last} onClick={() => onMove(1)}><ChevronDown /></IconButton>
          <IconButton label={`Delete goal ${number}`} tooltip="Delete" size="icon-xs" disabled={!onDelete} onClick={() => onDelete?.()}><Trash2 /></IconButton>
        </span>
      </div>
      <div className="space-y-2 p-2">
        <GrowingText className="text-[13px]" value={goal.title} maxLength={500} onValueChange={(title) => set({ title })} placeholder={goal.kind === 'check' ? 'e.g. The engineering laptop can’t reach the PLC' : 'e.g. Which device answers on port 502?'} aria-label={`Goal ${number}`} />

        {goal.kind === 'check' ? (
          <CheckFields check={goal.check ?? newCheck()} onChange={(check) => set({ check })} goal={goal} number={number} nodes={nodes} nodeIds={nodeIds} topologyId={topologyId} deployed={deployed} />
        ) : goal.kind === 'answer' ? (
          <label className="block space-y-1">
            <span className="text-2xs text-fg-muted">Accepted answers, one per line. Capitals and extra spaces don’t matter.</span>
            <GrowingText value={(goal.answers ?? []).join('\n')} onValueChange={(text) => set({ answers: text.split('\n') })} placeholder={'plc-1\n10.0.5.20'} aria-label={`Goal ${number}: accepted answers`} />
          </label>
        ) : null}

        {has.hint ? (
          <Part label="Hint" onRemove={() => { set({ hint: '' }); setOpened({ ...opened, hint: false }); }}>
            <GrowingText value={goal.hint ?? ''} maxLength={4000} autoFocus={opened.hint} onValueChange={(hint) => set({ hint })} placeholder="Shown when the student asks for it. You see that they did." aria-label={`Goal ${number}: hint`} />
          </Part>
        ) : null}
        {has.explanation ? (
          <Part label="Explanation" onRemove={() => { set({ explanation: '' }); setOpened({ ...opened, explanation: false }); }}>
            <GrowingText value={goal.explanation ?? ''} maxLength={8000} autoFocus={opened.explanation} onValueChange={(explanation) => set({ explanation })} placeholder="Shown once the goal is met, and after they submit." aria-label={`Goal ${number}: explanation`} />
          </Part>
        ) : null}
        {has.solution ? (
          <Part label="Solution, for your own test only" onRemove={() => { set({ solution: [] }); setOpened({ ...opened, solution: false }); }}>
            <CommandRows
              rows={(goal.solution ?? []).map((s) => ({ ...s, keep: false }))}
              onChange={(rows) => set({ solution: rows.map(({ node, command }) => ({ node, command })) })}
              nodes={nodes}
              noun="Command"
              placeholder="a command that meets the goal"
            />
          </Part>
        ) : null}
        {has.hint && has.explanation && (has.solution || goal.kind !== 'check') ? null : (
          <div className="flex flex-wrap gap-1">
            {has.hint ? null : <Add onClick={() => setOpened({ ...opened, hint: true })}>Hint</Add>}
            {has.explanation ? null : <Add onClick={() => setOpened({ ...opened, explanation: true })}>Explanation</Add>}
            {has.solution || goal.kind !== 'check' ? null : <Add onClick={() => setOpened({ ...opened, solution: true })}>Solution</Add>}
          </div>
        )}
        {problem ? <p role="alert" className="text-2xs text-danger">{problem}</p> : null}
        {test && !['waiting', 'running', 'ok'].includes(test.status) ? (
          <Result text={test.message} output={test.output} tone={test.status === 'already' ? 'text-warning' : test.status === 'skipped' ? 'text-fg-muted' : 'text-danger'} />
        ) : null}
      </div>
    </li>
  );
}

function CheckFields({ check, onChange, goal, number, nodes, nodeIds, topologyId, deployed }: {
  check: GoalCheck;
  onChange: (check: GoalCheck) => void;
  goal: ExerciseGoal;
} & Pick<GoalEditorProps, 'number' | 'nodes' | 'nodeIds' | 'topologyId' | 'deployed'>) {
  // A result belongs to the check it was made with: editing it takes it away.
  const [tried, setTried] = useState<{ of: string; result: CheckResult | null } | null>(null);
  const of = JSON.stringify(check);
  const shown = tried?.of === of ? tried : null;
  const problem = checkProblem(check, nodeIds);

  const tryIt = async () => {
    setTried({ of, result: null });
    try {
      // Only the check matters here: an unnamed goal can be tried too.
      const result = await tryGoal(topologyId, { ...goal, title: goal.title.trim() || 'Untitled', solution: [] });
      setTried({ of, result });
    } catch (err) {
      setTried({ of, result: { status: 'error', detail: errorMessage(err), output: '', reason: '' } });
    }
  };

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <DeviceSelect value={check.node} onChange={(node) => onChange({ ...check, node })} nodes={nodes} label={`Goal ${number}: ${check.type === 'reach' ? 'from' : 'device'}`} placeholder={check.type === 'reach' ? 'From' : 'Device'} />
        <Select size="sm" className="h-6 w-auto text-xs" value={checkChoice(check)} onValueChange={(choice) => onChange(withChoice(check, choice))} options={CHOICES} aria-label={`Goal ${number}: what to check`} />
        {check.type === 'reach' ? (
          <>
            <ArrowRight className="size-3.5 shrink-0 text-fg-subtle" aria-hidden />
            <DeviceSelect value={check.to} onChange={(to) => onChange({ ...check, to })} nodes={nodes} label={`Goal ${number}: to`} placeholder="To" />
            <Input
              className="h-6 w-24 text-xs"
              inputMode="numeric"
              value={check.port ?? ''}
              onChange={(e) => {
                const digits = e.target.value.replace(/\D/g, '');
                onChange({ ...check, port: digits ? Math.min(Number(digits), 65535) || null : null });
              }}
              placeholder="Port (ping)"
              title="A TCP port. Leave it empty to ping."
              aria-label={`Goal ${number}: TCP port, empty to ping`}
            />
          </>
        ) : null}
      </div>
      {check.type === 'command' ? (
        <>
          <GrowingText mono value={check.command} maxLength={4000} onValueChange={(command) => onChange({ ...check, command })} placeholder="e.g. nft list ruleset" aria-label={`Goal ${number}: command`} />
          <Input
            className="h-7 text-xs"
            value={check.contains ?? ''}
            maxLength={500}
            onChange={(e) => onChange({ ...check, contains: e.target.value })}
            placeholder="Output contains (optional)"
            title="Empty: met when the command succeeds. Put what gives the answer away here, not in the command: only the command enters the device, and a student could catch it there while it runs."
            aria-label={`Goal ${number}: output contains`}
          />
          <p className="text-2xs text-fg-subtle">{check.contains?.trim() ? 'Met when the output holds that text.' : 'Met when the command succeeds.'}</p>
        </>
      ) : null}
      <div className="flex items-center gap-2">
        <Button size="xs" variant="outline" disabled={!!problem || !deployed} loading={!!shown && !shown.result} title={!deployed ? 'Deploy the lab first' : problem ?? 'Run this check on your lab as it is now'} onClick={() => void tryIt()}><FlaskConical /> Try it now</Button>
        {shown?.result ? (
          <span role="status" className={cn('text-2xs', shown.result.status === 'met' ? 'text-success' : shown.result.status === 'unmet' ? 'text-fg-muted' : 'text-danger')}>
            {shown.result.status === 'met' ? 'Met right now' : shown.result.status === 'unmet' ? 'Not met right now' : 'Couldn’t check'}
          </span>
        ) : null}
      </div>
      {shown?.result && (shown.result.detail || shown.result.output) ? <Result text={shown.result.detail ?? ''} output={shown.result.output ?? ''} tone="text-fg-muted" /> : null}
    </div>
  );
}

function Part({ label, onRemove, children }: { label: string; onRemove: () => void; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-2xs text-fg-muted">{label}</span>
        <IconButton label={`Remove the ${label.split(',')[0].toLowerCase()}`} tooltip="Remove" size="icon-xs" onClick={onRemove}><Trash2 /></IconButton>
      </div>
      {children}
    </div>
  );
}

const Add = ({ onClick, children }: { onClick: () => void; children: React.ReactNode }) => (
  <Button size="xs" variant="ghost" onClick={onClick}><Plus /> {children}</Button>
);

function Result({ text, output, tone }: { text: string; output: string; tone: string }) {
  return (
    <div className="space-y-1">
      {text ? <p className={cn('text-2xs', tone)}>{text}</p> : null}
      {output.trim() ? <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded border border-border bg-surface px-2 py-1 font-mono text-2xs text-fg-muted">{output.trim()}</pre> : null}
    </div>
  );
}
