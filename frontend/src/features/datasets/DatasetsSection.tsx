import { useMemo } from 'react';
import { Database, Plus, X } from 'lucide-react';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import type { DatasetRecipe, TopologyData } from '@/types/topology';
import { cn } from '@/lib/cn';
import { hasMod } from '@/lib/keyboard';
import { IconButton } from '@/ui';
import { useLabPulse } from '@/features/pulse/useLabPulse';
import { createRecipe } from './actions';
import { DatasetsHome } from './DatasetsHome';
import { RecipeNotebook } from './RecipeNotebook';

const NO_RECIPES: DatasetRecipe[] = [];

function isRecipeUnsaved(id: string, topology: TopologyData, saved: TopologyData | null): boolean {
  const now = topology.datasets?.find((r) => r.id === id);
  const before = saved?.datasets?.find((r) => r.id === id);
  return now !== before;
}

/** The Datasets section of the right column: a tab per open recipe, plus the list. */
export function DatasetsSection({ onSave }: { onSave: () => void }) {
  // While the panel is open the canvas shows the lab live: links carrying
  // traffic, nodes with something running (what a recording does).
  useLabPulse();
  const { stored, openIds, activeId, topology, saved } = useAppShallow((s) => ({
    stored: (s.topology as TopologyData).datasets,
    openIds: s.openRecipeIds,
    activeId: s.activeRecipeId,
    topology: s.topology as TopologyData,
    saved: s.savedTopology as TopologyData | null,
  }));
  const recipes = stored ?? NO_RECIPES;
  const open = useMemo(
    () => openIds.map((id) => recipes.find((r) => r.id === id)).filter((r): r is DatasetRecipe => !!r),
    [openIds, recipes],
  );
  const active = open.find((r) => r.id === activeId) ?? null;
  const st = () => useAppStore.getState();

  return (
    <section
      aria-label="Datasets"
      data-own-keys
      className="flex h-full min-h-0 min-w-0 flex-col bg-surface"
      onKeyDown={(e) => { if (!hasMod(e) && !e.altKey) e.stopPropagation(); }}
    >
      <div className="ae-panel-header flex h-9 shrink-0 items-stretch border-b border-border">
        <div role="tablist" aria-label="Open datasets" className="flex min-w-0 flex-1 items-stretch overflow-x-auto">
          <Tab active={!active} onSelect={() => st().setActiveRecipe(null)} label="All datasets">
            <Database className="size-3.5 shrink-0" aria-hidden />
            {open.length === 0 ? <span className="ae-panel-title font-semibold">Datasets</span> : null}
          </Tab>
          {open.map((r) => (
            <Tab key={r.id} active={active?.id === r.id} onSelect={() => st().setActiveRecipe(r.id)} onClose={() => st().closeRecipe(r.id)} label={r.name}>
              <span className="max-w-36 truncate font-medium">{r.name}</span>
              {isRecipeUnsaved(r.id, topology, saved) ? <span className="size-1.5 shrink-0 rounded-full bg-warning" aria-label="unsaved changes" /> : null}
            </Tab>
          ))}
        </div>
        <div className="flex shrink-0 items-center gap-0.5 px-1">
          <IconButton label="New dataset" size="icon-xs" onClick={() => createRecipe()}><Plus /></IconButton>
          <IconButton label="Close datasets" size="icon-xs" onClick={() => st().setDatasetsOpen(false)}><X /></IconButton>
        </div>
      </div>
      {active ? (
        <RecipeNotebook key={active.id} recipe={active} unsaved={isRecipeUnsaved(active.id, topology, saved)} onSave={onSave} />
      ) : (
        <DatasetsHome recipes={recipes} />
      )}
    </section>
  );
}

function Tab({ active, onSelect, onClose, label, children }: {
  active: boolean;
  onSelect: () => void;
  onClose?: () => void;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div
      role="tab"
      tabIndex={0}
      aria-selected={active}
      aria-label={label}
      title={label}
      onClick={onSelect}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(); } }}
      className={cn(
        'group flex shrink-0 cursor-default items-center gap-1.5 border-r border-border px-2.5 text-xs outline-none focus-visible:bg-hover',
        active ? 'bg-surface text-fg shadow-[inset_0_-2px_0_var(--accent)]' : 'text-fg-muted hover:bg-hover hover:text-fg',
      )}
    >
      {children}
      {onClose ? (
        <IconButton label={`Close ${label}`} size="icon-xs" tooltip={false} className="-mr-1 opacity-50 group-hover:opacity-100"
          onClick={(e) => { e.stopPropagation(); onClose(); }}>
          <X />
        </IconButton>
      ) : null}
    </div>
  );
}
