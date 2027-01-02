import { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { Activity as ActivityIcon, ChevronDown, ChevronUp, Database, Gauge, Globe, ListChecks, Radio, SquareTerminal, X } from 'lucide-react';
import { useAppStore, type DockTab } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { cn } from '@/lib/cn';
import { LEAVE_TERMINAL } from '@/lib/keyboard';
import { locate } from '@/lib/topology';
import { Button, Dialog, IconButton, Spinner } from '@/ui';

// Heavy bodies load on first use: xterm (~400 kB), the capture table, charts.
const TerminalSession = lazy(() => import('@/features/terminal/TerminalSession').then((m) => ({ default: m.TerminalSession })));
const CaptureView = lazy(() => import('@/features/capture/CaptureView').then((m) => ({ default: m.CaptureView })));
const TrafficPanel = lazy(() => import('@/features/traffic/TrafficPanel').then((m) => ({ default: m.TrafficPanel })));
const MonitorPanel = lazy(() => import('@/features/monitor/MonitorPanel').then((m) => ({ default: m.MonitorPanel })));
const ScenarioPanel = lazy(() => import('@/features/scenario/ScenarioPanel').then((m) => ({ default: m.ScenarioPanel })));
const WebUiPanel = lazy(() => import('@/features/webui/WebUiPanel').then((m) => ({ default: m.WebUiPanel })));
const RecordingView = lazy(() => import('@/features/datasets/RecordingView').then((m) => ({ default: m.RecordingView })));

const ICONS = { terminal: SquareTerminal, capture: Radio, traffic: ActivityIcon, monitor: Gauge, scenario: ListChecks, webui: Globe, dataset: Database } as const;

const HINT_ID = 'dock-terminal-hint';
const tabElementId = (id: string) => `dock-tab:${id}`;
const panelId = (id: string) => `dock-panel:${id}`;

/** What a tab is called. A terminal goes by its device, as that is called now. */
function useTitles(tabs: DockTab[]): Map<string, { title: string; ip?: string }> {
  const topology = useAppStore((s) => s.topology);
  return new Map(
    tabs.map((t) => {
      if (t.kind !== 'terminal') return [t.id, { title: t.title }];
      const hit = locate(topology, t.containerId);
      const device = hit?.kind === 'container' ? hit.container : t; // deleted: as it was
      return [t.id, { title: device.name, ip: device.ip }];
    }),
  );
}

function Panel({ tab, name, onLeave, active }: { tab: DockTab; name: string; onLeave: () => void; active: boolean }) {
  switch (tab.kind) {
    case 'terminal':
      return <TerminalSession tabId={tab.id} containerId={tab.containerId} name={name} active={active} hintId={HINT_ID} onLeave={onLeave} />;
    case 'capture':
      return <CaptureView jobId={tab.jobId} />;
    case 'traffic':
      return <TrafficPanel tabId={tab.id} jobId={tab.jobId} />;
    case 'monitor':
      return <MonitorPanel tabId={tab.id} jobId={tab.jobId} />;
    case 'scenario':
      return <ScenarioPanel tabId={tab.id} jobId={tab.jobId} />;
    case 'webui':
      return <WebUiPanel nodeId={tab.nodeId} />;
    case 'dataset':
      return <RecordingView jobId={tab.jobId} />;
  }
}

/** Bottom dock: a tab strip over terminals, live captures, traffic runs and monitors. */
export function Dock() {
  const { tabs, activeId, minimized, live } = useAppShallow((s) => ({
    tabs: s.dockTabs,
    activeId: s.activeDockTabId,
    minimized: s.dockMinimized,
    live: s.activity.map((a) => a.job_id).join(' '),
  }));
  const titles = useTitles(tabs);
  const strip = useRef<HTMLDivElement>(null);
  const [ending, setEnding] = useState<DockTab | null>(null);
  const { closeDockTab, setActiveDockTab, setDockMinimized } = useAppStore.getState();
  // With many open, the one shown may be scrolled away.
  useEffect(() => { if (activeId) document.getElementById(tabElementId(activeId))?.parentElement?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' }); }, [activeId]);
  if (tabs.length === 0) return null;

  const focusTab = (id: string | null) => { if (id) document.getElementById(tabElementId(id))?.focus(); };
  const askToClose = (t: DockTab) => {
    // The shell goes with its tab, and what it is running with the shell.
    if (t.kind === 'terminal' && useAppStore.getState().busyTerminals[t.containerId]) setEnding(t);
    else close(t.id);
  };
  const close = (id: string) => {
    const keyboardHere = strip.current?.contains(document.activeElement);
    closeDockTab(id);
    if (keyboardHere) focusTab(useAppStore.getState().activeDockTabId);
  };
  const onTabKey = (e: React.KeyboardEvent, i: number) => {
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (to !== undefined) {
      const next = tabs[(to + tabs.length) % tabs.length].id;
      setActiveDockTab(next);
      focusTab(next);
    } else if (e.key === 'Delete' || e.key === 'Backspace') askToClose(tabs[i]);
    else return;
    // The canvas has keys of its own, Delete among them.
    e.preventDefault();
    e.stopPropagation();
  };
  const onTabClick = (t: DockTab) => {
    const shown = t.id === activeId && !minimized;
    // A terminal's tab leads into the terminal, always; a second click puts the others away.
    if (shown && t.kind !== 'terminal') setDockMinimized(true);
    else setActiveDockTab(t.id, { focus: t.kind === 'terminal' });
  };
  const inTerminal = !minimized && tabs.find((t) => t.id === activeId)?.kind === 'terminal';

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface" data-own-keys>
      <div className="ae-panel-header @container flex h-8 shrink-0 items-stretch border-y border-border bg-surface-2/60">
        <div ref={strip} role="tablist" aria-label="Dock" className="flex min-w-0 flex-1 items-stretch overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {tabs.map((t, i) => {
            const active = t.id === activeId && !minimized;
            const Icon = ICONS[t.kind];
            const running = t.kind !== 'terminal' && 'jobId' in t && !!t.jobId && live.includes(t.jobId);
            const { title, ip } = titles.get(t.id)!;
            return (
              <div
                key={t.id}
                role="presentation"
                className={cn(
                  'group flex min-w-32 items-center border-r border-border text-xs',
                  active ? 'bg-surface text-fg shadow-[inset_0_2px_0_var(--accent)]' : 'text-fg-muted hover:bg-hover hover:text-fg',
                )}
              >
                <button
                  type="button"
                  role="tab"
                  id={tabElementId(t.id)}
                  aria-selected={active}
                  aria-controls={minimized ? undefined : panelId(t.id)}
                  tabIndex={t.id === activeId ? 0 : -1}
                  onClick={() => onTabClick(t)}
                  onKeyDown={(e) => onTabKey(e, i)}
                  className="flex h-full min-w-0 cursor-default items-center gap-2 pl-3 pr-1.5 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
                >
                  <Icon className="size-3.5 shrink-0 opacity-70" aria-hidden />
                  <span className="max-w-56 truncate font-medium">{title}</span>
                  {ip ? <span className="min-w-0 truncate font-mono text-2xs text-fg-subtle">{ip}</span> : null}
                  {running ? <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-success" aria-label="running" /> : null}
                </button>
                <IconButton
                  label={t.kind === 'terminal' ? `Close the terminal on ${title}` : `Close ${title}`}
                  size="icon-xs"
                  tooltip={false}
                  // Delete does it from the keyboard.
                  tabIndex={-1}
                  className="mr-1.5 opacity-50 group-hover:opacity-100"
                  onClick={() => askToClose(t)}
                >
                  <X />
                </IconButton>
              </div>
            );
          })}
        </div>
        {inTerminal ? (
          <p id={HINT_ID} className="hidden shrink-0 items-center px-2 text-2xs text-fg-subtle @2xl:flex">
            {LEAVE_TERMINAL} leaves the terminal
          </p>
        ) : null}
        <IconButton label={minimized ? 'Restore dock' : 'Minimize dock'} size="icon-sm" className="m-0.5" onClick={() => setDockMinimized(!minimized)}>
          {minimized ? <ChevronUp /> : <ChevronDown />}
        </IconButton>
      </div>
      {!minimized ? (
        <div className="min-h-0 flex-1 bg-canvas">
          <Suspense fallback={<div className="flex h-full items-center justify-center"><Spinner /></div>}>
            {/* Every tab stays mounted (hidden when inactive), so live views keep streaming
                while another tab is shown. */}
            {tabs.map((t) => (
              <div
                key={t.id}
                role="tabpanel"
                id={panelId(t.id)}
                aria-labelledby={tabElementId(t.id)}
                className={t.id === activeId ? 'flex h-full min-h-0 flex-1' : 'hidden'}
              >
                <Panel tab={t} name={titles.get(t.id)!.title} active={t.id === activeId} onLeave={() => focusTab(t.id)} />
              </div>
            ))}
          </Suspense>
        </div>
      ) : null}
      <Dialog
        open={!!ending}
        onOpenChange={(open) => { if (!open) setEnding(null); }}
        title={`Close the terminal on ${ending ? titles.get(ending.id)?.title : ''}?`}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setEnding(null)}>Keep it open</Button>
            <Button variant="danger" onClick={() => { const t = ending!; setEnding(null); close(t.id); }}>Close it</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">Something is running in it, and stops when you close it. To only put the terminals away, minimize the dock.</p>
      </Dialog>
    </div>
  );
}
