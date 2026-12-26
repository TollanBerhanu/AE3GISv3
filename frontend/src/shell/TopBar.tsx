import { useState } from 'react';
import { Activity, AlertTriangle, BookOpen, Boxes, ChevronDown, ClipboardCheck, Database, Download, FileJson, Layers3, Library, ListChecks, PackageOpen, PanelLeft, PanelRight, Play, Redo2, RotateCcw, Save, Search, Square, Undo2 } from 'lucide-react';
import type { ExportFormat } from '@/api/client';
import { cn } from '@/lib/cn';
import { MOD } from '@/lib/keyboard';
import { useAppStore, undo, redo, type DeployStatus } from '@/store';
import { useAppShallow, useUndoState } from '@/store/selectors';
import {
  Badge, Button, IconButton, Separator, Tooltip,
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/ui';
import { CheckpointsButton } from '@/features/deployment/CheckpointsButton';
import { JobDetailsPopover } from '@/features/deployment/JobDetailsPopover';
import { openScenarioPanel } from '@/features/scenario/actions';
import { openTutorialsPanel } from '@/features/tutorials/actions';
import { openDatasetsPanel } from '@/features/datasets/actions';
import { openExercisesPanel } from '@/features/exercises/actions';
import { ExercisesButton } from '@/features/exercises/ExercisesButton';
import { useCan } from '@/lib/permissions';
import { RecordChips } from '@/features/topology/SourceBanner';
import { AgentButton } from '@/features/agent/AgentButton';
import { AppearanceMenu } from './AppearanceMenu';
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
  // An idle lab with a save to resume says so.
  const status = deployStatus === 'idle' && savedState ? { ...STATUS.idle, label: 'Saved' } : STATUS[deployStatus];
  const transitioning = deployStatus === 'deploying' || deployStatus === 'destroying';
  const runningStep = activeJob?.steps.find((st) => st.status === 'running');
  const stepLabel = runningStep ? `${status.label.replace('…', '')} · ${runningStep.message ?? runningStep.name}` : status.label;

  return (
    <div className="flex w-full items-center gap-2">
      <div className="flex items-center gap-1">
        <IconButton label="Topology library" onClick={onLibrary}><Library /></IconButton>
        <span className="ae-brand hidden select-none text-sm font-semibold tracking-tight sm:inline">AE3GIS</span>
      </div>
      <Separator orientation="vertical" className="mx-1 h-5" />
      <IconButton label={sidebarOpen ? 'Hide sidebar' : 'Show sidebar'} shortcut={`${MOD}B`} size="icon-sm" variant={sidebarOpen ? 'secondary' : 'ghost'} onClick={() => setSidebarOpen(!sidebarOpen)}><PanelLeft /></IconButton>
      <IconButton label={inspectorOpen ? 'Hide inspector' : 'Show inspector'} shortcut={`${MOD}I`} size="icon-sm" variant={inspectorOpen ? 'secondary' : 'ghost'} onClick={() => setInspectorOpen(!inspectorOpen)}><PanelRight /></IconButton>
      <Separator orientation="vertical" className="mx-1 h-5" />

      <div className="flex min-w-0 items-center gap-2">
        <NameEditor value={name} onCommit={(v) => setMeta({ name: v })} readOnly={readOnly} />
        {dirty ? (
          <Tooltip content="Unsaved changes"><span className="size-1.5 shrink-0 rounded-full bg-warning" /></Tooltip>
        ) : null}
        <RecordChips />
      </div>

      <div className="ml-auto flex items-center gap-1">
        <Tooltip content="Search & commands" shortcut={`${MOD}K`}>
          <Button size="sm" variant="outline" className="hidden w-44 justify-start gap-2 text-fg-subtle md:inline-flex" onClick={() => setCommandPaletteOpen(true)}>
            <Search /> Search… <span className="ml-auto font-mono text-2xs">{MOD}K</span>
          </Button>
        </Tooltip>
        {!readOnly ? (
          <>
            <IconButton label="Undo" shortcut={`${MOD}Z`} size="icon-sm" disabled={!canUndo} onClick={() => undo()}><Undo2 /></IconButton>
            <IconButton label="Redo" shortcut={`⇧${MOD}Z`} size="icon-sm" disabled={!canRedo} onClick={() => redo()}><Redo2 /></IconButton>
            <Separator orientation="vertical" className="mx-1 h-5" />
            <Tooltip content="Save" shortcut={`${MOD}S`}>
              <Button size="sm" variant={dirty ? 'primary' : 'secondary'} onClick={onSave} disabled={busy || transitioning} loading={busy && !transitioning}>
                <Save /> Save
              </Button>
            </Tooltip>
          </>
        ) : null}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="sm" variant="ghost">More <ChevronDown className="-mr-1 opacity-70" /></Button>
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
        <Separator orientation="vertical" className="mx-1 h-5" />

        <ExercisesButton />
        <JobDetailsPopover>
          <button type="button" title={lastError ?? `${stepLabel} — click for details`} data-deploy-status={deployStatus} className="ae-deploy-status rounded-full focus-visible:outline-2 focus-visible:outline-ring">
            <Badge tone={status.tone} dot={status.dot} className="h-6 max-w-64 cursor-pointer px-2 hover:brightness-110"><span className="truncate">{stepLabel}</span></Badge>
          </button>
        </JobDetailsPopover>
        {errorCount > 0 ? (
          <Tooltip content={`${errorCount} issue${errorCount === 1 ? '' : 's'} block deployment — see Issues in the inspector`}>
            <Badge tone="danger" className="h-6 px-2"><AlertTriangle className="size-3" /> {errorCount}</Badge>
          </Tooltip>
        ) : null}
        <CheckpointsButton readOnly={readOnly} />
        {deployStatus === 'deployed' || deployStatus === 'destroying' ? (
          <Button size="sm" variant="danger-soft" onClick={onDestroy} disabled={busy || transitioning} loading={deployStatus === 'destroying'}>
            <Square /> Destroy
          </Button>
        ) : (
          <div className="flex items-center">
            <Tooltip content={!backendId ? 'Save the topology before deploying' : errorCount ? `Fix ${errorCount} issue${errorCount === 1 ? '' : 's'} before deploying` : savedState ? `Resume the lab state saved ${savedAt(savedState.created_at)} (${savedState.nodes} node${savedState.nodes === 1 ? '' : 's'})` : deployStatus === 'error' ? 'Retry deployment' : 'Deploy with Kathara'}>
              <Button size="sm" variant="primary" onClick={onDeploy} disabled={busy || transitioning || !backendId || readOnly || errorCount > 0} loading={deployStatus === 'deploying'} className={cn(deployStatus !== 'deploying' && 'bg-success hover:bg-success/90', savedState && onDeployFresh && 'rounded-r-none')}>
                <Play /> {savedState ? 'Resume' : 'Deploy'}
              </Button>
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
        <Separator orientation="vertical" className="mx-1 h-5" />
        <AgentButton />
        <AppearanceMenu />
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
        'h-7 min-w-24 max-w-72 truncate rounded-md border border-transparent bg-transparent px-1.5 text-[13px] font-medium text-fg outline-none',
        'hover:border-border focus:border-accent focus:bg-surface focus:ring-2 focus:ring-accent/25',
        'placeholder:font-normal placeholder:text-fg-subtle',
      )}
      style={{ width: `${Math.max(10, Math.min(40, draft.length + 2))}ch` }}
    />
  );
}
