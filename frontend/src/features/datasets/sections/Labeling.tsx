import { ArrowRight, Plus, ShieldCheck, Trash2 } from 'lucide-react';
import type { DatasetLabeling, DatasetRule } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { Button, IconButton, MultiSelect, Select, Switch, type SelectOption } from '@/ui';
import { infrastructureRules } from '../model';

const PROTOCOLS: SelectOption<DatasetRule['protocol']>[] = [
  { value: 'any', label: 'Any' },
  { value: 'tcp', label: 'TCP' },
  { value: 'udp', label: 'UDP' },
  { value: 'icmp', label: 'ICMP' },
  { value: 'icmp6', label: 'ICMPv6' },
  { value: 'ospf', label: 'OSPF' },
  { value: 'igmp', label: 'IGMP' },
];

function BinaryLabel({ value, onChange }: { value: 'attack' | 'benign'; onChange: (v: 'attack' | 'benign') => void }) {
  return (
    <div role="radiogroup" aria-label="Rule label" className="inline-flex shrink-0 overflow-hidden rounded-md border border-border">
      {(['benign', 'attack'] as const).map((v) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          className={cn(
            'h-6 px-2 text-xs font-medium capitalize outline-none focus-visible:ring-2 focus-visible:ring-accent/40',
            value === v ? (v === 'attack' ? 'bg-danger-soft text-danger' : 'bg-success-soft text-success') : 'text-fg-muted hover:bg-hover',
          )}
        >
          {v}
        </button>
      ))}
    </div>
  );
}

/** ③ How traffic gets its label: from the block that caused it, else a rule,
 *  else unlabeled. Labeling can be switched off (unlabelled tables). */
export function Labeling({ labeling, nodeOptions, classList, edit }: {
  labeling: DatasetLabeling;
  nodeOptions: SelectOption[];
  classList: string;
  edit: (change: (l: DatasetLabeling) => void) => void;
}) {
  const pick = nodeOptions.map((o) => ({ value: o.value, label: String(o.label) }));
  const hasInfra = labeling.rules.some((r) => r.className === 'infrastructure');
  return (
    <div className="space-y-2">
      <label className="flex items-center gap-2 text-xs text-fg">
        <Switch checked={labeling.enabled} onCheckedChange={(enabled) => edit((l) => { l.enabled = enabled; })} aria-label="Label the dataset" />
        Label the dataset
      </label>
      {labeling.enabled ? (
        <>
          <p className="text-2xs leading-relaxed text-fg-muted">
            A flow takes the label of the block that caused it. Rules label what no block starts (an HMI polling its PLC, routing).
            Anything else stays <span className="font-medium text-fg">unlabeled</span>, never assumed benign.
          </p>
          {labeling.rules.map((r, i) => {
            const set = (change: (x: DatasetRule) => void) => edit((l) => { change(l.rules[i]); });
            return (
              <div key={r.id} className="group/rule space-y-1 rounded-md border border-border bg-surface p-1.5">
                <div className="flex items-center gap-1">
                  <MultiSelect size="sm" className="min-w-0 flex-1" value={r.from ?? []} onValueChange={(from) => set((x) => { x.from = from.length ? from : null; })} options={pick} placeholder="any node" aria-label="From" />
                  <ArrowRight className="size-3 shrink-0 text-fg-subtle" aria-hidden />
                  <MultiSelect size="sm" className="min-w-0 flex-1" value={r.to ?? []} onValueChange={(to) => set((x) => { x.to = to.length ? to : null; })} options={pick} placeholder="any node" aria-label="To" />
                  <IconButton label="Remove rule" size="icon-xs" className="opacity-50 group-hover/rule:opacity-100" onClick={() => edit((l) => { l.rules.splice(i, 1); })}><Trash2 /></IconButton>
                </div>
                <div className="flex flex-wrap items-center gap-1 text-2xs text-fg-muted">
                  <Select size="sm" className="h-6 w-20 text-xs" value={r.protocol} onValueChange={(protocol) => set((x) => { x.protocol = protocol; })} options={PROTOCOLS} aria-label="Protocol" />
                  <span>port</span>
                  <input
                    type="number"
                    min={0}
                    max={65535}
                    className="h-6 w-16 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
                    value={r.port ?? ''}
                    placeholder="any"
                    onChange={(e) => set((x) => { x.port = e.target.value ? Number(e.target.value) : null; })}
                    aria-label="Port"
                  />
                  <span>is</span>
                  <BinaryLabel value={r.label} onChange={(label) => set((x) => { x.label = label; })} />
                  <div className="min-w-20 flex-1">
                    <CommitInput className="h-6 text-xs" value={r.className ?? ''} onCommit={(c) => set((x) => { x.className = c; })} placeholder="class" aria-label="Rule class" list={classList} spellCheck={false} />
                  </div>
                </div>
              </div>
            );
          })}
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="xs"
              variant="outline"
              onClick={() => edit((l) => { l.rules.push({ id: generateId('rule'), label: 'benign', className: '', from: null, to: null, protocol: 'tcp', port: null }); })}
            >
              <Plus /> Rule
            </Button>
            {!hasInfra ? (
              <Button size="xs" variant="ghost" onClick={() => edit((l) => { l.rules.push(...infrastructureRules()); })} title="OSPF, IGMP and ICMPv6 are benign">
                <ShieldCheck /> Lab infrastructure is benign
              </Button>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-fg-muted" title="A flow is a block's if it starts while the block runs, give or take these margins">
            <span className="font-medium text-fg">Block margins</span>
            <span className="flex items-center gap-1">
              <NumberBox value={labeling.guardPreS ?? 0.5} onChange={(v) => edit((l) => { l.guardPreS = v; })} label="Seconds before a block" /> s before
            </span>
            <span className="flex items-center gap-1">
              <NumberBox value={labeling.guardPostS ?? 2} onChange={(v) => edit((l) => { l.guardPostS = v; })} label="Seconds after a block" /> s after
            </span>
          </div>
        </>
      ) : (
        <p className="text-2xs text-fg-muted">The tables are built without label columns. You can rebuild a recording with labels later.</p>
      )}
    </div>
  );
}

export function NumberBox({ value, onChange, label, min = 0, step = 0.5, width = 'w-12' }: {
  value: number;
  onChange: (v: number) => void;
  label: string;
  min?: number;
  step?: number;
  width?: string;
}) {
  return (
    <input
      type="number"
      min={min}
      step={step}
      className={cn('h-6 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent', width)}
      value={value}
      onChange={(e) => {
        const n = Number(e.target.value);
        if (e.target.value.trim() && Number.isFinite(n) && n >= min) onChange(n);
      }}
      aria-label={label}
    />
  );
}
