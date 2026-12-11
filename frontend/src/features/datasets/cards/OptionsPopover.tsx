import { Settings2 } from 'lucide-react';
import { Button, Checkbox, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import type { Options, Recipe } from '../model';
import { NumberBox } from './NumberBox';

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

/** How long to record for, when there are no steps (it then must be set). */
export function DurationField({ recipe, edit }: { recipe: Recipe; edit: (change: (o: Options) => void) => void }) {
  const set = recipe.options.duration_s != null && recipe.options.duration_s > 0;
  return (
    <label className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
      <Checkbox
        checked={set}
        onCheckedChange={(v) => edit((o) => { o.duration_s = v === true ? o.duration_s || 300 : null; })}
        aria-label="Fixed duration"
      />
      <span>Duration</span>
      {set ? (
        <>
          <NumberBox value={Math.round((recipe.options.duration_s ?? 300) / 6) / 10} onChange={(v) => edit((o) => { o.duration_s = Math.max(Math.round(v * 60), 1); })} label="Minutes" step={0.5} min={0.1} width="w-14" />
          <span>min</span>
        </>
      ) : (
        <span>until the steps finish</span>
      )}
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
      <PopoverContent className="w-80 space-y-3 p-3" align="start" side="top">
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-fg">Recording</p>
          <DurationField recipe={recipe} edit={edit} />
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
            <span>Warm-up</span>
            <NumberBox value={o.warmup_s} onChange={(v) => edit((x) => { x.warmup_s = v; })} label="Warm-up seconds" step={1} />
            <span>s · Tail</span>
            <NumberBox value={o.tail_s} onChange={(v) => edit((x) => { x.tail_s = v; })} label="Tail seconds" step={1} />
            <span>s</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted" title="Each capture point starts a new pcap file this often; flows are cut where files meet">
            <span>New file every</span>
            <NumberBox value={o.chunk_minutes} onChange={(v) => edit((x) => { x.chunk_minutes = Math.min(Math.max(v, 0.5), 1440); })} label="File length (minutes)" step={5} min={0.5} width="w-14" />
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
      <Check checked={o.flows} onChange={(v) => edit((x) => { x.flows = v; })} label="Flows" hint="Bidirectional flows with NFStream statistics" />
      <Check checked={o.windows} onChange={(v) => edit((x) => { x.windows = v; })} label="Window features" hint="Per capture point and time window" />
      <Check checked={o.counts} onChange={(v) => edit((x) => { x.counts = v; })} label="Count features" hint="Per device and time window" />
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <span>Window</span>
        <NumberBox value={o.window_s} onChange={(v) => edit((x) => { x.window_s = Math.max(v, 0.1); })} label="Window seconds" min={0.1} step={0.5} />
        <span>s · Format</span>
        <label className="flex items-center gap-1"><Checkbox checked={o.formats.includes('csv')} onCheckedChange={(v) => format('csv', v === true)} aria-label="CSV" /> CSV</label>
        <label className="flex items-center gap-1"><Checkbox checked={o.formats.includes('parquet')} onCheckedChange={(v) => format('parquet', v === true)} aria-label="Parquet" /> Parquet</label>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <span>Flow idle timeout</span>
        <NumberBox value={o.idle_timeout_s} onChange={(v) => edit((x) => { x.idle_timeout_s = Math.max(Math.round(v), 1); })} label="Flow idle timeout" step={10} min={1} width="w-14" />
        <span>s</span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted" title="NFStream's early-flow features: size, direction and gap of each of a flow's first packets">
        <span>First-packet features</span>
        <NumberBox value={o.splt} onChange={(v) => edit((x) => { x.splt = Math.min(Math.round(v), 32); })} label="First packets" step={1} min={0} />
        <span>packets (0 = off)</span>
      </div>
    </div>
  );
}
