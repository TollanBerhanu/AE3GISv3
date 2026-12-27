import { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, CircleDot, Download, FileText, RefreshCw, Square, Trash2 } from 'lucide-react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import type { TopologyData } from '@/types/topology';
import { cn } from '@/lib/cn';
import { Badge, Button, Select, Spinner } from '@/ui';
import { cancelBuild, deleteRecording, download, stopRecording } from './actions';
import { blockTitle, formatDuration, planBlocks, type RecordedBlock as RecBlock, type TimelineBar } from './model';
import { BlockState, LabelBar, LabelChip, StatusBadge } from './parts';
import { formatBytes } from './view';
import { RebuildDialog } from './RebuildDialog';
import { useBuildStream, useRecordingStream, type GroupLive } from './streams';
import { TimelinePreview } from './TimelinePreview';

interface ResultBlock { id: string; status?: string | null; skipped?: string | null; start_s?: number | null; end_s?: number | null; note?: string }
interface ResultGroup {
  id: string;
  name: string;
  folder: string;
  color?: string;
  members?: number;
  listen?: string;
  bpf?: string;
  direction?: string | null;
  points: number;
  failed_points?: number;
  packets: number;
  bytes: number;
  dropped_by_kernel?: number;
}
interface RecResult {
  stopped_by?: string | null;
  duration_s?: number;
  packets?: number;
  bytes?: number;
  error?: string | null;
  build_job_id?: string | null;
  activity_start?: number | null;
  t0?: number | null;
  groups?: ResultGroup[];
  blocks?: ResultBlock[];
}

const PHASES: Record<string, string> = {
  capture: 'Starting captures',
  warmup: 'Warm-up',
  recording: 'Recording',
  tail: 'Tail',
  finish: 'Stopping captures',
};

const STOPPED: Record<string, string> = {
  completed: 'completed',
  duration: 'duration reached',
  user: 'stopped by user',
  destroy: 'lab destroyed',
  shutdown: 'server restarted',
  'limit:time': 'time limit',
  'limit:size': 'size limit',
  'limit:disk': 'disk nearly full',
  capture_exit: 'every capture stopped',
};

/** A group's colour in the recording: its own, else by its place. */
function colorOf(groups: readonly { id: string; color?: string }[], id: string): string {
  const i = groups.findIndex((g) => g.id === id);
  return (i >= 0 && groups[i].color) || `var(--chart-${((i < 0 ? 0 : i) % 6) + 1})`;
}

interface GroupRow { id: string; name: string; color: string; live?: GroupLive; done?: ResultGroup }

/** A dataset recording in the dock: live while it runs (timeline, packets per
 *  capture point, each block's state and output), then its dataset build. */
export function RecordingView({ jobId }: { jobId: string }) {
  const topologyId = useAppStore((s) => s.backendId);
  const stream = useRecordingStream(topologyId, jobId);
  const rec = stream.recording;
  const result = (rec?.result ?? null) as RecResult | null;
  const recipe = rec?.recipe as { blocks?: RecBlock[]; labeling?: { labels?: string[]; default_label?: string } } | undefined;
  const blocks = useMemo(() => recipe?.blocks ?? [], [recipe]);
  const order = useMemo(() => recipe?.labeling?.labels ?? [...new Set(blocks.map((b) => b.label ?? '').filter(Boolean))], [recipe, blocks]);
  const defaultLabel = recipe?.labeling?.default_label;
  const live = !!rec?.live && !stream.ended;
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now() / 1000), 500);
    return () => clearInterval(t);
  }, [live]);

  const origin = stream.t0 ?? result?.t0 ?? null;
  const elapsed = live && origin ? now - origin : result?.duration_s ?? stream.elapsed;
  const { bars, total } = useMemo(() => timeline(blocks, stream, result, origin, live ? now : null), [blocks, stream, result, origin, live, now]);
  const groups: GroupRow[] = useMemo(() => {
    const listed = (rec?.groups ?? []) as { id: string; name: string; color?: string }[];
    const done = new Map((result?.groups ?? []).map((g) => [g.id, g]));
    return listed.map((g) => ({ id: g.id, name: g.name, color: colorOf(listed, g.id), live: stream.groups[g.id], done: done.get(g.id) }));
  }, [rec?.groups, result, stream.groups]);
  const packets = groups.reduce((n, g) => n + (g.done?.packets ?? g.live?.packets ?? 0), 0);
  const size = groups.reduce((n, g) => n + (g.done?.bytes ?? g.live?.bytes ?? 0), 0);

  if (!rec) {
    return <div className="flex flex-1 items-center justify-center"><Spinner /></div>;
  }
  const notices = (
    <>
      {rec.warnings?.length ? (
        <ul className="space-y-1 rounded-md bg-warning-soft px-3 py-2 text-xs text-warning">
          {rec.warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      ) : null}
      {rec.status === 'failed' && rec.job.error ? (
        <div className="rounded-md bg-danger-soft px-3 py-2 text-xs text-danger">{rec.job.error}</div>
      ) : null}
    </>
  );
  const activityView = (
    <>
      <TimelinePreview bars={bars} total={total} order={order} defaultLabel={defaultLabel} playhead={live ? elapsed : null} emptyText="No activity (baseline)" />
      <BlockList blocks={blocks} order={order} defaultLabel={defaultLabel} stream={stream} result={result} origin={origin} />
    </>
  );

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-3 py-1.5">
        {live ? <CircleDot className="size-3.5 animate-pulse text-danger" aria-hidden /> : null}
        <span className="truncate text-xs font-semibold text-fg">{rec.name}</span>
        <StatusBadge status={rec.status} live={live} />
        <span className="text-2xs tabular-nums text-fg-muted">
          {live ? `${PHASES[stream.phase ?? ''] ?? 'Starting'} · ` : ''}
          {formatDuration(elapsed)} · {packets.toLocaleString()} packets · {formatBytes(size)}
          {!live && result?.stopped_by ? ` · ended: ${STOPPED[result.stopped_by] ?? result.stopped_by}` : ''}
        </span>
        <div className="ml-auto flex items-center gap-1">
          {live ? (
            <Button size="xs" variant="danger-soft" onClick={() => void stopRecording(jobId)} title="Stop now; captured data is kept and built">
              <Square /> Stop
            </Button>
          ) : (
            <Button size="xs" variant="ghost" onClick={() => void deleteRecording(jobId)}><Trash2 /> Delete</Button>
          )}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        {live ? (
          <>
            <div className="min-w-0 space-y-3">
              {notices}
              {activityView}
            </div>
            <div className="min-w-0 space-y-3">
              <GroupTable groups={groups} live={live} diskFree={stream.diskFree} />
              <p className="rounded-md border border-dashed border-border px-3 py-2 text-2xs text-fg-muted">
                The dataset is built when the recording ends.
              </p>
            </div>
          </>
        ) : (
          // Finished: the dataset (and its downloads) first, what happened beside it.
          <>
            <div className="min-w-0 space-y-3">
              {notices}
              <BuildPanel rec={rec} topologyId={topologyId} order={order} defaultLabel={defaultLabel} />
            </div>
            <div className="min-w-0 space-y-3">
              <GroupTable groups={groups} live={live} diskFree={stream.diskFree} />
              {activityView}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** Planned bars before a block starts, what happened once it did. Times are
 *  seconds since the captures started. */
function timeline(
  blocks: RecBlock[],
  stream: ReturnType<typeof useRecordingStream>,
  result: RecResult | null,
  origin: number | null,
  now: number | null,
): { bars: TimelineBar[]; total: number } {
  const plan = planBlocks(blocks.map((b, i) => ({ ...b, name: blockTitle(b, i) })));
  const activityStart = stream.activityStart ?? result?.activity_start ?? null;
  const offset = origin && activityStart ? activityStart - origin : 0;
  const done = new Map((result?.blocks ?? []).map((b) => [b.id, b]));
  const bars = plan.bars.map((p): TimelineBar => {
    const r = done.get(p.id);
    if (r && r.start_s != null) {
      return { ...p, start: r.start_s, end: r.end_s ?? r.start_s, open: false, estimated: false };
    }
    const l = stream.blocks[p.id];
    if (l?.started_at && origin) {
      const end = l.ended_at ?? now ?? l.started_at;
      return { ...p, start: l.started_at - origin, end: end - origin, open: false, estimated: false };
    }
    if (result) return { ...p, start: 0, end: 0, open: false, estimated: false };
    return { ...p, start: p.start + offset, end: p.end + offset };
  });
  const elapsed = now && origin ? now - origin : result?.duration_s ?? 0;
  return { bars, total: Math.max(plan.total + offset, elapsed, ...bars.map((b) => b.end)) };
}

function BlockList({ blocks, order, defaultLabel, stream, result, origin }: {
  blocks: RecBlock[];
  order: readonly string[];
  defaultLabel?: string;
  stream: ReturnType<typeof useRecordingStream>;
  result: RecResult | null;
  origin: number | null;
}) {
  const nodes = useAppStore((s) => s.topology as TopologyData);
  const name = (id: string) => {
    for (const site of nodes.sites) for (const sub of site.subnets) for (const c of sub.containers) if (c.id === id) return c.name;
    return id;
  };
  if (!blocks.length) return null;
  const done = new Map((result?.blocks ?? []).map((b) => [b.id, b]));
  return (
    <ul className="divide-y divide-border rounded-md border border-border bg-surface">
      {blocks.map((b, i) => {
        const r = done.get(b.id);
        const l = stream.blocks[b.id];
        const status = r ? (r.skipped ? 'skipped' : r.status ?? 'unknown') : l?.status ?? 'pending';
        const start = r?.start_s ?? (l?.started_at && origin ? l.started_at - origin : null);
        const end = r?.end_s ?? (l?.ended_at && origin ? l.ended_at - origin : null);
        // After a reload only the result's own note is left (who did not answer).
        const out = (stream.output[b.id] ?? '').trim().split('\n').pop() || r?.note;
        return (
          <li key={b.id} className="space-y-0.5 px-2.5 py-1.5">
            <div className="flex items-center gap-2">
              <span className="flex min-w-0 flex-1 items-center gap-1.5 text-xs" title={b.name}>
                <span className="shrink-0 text-2xs tabular-nums text-fg-subtle">{i + 1}</span>
                {b.who && b.kind !== 'traffic' && b.shown ? (
                  <>
                    <span className="shrink-0 font-medium text-fg">{b.who}</span>
                    <span className="min-w-0 truncate font-mono text-fg-muted">$ {b.shown}</span>
                  </>
                ) : b.who ? (
                  <span className="min-w-0 truncate font-medium text-fg">{b.who} <span className="font-normal text-fg-subtle">{b.shown}</span></span>
                ) : (
                  <span className="min-w-0 truncate font-medium text-fg">{blockTitle(b, i).replace(/^\d+\. /, '')}</span>
                )}
              </span>
              {b.label ? <LabelChip label={b.label} order={order} defaultLabel={defaultLabel} className="max-w-32 shrink-0" /> : null}
              <BlockState status={status} />
            </div>
            <div className="flex gap-2 text-2xs tabular-nums text-fg-subtle">
              <span className="truncate">{(b.nodes ?? []).map(name).join(', ') || b.kind}</span>
              {start != null ? <span className="ml-auto shrink-0">{formatDuration(start)} → {end != null ? formatDuration(end) : '…'}</span> : null}
            </div>
            {out ? <div className="truncate font-mono text-2xs text-fg-muted" title={stream.output[b.id] ?? out}>{out}</div> : null}
          </li>
        );
      })}
    </ul>
  );
}

function GroupTable({ groups, live, diskFree }: { groups: GroupRow[]; live: boolean; diskFree: number | null }) {
  if (!groups.length) return null;
  return (
    <div className="overflow-hidden rounded-md border border-border bg-surface">
      <table className="w-full text-2xs">
        <thead className="bg-surface-2/60 text-fg-muted">
          <tr>
            <th className="px-2 py-1 text-left font-medium">Group</th>
            <th className="px-2 py-1 text-right font-medium">Points</th>
            <th className="px-2 py-1 text-right font-medium">Packets</th>
            <th className="px-2 py-1 text-right font-medium">{live ? 'Rate' : 'Size'}</th>
            <th className="px-2 py-1 text-right font-medium" />
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {groups.map((g) => {
            const points = g.done?.points ?? g.live?.points ?? 0;
            const failed = g.done?.failed_points ?? g.live?.failed ?? 0;
            const dropped = g.done?.dropped_by_kernel ?? g.live?.dropped ?? 0;
            const bytes = g.done?.bytes ?? g.live?.bytes ?? 0;
            return (
              <tr key={g.id}>
                <td className="max-w-0 px-2 py-1">
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className="size-2 shrink-0 rounded-full" style={{ background: g.color }} aria-hidden />
                    <span className="truncate font-medium text-fg" title={g.done?.bpf ? `tcpdump ${g.done.bpf}` : undefined}>{g.name}</span>
                  </span>
                </td>
                <td className="px-2 py-1 text-right tabular-nums text-fg-muted">{points.toLocaleString()}</td>
                <td className="px-2 py-1 text-right tabular-nums text-fg">{(g.done?.packets ?? g.live?.packets ?? 0).toLocaleString()}</td>
                <td className="px-2 py-1 text-right tabular-nums text-fg-muted">
                  {live ? `${formatBytes((g.live?.rate_bps ?? 0) / 8)}/s` : formatBytes(bytes)}
                </td>
                <td className="px-2 py-1 text-right">
                  {failed ? <Badge tone="warning">{failed} failed</Badge> : null}
                  {dropped ? <Badge tone="warning">{dropped.toLocaleString()} dropped</Badge> : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {live && diskFree != null ? (
        <p className="border-t border-border px-2 py-1 text-2xs text-fg-muted">{formatBytes(diskFree)} free on the server; the recording stops itself before the disk fills.</p>
      ) : null}
    </div>
  );
}

type BuildGroup = { id: string; name: string; folder: string; points: number; packets: number; rows: Record<string, number>; counts: Record<string, Record<string, number>>; display_filter?: string };
type BuildResult = {
  groups?: BuildGroup[];
  counts?: Record<string, Record<string, number>>;
  labels?: string[];
  tiers?: Record<string, number>;
  rows?: Record<string, number>;
  warnings?: string[];
  packets?: number;
  seconds?: number;
};

/** How a row got its label (the build's tiers), in the panel's words. */
const TIER_TEXT: Record<string, string> = {
  exact: 'traffic item',
  declared: 'activity target',
  node: 'activity device',
  rule: 'rule',
  none: 'everything else',
};

/** The recording's dataset: building, then what it holds and the download. */
function BuildPanel({ rec, topologyId, order: recorded, defaultLabel: recordedDefault }: {
  rec: api.DatasetRecording;
  topologyId: string | null;
  order: readonly string[];
  defaultLabel?: string;
}) {
  // Builds started from here join the recording's list (newest first) without a refetch.
  const [started, setStarted] = useState<api.DatasetBuild[]>([]);
  const builds = useMemo(() => {
    const known = new Set(rec.builds.map((b) => b.id));
    return [...started.filter((b) => !known.has(b.id)), ...rec.builds];
  }, [started, rec.builds]);
  const first = (rec.result as RecResult | null)?.build_job_id ?? builds[0]?.id ?? null;
  // The build shown: the one picked (or just started), else the latest.
  const [picked, setBuildId] = useState<string | null>(null);
  const buildId = picked ?? first;
  const [rebuildOpen, setRebuildOpen] = useState(false);
  const { build, message } = useBuildStream(topologyId, buildId);
  const result = (build?.result ?? null) as BuildResult | null;

  const header = (
    <div className="flex items-center gap-2">
      <FileText className="size-3.5 text-fg-muted" aria-hidden />
      <h3 className="text-xs font-semibold text-fg">Dataset</h3>
      {builds.length > 1 ? (
        <Select
          size="sm"
          className="h-6 w-auto text-xs"
          value={buildId ?? undefined}
          onValueChange={setBuildId}
          options={builds.map((b, i) => ({ value: b.id, label: `${i === 0 ? 'Latest build' : `Build ${builds.length - i}`}${b.labeled ? '' : ' (unlabelled)'}` }))}
          aria-label="Build"
        />
      ) : null}
      <Button size="xs" variant="ghost" className="ml-auto" onClick={() => setRebuildOpen(true)} disabled={!!build?.live}><RefreshCw /> Rebuild…</Button>
      <RebuildDialog rec={rec} open={rebuildOpen} onOpenChange={setRebuildOpen} onStarted={(b) => { setStarted((s) => [b, ...s]); setBuildId(b.id); }} />
    </div>
  );

  if (!buildId) {
    return (
      <div className="space-y-2 rounded-md border border-border bg-surface p-2.5">
        {header}
        <p className="text-2xs text-fg-muted">{(rec.result as RecResult | null)?.packets ? 'Not built yet.' : 'No packets captured.'}</p>
      </div>
    );
  }
  if (!build || build.live) {
    const steps = build?.job.steps ?? [];
    return (
      <div className="space-y-2 rounded-md border border-border bg-surface p-2.5">
        {header}
        <div className="flex items-center gap-2 text-2xs text-fg-muted">
          <Spinner className="size-3" />
          <span className="min-w-0 flex-1 truncate">{message ?? steps.find((s) => s.status === 'running')?.message ?? 'Queued'}</span>
          {build ? <Button size="xs" variant="ghost" onClick={() => void cancelBuild(build.id)}>Cancel</Button> : null}
        </div>
        <ol className="flex gap-1 text-2xs">
          {['prepare', 'build', 'package'].map((name) => {
            const s = steps.find((x) => x.name === name);
            return (
              <li key={name} className={cn('flex-1 rounded px-1.5 py-0.5 text-center capitalize', s?.status === 'succeeded' ? 'bg-success-soft text-success' : s?.status === 'running' ? 'bg-accent-soft text-accent' : 'bg-surface-2 text-fg-subtle')}>
                {name === 'prepare' ? 'Prepare' : name === 'build' ? 'Flows & features' : 'Package'}
              </li>
            );
          })}
        </ol>
      </div>
    );
  }
  if (build.status !== 'succeeded') {
    return (
      <div className="space-y-2 rounded-md border border-border bg-surface p-2.5">
        {header}
        <div className="rounded-md bg-danger-soft px-2.5 py-1.5 text-2xs text-danger">The build {build.status}{build.job.error ? `: ${build.job.error}` : ''}</div>
      </div>
    );
  }
  const counts = result?.counts ?? {};
  // A rebuild may reorder the labels: the build says which it used.
  const order = result?.labels?.length ? result.labels : recorded;
  const defaultLabel = result?.labels?.length ? result.labels.at(-1) : recordedDefault;
  const tiers = result?.tiers ?? {};
  const listed = (rec.groups ?? []) as { id: string; name: string; color?: string }[];
  const shared = build.files.filter((f) => !f.group);
  return (
    <div className="space-y-3 rounded-md border border-border bg-surface p-2.5">
      {header}
      <div className="space-y-1">
        <p className="flex items-center gap-1.5 text-xs font-medium text-fg">
          <CheckCircle2 className="size-3.5 text-success" aria-hidden />
          Dataset ready
          <span className="font-normal text-fg-muted">
            · {(result?.rows?.flows ?? 0).toLocaleString()} flows{result?.groups?.length ? ` in ${result.groups.length} group${result.groups.length === 1 ? '' : 's'}` : ''}
          </span>
        </p>
        {build.labeled && counts.flows ? <LabelBar counts={counts.flows} order={order} defaultLabel={defaultLabel} /> : null}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="primary" onClick={() => download(api.datasetDownloadHref(build.id))}><Download /> Download all</Button>
        <Button size="sm" variant="secondary" onClick={() => download(api.datasetDownloadHref(build.id, false, { tablesOnly: true }))} title="Tables, README and labels; no pcaps, no recording files">Tables only</Button>
      </div>
      {build.labeled && Object.keys(tiers).length ? (
        <p className="text-2xs text-fg-muted">
          Flows labelled by: {Object.entries(tiers).map(([t, n]) => `${TIER_TEXT[t] ?? t} ${n.toLocaleString()}`).join(' · ')}
        </p>
      ) : null}
      {!build.labeled ? <p className="text-2xs text-fg-muted">Built without labels.</p> : null}
      {(result?.groups ?? []).map((g) => (
        <section key={g.id} className="space-y-1.5 rounded-md border border-border p-2" aria-label={g.name}>
          <div className="flex items-center gap-2">
            <span className="size-2 shrink-0 rounded-full" style={{ background: colorOf(listed, g.id) }} aria-hidden />
            <span className="min-w-0 flex-1 truncate text-xs font-medium text-fg">{g.name}</span>
            <span className="shrink-0 text-2xs tabular-nums text-fg-subtle">{g.points} point{g.points === 1 ? '' : 's'} · {g.packets.toLocaleString()} packets</span>
            <Button size="xs" variant="ghost" onClick={() => download(api.datasetDownloadHref(build.id, true, { group: g.id }))} title={`${g.name}: its tables and pcaps`}><Download /> Group</Button>
          </div>
          {g.display_filter ? <p className="truncate font-mono text-2xs text-fg-subtle" title="Display filter">{g.display_filter}</p> : null}
          {build.labeled
            ? Object.entries(g.counts ?? {}).map(([table, c]) => (
                <div key={table} className="space-y-0.5">
                  <div className="text-2xs capitalize text-fg-muted">{table} <span className="tabular-nums text-fg-subtle">{(g.rows?.[table] ?? 0).toLocaleString()}</span></div>
                  <LabelBar counts={c} order={order} defaultLabel={defaultLabel} />
                </div>
              ))
            : null}
          <FileList files={build.files.filter((f) => f.group === g.id)} />
        </section>
      ))}
      {!result?.groups?.length && build.labeled ? (
        <div className="space-y-2">
          {Object.entries(counts).map(([table, c]) => (
            <div key={table} className="space-y-0.5">
              <div className="text-2xs font-medium capitalize text-fg">{table}</div>
              <LabelBar counts={c} order={order} defaultLabel={defaultLabel} />
            </div>
          ))}
        </div>
      ) : null}
      <FileList files={shared} />
      {result?.warnings?.length ? <ul className="list-disc pl-4 text-2xs text-warning">{result.warnings.map((w) => <li key={w}>{w}</li>)}</ul> : null}
    </div>
  );
}

function FileList({ files }: { files: api.DatasetFile[] }) {
  if (!files.length) return null;
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {files.map((f) => (
        <li key={f.name} className="flex items-center gap-2 px-2 py-1 text-2xs">
          <a className="font-mono text-accent hover:underline" href={api.artifactHref(f.url)} download>{f.name.split('/').pop()}</a>
          <span className="min-w-0 flex-1 truncate text-fg-muted" title={f.description}>{f.description}</span>
          {f.rows != null ? <span className="shrink-0 tabular-nums text-fg-subtle">{f.rows.toLocaleString()} rows</span> : null}
          <span className="shrink-0 tabular-nums text-fg-subtle">{formatBytes(f.size)}</span>
        </li>
      ))}
    </ul>
  );
}
