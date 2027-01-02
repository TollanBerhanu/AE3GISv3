import { useRef, useState } from 'react';
import { ArrowRight, ChevronDown, ChevronUp, Ellipsis, FlaskConical, Lightbulb, ListChecks, Plus, ShieldCheck, Text, Trash2, X } from 'lucide-react';
import type { CheckResult, ExerciseGoal, ExerciseTest, ExerciseValue, GoalCheck } from '@/api/client';
import { errorMessage, tryGoal } from '@/api/client';
import { cn } from '@/lib/cn';
import {
  Badge, Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, IconButton, Input, Select, Spinner, type SelectOption,
} from '@/ui';
import { CommandRows, DeviceSelect } from './CommandRows';
import { GrowingText } from './GrowingText';
import { checkProblem, newCheck, wayOf, withWay, type Way } from './model';

const WAYS: SelectOption<Way>[] = [
  { value: 'reach', label: 'Can reach', group: 'Checked in the lab' },
  { value: 'blocked', label: 'Can’t reach', group: 'Checked in the lab' },
  { value: 'command', label: 'Command', group: 'Checked in the lab' },
  { value: 'choice', label: 'Multiple choice', group: 'A question' },
  { value: 'answer', label: 'Short answer', group: 'A question' },
  { value: 'written', label: 'Written answer', group: 'A question' },
];
const EXAMPLE: Record<Way, string> = {
  reach: 'e.g. The HMI still reaches the PLC',
  blocked: 'e.g. The laptop can’t reach the PLC',
  command: 'e.g. The firewall logs what it drops',
  choice: 'e.g. Which of these is encrypted?',
  answer: 'e.g. Which port does the PLC answer on?',
  written: 'e.g. Why is that port a risk?',
};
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
  /** The exercise's values that differ per student: what `{{name}}` stands for in a check. */
  perStudent: ExerciseValue[];
  topologyId: string;
  deployed: boolean;
  problem: string | null;
  /** The last test's result, which a later "Try it now" takes the place of. */
  test: TestGoal | undefined;
  onTry: () => void;
  onChange: (goal: ExerciseGoal) => void;
  onMove: (by: -1 | 1) => void;
  onDelete: (() => void) | null;
}

type Extra = 'hint' | 'explanation' | 'solution';

/** One goal: what to reach and how it is found out. The rest (a hint, an
 *  explanation, a solution) is in its menu, and shows once it is there. */
export function GoalEditor({ goal, number, first, last, nodes, nodeIds, perStudent, topologyId, deployed, problem, test, onTry, onChange, onMove, onDelete }: GoalEditorProps) {
  const set = (patch: Partial<ExerciseGoal>) => onChange({ ...goal, ...patch });
  const way = wayOf(goal);
  const check = goal.kind === 'check' ? goal.check ?? newCheck() : null;
  const [opened, setOpened] = useState<Extra | null>(null);
  const has = (extra: Extra) => opened === extra || !!goal[extra]?.length;
  const name = `Goal ${number}`;
  // Added once the menu is gone, so the new box gets the focus and not the menu's button.
  const adding = useRef<Extra | null>(null);

  // A result belongs to the check it was made with: editing it takes it away.
  const [tried, setTried] = useState<{ of: string; result: CheckResult | null } | null>(null);
  const of = JSON.stringify([goal.check, perStudent]);
  const shown = check && !test && tried?.of === of ? tried : null;
  const blocked = !deployed ? 'Deploy the lab first' : check ? checkProblem(check, nodeIds) : null;
  const tryIt = async () => {
    onTry();
    setTried({ of, result: null });
    try {
      // Only the check matters here: an unnamed goal can be tried too.
      const result = await tryGoal(topologyId, { ...goal, title: goal.title.trim() || 'Untitled', solution: [] }, perStudent);
      setTried({ of, result });
    } catch (err) {
      setTried({ of, result: { status: 'error', detail: errorMessage(err), output: '', reason: '' } });
    }
  };

  return (
    <li id={`goal-${goal.id}`} className={cn('group/goal space-y-1.5 rounded-md border bg-surface-2/40 p-1.5', problem ? 'border-danger/60' : 'border-border')}>
      <div className="flex items-start gap-1">
        <span className="w-4 shrink-0 pt-1 text-right text-xs tabular-nums text-fg-subtle" aria-hidden>{number}</span>
        <GrowingText className="border-transparent bg-transparent text-[13px] hover:border-border focus:bg-surface" value={goal.title} maxLength={500} onValueChange={(title) => set({ title })} placeholder={EXAMPLE[way]} aria-label={name} />
        {test ? (
          <Badge className="mt-1" tone={TEST_BADGE[test.status].tone}>{test.status === 'running' ? <Spinner className="size-2.5" /> : null}{test.status === 'ok' && goal.kind === 'written' ? 'You read it' : TEST_BADGE[test.status].label}</Badge>
        ) : null}
        <DropdownMenu>
          <DropdownMenuTrigger asChild><IconButton label={`${name}: more`} tooltip="More" size="icon-xs" className="mt-0.5"><Ellipsis /></IconButton></DropdownMenuTrigger>
          <DropdownMenuContent align="end" onCloseAutoFocus={(e) => {
            if (!adding.current) return;
            e.preventDefault();
            setOpened(adding.current);
            adding.current = null;
          }}>
            {has('hint') ? null : <DropdownMenuItem onSelect={() => { adding.current = 'hint'; }}><Lightbulb /> Add a hint</DropdownMenuItem>}
            {has('explanation') ? null : <DropdownMenuItem onSelect={() => { adding.current = 'explanation'; }}><Text /> Add an explanation</DropdownMenuItem>}
            {has('solution') || !check ? null : <DropdownMenuItem onSelect={() => { adding.current = 'solution'; }}><ListChecks /> Add a solution, for your test</DropdownMenuItem>}
            <DropdownMenuItem disabled={first} onSelect={() => onMove(-1)}><ChevronUp /> Move up</DropdownMenuItem>
            <DropdownMenuItem disabled={last} onSelect={() => onMove(1)}><ChevronDown /> Move down</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="danger" disabled={!onDelete} onSelect={() => onDelete?.()}><Trash2 /> Delete goal</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div className="space-y-1.5 pl-5">
        <div className="flex flex-wrap items-center gap-1">
          <Select size="sm" className="h-6 w-auto shrink-0 text-xs" value={way} onValueChange={(w) => onChange(withWay(goal, w))} options={WAYS} aria-label={`${name}: how it is met`} />
          {check?.type === 'command' ? <DeviceSelect className="max-w-[calc(100%-3.5rem)]" value={check.node} onChange={(node) => set({ check: { ...check, node } })} nodes={nodes} label={`${name}: device`} /> : null}
          {check ? (
            <span className="ml-auto flex shrink-0">
              <IconButton
                label="Check again at Submit"
                tooltip={goal.hold ? 'Checked again at Submit. Click to let it stay met' : 'Check again at Submit, for something they mustn’t break'}
                size="icon-xs"
                variant={goal.hold ? 'secondary' : 'ghost'}
                aria-pressed={!!goal.hold}
                onClick={() => set({ hold: !goal.hold })}
              >
                <ShieldCheck />
              </IconButton>
              <IconButton label="Try it now" tooltip={blocked ?? 'Try it now, on your lab'} size="icon-xs" disabled={!!blocked || (!!shown && !shown.result)} onClick={() => void tryIt()}>
                {shown && !shown.result ? <Spinner className="size-3" /> : <FlaskConical />}
              </IconButton>
            </span>
          ) : null}
        </div>
        {check ? <CheckFields check={check} onChange={(c) => set({ check: c })} name={name} nodes={nodes} /> : null}
        {goal.kind === 'answer' ? (
          <GrowingText value={(goal.answers ?? []).join('\n')} onValueChange={(text) => set({ answers: text.split('\n') })} placeholder="Accepted answers, one per line" title="Capitals and extra spaces don’t matter" aria-label={`${name}: accepted answers`} />
        ) : null}
        {goal.kind === 'choice' ? <Choices goal={goal} name={name} onChange={set} /> : null}
        {shown?.result ? (
          <Result
            text={[shown.result.status === 'met' ? 'Met right now' : shown.result.status === 'unmet' ? 'Not met right now' : 'Couldn’t check', shown.result.detail].filter(Boolean).join(': ')}
            output={shown.result.output ?? ''}
            tone={shown.result.status === 'met' ? 'text-success' : shown.result.status === 'unmet' ? 'text-fg-muted' : 'text-danger'}
          />
        ) : null}

        {has('hint') ? <Extra label="Hint" value={goal.hint ?? ''} max={4000} autoFocus={opened === 'hint'} onChange={(hint) => set({ hint })} placeholder="Shown when they ask for it" name={name} /> : null}
        {has('explanation') ? <Extra label="Explanation" value={goal.explanation ?? ''} max={8000} autoFocus={opened === 'explanation'} onChange={(explanation) => set({ explanation })} placeholder="Shown once the goal is met" name={name} /> : null}
        {check && has('solution') ? (
          <div className="space-y-1">
            <span className="text-2xs text-fg-muted">Solution, only for your test</span>
            <CommandRows
              rows={(goal.solution ?? []).map((s) => ({ ...s, keep: false }))}
              onChange={(rows) => set({ solution: rows.map(({ node, command }) => ({ node, command })) })}
              nodes={nodes}
              placeholder="a command that meets the goal"
            />
          </div>
        ) : null}
        {problem ? <p role="alert" className="text-2xs text-danger">{problem}</p> : null}
        {test && !['waiting', 'running', 'ok'].includes(test.status) ? (
          <Result text={test.message} output={test.output} tone={test.status === 'already' ? 'text-warning' : test.status === 'skipped' ? 'text-fg-muted' : 'text-danger'} />
        ) : null}
      </div>
    </li>
  );
}

/** What there is to pick, the right ones ticked. A right one that is reworded stays right. */
function Choices({ goal, name, onChange }: { goal: ExerciseGoal; name: string; onChange: (patch: Partial<ExerciseGoal>) => void }) {
  const choices = goal.choices ?? [];
  const right = goal.answers ?? [];
  const rows = useRef<HTMLUListElement>(null);
  const isRight = (c: string) => !!c.trim() && right.includes(c);
  const reword = (i: number, text: string) => onChange({
    choices: choices.map((c, j) => (j === i ? text : c)),
    answers: isRight(choices[i]) ? right.map((a) => (a === choices[i] ? text : a)) : right,
  });
  const add = () => {
    if (choices.length >= 12) return;
    onChange({ choices: [...choices, ''] });
    setTimeout(() => rows.current?.querySelector<HTMLInputElement>('li:last-child input:not([type=checkbox])')?.focus(), 0);
  };
  return (
    <div className="space-y-1">
      <ul ref={rows} className="space-y-1">
        {choices.map((c, i) => (
          <li key={i} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              className="size-3.5 shrink-0 accent-[var(--success)]"
              checked={isRight(c)}
              disabled={!c.trim()}
              onChange={(e) => onChange({ answers: e.target.checked ? [...choices.filter(isRight), c] : choices.filter((x) => x !== c && isRight(x)) })}
              title="Right"
              aria-label={`${name}: choice ${i + 1} is right`}
            />
            <Input
              className="h-6 text-xs"
              value={c}
              maxLength={300}
              onChange={(e) => reword(i, e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } }}
              placeholder={`Choice ${i + 1}`}
              aria-label={`${name}: choice ${i + 1}`}
            />
            <IconButton label={`Delete choice ${i + 1}`} tooltip="Delete" size="icon-xs" disabled={choices.length <= 2} onClick={() => onChange({ choices: choices.filter((_, j) => j !== i), answers: right.filter((a) => a !== c) })}><X /></IconButton>
          </li>
        ))}
      </ul>
      <div className="flex items-center gap-2">
        <Button size="xs" variant="outline" disabled={choices.length >= 12} onClick={add}><Plus /> Choice</Button>
        <span className="text-2xs text-fg-muted">{choices.filter(isRight).length > 1 ? 'Students pick all that apply' : 'Tick what is right'}</span>
      </div>
    </div>
  );
}

function CheckFields({ check, onChange, name, nodes }: { check: GoalCheck; onChange: (check: GoalCheck) => void; name: string; nodes: SelectOption[] }) {
  if (check.type === 'reach') {
    return (
      <div className="flex items-center gap-1">
        <DeviceSelect className="min-w-0 flex-1" value={check.node} onChange={(node) => onChange({ ...check, node })} nodes={nodes} label={`${name}: from`} placeholder="From" />
        <ArrowRight className="size-3.5 shrink-0 text-fg-subtle" aria-hidden />
        <DeviceSelect className="min-w-0 flex-1" value={check.to} onChange={(to) => onChange({ ...check, to })} nodes={nodes} label={`${name}: to`} placeholder="To" />
        <Input
          className="h-6 w-16 shrink-0 px-1.5 text-xs"
          value={check.port ?? ''}
          onChange={(e) => {
            const text = e.target.value.trim();
            const digits = text.replace(/\D/g, '');
            onChange({ ...check, port: text.startsWith('{') ? text : digits ? Math.min(Number(digits), 65535) || null : null });
          }}
          placeholder="Port"
          title="A TCP port, or the {{name}} of a number that differs per student. Empty: ping"
          aria-label={`${name}: TCP port, empty to ping`}
        />
      </div>
    );
  }
  return (
    <>
      <GrowingText mono value={check.command} maxLength={4000} onValueChange={(command) => onChange({ ...check, command })} placeholder="e.g. iptables -S FORWARD" title="Runs on the device when the goal is checked, for example to look at its firewall rules or a file" aria-label={`${name}: command`} />
      <Input
        className="h-7 text-xs"
        value={check.contains ?? ''}
        maxLength={500}
        onChange={(e) => onChange({ ...check, contains: e.target.value })}
        placeholder="Output contains (empty: it succeeds)"
        title="Put what gives the answer away here, not in the command: a student could see the command on the device while it runs. Error messages don’t count."
        aria-label={`${name}: output contains`}
      />
    </>
  );
}

function Extra({ label, value, max, autoFocus, onChange, placeholder, name }: { label: string; value: string; max: number; autoFocus: boolean; onChange: (v: string) => void; placeholder: string; name: string }) {
  return (
    <label className="block space-y-1">
      <span className="text-2xs text-fg-muted">{label}</span>
      <GrowingText value={value} maxLength={max} autoFocus={autoFocus} onValueChange={onChange} placeholder={placeholder} aria-label={`${name}: ${label.toLowerCase()}`} />
    </label>
  );
}

function Result({ text, output, tone }: { text: string; output: string; tone: string }) {
  return (
    <div className="space-y-1" role="status">
      {text ? <p className={cn('text-2xs', tone)}>{text}</p> : null}
      {output.trim() ? <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded border border-border bg-surface px-2 py-1 font-mono text-2xs text-fg-muted">{output.trim()}</pre> : null}
    </div>
  );
}
