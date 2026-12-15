import { useEffect, useState } from 'react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import type { DatasetOutputs, TopologyData } from '@/types/topology';
import { Button, Dialog, DialogClose, Select, Switch } from '@/ui';
import { rebuild } from './actions';
import { labelingRequest, outputsRequest } from './model';
import { Outputs } from './sections/Outputs';

interface RecordedOutputs { flows?: boolean; windows?: boolean; counts?: boolean; window_s?: number; formats?: ('csv' | 'parquet')[]; flow_options?: { splt?: number; idle_timeout_s?: number; active_timeout_s?: number } }
interface RecordedLabeling { enabled?: boolean; rules?: unknown[]; guard_pre_s?: number; guard_post_s?: number }

function fromRecorded(o: RecordedOutputs | undefined): DatasetOutputs {
  return {
    flows: o?.flows ?? true,
    windows: o?.windows ?? true,
    counts: o?.counts ?? true,
    windowS: o?.window_s ?? 1,
    formats: o?.formats ?? ['csv', 'parquet'],
    splt: o?.flow_options?.splt ?? 0,
    idleTimeoutS: o?.flow_options?.idle_timeout_s ?? 120,
    activeTimeoutS: o?.flow_options?.active_timeout_s ?? 1800,
  };
}

/** Build a recording again: other labels (on or off, or the recipe's rules as
 *  they are now), another window size, other tables. Nothing is recorded again. */
export function RebuildDialog({ rec, open, onOpenChange, onStarted }: {
  rec: api.DatasetRecording;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onStarted: (build: api.DatasetBuild) => void;
}) {
  const recorded = rec.recipe as { labeling?: RecordedLabeling; outputs?: RecordedOutputs };
  const current = useAppStore((s) => (s.topology as TopologyData).datasets?.find((r) => r.id === rec.recipe_id));
  const [labeled, setLabeled] = useState(recorded.labeling?.enabled ?? true);
  const [rules, setRules] = useState<'recorded' | 'current'>('recorded');
  const [outputs, setOutputs] = useState<DatasetOutputs>(() => fromRecorded(recorded.outputs));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLabeled(recorded.labeling?.enabled ?? true);
    setRules('recorded');
    setOutputs(fromRecorded(recorded.outputs));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async () => {
    setBusy(true);
    try {
      const labeling: api.DatasetBuildRequest['labeling'] = !labeled
        ? { enabled: false, rules: [], guard_pre_s: 0.5, guard_post_s: 2 }
        : rules === 'current' && current
          ? labelingRequest({ ...current.labeling, enabled: true })
          : ({ ...(recorded.labeling ?? {}), enabled: true } as api.DatasetBuildRequest['labeling']);
      const build = await rebuild(rec.id, { labeling, outputs: outputsRequest(outputs) });
      if (build) {
        onStarted(build);
        onOpenChange(false);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Rebuild the dataset"
      description="Builds again from this recording's pcaps and ledger; the earlier build is kept."
      size="md"
      footer={
        <>
          <DialogClose asChild><Button variant="ghost">Cancel</Button></DialogClose>
          <Button variant="primary" loading={busy} onClick={() => void submit()} disabled={!outputs.formats.length}>Rebuild</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-xs text-fg">
            <Switch checked={labeled} onCheckedChange={setLabeled} aria-label="Label the dataset" /> Label the dataset
          </label>
          {labeled ? (
            <div className="flex items-center gap-2 text-2xs text-fg-muted">
              <span>Rules and margins</span>
              <Select
                size="sm"
                className="h-6 w-auto text-xs"
                value={rules}
                onValueChange={setRules}
                options={[
                  { value: 'recorded', label: 'as recorded' },
                  { value: 'current', label: current ? 'from the recipe as it is now' : 'from the recipe (deleted)', disabled: !current },
                ]}
                aria-label="Which rules"
              />
            </div>
          ) : null}
          {labeled ? <p className="text-2xs text-fg-subtle">Block labels always come from the recording: they are part of what ran.</p> : null}
        </div>
        <Outputs outputs={outputs} onChange={(change) => setOutputs((o) => { const next = { ...o, formats: [...o.formats] }; change(next); return next; })} />
      </div>
    </Dialog>
  );
}
