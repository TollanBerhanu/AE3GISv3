import type { DatasetOutputs, DatasetRecipe } from '@/types/topology';
import { Checkbox, Select } from '@/ui';
import { NumberBox } from './Labeling';

function Check({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint: string }) {
  return (
    <label className="flex cursor-default items-start gap-2">
      <Checkbox checked={checked} onCheckedChange={(v) => onChange(v === true)} className="mt-0.5" aria-label={label} />
      <span className="min-w-0">
        <span className="block text-xs text-fg">{label}</span>
        <span className="block text-2xs text-fg-muted">{hint}</span>
      </span>
    </label>
  );
}

/** ④ How long the recording lasts around its blocks, and what a build makes. */
export function RecordingSettings({ recipe, edit }: { recipe: DatasetRecipe; edit: (change: (r: DatasetRecipe) => void) => void }) {
  const fixed = recipe.durationS != null && recipe.durationS > 0;
  return (
    <div className="space-y-1.5 text-2xs text-fg-muted">
      <div className="flex flex-wrap items-center gap-1.5">
        <span>Capture</span>
        <NumberBox value={recipe.warmupS ?? 3} onChange={(v) => edit((r) => { r.warmupS = v; })} label="Warm-up seconds" step={1} />
        <span>s before the first block and</span>
        <NumberBox value={recipe.tailS ?? 3} onChange={(v) => edit((r) => { r.tailS = v; })} label="Tail seconds" step={1} />
        <span>s after the activity ends.</span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span>The activity ends</span>
        <Select
          size="sm"
          className="h-6 w-auto text-xs"
          value={fixed ? 'fixed' : 'blocks'}
          onValueChange={(v) => edit((r) => { r.durationS = v === 'fixed' ? r.durationS || 300 : null; })}
          options={[{ value: 'blocks', label: 'when the last block ends' }, { value: 'fixed', label: 'after a set time' }]}
          aria-label="When the activity ends"
        />
        {fixed ? (
          <>
            <NumberBox value={recipe.durationS ?? 300} onChange={(v) => edit((r) => { r.durationS = Math.max(v, 1); })} label="Duration seconds" step={10} min={1} width="w-16" />
            <span>s</span>
          </>
        ) : null}
      </div>
    </div>
  );
}

/** ⑤ What a build makes from the recording's pcaps (pcaps are always kept). */
export function Outputs({ outputs, onChange }: { outputs: DatasetOutputs; onChange: (change: (o: DatasetOutputs) => void) => void }) {
  const format = (f: 'csv' | 'parquet', on: boolean) =>
    onChange((o) => { o.formats = on ? [...new Set([...o.formats, f])] : o.formats.filter((x) => x !== f); });
  return (
    <div className="space-y-2">
      <Check checked={outputs.flows} onChange={(v) => onChange((o) => { o.flows = v; })} label="Flows" hint="One row per bidirectional flow: NFStream's statistics, the nodes at each end, the label." />
      <Check checked={outputs.windows} onChange={(v) => onChange((o) => { o.windows = v; })} label="Window features" hint="Per capture point and time window: packets, bytes, protocol mix, header statistics, new connections." />
      <Check checked={outputs.counts} onChange={(v) => onChange((o) => { o.counts = v; })} label="Count features" hint="Per window and node: connections, distinct peers and ports (fan-out), SYNs, resets." />
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <span>Windows of</span>
        <NumberBox value={outputs.windowS} onChange={(v) => onChange((o) => { o.windowS = Math.max(v, 0.1); })} label="Window seconds" min={0.1} step={0.5} />
        <span>s · as</span>
        <label className="flex items-center gap-1"><Checkbox checked={outputs.formats.includes('csv')} onCheckedChange={(v) => format('csv', v === true)} aria-label="CSV" /> CSV</label>
        <label className="flex items-center gap-1"><Checkbox checked={outputs.formats.includes('parquet')} onCheckedChange={(v) => format('parquet', v === true)} aria-label="Parquet" /> Parquet</label>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-fg-muted">
        <span className="flex items-center gap-1">
          A flow ends after
          <NumberBox value={outputs.idleTimeoutS ?? 120} onChange={(v) => onChange((o) => { o.idleTimeoutS = Math.max(Math.round(v), 1); })} label="Flow idle timeout" step={10} min={1} width="w-14" />
          s idle
        </span>
        <span className="flex items-center gap-1" title="NFStream's early-flow features: size, direction and gap of each of a flow's first packets">
          First-packet features
          <NumberBox value={outputs.splt ?? 0} onChange={(v) => onChange((o) => { o.splt = Math.min(Math.round(v), 32); })} label="First packets" step={1} min={0} />
          packets (0: off)
        </span>
      </div>
    </div>
  );
}
