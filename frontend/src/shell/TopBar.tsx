import { useMemo, useState } from 'react';
import { Activity, AlertTriangle, BookOpen, Boxes, ChevronDown, ClipboardCheck, Database, Download, Ellipsis, FileJson, Layers3, Library, ListChecks, PackageOpen, PanelLeft, PanelRight, Play, Redo2, RotateCcw, Save, Search, Square, Undo2 } from 'lucide-react';
import type { ExportFormat } from '@/api/client';
import { cn } from '@/lib/cn';
import { MOD } from '@/lib/keyboard';
import { useAppStore, undo, redo, type DeployStatus } from '@/store';
import { useAppShallow, useUndoState } from '@/store/selectors';
import {
  Badge, Button, IconButton, Separator, Tooltip,
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/ui';
import { nodesOf } from '@/features/monitor/selection';
import { CheckpointsButton } from '@/features/deployment/CheckpointsButton';
import { JobDetailsPopover } from '@/features/deployment/JobDetailsPopover';
import { openScenarioPanel } from '@/features/scenario/actions';
import { openTutorialsPanel } from '@/features/tutorials/actions';
import { openDatasetsPanel } from '@/features/datasets/actions';
import { openExercisesPanel } from '@/features/exercises/actions';
import { useCan } from '@/lib/permissions';
import { RecordChips } from '@/features/topology/SourceBanner';
import { AgentButton } from '@/features/agent/AgentButton';
import { InstructorButton } from '@/features/class/now/InstructorButton';
import { AppearanceMenu } from './AppearanceMenu';
import { DemoBadge } from './DemoBadge';
import { UserMenu } from './UserMenu';

export interface TopBarProps {
  onSave: () => void;
  onExport: () => void;
  onExportLab: (format: ExportFormat) => void;
  onDeploy: () => void;
  onDestroy: () => void;
  /** Deploy from the catalog images, discarding the saved lab state. */
  onDeployFresh?: () => void;
  onLibrary: () => void;
  readOnly?: boolean;
}

const STATUS: Record<DeployStatus, { label: string; tone: 'neutral' | 'success' | 'warning' | 'danger'; dot: boolean | 'pulse' }> = {
  idle: { label: 'Not deployed', tone: 'neutral', dot: true },
  deploying: { label: 'Deploying…', tone: 'warning', dot: 'pulse' },
  deployed: { label: 'Deployed', tone: 'success', dot: 'pulse' },
  destroying: { label: 'Destroying…', tone: 'warning', dot: 'pulse' },
  error: { label: 'Error', tone: 'danger', dot: true },
};

export function TopBar({ onSave, onExport, onExportLab, onDeploy, onDestroy, onDeployFresh, onLibrary, readOnly }: TopBarProps) {
  const { name, dirty, backendId, deployStatus, busy, lastError, sidebarOpen, inspectorOpen, activeJob, errorCount, savedState } = useAppShallow((s) => ({
    name: s.topology.name ?? '', dirty: s.dirty, backendId: s.backendId, deployStatus: s.deployStatus, busy: s.busy, lastError: s.lastError,
    sidebarOpen: s.sidebarOpen, inspectorOpen: s.inspectorOpen, activeJob: s.activeJob,
    errorCount: s.diagnostics.filter((d) => d.severity === 'error').length,
    savedState: s.savedState,
  }));
  const { setSidebarOpen, setInspectorOpen, setPurdueOpen, setCommandPaletteOpen, openImages } = useAppStore.getState();
  const setMeta = useAppStore((s) => s.setTopologyMeta);
  const { canUndo, canRedo } = useUndoState();
  const manageImages = useCan('manageImages');
  const datasets = useCan('generateDatasets');
  const { containerStatus, topology, tutorials, tutorialsOpen, exercises, exercisesOpen } = useAppShallow((s) => ({
    containerStatus: s.containerStatus, topology: s.topology,
    tutorials: s.topology.tutorials?.length ?? 0, tutorialsOpen: s.tutorialsOpen,
    exercises: s.exercisesFor === s.backendId ? s.exercises.length : 0, exercisesOpen: s.exercisesOpen,
  }));
  const stopped = useMemo(() => nodesOf(topology).filter((n) => containerStatus[n.id] === 'stopped').map((n) => n.name), [topology, containerStatus]);
  const empty = !topology.sites.some((site) => site.subnets.some((n) => n.containers.length));
  // An idle lab with a save to resume says so, and one with a device down.
  const status = deployStatus === 'idle' && savedState ? { ...STATUS.idle, label: 'Saved' }
    : deployStatus === 'deployed' && stopped.length ? { label: `Deployed · ${stopped.length} stopped`, tone: 'warning' as const, dot: true }
      : STATUS[deployStatus];
  const deployHint = empty ? 'Add a device first'
    : errorCount ? `Fix ${errorCount} issue${errorCount === 1 ? '' : 's'} before deploying`
      : !backendId ? 'Saves the topology, then deploys it'
        : savedState ? `Resume the lab state saved ${savedAt(savedState.created_at)} (${savedState.nodes} node${savedState.nodes === 1 ? '' : 's'})`
          : deployStatus === 'error' ? 'Retry deployment' : 'Deploy with Kathara';
  const transitioning = deployStatus === 'deploying' || deployStatus === 'destroying';
  const runningStep = activeJob?.steps.find((st) => st.status === 'running');
  const stepLabel = runningStep ? `${status.label.replace('…', '')} · ${runningStep.message ?? runningStep.name}` : status.label;

  return (
    // A container: what fits depends on the room left beside the agent panel, not on the window.
    <div className="@container flex w-full min-w-0 items-center gap-1.5">
      <div className="flex shrink-0 items-center gap-1">
        <IconButton label="Topology library" onClick={onLibrary}><Library /></IconButton>
        <span className="ae-brand hidden select-none text-sm font-semibold tracking-tight @4xl:inline">AE3GIS</span>
        <DemoBadge />
      </div>
      <Separator orientation="vertical" className="mx-1 hidden h-5 @2xl:block" />
      <IconButton label={sidebarOpen ? 'Hide sidebar' : 'Show sidebar'} shortcut={`${MOD}B`} size="icon-sm" variant={sidebarOpen ? 'secondary' : 'ghost'} onClick={() => setSidebarOpen(!sidebarOpen)}><PanelLeft /></IconButton>
      <IconButton label={inspectorOpen ? 'Hide inspector' : 'Show inspector'} shortcut={`${MOD}I`} size="icon-sm" variant={inspectorOpen ? 'secondary' : 'ghost'} onClick={() => setInspectorOpen(!inspectorOpen)}><PanelRight /></IconButton>
      <Separator orientation="vertical" className="mx-1 hidden h-5 @2xl:block" />

      <div className="flex min-w-0 flex-1 items-center gap-2">
        <NameEditor value={name} onCommit={(v) => setMeta({ name: v })} readOnly={readOnly} />
        {dirty ? (
          <Tooltip content="Unsaved changes"><span className="size-1.5 shrink-0 rounded-full bg-warning" /></Tooltip>
        ) : null}
        <span className="hidden shrink-0 items-center gap-1 @2xl:flex"><RecordChips /></span>
      </div>

      <div className="flex shrink-0 items-center gap-1">
        <Tooltip content="Search & commands" shortcut={`${MOD}K`}>
          <Button size="sm" variant="outline" aria-label="Search & commands" className="hidden justify-start gap-2 text-fg-subtle @3xl:inline-flex @6xl:w-44" onClick={() => setCommandPaletteOpen(true)}>
            <Search /> <span className="hidden @6xl:inline">Search…</span> <span className="ml-auto hidden font-mono text-2xs @6xl:inline">{MOD}K</span>
          </Button>
        </Tooltip>
        {!readOnly ? (
          <>
            <IconButton label="Undo" shortcut={`${MOD}Z`} size="icon-sm" className="hidden @3xl:inline-flex" disabled={!canUndo} onClick={() => undo()}><Undo2 /></IconButton>
            <IconButton label="Redo" shortcut={`⇧${MOD}Z`} size="icon-sm" className="hidden @3xl:inline-flex" disabled={!canRedo} onClick={() => redo()}><Redo2 /></IconButton>
            <Separator orientation="vertical" className="mx-1 hidden h-5 @3xl:block" />
            <Tooltip content="Save" shortcut={`${MOD}S`}>
              <Button size="sm" variant={dirty ? 'primary' : 'secondary'} aria-label="Save" onClick={onSave} disabled={busy || transitioning} loading={busy && !transitioning}>
                <Save /> <span className="hidden @4xl:inline">Save</span>
              </Button>
            </Tooltip>
          </>
        ) : null}
        {tutorials && !tutorialsOpen ? <IconButton label={tutorials === 1 ? 'Tutorial' : `${tutorials} tutorials`} size="icon-sm" onClick={() => openTutorialsPanel()}><BookOpen /></IconButton> : null}
        {exercises && !exercisesOpen ? <IconButton label={exercises === 1 ? 'Exercise' : `${exercises} exercises`} size="icon-sm" onClick={() => openExercisesPanel()}><ClipboardCheck /></IconButton> : null}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="sm" variant="ghost" aria-label="More"><span className="hidden @4xl:inline">More</span><Ellipsis className="@4xl:hidden" /><ChevronDown className="-mr-1 hidden opacity-70 @4xl:block" /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onExport}><FileJson /> Export design (JSON)</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => onExportLab('labspec')} disabled={!backendId}><Download /> Lab spec (JSON)</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onExportLab('kathara')} disabled={!backendId}><PackageOpen /> Kathara lab (zip)</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onExportLab('containerlab')} disabled={!backendId}><PackageOpen /> ContainerLab topology (zip)</DropdownMenuItem>
            <DropdownMenuSeparator />
            {manageImages ? <DropdownMenuItem onSelect={() => openImages()}><Boxes /> Images…</DropdownMenuItem> : null}
            <DropdownMenuItem onSelect={() => openScenarioPanel()}><ListChecks /> Scenario runner…</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => openTutorialsPanel()}><BookOpen /> Tutorials…</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => openExercisesPanel()}><ClipboardCheck /> Exercises…</DropdownMenuItem>
            {datasets ? <DropdownMenuItem onSelect={() => openDatasetsPanel()}><Database /> Datasets…</DropdownMenuItem> : null}
            <DropdownMenuItem onSelect={() => setPurdueOpen(true)}><Layers3 /> Purdue model…</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => useAppStore.getState().setRunsOpen(true)} disabled={!backendId}><Activity /> Monitors, captures & traffic…</DropdownMenuItem>
            <DropdownMenuItem onSelect={onLibrary}><Library /> Topology library</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Separator orientation="vertical" className="mx-1 hidden h-5 @2xl:block" />

        <JobDetailsPopover>
          <button type="button" title={lastError ?? (stopped.length ? `Stopped: ${stopped.join(', ')}. Destroy and deploy the lab to bring ${stopped.length === 1 ? 'it' : 'them'} back.` : `${stepLabel}. Click for details`)} aria-label={`${stepLabel}: details`} data-deploy-status={deployStatus} className="ae-deploy-status rounded-full focus-visible:outline-2 focus-visible:outline-ring">
            <Badge tone={status.tone} dot={status.dot} className="h-6 max-w-64 cursor-pointer px-2 hover:brightness-110"><span className="hidden truncate @2xl:inline">{stepLabel}</span></Badge>
          </button>
        </JobDetailsPopover>
        {errorCount > 0 ? (
          <Tooltip content={`${errorCount} issue${errorCount === 1 ? '' : 's'} block deployment — see Issues in the inspector`}>
            <Badge tone="danger" className="h-6 px-2"><AlertTriangle className="size-3" /> {errorCount}</Badge>
          </Tooltip>
        ) : null}
        <CheckpointsButton readOnly={readOnly} />
        {deployStatus === 'deployed' || deployStatus === 'destroying' ? (
          <Button size="sm" variant="danger-soft" aria-label="Destroy" onClick={onDestroy} disabled={busy || transitioning} loading={deployStatus === 'destroying'}>
            <Square /> <span className="hidden @md:inline">Destroy</span>
          </Button>
        ) : (
          <div className="flex items-center">
            <Tooltip content={deployHint}>
              {/* A disabled button shows no tooltip: the span does, and says why. */}
              <span>
                <Button size="sm" variant="primary" aria-label={savedState ? 'Resume' : 'Deploy'} onClick={onDeploy} disabled={busy || transitioning || empty || readOnly || errorCount > 0} loading={deployStatus === 'deploying'} className={cn(deployStatus !== 'deploying' && 'bg-success hover:bg-success/90', savedState && onDeployFresh && 'rounded-r-none')}>
                  <Play /> <span className="hidden @md:inline">{savedState ? 'Resume' : 'Deploy'}</span>
                </Button>
              </span>
            </Tooltip>
            {savedState && onDeployFresh ? (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button size="sm" variant="primary" aria-label="Deploy options" disabled={busy || transitioning || readOnly || errorCount > 0} className="rounded-l-none border-l border-black/15 bg-success px-1.5 hover:bg-success/90">
                    <ChevronDown />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={onDeploy}><Play /> Resume saved state</DropdownMenuItem>
                  <DropdownMenuItem onSelect={onDeployFresh} variant="danger"><RotateCcw /> Deploy fresh (discard saved state)</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}
          </div>
        )}
        <Separator orientation="vertical" className="mx-1 hidden h-5 @2xl:block" />
        <InstructorButton />
        <AgentButton />
        <span className="hidden @2xl:contents"><AppearanceMenu /></span>
        <UserMenu />
      </div>
    </div>
  );
}

/** "today 14:05" / "Nov 3 09:12" for a saved state's timestamp. */
function savedAt(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === new Date().toDateString() ? `today ${time}` : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

function NameEditor({ value, onCommit, readOnly }: { value: string; onCommit: (v: string) => void; readOnly?: boolean }) {
  const [draft, setDraft] = useState(value);
  const [prev, setPrev] = useState(value);
  if (prev !== value) {
    setPrev(value);
    setDraft(value);
  }
  const commit = () => {
    const v = draft.trim();
    if (v && v !== value) onCommit(v);
    else setDraft(value);
  };
  return (
    <input
      value={draft}
      readOnly={readOnly}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
        if (e.key === 'Escape') { setDraft(value); (e.target as HTMLInputElement).blur(); }
      }}
      placeholder="Untitled topology"
      aria-label="Topology name"
      className={cn(
        'h-7 min-w-0 max-w-72 truncate rounded-md border border-transparent bg-transparent px-1.5 text-[13px] font-medium text-fg outline-none',
        'hover:border-border focus:border-accent focus:bg-surface focus:ring-2 focus:ring-accent/25',
        'placeholder:font-normal placeholder:text-fg-subtle',
      )}
      style={{ width: `${Math.max(10, Math.min(40, draft.length + 2))}ch` }}
    />
  );
}
