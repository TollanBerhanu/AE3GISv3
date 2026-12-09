import { useEffect, useState } from 'react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import type { TopologyData } from '@/types/topology';
import { Button, Dialog, DialogClose, Select, Switch } from '@/ui';
import { rebuild } from './actions';
import { complete, DEFAULT_OPTIONS, labelOrder, type Options, type Recipe } from './model';
import { OutputFields } from './cards/OptionsPopover';

/** What a recording was recorded with: the recipe as it was sent. */
function recordedRecipe(rec: api.DatasetRecording): Recipe | null {
  const source = (rec.recipe as { source?: Partial<Recipe> & { id: string; name: string } }).source;
  return source ? complete(source) : null;
}

/** Build a recording again: labels on or off, the labels and rules as recorded
 *  or as the recipe is now, other tables. Nothing is recorded again. */
export function RebuildDialog({ rec, open, onOpenChange, onStarted }: {
  rec: api.DatasetRecording;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onStarted: (build: api.DatasetBuild) => void;
}) {
  const recorded = recordedRecipe(rec);
  const stored = useAppStore((s) => (s.topology as TopologyData).datasets?.find((r) => r.id === rec.recipe_id));
  const current = stored ? complete(stored) : null;
  const [labeled, setLabeled] = useState(recorded?.labeled ?? true);
  const [labels, setLabels] = useState<'recorded' | 'current'>('recorded');
  const [options, setOptions] = useState<Options>(() => ({ ...DEFAULT_OPTIONS, ...recorded?.options }));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLabeled(recorded?.labeled ?? true);
    setLabels('recorded');
    setOptions({ ...DEFAULT_OPTIONS, ...recorded?.options });
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async () => {
    setBusy(true);
    try {
      const body: api.DatasetBuildRequest = { labeled, options };
      if (labeled && labels === 'current' && current) {
        Object.assign(body, { labels: labelOrder(current).map((name) => ({ name, color: '' })), default_label: current.default_label, rules: current.rules });
      }
      const build = await rebuild(rec.id, body);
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
      description="Builds again from this recording's pcaps and activity log; the earlier build is kept."
      size="md"
      footer={
        <>
          <DialogClose asChild><Button variant="ghost">Cancel</Button></DialogClose>
          <Button variant="primary" loading={busy} onClick={() => void submit()} disabled={!options.formats.length}>Rebuild</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-xs text-fg">
            <Switch checked={labeled} onCheckedChange={setLabeled} aria-label="Label the data" /> Label the data
          </label>
          {labeled ? (
            <div className="flex items-center gap-2 text-2xs text-fg-muted">
              <span>Label order and rules</span>
              <Select
                size="sm"
                className="h-6 w-auto text-xs"
                value={labels}
                onValueChange={setLabels}
                options={[
                  { value: 'recorded', label: 'as recorded' },
                  { value: 'current', label: current ? 'from the recipe as it is now' : 'from the recipe (deleted)', disabled: !current },
                ]}
                aria-label="Which labels and rules"
              />
            </div>
          ) : null}
          {labeled ? <p className="text-2xs text-fg-subtle">Each activity keeps the label it ran with: that is part of what was recorded.</p> : null}
        </div>
        <OutputFields options={options} edit={(change) => setOptions((o) => { const next = { ...o, formats: [...o.formats] }; change(next); return next; })} />
      </div>
    </Dialog>
  );
}
