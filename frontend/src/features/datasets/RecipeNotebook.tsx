import { useMemo } from 'react';
import { Copy, Ellipsis, Trash2 } from 'lucide-react';
import { undo, useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import type { DatasetRecipe, Scenario, TopologyData } from '@/types/topology';
import { MOD } from '@/lib/keyboard';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { CommitTextarea } from '@/features/tutorials/CommitTextarea';
import { nodesOf } from '@/features/monitor/selection';
import { Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, IconButton, Kbd, toast } from '@/ui';
import { complete, groupViews, recipeProblems, type Recipe, type RecipeContext, type RecipeNode } from './model';
import { devicesOf, linksOf } from './groups';
import { RecordBar } from './RecordBar';
import { RecipeRecordings } from './RecipeRecordings';
import { GroupsCard } from './cards/GroupsCard';
import { ActivityCard } from './cards/ActivityCard';
import { LabelsCard } from './cards/LabelsCard';
import { useLinkChoices } from './useLinkChoices';
import { useDeployedInterfaces } from '@/features/deployment/useDeployedInterfaces';

const NO_SCENARIOS: Scenario[] = [];

/** One dataset recipe: what to capture, what happens (a timeline), how it is
 *  labelled; its recordings below, Record at the foot. */
export function RecipeNotebook({ recipe: stored, unsaved, onSave }: { recipe: DatasetRecipe; unsaved: boolean; onSave: () => void }) {
  const { topology } = useAppShallow((s) => ({ topology: s.topology as TopologyData }));
  const st = () => useAppStore.getState();
  const recipe = useMemo(() => complete(stored), [stored]);
  // Edits apply to the completed recipe, so a stored one missing fields gains them.
  const edit = (change: (r: Recipe) => void) =>
    st().editDatasetRecipe(recipe.id, (r) => {
      const full = complete(r);
      Object.assign(r, full);
      change(r as Recipe);
    });

  const nodes = useMemo(() => new Map<string, RecipeNode>(nodesOf(topology).map((n) => [n.id, { id: n.id, name: n.name, ip: n.ip }])), [topology]);
  const links = useLinkChoices(topology);
  const deployed = useDeployedInterfaces();
  const ctx: RecipeContext = useMemo(
    () => ({
      nodes,
      connections: new Set(links.map((l) => l.id)),
      topology,
      devices: devicesOf(topology),
      links: linksOf(topology, deployed),
    }),
    [nodes, links, topology, deployed],
  );
  const views = useMemo(() => groupViews(recipe, ctx), [recipe, ctx]);
  const problems = recipeProblems(recipe, ctx, views);
  const scenarios = topology.scenarios ?? NO_SCENARIOS;
  const has = (...where: string[]) => problems.some((p) => where.includes(p.where));

  const remove = () => {
    const { id, name } = recipe;
    st().closeRecipe(id);
    st().removeDatasetRecipe(id);
    toast(`Deleted “${name}”`, { duration: 10000, action: { label: 'Undo', onClick: () => { undo(); st().openRecipe(id); } } });
  };

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col">
      <header className="shrink-0 space-y-1 border-b border-border px-3 py-2">
        <div className="flex items-center gap-1.5">
          <div className="min-w-0 flex-1">
            <CommitInput
              className="h-7 border-transparent bg-transparent px-1 text-sm font-semibold hover:border-border focus:bg-surface"
              value={recipe.name}
              onCommit={(name) => edit((r) => { r.name = name; })}
              validate={(v) => (v ? null : 'Name required')}
              aria-label="Dataset name"
            />
          </div>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton label="More" size="icon-xs"><Ellipsis /></IconButton>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => { const id = st().duplicateDatasetRecipe(recipe.id); if (id) st().openRecipe(id); }}><Copy /> Duplicate</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="danger" onSelect={remove}><Trash2 /> Delete dataset</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <CommitTextarea
          className="min-h-0 border-transparent bg-transparent px-1 py-0.5 text-2xs text-fg-muted hover:border-border focus:bg-surface"
          value={recipe.notes ?? ''}
          onCommit={(notes) => edit((r) => { r.notes = notes; })}
          placeholder="Description (included in the README)"
          aria-label="Notes"
        />
        {/* Always there: appearing on the first change, it would push the button
            being pressed from under the pointer. */}
        {!unsaved ? <div className="flex h-5 items-center text-2xs text-fg-subtle">Saved</div> : null}
        {unsaved ? (
          <div className="flex h-5 items-center gap-1.5 text-2xs text-fg-muted">
            <span className="size-1.5 rounded-full bg-warning" aria-hidden />
            Unsaved changes
            <Button size="xs" variant="link" className="h-auto px-1" onClick={onSave}>Save</Button>
            <Kbd>{MOD}S</Kbd>
          </div>
        ) : null}
      </header>

      <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-2.5">
        {/* An empty card guides with its buttons; its border warns only once it has something wrong. */}
        <GroupsCard recipe={recipe} views={views} ctx={ctx} links={links} edit={edit} problem={recipe.groups.length > 0 && has('capture')} />
        <ActivityCard recipe={recipe} ctx={ctx} scenarios={scenarios} edit={edit} problem={recipe.activity.length > 0 && (has('activity') || problems.some((p) => p.where === 'options' && p.text.startsWith('Nothing ends')))} />
        <LabelsCard recipe={recipe} ctx={ctx} edit={edit} problem={has('labels')} />
        <RecipeRecordings recipeId={recipe.id} />
      </div>

      <RecordBar recipe={recipe} ctx={ctx} views={views} edit={edit} onSave={onSave} />
    </div>
  );
}
