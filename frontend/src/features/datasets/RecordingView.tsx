import { useEffect, useMemo, useState } from 'react';
import { CircleDot, Download, FileText, RefreshCw, Square, Trash2 } from 'lucide-react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import type { DatasetLabel, TopologyData } from '@/types/topology';
import { cn } from '@/lib/cn';
import { Badge, Button, Select, Spinner } from '@/ui';
import { cancelBuild, deleteRecording, download, stopRecording } from './actions';
import { estimateTimeline, formatDuration, type TimelineBar } from './model';
import { BlockState, LabelBar, LabelPill, StatusBadge } from './parts';
import { formatBytes } from './view';
import { RebuildDialog } from './RebuildDialog';
import { useBuildStream, useRecordingStream, type PointLive } from './streams';
import { TimelinePreview } from './TimelinePreview';

interface RecBlock {
  id: string;
  name: string;
  kind: string;
  label: DatasetLabel;
  class_name?: string;
  nodes?: string[];
  timing?: { start: 'after' | 'with'; offset_s?: number; run: 'done' | 'for' | 'until_end'; seconds?: number | null };
  steps?: unknown[];
}
interface ResultBlock { id: string; status?: string | null; skipped?: string | null; start_s?: number | null; end_s?: number | null }
interface ResultPoint { id: string; machine: string; interface: string; filter?: string; packets: number; file_bytes: number; dropped_by_kernel?: number | null; file?: string | null }
interface RecResult {
  stopped_by?: string | null;
  duration_s?: number;
  packets?: number;
  bytes?: number;
  error?: string | null;
  build_job_id?: string | null;
  activity_start?: number | null;
  t0?: number | null;
  points?: ResultPoint[];
  blocks?: ResultBlock[];
}

const PHASES: Record<string, string> = {
  capture: 'Starting the captures',
  warmup: 'Warming up',
  recording: 'Recording',
  tail: 'Ending the activity',
  finish: 'Stopping the captures',
};

const STOPPED: Record<string, string> = {
  completed: 'every block ran',
  duration: 'its set time ran out',
  user: 'stopped',
  destroy: 'the lab was destroyed',
  shutdown: 'the server restarted',
  'limit:time': 'it reached the time limit',
  'limit:size': 'it reached the size limit',
  capture_exit: 'a capture stopped',
};

/** A dataset recording in the dock: live while it runs (timeline, packets per
 *  capture point, each block's state and output), then its dataset build. */
export function RecordingView({ jobId }: { jobId: string }) {
  const topologyId = useAppStore((s) => s.backendId);
  const stream = useRecordingStream(topologyId, jobId);
  const rec = stream.recording;
  const result = (rec?.result ?? null) as RecResult | null;
  const recipe = rec?.recipe as { blocks?: RecBlock[] } | undefined;
  const blocks = useMemo(() => recipe?.blocks ?? [], [recipe]);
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
  const points: (PointLive & { meta?: ResultPoint })[] = useMemo(() => {
    const done = result?.points ?? [];
    if (!live && done.length) return done.map((p) => ({ id: p.id, packets: p.packets, bytes: 0, file_bytes: p.file_bytes, meta: p }));
    return stream.points.map((p) => ({ ...p, meta: done.find((d) => d.id === p.id) }));
  }, [live, result, stream.points]);
  const packets = points.reduce((n, p) => n + p.packets, 0);
  const size = points.reduce((n, p) => n + p.file_bytes, 0);

  if (!rec) {
    return <div className="flex flex-1 items-center justify-center"><Spinner /></div>;
  }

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
            <Button size="xs" variant="danger-soft" onClick={() => void stopRecording(jobId)} title="End the activity now; what was captured is kept and built">
              <Square /> Stop
            </Button>
          ) : (
            <Button size="xs" variant="ghost" onClick={() => void deleteRecording(jobId)}><Trash2 /> Delete</Button>
          )}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-3">
          {rec.status === 'failed' && rec.job.error ? (
            <div className="rounded-md bg-danger-soft px-3 py-2 text-xs text-danger">{rec.job.error}</div>
          ) : null}
          <TimelinePreview bars={bars} total={total} playhead={live ? elapsed : null} emptyText="No activity blocks: a baseline recording" />
          <BlockList blocks={blocks} stream={stream} result={result} origin={origin} />
        </div>
        <div className="min-w-0 space-y-3">
          <PointTable points={points} live={live} jobId={jobId} />
          {!live ? <BuildPanel rec={rec} topologyId={topologyId} /> : (
            <p className="rounded-md border border-dashed border-border px-3 py-2 text-2xs text-fg-muted">
              When the recording ends, its dataset is built: flows, window and count features, labels.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

function asTimingBlocks(blocks: RecBlock[]) {
  return blocks.map((b) => ({
    id: b.id,
    name: b.name,
    kind: b.kind as 'command',
    label: b.label,
    steps: (b.steps ?? []) as never[],
    timing: { start: b.timing?.start ?? 'after', offsetS: b.timing?.offset_s ?? 0, run: b.timing?.run ?? 'done', seconds: b.timing?.seconds ?? undefined },
  }));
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
  const plan = estimateTimeline({ blocks: asTimingBlocks(blocks), durationS: null });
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

function BlockList({ blocks, stream, result, origin }: {
  blocks: RecBlock[];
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
      {blocks.map((b) => {
        const r = done.get(b.id);
        const l = stream.blocks[b.id];
        const status = r ? (r.skipped ? 'skipped' : r.status ?? 'unknown') : l?.status ?? 'pending';
        const start = r?.start_s ?? (l?.started_at && origin ? l.started_at - origin : null);
        const end = r?.end_s ?? (l?.ended_at && origin ? l.ended_at - origin : null);
        const out = (stream.output[b.id] ?? '').trim().split('\n').pop();
        return (
          <li key={b.id} className="space-y-0.5 px-2.5 py-1.5">
            <div className="flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate text-xs font-medium text-fg">{b.name}</span>
              {b.label !== 'none' ? <LabelPill label={b.label} /> : null}
              {b.class_name ? <span className="max-w-24 truncate font-mono text-2xs text-fg-muted">{b.class_name}</span> : null}
              <BlockState status={status} />
            </div>
            <div className="flex gap-2 text-2xs tabular-nums text-fg-subtle">
              <span className="truncate">{(b.nodes ?? []).map(name).join(', ') || b.kind}</span>
              {start != null ? <span className="ml-auto shrink-0">{formatDuration(start)} → {end != null ? formatDuration(end) : '…'}</span> : null}
            </div>
            {out ? <div className="truncate font-mono text-2xs text-fg-muted" title={stream.output[b.id]}>{out}</div> : null}
          </li>
        );
      })}
    </ul>
  );
}

function PointTable({ points, live, jobId }: { points: (PointLive & { meta?: ResultPoint })[]; live: boolean; jobId: string }) {
  if (!points.length) return null;
  return (
    <div className="overflow-hidden rounded-md border border-border bg-surface">
      <table className="w-full text-2xs">
        <thead className="bg-surface-2/60 text-fg-muted">
          <tr>
            <th className="px-2 py-1 text-left font-medium">Capture point</th>
            <th className="px-2 py-1 text-right font-medium">Packets</th>
            <th className="px-2 py-1 text-right font-medium">Size</th>
            <th className="px-2 py-1 text-right font-medium" />
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {points.map((p) => (
            <tr key={p.id}>
              <td className="max-w-0 truncate px-2 py-1 font-mono text-fg">{p.id}{p.meta?.filter ? <span className="ml-1 text-fg-subtle">({p.meta.filter})</span> : null}</td>
              <td className="px-2 py-1 text-right tabular-nums text-fg">{p.packets.toLocaleString()}</td>
              <td className="px-2 py-1 text-right tabular-nums text-fg-muted">{formatBytes(p.file_bytes)}</td>
              <td className="px-2 py-1 text-right">
                {p.meta?.dropped_by_kernel ? <Badge tone="warning">{p.meta.dropped_by_kernel} dropped</Badge> : null}
                {!live && p.meta?.file ? (
                  <a className="text-accent hover:underline" href={api.artifactHref(api.artifactUrl(jobId, p.meta.file))} download>pcap</a>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type BuildResult = {
  counts?: Record<string, Record<string, number>>;
  classes?: Record<string, Record<string, number>>;
  tiers?: Record<string, number>;
  rows?: Record<string, number>;
  warnings?: string[];
  packets?: number;
  seconds?: number;
};

const TIER_TEXT: Record<string, string> = {
  exact: 'exact connection',
  declared: 'declared flow',
  node: 'started by the block’s node',
  rule: 'a rule',
  none: 'no match',
};

/** The recording's dataset: building, then what it holds and the download. */
function BuildPanel({ rec, topologyId }: { rec: api.DatasetRecording; topologyId: string | null }) {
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
        <p className="text-2xs text-fg-muted">{(rec.result as RecResult | null)?.packets ? 'Not built yet.' : 'Nothing was captured, so there is nothing to build.'}</p>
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
          <span className="min-w-0 flex-1 truncate">{message ?? steps.find((s) => s.status === 'running')?.message ?? 'Waiting to build'}</span>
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
  const classes = result?.classes?.flows ?? {};
  const tiers = result?.tiers ?? {};
  return (
    <div className="space-y-3 rounded-md border border-border bg-surface p-2.5">
      {header}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="primary" onClick={() => download(api.datasetDownloadHref(build.id))}><Download /> Download dataset</Button>
        <Button size="sm" variant="secondary" onClick={() => download(api.datasetDownloadHref(build.id, false))} title="Without the pcaps: tables, labels, README">Tables only</Button>
      </div>
      {build.labeled ? (
        <div className="space-y-2">
          {Object.entries(counts).map(([table, c]) => (
            <div key={table} className="space-y-0.5">
              <div className="text-2xs font-medium capitalize text-fg">{table}</div>
              <LabelBar counts={c} />
            </div>
          ))}
          {Object.keys(classes).length ? (
            <div className="flex flex-wrap gap-1">
              {Object.entries(classes).sort((a, b) => b[1] - a[1]).map(([cls, n]) => (
                <Badge key={cls} tone="outline" mono>{cls} {n.toLocaleString()}</Badge>
              ))}
            </div>
          ) : null}
          {Object.keys(tiers).length ? (
            <p className="text-2xs text-fg-muted">
              Flows labelled by: {Object.entries(tiers).map(([t, n]) => `${TIER_TEXT[t] ?? t} ${n}`).join(' · ')}
            </p>
          ) : null}
          {(counts.flows?.ambiguous ?? 0) > 0 ? (
            <p className="text-2xs text-warning">Some flows match blocks labelled attack and benign at once: declare their flows or narrow the blocks’ targets, then rebuild.</p>
          ) : null}
        </div>
      ) : <p className="text-2xs text-fg-muted">Built without labels.</p>}
      <ul className="divide-y divide-border rounded-md border border-border">
        {build.files.map((f) => (
          <li key={f.name} className="flex items-center gap-2 px-2 py-1 text-2xs">
            <a className="font-mono text-accent hover:underline" href={api.artifactHref(f.url)} download>{f.name}</a>
            <span className="min-w-0 flex-1 truncate text-fg-muted" title={f.description}>{f.description}</span>
            {f.rows != null ? <span className="shrink-0 tabular-nums text-fg-subtle">{f.rows.toLocaleString()} rows</span> : null}
            <span className="shrink-0 tabular-nums text-fg-subtle">{formatBytes(f.size)}</span>
          </li>
        ))}
      </ul>
      {result?.warnings?.length ? <ul className="list-disc pl-4 text-2xs text-warning">{result.warnings.map((w) => <li key={w}>{w}</li>)}</ul> : null}
    </div>
  );
}
