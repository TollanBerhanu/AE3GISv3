import { Settings2 } from 'lucide-react';
import { Button, Checkbox, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import type { Options, Recipe } from '../model';
import { FieldLabel } from '../parts';
import { NumberBox } from './NumberBox';

const TIPS = {
  warmup: 'Seconds captured before the first activity starts.',
  tail: 'Seconds captured after the activity ends.',
  files: 'Each capture point starts a new pcap file this often. Flows are split where two files meet.',
  flows: 'Bidirectional flows with NFStream statistics, one row per flow.',
  windows: 'Packet and byte counts per capture point and time window.',
  counts: 'Per device and time window: connections, peers, ports.',
  window: 'The length of a time window for the window and count features.',
  idle: 'A flow with no packet for this long ends.',
  splt: 'NFStream’s early-flow features: the size, direction and gap of each of a flow’s first packets (0: off).',
};

function Check({ checked, onChange, label, tip }: { checked: boolean; onChange: (v: boolean) => void; label: string; tip: string }) {
  return (
    <label className="flex cursor-default items-center gap-2 text-xs text-fg">
      <Checkbox checked={checked} onCheckedChange={(v) => onChange(v === true)} aria-label={label} />
      <FieldLabel tip={tip} className="text-xs text-fg">{label}</FieldLabel>
    </label>
  );
}

/** The recording's and the build's settings, behind the footer's Options button. */
export function OptionsPopover({ recipe, edit }: { recipe: Recipe; edit: (change: (o: Options) => void) => void }) {
  const o = recipe.options;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button size="xs" variant="ghost"><Settings2 /> Options</Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 space-y-3 p-3" align="start" side="top">
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-fg">Recording</p>
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
            <FieldLabel tip={TIPS.warmup}>Warm-up</FieldLabel>
            <NumberBox value={o.warmup_s} onChange={(v) => edit((x) => { x.warmup_s = v; })} label="Warm-up seconds" step={1} max={120} />
            <span>s</span>
            <FieldLabel tip={TIPS.tail} className="ml-2">Tail</FieldLabel>
            <NumberBox value={o.tail_s} onChange={(v) => edit((x) => { x.tail_s = v; })} label="Tail seconds" step={1} max={120} />
            <span>s</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
            <FieldLabel tip={TIPS.files}>New file every</FieldLabel>
            <NumberBox value={o.chunk_minutes} onChange={(v) => edit((x) => { x.chunk_minutes = v; })} label="File length (minutes)" step={5} min={0.5} max={1440} width="w-14" />
            <span>min</span>
          </div>
        </div>
        <div className="space-y-2">
          <p className="text-xs font-medium text-fg">Outputs</p>
          <OutputFields options={o} edit={edit} />
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** What a build makes: the tables, window size, formats, flow settings. */
export function OutputFields({ options: o, edit }: { options: Options; edit: (change: (o: Options) => void) => void }) {
  const format = (f: 'csv' | 'parquet', on: boolean) => edit((x) => { x.formats = on ? [...new Set([...x.formats, f])] : x.formats.filter((y) => y !== f); });
  return (
    <div className="space-y-2">
      <Check checked={o.flows} onChange={(v) => edit((x) => { x.flows = v; })} label="Flows" tip={TIPS.flows} />
      <Check checked={o.windows} onChange={(v) => edit((x) => { x.windows = v; })} label="Window features" tip={TIPS.windows} />
      <Check checked={o.counts} onChange={(v) => edit((x) => { x.counts = v; })} label="Count features" tip={TIPS.counts} />
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <FieldLabel tip={TIPS.window}>Window</FieldLabel>
        <NumberBox value={o.window_s} onChange={(v) => edit((x) => { x.window_s = v; })} label="Window seconds" min={0.1} step={0.5} />
        <span>s</span>
        <span className="ml-2">Format</span>
        <label className="flex items-center gap-1"><Checkbox checked={o.formats.includes('csv')} onCheckedChange={(v) => format('csv', v === true)} aria-label="CSV" /> CSV</label>
        <label className="flex items-center gap-1"><Checkbox checked={o.formats.includes('parquet')} onCheckedChange={(v) => format('parquet', v === true)} aria-label="Parquet" /> Parquet</label>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <FieldLabel tip={TIPS.idle}>Flow idle timeout</FieldLabel>
        <NumberBox value={o.idle_timeout_s} onChange={(v) => edit((x) => { x.idle_timeout_s = Math.round(v); })} label="Flow idle timeout" step={10} min={1} max={3600} width="w-14" />
        <span>s</span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <FieldLabel tip={TIPS.splt}>First-packet features</FieldLabel>
        <NumberBox value={o.splt} onChange={(v) => edit((x) => { x.splt = Math.round(v); })} label="First packets" step={1} min={0} max={32} />
        <span>packets</span>
      </div>
    </div>
  );
}
