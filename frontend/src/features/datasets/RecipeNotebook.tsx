import { Fragment, useId, useMemo } from 'react';
import { Copy, Ellipsis, Trash2 } from 'lucide-react';
import { undo, useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import type { DatasetBlock, DatasetRecipe, Scenario, TopologyData } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { MOD } from '@/lib/keyboard';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { CommitTextarea } from '@/features/tutorials/CommitTextarea';
import { nodesOf } from '@/features/monitor/selection';
import { Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, IconButton, Kbd, toast } from '@/ui';
import { blockNear, classesOf, estimateTimeline, formatDuration, recipeProblems, type RecipeContext, type RecipeNode } from './model';
import { Section } from './parts';
import { RecordBar } from './RecordBar';
import { RecipeRecordings } from './RecipeRecordings';
import { TimelinePreview } from './TimelinePreview';
import { ActivityCell, BlockInserter } from './sections/ActivityCell';
import { CapturePoints } from './sections/CapturePoints';
import { useLinkChoices } from './useLinkChoices';
import { Labeling } from './sections/Labeling';
import { Outputs, RecordingSettings } from './sections/Outputs';

const NO_SCENARIOS: Scenario[] = [];

/** One dataset recipe, top to bottom: where to capture, what runs when (each
 *  block labelled), how traffic is labelled, what a build makes, the
 *  recordings made from it; Record at the foot. */
export function RecipeNotebook({ recipe, unsaved, onSave }: { recipe: DatasetRecipe; unsaved: boolean; onSave: () => void }) {
  const { topology } = useAppShallow((s) => ({ topology: s.topology as TopologyData }));
  const st = () => useAppStore.getState();
  const edit = (change: (r: DatasetRecipe) => void) => st().editDatasetRecipe(recipe.id, change);
  const classList = useId();

  const nodes = useMemo(() => new Map<string, RecipeNode>(nodesOf(topology).map((n) => [n.id, { id: n.id, name: n.name, ip: n.ip }])), [topology]);
  const links = useLinkChoices(topology);
  const ctx: RecipeContext = useMemo(() => ({ nodes, connections: new Set(links.map((l) => l.id)) }), [nodes, links]);
  const nodeOptions = useMemo(() => [...nodes.values()].map((n) => ({ value: n.id, label: n.ip ? `${n.name} · ${n.ip}` : n.name })), [nodes]);
  const estimate = useMemo(() => estimateTimeline(recipe), [recipe]);
  const problems = recipeProblems(recipe, ctx);
  const classes = classesOf(recipe);
  const scenarios = topology.scenarios ?? NO_SCENARIOS;
  const blocks = recipe.blocks;
  const attack = blocks.filter((b) => b.label === 'attack').length;
  const benign = blocks.filter((b) => b.label === 'benign').length;

  const addBlock = (kind: DatasetBlock['kind'], at: number) => {
    const b = blockNear(kind, recipe, at);
    edit((r) => { r.blocks.splice(at, 0, b); });
    // Name it first: the name field takes focus with its text selected.
    requestAnimationFrame(() => {
      const input = document.querySelector<HTMLInputElement>(`[data-block-id="${b.id}"] input`);
      input?.focus();
      input?.select();
    });
  };
  const editBlock = (i: number) => (change: (b: DatasetBlock) => void) => edit((r) => { change(r.blocks[i]); });

  const remove = () => {
    const { id, name } = recipe;
    st().closeRecipe(id);
    st().removeDatasetRecipe(id);
    toast(`Deleted “${name}”`, { duration: 10000, action: { label: 'Undo', onClick: () => { undo(); st().openRecipe(id); } } });
  };

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col">
      <header className="shrink-0 space-y-1.5 border-b border-border px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          <div className="min-w-0 flex-1">
            <CommitInput
              className="h-7 border-transparent bg-transparent px-1 text-sm font-semibold hover:border-border focus:bg-surface"
              value={recipe.name}
              onCommit={(name) => edit((r) => { r.name = name; })}
              validate={(v) => (v ? null : 'Give the dataset a name')}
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
              <DropdownMenuItem variant="danger" onSelect={remove}><Trash2 /> Delete recipe</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <CommitTextarea
          className="border-transparent bg-transparent px-1 py-0.5 text-2xs text-fg-muted hover:border-border focus:bg-surface"
          value={recipe.notes ?? ''}
          onCommit={(notes) => edit((r) => { r.notes = notes; })}
          placeholder="What this dataset is for (goes into its README)"
          aria-label="Notes"
        />
        <TimelinePreview bars={estimate.bars} total={estimate.total} />
        {unsaved ? (
          <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
            <span className="size-1.5 rounded-full bg-warning" aria-hidden />
            Unsaved recipe (it records as it is; save to keep it)
            <Button size="xs" variant="link" className="h-auto px-1" onClick={onSave}>Save</Button>
            <Kbd>{MOD}S</Kbd>
          </div>
        ) : null}
      </header>

      <datalist id={classList}>{classes.map((c) => <option key={c} value={c} />)}</datalist>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <Section
          index={1}
          title="Capture points"
          summary={recipe.points.length ? `${recipe.points.length}` : 'where packets are recorded'}
          problem={problems.some((p) => p.where === 'points')}
        >
          <CapturePoints recipe={recipe} ctx={ctx} links={links} edit={edit} />
        </Section>

        <Section
          index={2}
          title="Activity"
          summary={blocks.length ? `${blocks.length} block${blocks.length === 1 ? '' : 's'} · ${attack} attack · ${benign} benign · ~${formatDuration(estimate.total)}` : 'what runs, when, and its label'}
          problem={problems.some((p) => p.where === 'blocks' || p.where === 'recording')}
        >
          {blocks.length === 0 ? (
            <p className="text-2xs text-fg-muted">
              Blocks run top to bottom; join one to the block above to run them together. Label each: a flow takes the label of the block that caused it.
            </p>
          ) : null}
          <div className="flex flex-col">
            {blocks.map((b, i) => (
              <Fragment key={b.id}>
                <BlockInserter onAdd={(kind) => addBlock(kind, i)} />
                <ActivityCell
                  block={b}
                  index={i}
                  count={blocks.length}
                  first={i === 0}
                  ctx={ctx}
                  nodeOptions={nodeOptions}
                  classList={classList}
                  scenarios={scenarios}
                  edit={editBlock(i)}
                  onMove={(to) => edit((r) => { const [m] = r.blocks.splice(i, 1); r.blocks.splice(to, 0, m); })}
                  onRemove={() => edit((r) => { r.blocks.splice(i, 1); })}
                  onDuplicate={() => edit((r) => { r.blocks.splice(i + 1, 0, { ...JSON.parse(JSON.stringify(b)), id: generateId('blk'), name: `${b.name} (copy)` }); })}
                />
              </Fragment>
            ))}
            <BlockInserter always onAdd={(kind) => addBlock(kind, blocks.length)} />
          </div>
        </Section>

        <Section index={3} title="Labels" summary={recipe.labeling.enabled ? `${recipe.labeling.rules.length} rule${recipe.labeling.rules.length === 1 ? '' : 's'}` : 'off'} problem={problems.some((p) => p.where === 'labeling')}>
          <Labeling labeling={recipe.labeling} nodeOptions={nodeOptions} classList={classList} edit={(change) => edit((r) => { change(r.labeling); })} />
        </Section>

        <Section index={4} title="Recording & outputs" defaultOpen={false} summary={[recipe.outputs.flows && 'flows', recipe.outputs.windows && 'windows', recipe.outputs.counts && 'counts'].filter(Boolean).join(' · ') || 'pcaps only'}>
          <RecordingSettings recipe={recipe} edit={edit} />
          <div className="h-px bg-border" />
          <Outputs outputs={recipe.outputs} onChange={(change) => edit((r) => { change(r.outputs); })} />
        </Section>

        <Section index={5} title="Recordings" summary="datasets made from this recipe">
          <RecipeRecordings recipeId={recipe.id} />
        </Section>
      </div>

      <RecordBar recipe={recipe} ctx={ctx} />
    </div>
  );
}
