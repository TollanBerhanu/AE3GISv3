import { Download, Ellipsis, Trash2 } from 'lucide-react';
import * as api from '@/api/client';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, IconButton, Button, Spinner } from '@/ui';
import { deleteRecording, download, openRecording } from './actions';
import { formatDuration } from './model';
import { Card, LabelBar, StatusBadge } from './parts';
import { buildLabels, formatBytes } from './view';
import { useRecordings } from './useRecordings';

const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '');

type Result = { duration_s?: number; packets?: number; bytes?: number; stopped_by?: string | null } | null | undefined;
type BuildResult = { counts?: Record<string, Record<string, number>> } | null | undefined;

/** A recording as one row: when, how long, how much, its latest build's labels. */
export function RecordingRow({ rec, onDeleted, title }: { rec: api.DatasetRecording; onDeleted: () => void; title?: string }) {
  const result = rec.result as Result;
  const build = rec.builds[0];
  const counts = (build?.result as BuildResult)?.counts?.flows;
  const legend = buildLabels(build?.result);
  return (
    <li className="space-y-1 px-2.5 py-2">
      {title ? <div className="truncate text-2xs font-medium text-fg-muted">{title}</div> : null}
      <div className="flex items-center gap-2">
        <button type="button" className="min-w-0 flex-1 truncate text-left text-xs font-medium text-fg hover:underline" onClick={() => openRecording(rec.id, rec.name, rec.job.started_at ?? rec.job.created_at)}>
          {when(rec.job.started_at ?? rec.job.created_at) || rec.name}
        </button>
        <StatusBadge status={rec.status} live={rec.live} />
        {build?.status === 'succeeded' ? (
          <IconButton label="Download dataset" size="icon-xs" onClick={() => download(api.datasetDownloadHref(build.id))}><Download /></IconButton>
        ) : null}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Recording actions" size="icon-xs"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => openRecording(rec.id, rec.name, rec.job.started_at ?? rec.job.created_at)}>Open</DropdownMenuItem>
            <DropdownMenuItem variant="danger" disabled={rec.live} onSelect={() => void deleteRecording(rec.id).then((ok) => ok && onDeleted())}><Trash2 /> Delete recording</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <div className="flex flex-wrap gap-x-2 text-2xs text-fg-muted">
        {result?.duration_s ? <span>{formatDuration(result.duration_s)}</span> : null}
        {result?.packets ? <span>{result.packets.toLocaleString()} packets</span> : null}
        {result?.bytes ? <span>{formatBytes(result.bytes)}</span> : null}
        {result?.stopped_by && !['completed', 'duration'].includes(result.stopped_by) ? <span className="text-warning">stopped: {result.stopped_by}</span> : null}
        {rec.status === 'failed' && rec.job.error ? <span className="truncate text-danger">{rec.job.error}</span> : null}
        {build && build.status !== 'succeeded' ? <span>build {build.status}</span> : null}
      </div>
      {counts ? <LabelBar counts={counts} order={legend.order} defaultLabel={legend.defaultLabel} /> : null}
    </li>
  );
}

/** The recordings made from one recipe, as the last step of its card stack
 *  (nothing until the first). */
export function RecipeRecordings({ recipeId }: { recipeId: string }) {
  const { recordings, error, refresh } = useRecordings();
  if (error) return <p className="text-2xs text-danger">{error}</p>;
  if (!recordings) return <div className="flex justify-center py-2"><Spinner /></div>;
  const mine = recordings.filter((r) => r.recipe_id === recipeId);
  if (!mine.length) return null;
  return (
    <Card title="Recordings" step={4} subtitle="Each time this dataset was recorded, newest first: open one to follow it, see its labels and download it.">
      <ul className="-mx-1 divide-y divide-border rounded-md border border-border bg-surface">
        {mine.map((r) => <RecordingRow key={r.id} rec={r} onDeleted={refresh} />)}
        {mine.length >= 50 ? <li className="px-2.5 py-1.5"><Button size="xs" variant="link" onClick={refresh}>Refresh</Button></li> : null}
      </ul>
    </Card>
  );
}
