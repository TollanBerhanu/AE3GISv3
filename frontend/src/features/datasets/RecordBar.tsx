import { useState } from 'react';
import { AlertTriangle, Check, Circle, CircleDot, Square, X } from 'lucide-react';
import * as api from '@/api/client';
import { useAppShallow } from '@/store/selectors';
import { cn } from '@/lib/cn';
import { startPolling } from '@/features/deployment/statusPolling';
import { Button, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import { estimate, formatDuration, recipeProblems, type Recipe, type RecipeContext } from './model';
import { OptionsPopover } from './cards/OptionsPopover';
import { openRecording, startRecording, stopRecording } from './actions';

const DRIVERS = ['traffic', 'scenario', 'background'];
const DRIVER_NAMES: Record<string, string> = { traffic: 'Traffic run', scenario: 'Scenario run', background: 'Background commands' };

interface Check { ok: boolean; warn?: boolean; text: string; action?: React.ReactNode }

/** The recipe's foot: what stands between it and a recording, and the Record button
 *  (Stop while one of this topology's recordings runs). */
export function RecordBar({ recipe, ctx, edit }: { recipe: Recipe; ctx: RecipeContext; edit: (change: (r: Recipe) => void) => void }) {
  const { backendId, deployStatus, activity, terminals } = useAppShallow((s) => ({
    backendId: s.backendId,
    deployStatus: s.deployStatus,
    activity: s.activity,
    terminals: s.dockTabs.filter((t) => t.kind === 'terminal').length,
  }));
  const [busy, setBusy] = useState(false);
  const recording = activity.find((a) => a.kind === 'dataset_record');
  const drivers = activity.filter((a) => DRIVERS.includes(a.kind));
  const problems = recipeProblems(recipe, ctx);
  const total = estimate(recipe).total + recipe.options.warmup_s + recipe.options.tail_s;

  const checks: Check[] = [
    { ok: !!backendId, text: backendId ? 'Saved' : 'Save the topology' },
    { ok: deployStatus === 'deployed', text: deployStatus === 'deployed' ? 'The lab is deployed' : 'Deploy the topology' },
    problems.length
      ? { ok: false, text: `${problems.length} thing${problems.length === 1 ? '' : 's'} to fix: ${problems[0].text}` }
      : { ok: true, text: 'The recipe is complete' },
    drivers.length
      ? {
          ok: false,
          text: `${drivers.map((d) => DRIVER_NAMES[d.kind] ?? d.kind).join(', ')} running: the dataset should hold only what the recipe does`,
          action: (
            <Button size="xs" variant="outline" onClick={() => void Promise.all(drivers.map((d) => api.stopJob(d.job_id))).then(() => backendId && startPolling(backendId))}>
              Stop
            </Button>
          ),
        }
      : { ok: true, text: 'Nothing else drives the lab' },
  ];
  if (terminals) checks.push({ ok: true, warn: true, text: `${terminals} terminal${terminals === 1 ? ' is' : 's are'} open: anything typed there is recorded and left unlabeled` });
  const blocking = checks.filter((c) => !c.ok);
  const ready = blocking.length === 0 && !recording;

  const record = async () => {
    setBusy(true);
    try { await startRecording(recipe); } finally { setBusy(false); }
  };

  return (
    <footer className="shrink-0 border-t border-border bg-surface px-3 py-2">
      {recording ? (
        <div className="flex items-center gap-2">
          <CircleDot className="size-3.5 shrink-0 animate-pulse text-danger" aria-hidden />
          <div className="min-w-0 flex-1">
            <div className="truncate text-xs font-medium text-fg">Recording {recording.label ? `“${recording.label}”` : ''}</div>
            <div className="truncate text-2xs text-fg-muted">{recording.message ?? 'Starting…'}</div>
          </div>
          <Button size="xs" variant="secondary" onClick={() => openRecording(recording.job_id, recording.label || 'Dataset recording')}>Open</Button>
          <Button size="xs" variant="danger-soft" onClick={() => void stopRecording(recording.job_id)}><Square /> Stop</Button>
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <Popover>
            <PopoverTrigger asChild>
              <button type="button" className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1 py-0.5 text-left outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-accent/40">
                {blocking.length ? <AlertTriangle className="size-3.5 shrink-0 text-warning" aria-hidden /> : <Check className="size-3.5 shrink-0 text-success" aria-hidden />}
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs text-fg">{blocking.length ? blocking[0].text : 'Ready to record'}</span>
                  <span className="block truncate text-2xs text-fg-muted">
                    about {formatDuration(total)} · {recipe.capture.length} capture point{recipe.capture.length === 1 ? '' : 's'} · {recipe.steps.length} step{recipe.steps.length === 1 ? '' : 's'}
                  </span>
                </span>
              </button>
            </PopoverTrigger>
            <PopoverContent className="w-80 space-y-1.5 p-3" align="start" side="top">
              <p className="text-xs font-medium text-fg">Before recording</p>
              {checks.map((c, i) => (
                <div key={i} className="flex items-start gap-2 text-2xs">
                  {c.warn ? <AlertTriangle className="mt-0.5 size-3 shrink-0 text-warning" /> : c.ok ? <Check className="mt-0.5 size-3 shrink-0 text-success" /> : <X className="mt-0.5 size-3 shrink-0 text-danger" />}
                  <span className={cn('min-w-0 flex-1', c.ok ? 'text-fg-muted' : 'text-fg')}>{c.text}</span>
                  {c.action}
                </div>
              ))}
              {problems.length > 1 ? (
                <ul className="ml-5 list-disc space-y-0.5 text-2xs text-fg-muted">
                  {problems.slice(1, 6).map((p, i) => <li key={i}>{p.text}</li>)}
                </ul>
              ) : null}
            </PopoverContent>
          </Popover>
          <OptionsPopover recipe={recipe} edit={(change) => edit((r) => { change(r.options); })} />
          <Button size="sm" variant="primary" disabled={!ready || busy} loading={busy} onClick={() => void record()}>
            {busy ? null : <Circle className="fill-current" />} Record
          </Button>
        </div>
      )}
    </footer>
  );
}
