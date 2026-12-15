// Dataset actions: plain functions over the store and the API, callable from
// the panel, the top bar, ⌘K, the runs sheet and the dock.
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { datasetTabId } from '@/store/slices/dockSlice';
import { startPolling } from '@/features/deployment/statusPolling';
import type { TopologyData } from '@/types/topology';
import { toast } from '@/ui';
import { complete, defaultRecipe, type Recipe } from './model';
import { addSelection, newGroup } from './groups';

/** Every connection id of the topology (links a group may name). */
function connectionIds(t: TopologyData): Set<string> {
  const ids = new Set<string>();
  for (const c of t.siteConnections ?? []) if (c.id) ids.add(c.id);
  for (const site of t.sites) {
    for (const c of site.subnetConnections ?? []) if (c.id) ids.add(c.id);
    for (const sub of site.subnets) for (const c of sub.connections) if (c.id) ids.add(c.id);
  }
  return ids;
}

/** Add canvas items (devices, subnet and site cards, links) to a group of the
 *  open recipe, or to a new group (`groupId` null); the group opens. */
export function addToGroup(recipeId: string, groupId: string | null, items: { nodeIds: readonly string[]; edgeIds: readonly string[] }): void {
  const st = useAppStore.getState();
  const t = st.topology as TopologyData;
  let target = groupId;
  let added = 0;
  let name = '';
  st.editDatasetRecipe(recipeId, (r) => {
    Object.assign(r, complete(r));
    const recipe = r as Recipe;
    let g = recipe.groups.find((x) => x.id === target);
    if (!g) {
      g = newGroup(`Group ${recipe.groups.length + 1}`);
      recipe.groups.push(g);
      target = g.id;
    }
    added = addSelection(g.members, items, t, connectionIds(t));
    name = g.name;
  });
  if (target) st.setActiveGroup(target);
  toast.success(added ? `Added ${added} to ${name}` : `Already in ${name}`);
}

/** Show the Datasets section of the right column (it takes the Tutorials' place). */
export function openDatasetsPanel(): void {
  useAppStore.getState().setDatasetsOpen(true);
}

/** Add a recipe and open it. */
export function createRecipe(): string {
  const st = useAppStore.getState();
  const n = ((st.topology as TopologyData).datasets ?? []).length;
  const id = st.addDatasetRecipe(defaultRecipe(`Dataset ${n + 1}`));
  st.openRecipe(id);
  return id;
}

/** A recording (live or finished) in the dock, its tab titled with the time
 * it started so two recordings of one recipe can be told apart. */
export function openRecording(jobId: string, title = 'Dataset recording', at?: string | null): void {
  const time = at ? new Date(at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) : '';
  const full = time && time !== 'Invalid Date' ? `${title} · ${time}` : title;
  useAppStore.getState().openDockTab({ kind: 'dataset', id: datasetTabId(jobId), jobId, title: full });
}

const KIND_NAMES: Record<string, string> = { traffic: 'a traffic run', scenario: 'a scenario run', background: 'background commands' };

/** Record the recipe on the deployed lab; its live view opens in the dock. */
export async function startRecording(recipe: Recipe): Promise<api.DatasetRecording | null> {
  const id = useAppStore.getState().backendId;
  if (!id) return null;
  try {
    const rec = await api.startRecording(id, { recipe: complete(recipe), recipe_id: '', auto_build: true });
    openRecording(rec.id, rec.name, rec.job.started_at ?? rec.job.created_at);
    startPolling(id);
    for (const warning of rec.warnings ?? []) toast.warning('Recording started with a warning', { description: warning });
    return rec;
  } catch (err) {
    if (err instanceof api.ApiError && err.code === 'lab_busy') {
      const jobs = (err.data.jobs as { job_id: string; kind: string; label: string }[] | undefined) ?? [];
      const what = jobs.map((j) => (j.label ? `${KIND_NAMES[j.kind] ?? j.kind} (${j.label})` : KIND_NAMES[j.kind] ?? j.kind)).join(', ');
      toast.error('Lab is busy', {
        description: `Stop ${what || 'the running job'} before recording.`,
        action: jobs.length ? { label: 'Stop', onClick: () => void Promise.all(jobs.map((j) => api.stopJob(j.job_id))).then(() => startPolling(id)) } : undefined,
      });
      return null;
    }
    const running = err instanceof api.ApiError && err.code === 'recording_active' ? String(err.data.job_id ?? '') : '';
    toast.error('Could not start the recording', {
      description: api.errorMessage(err),
      action: running ? { label: 'Open', onClick: () => openRecording(running) } : undefined,
    });
    return null;
  }
}

/** End the activity; what was captured is kept, and built. */
export async function stopRecording(jobId: string): Promise<void> {
  try {
    await api.stopJob(jobId);
    const id = useAppStore.getState().backendId;
    if (id) startPolling(id);
  } catch (err) {
    toast.error('Could not stop the recording', { description: api.errorMessage(err) });
  }
}

/** Build a recording again with other labeling or outputs. */
export async function rebuild(recordingId: string, body: api.DatasetBuildRequest): Promise<api.DatasetBuild | null> {
  try {
    return await api.startBuild(recordingId, body);
  } catch (err) {
    toast.error('Could not start the build', { description: api.errorMessage(err) });
    return null;
  }
}

export async function cancelBuild(buildId: string): Promise<void> {
  try {
    await api.cancelJob(buildId);
  } catch (err) {
    toast.error('Could not cancel the build', { description: api.errorMessage(err) });
  }
}

export async function deleteRecording(jobId: string): Promise<boolean> {
  try {
    await api.deleteRecording(jobId);
    useAppStore.getState().closeDockTab(datasetTabId(jobId));
    return true;
  } catch (err) {
    toast.error('Could not delete the recording', { description: api.errorMessage(err) });
    return false;
  }
}

/** Download through a plain link: the bundle streams straight to disk. */
export function download(href: string): void {
  const a = document.createElement('a');
  a.href = href;
  a.rel = 'noopener';
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}
