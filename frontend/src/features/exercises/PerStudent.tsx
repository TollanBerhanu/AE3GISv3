import { Plus, Trash2 } from 'lucide-react';
import type { ExerciseValue } from '@/api/client';
import { Button, IconButton, Input, Select, type SelectOption } from '@/ui';
import { GrowingText } from './GrowingText';
import { newValue, nextName, placeOf } from './model';

const KINDS: SelectOption<ExerciseValue['kind']>[] = [
  { value: 'number', label: 'Number' },
  { value: 'code', label: 'Random code' },
  { value: 'pick', label: 'One of a list' },
];
const MOST = 1_000_000_000;

/** What each student has their own of, so that an answer passed on is the wrong one. */
export function PerStudent({ values, problem, onChange }: { values: ExerciseValue[]; problem: string | null; onChange: (values: ExerciseValue[]) => void }) {
  const set = (i: number, patch: Partial<ExerciseValue>) => onChange(values.map((v, j) => (j === i ? { ...v, ...patch } : v)));
  const first = values[0]?.name || 'port';
  return (
    <div className="space-y-1.5">
      <p className="text-xs font-medium text-fg-muted" title="Each student gets their own and keeps it when they start over. Changing one here gives everyone a new one, also in the middle of a try.">Different for each student</p>
      {values.map((v, i) => {
        const name = v.name || `value ${i + 1}`;
        return (
          <div key={i} className="space-y-1.5 rounded-md border border-border bg-surface p-1.5">
            <div className="flex items-center gap-1.5">
              <Input className="h-6 min-w-0 flex-1 px-1.5 font-mono text-xs" value={v.name} maxLength={32} onChange={(e) => set(i, { name: e.target.value.trim() })} placeholder="name" aria-label={`Value ${i + 1}: name`} />
              <Select size="sm" className="h-6 w-auto shrink-0 text-xs" value={v.kind} onValueChange={(kind) => set(i, { kind })} options={KINDS} aria-label={`${name}: what it is`} />
              <IconButton label={`Delete ${name}`} tooltip="Delete" size="icon-xs" onClick={() => onChange(values.filter((_, j) => j !== i))}><Trash2 /></IconButton>
            </div>
            {v.kind === 'number' ? (
              <div className="flex items-center gap-1.5 text-xs text-fg-muted">
                from <Count value={v.min} most={MOST} onChange={(min) => set(i, { min })} label={`${name}: lowest`} />
                to <Count value={v.max} most={MOST} onChange={(max) => set(i, { max })} label={`${name}: highest`} />
              </div>
            ) : v.kind === 'code' ? (
              <div className="flex items-center gap-1.5 text-xs text-fg-muted">
                <Count value={v.length} most={32} least={4} onChange={(length) => set(i, { length })} label={`${name}: how many characters`} /> letters and digits
              </div>
            ) : (
              <GrowingText value={(v.options ?? []).join('\n')} onValueChange={(text) => set(i, { options: text.split('\n') })} placeholder="One per line" aria-label={`${name}: the list`} />
            )}
          </div>
        );
      })}
      <div className="flex items-center gap-2">
        <Button size="xs" variant="outline" disabled={values.length >= 20} onClick={() => onChange([...values, newValue(nextName(values))])}><Plus /> Value</Button>
        {values.length ? <span className="min-w-0 text-2xs text-fg-muted">Write <code className="font-mono text-fg">{placeOf(first)}</code> where it goes: in texts, answers, checks and commands.</span> : null}
      </div>
      {problem ? <p role="alert" className="text-2xs text-danger">{problem}</p> : null}
    </div>
  );
}

function Count({ value, least = 0, most, onChange, label }: { value: number; least?: number; most: number; onChange: (n: number) => void; label: string }) {
  return (
    <Input
      className="h-6 w-20 px-1.5 text-xs"
      inputMode="numeric"
      value={value}
      onChange={(e) => onChange(Math.min(Number(e.target.value.replace(/\D/g, '')), most))}
      onBlur={() => { if (value < least) onChange(least); }}
      aria-label={label}
    />
  );
}
