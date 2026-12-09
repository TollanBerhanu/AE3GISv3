import { Database, Plus } from 'lucide-react';
import { useAppStore } from '@/store';
import type { DatasetRecipe } from '@/types/topology';
import { Button, EmptyState, Spinner } from '@/ui';
import { createRecipe } from './actions';
import { complete, estimate, formatDuration, labelOrder } from './model';
import { RecordingRow } from './RecipeRecordings';
import { useRecordings } from './useRecordings';

/** The list: this topology's recipes, and every recording made on it. */
export function DatasetsHome({ recipes }: { recipes: DatasetRecipe[] }) {
  const { recordings, refresh } = useRecordings();
  const st = () => useAppStore.getState();
  if (!recipes.length && !recordings?.length) {
    return (
      <EmptyState
        className="flex-1"
        icon={<Database />}
        title="Record a labelled dataset"
        description="Pick where to record, say what happens (what runs the whole time, then steps in order) and name each one's label. Record, and get pcaps, labelled flows and window features, ready for an IDS or a model. The agent can draft one for you too."
        action={<Button size="sm" variant="primary" onClick={() => createRecipe()}><Plus /> New dataset</Button>}
      />
    );
  }
  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3">
      <section className="space-y-1.5">
        <div className="flex items-center">
          <h3 className="text-xs font-semibold text-fg">Recipes</h3>
          <Button size="xs" variant="ghost" className="ml-auto" onClick={() => createRecipe()}><Plus /> New</Button>
        </div>
        {recipes.length ? (
          <ul className="divide-y divide-border rounded-md border border-border bg-surface">
            {recipes.map((stored) => {
              const r = complete(stored);
              const labels = labelOrder(r);
              const runs = recordings?.filter((x) => x.recipe_id === r.id).length ?? 0;
              return (
                <li key={r.id}>
                  <button type="button" onClick={() => st().openRecipe(r.id)} className="flex w-full flex-col gap-0.5 px-2.5 py-2 text-left outline-none hover:bg-hover focus-visible:bg-hover">
                    <span className="truncate text-xs font-medium text-fg">{r.name}</span>
                    <span className="truncate text-2xs text-fg-muted">
                      {r.steps.length} step{r.steps.length === 1 ? '' : 's'}{r.background.length ? ` + ${r.background.length} throughout` : ''} · ~{formatDuration(estimate(r).total)}
                      {labels.length ? ` · ${labels.slice(0, 3).join(', ')}${labels.length > 3 ? '…' : ''}` : ''}
                      {runs ? ` · ${runs} recording${runs === 1 ? '' : 's'}` : ''}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : <p className="text-2xs text-fg-muted">No recipes in this topology.</p>}
      </section>
      <section className="space-y-1.5">
        <h3 className="text-xs font-semibold text-fg">Recordings</h3>
        {!recordings ? (
          <div className="flex justify-center py-2"><Spinner /></div>
        ) : recordings.length ? (
          <ul className="divide-y divide-border rounded-md border border-border bg-surface">
            {recordings.map((r) => <RecordingRow key={r.id} rec={r} title={r.name} onDeleted={refresh} />)}
          </ul>
        ) : <p className="text-2xs text-fg-muted">None yet.</p>}
      </section>
    </div>
  );
}
