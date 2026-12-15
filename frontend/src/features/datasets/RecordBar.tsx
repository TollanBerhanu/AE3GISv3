import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, Circle, CircleDot, Square, X } from 'lucide-react';
import * as api from '@/api/client';
import { useAppShallow } from '@/store/selectors';
import { cn } from '@/lib/cn';
import { startPolling } from '@/features/deployment/statusPolling';
import { deployTopology } from '@/features/deployment/actions';
import { Button, Popover, PopoverContent, PopoverTrigger, toast } from '@/ui';
import { activityTotal, formatDuration, recipeProblems, type GroupView, type Recipe, type RecipeContext } from './model';
import { OptionsPopover } from './cards/OptionsPopover';
import { openRecording, startRecording, stopRecording } from './actions';

const DRIVERS = ['traffic', 'scenario', 'background'];
const DRIVER_NAMES: Record<string, string> = { traffic: 'Traffic run', scenario: 'Scenario run', background: 'Background commands' };

interface Check { ok: boolean; warn?: boolean; text: string; action?: React.ReactNode }

/** The recipe's foot: what stands between it and a recording (with the button
 *  that fixes it: Save, Deploy, Stop), and the Record button (Stop while one of
 *  this topology's recordings runs). Says when a recording has ended. */
export function RecordBar({ recipe, ctx, views, edit, onSave }: {
  recipe: Recipe;
  ctx: RecipeContext;
  views: GroupView[];
  edit: (change: (r: Recipe) => void) => void;
  onSave?: () => void;
}) {
  const { backendId, deployStatus, activity, terminals } = useAppShallow((s) => ({
    backendId: s.backendId,
    deployStatus: s.deployStatus,
    activity: s.activity,
    terminals: s.dockTabs.filter((t) => t.kind === 'terminal').length,
  }));
  const [busy, setBusy] = useState(false);
  const recording = activity.find((a) => a.kind === 'dataset_record');
  const drivers = activity.filter((a) => DRIVERS.includes(a.kind));
  const problems = recipeProblems(recipe, ctx, views);
  const total = activityTotal(recipe) + recipe.options.warmup_s + recipe.options.tail_s;
  const points = views.reduce((n, v) => n + v.points.length, 0);

  const deployed = deployStatus === 'deployed';
  const deploying = deployStatus === 'deploying';
  const checks: Check[] = [
    {
      ok: !!backendId,
      text: backendId ? 'Topology saved' : 'Topology not saved',
      action: !backendId && onSave ? <Button size="xs" variant="outline" onClick={onSave}>Save</Button> : undefined,
    },
    {
      ok: deployed,
      text: deployed ? 'Lab deployed' : deploying ? 'Lab deploying…' : 'Lab not deployed',
      action: backendId && !deployed && !deploying ? <Button size="xs" variant="outline" onClick={() => void deployTopology()}>Deploy</Button> : undefined,
    },
    problems.length
      ? { ok: false, text: `${problems.length} issue${problems.length === 1 ? '' : 's'}: ${problems[0].text}` }
      : { ok: true, text: 'Recipe valid' },
    drivers.length
      ? {
          ok: false,
          text: `${drivers.map((d) => DRIVER_NAMES[d.kind] ?? d.kind).join(', ')} running`,
          action: (
            <Button size="xs" variant="outline" onClick={() => void Promise.all(drivers.map((d) => api.stopJob(d.job_id))).then(() => backendId && startPolling(backendId))}>
              Stop
            </Button>
          ),
        }
      : { ok: true, text: 'No other runs active' },
  ];
  if (terminals) checks.push({ ok: true, warn: true, text: `${terminals} open terminal${terminals === 1 ? '' : 's'} (traffic gets the default label)` });
  const blocking = checks.filter((c) => !c.ok);
  const ready = blocking.length === 0 && !recording;
  const fix = blocking[0]?.action;
  useRecordingEnded(recording ? { jobId: recording.job_id, label: recording.label } : null);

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
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <Popover>
            <PopoverTrigger asChild>
              <button type="button" className="flex min-w-0 flex-1 basis-44 items-center gap-1.5 rounded-md px-1 py-0.5 text-left outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-accent/40">
                {blocking.length ? <AlertTriangle className="size-3.5 shrink-0 text-warning" aria-hidden /> : <Check className="size-3.5 shrink-0 text-success" aria-hidden />}
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs text-fg">{blocking.length ? blocking[0].text : 'Ready to record'}</span>
                  <span className="block truncate text-2xs text-fg-muted">
                    ≈ {formatDuration(total)} · {recipe.groups.length} group{recipe.groups.length === 1 ? '' : 's'} · {points.toLocaleString()} capture point{points === 1 ? '' : 's'}
                  </span>
                </span>
              </button>
            </PopoverTrigger>
            <PopoverContent className="w-80 space-y-1.5 p-3" align="start" side="top">
              <p className="text-xs font-medium text-fg">Checks</p>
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
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {fix}
            <OptionsPopover recipe={recipe} edit={(change) => edit((r) => { change(r.options); })} />
            <Button size="sm" variant="primary" disabled={!ready || busy} loading={busy} onClick={() => void record()}>
              {busy ? null : <Circle className="fill-current" />} Record
            </Button>
          </div>
        </div>
      )}
    </footer>
  );
}

/** A toast once the running recording ends (its dataset builds next), with a
 *  way to open it. */
function useRecordingEnded(running: { jobId: string; label: string | null } | null): void {
  const last = useRef(running);
  useEffect(() => {
    const was = last.current;
    last.current = running;
    if (was && !running) {
      toast.success('Recording finished', {
        description: 'Its dataset is being built; open it to follow along and download it.',
        action: { label: 'Open', onClick: () => openRecording(was.jobId, was.label || 'Dataset recording') },
      });
    }
  }, [running?.jobId]); // eslint-disable-line react-hooks/exhaustive-deps
}
