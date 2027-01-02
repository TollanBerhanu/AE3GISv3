import { useRef } from 'react';
import { Dialog as RDialog } from 'radix-ui';
import { useCommandState } from 'cmdk';
import { useNavigate } from 'react-router';
import { Activity, BookOpen, Gauge, Boxes, Building2, ClipboardCheck, Database, Download, GraduationCap, History, Layers3, LayoutTemplate, Library, ListChecks, Monitor, Network, PanelLeft, PanelRight, Play, Plus, Radio, RotateCcw, Save, ShieldCheck, Sparkles, Square, Users } from 'lucide-react';
import { openTrafficPanel } from '@/features/traffic/actions';
import { openMonitorPanel } from '@/features/monitor/actions';
import { openScenarioPanel } from '@/features/scenario/actions';
import { useAppStore } from '@/store';
import { useCan, useIsStudent } from '@/lib/permissions';
import { useAppShallow } from '@/store/selectors';
import { colorFor } from '@/catalog/catalog';
import { NodeGlyph } from '@/catalog/icons';
import { ICON_STYLES, glyphFor } from '@/catalog/icons/registry';
import { THEMES } from '@/app/themes';
import { ThemeSwatch } from './AppearanceMenu';
import { goToSection } from './goToSection';
import { MOD } from '@/lib/keyboard';
import type { Scope } from '@/lib/topology';
import { LAYOUT_MODES, lastLayout } from '@/canvas/layout';
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandSeparator } from '@/ui';
import { createNewTopology, deployFresh, exportLab, exportTopologyJson, requestDestroy } from '@/features/deployment/actions';
import { useAddEntity } from '@/features/topology/AddEntityContext';
import { targetSiteFor, targetSubnetFor } from '@/features/topology/addTargets';
import { cn } from '@/lib/cn';
import { LAYER } from '@/ui/layers';
import { useAgentStore } from '@/features/agent/agentStore';

export interface CommandPaletteProps {
  scope: Scope;
  onNavigate: (scope: Scope) => void;
  onSave: () => void;
  /** Saves a new topology first. */
  onDeploy: () => void;
}

interface Place {
  id: string;
  kind: 'site' | 'subnet' | 'device';
  name: string;
  /** What it is found by, beside its name. */
  also: string;
  icon: React.ReactNode;
  note: React.ReactNode;
  onSelect: () => void;
}

/** The places called exactly what was typed, or (`others`) the rest. */
function usePlaces(places: Place[], others = false): Place[] {
  const search = useCommandState((s) => s.search).trim().toLowerCase();
  return places.filter((p) => (!!search && p.name.toLowerCase() === search) !== others);
}

function PlaceItem({ place: p, forceMount }: { place: Place; forceMount?: true }) {
  return (
    <CommandItem value={`${p.kind} ${p.name} ${p.also}`} onSelect={p.onSelect} forceMount={forceMount}>
      {p.icon} {p.name} {p.note}
    </CommandItem>
  );
}

/** A name typed in full comes first. The groups stay in their order, so an action that
 *  merely has the same letters would be above it. */
function NamedPlaces({ places }: { places: Place[] }) {
  const named = usePlaces(places);
  if (!named.length) return <CommandEmpty>Nothing matches.</CommandEmpty>;
  return <CommandGroup forceMount>{named.map((p) => <PlaceItem key={p.id} place={p} forceMount />)}</CommandGroup>;
}

function OtherPlaces({ places }: { places: Place[] }) {
  return usePlaces(places, true).map((p) => <PlaceItem key={p.id} place={p} />);
}

/** ⌘K: jump to any entity or run an editor action. */
export function CommandPalette({ scope, onNavigate, onSave, onDeploy }: CommandPaletteProps) {
  const manageImages = useCan('manageImages');
  const datasets = useCan('generateDatasets');
  const manageClass = useCan('manageClass');
  const manageUsers = useCan('manageUsers');
  const isStudent = useIsStudent();
  const accounts = useAppStore((s) => !!s.authRequired);
  const agentMode = useAgentStore((s) => s.status?.mode ?? null);
  const { open, topology, deployStatus, backendId, savedState, sidebarOpen, inspectorOpen, layoutMode, selection } = useAppShallow((s) => ({
    open: s.commandPaletteOpen, topology: s.topology, deployStatus: s.deployStatus, backendId: s.backendId, savedState: s.savedState,
    sidebarOpen: s.sidebarOpen, inspectorOpen: s.inspectorOpen, layoutMode: s.layoutMode, selection: s.selection,
  }));
  const relayout = lastLayout(topology, scope) ?? layoutMode;
  const navigate = useNavigate();
  const { requestAdd } = useAddEntity();
  const st = useAppStore.getState;
  /** What had the keyboard before, a terminal for one: it gets it back. */
  const from = useRef<HTMLElement | null>(null);

  const close = () => st().setCommandPaletteOpen(false);
  const run = (fn: () => void) => () => { close(); fn(); };
  const goTo = (target: Scope, selectId?: string) => run(() => { if (selectId) st().selectNodes([selectId]); onNavigate(target); });

  const places: Place[] = topology.sites.flatMap((site) => [
    { id: site.id, kind: 'site', name: site.name, also: site.location, icon: <Building2 className="!text-accent" />, note: <span className="text-2xs text-fg-subtle">site</span>, onSelect: goTo({ level: 'site', siteId: site.id }) } satisfies Place,
    ...site.subnets.flatMap((sn) => [
      { id: sn.id, kind: 'subnet', name: sn.name, also: `${sn.cidr} ${site.name}`, icon: <Network className="!text-info" />, note: <span className="font-mono text-2xs text-fg-subtle">{sn.cidr}</span>, onSelect: goTo({ level: 'subnet', siteId: site.id, subnetId: sn.id }) } satisfies Place,
      ...sn.containers.map((c): Place => ({
        id: c.id,
        kind: 'device',
        name: c.name,
        also: `${c.ip} ${c.type} ${sn.name}`,
        icon: <NodeGlyph type={c.type} size={14} color={colorFor(c.type)} />,
        note: <span className="font-mono text-2xs text-fg-subtle">{c.ip}</span>,
        onSelect: goTo({ level: 'subnet', siteId: site.id, subnetId: sn.id }, c.id),
      })),
    ]),
  ]);

  return (
    <RDialog.Root open={open} onOpenChange={(o) => st().setCommandPaletteOpen(o)}>
      <RDialog.Portal>
        <RDialog.Overlay className={cn('fixed inset-0 bg-black/40 animate-fade', LAYER.overlay)} />
        <RDialog.Content
          className={cn('fixed left-1/2 top-[12vh] w-[calc(100vw-32px)] max-w-xl -translate-x-1/2 overflow-hidden rounded-xl border border-border bg-elevated shadow-lg outline-none animate-pop', LAYER.palette)}
          onOpenAutoFocus={() => { from.current = document.activeElement as HTMLElement | null; }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            // Unless the chosen action has taken it, as a dialog does.
            if (document.activeElement === document.body) from.current?.focus();
          }}
        >
          <RDialog.Title className="sr-only">Command palette</RDialog.Title>
          <RDialog.Description className="sr-only">Search entities and actions</RDialog.Description>
          <Command loop>
            <CommandInput placeholder="Jump to a site, subnet, device… or run an action" />
            <CommandList className="max-h-[50vh]">
              <NamedPlaces places={places} />

              <CommandGroup heading="Actions">
                {agentMode ? (
                  <CommandItem onSelect={run(() => st().setAgentOpen(true))} shortcut={`${MOD}J`} keywords={['agent', 'assistant', 'ai', 'chat', 'help', 'tutor', 'claude']}>
                    <Sparkles /> {agentMode === 'tutor' ? 'Ask the tutor' : 'Ask the agent'}
                  </CommandItem>
                ) : null}
                <CommandItem onSelect={run(onSave)} shortcut={`${MOD}S`}><Save /> Save topology</CommandItem>
                {deployStatus === 'deployed' ? (
                  <CommandItem onSelect={run(requestDestroy)} keywords={['save', 'stop', 'suspend', 'log off']}><Square /> Destroy deployment…</CommandItem>
                ) : (
                  <CommandItem onSelect={run(onDeploy)} disabled={deployStatus === 'deploying'}><Play /> {savedState ? 'Resume saved lab state' : 'Deploy topology'}</CommandItem>
                )}
                {deployStatus === 'deployed' ? (
                  <CommandItem onSelect={run(() => st().setCheckpointsOpen(true))} keywords={['save', 'snapshot', 'restore', 'go back', 'rewind']}><History /> Checkpoints…</CommandItem>
                ) : null}
                {deployStatus !== 'deployed' && savedState ? (
                  <CommandItem onSelect={run(() => void deployFresh())} disabled={!backendId || deployStatus === 'deploying'} keywords={['fresh', 'reset', 'discard', 'saved']}><RotateCcw /> Deploy fresh (discard saved state)</CommandItem>
                ) : null}
                {LAYOUT_MODES.map((m) => (
                  <CommandItem key={m.value} value={`layout ${m.label}`} keywords={['arrange', 'auto layout', 'tidy']} onSelect={run(() => st().applyLayout(scope, m.value))} shortcut={m.value === relayout ? 'L' : undefined}>
                    <Sparkles /> {m.value === relayout ? 'Re-apply' : 'Apply'} {m.label} layout
                  </CommandItem>
                ))}
                {scope.level === 'root' ? <CommandItem onSelect={run(() => requestAdd({ kind: 'site' }, {}))}><Plus /> Add site…</CommandItem> : null}
                {scope.level !== 'subnet' ? <CommandItem onSelect={run(() => requestAdd({ kind: 'subnet' }, { siteId: targetSiteFor(scope, selection.nodeIds) }))}><Plus /> Add subnet…</CommandItem> : null}
                {scope.level !== 'root' ? <CommandItem onSelect={run(() => requestAdd({ kind: 'device', type: 'workstation' }, { subnetId: targetSubnetFor(scope, selection.nodeIds) }))}><Plus /> Add device…</CommandItem> : null}
                <CommandItem onSelect={run(exportTopologyJson)}><Download /> Export design (JSON)</CommandItem>
                <CommandItem onSelect={run(() => void exportLab('kathara'))} disabled={!backendId}><Download /> Export Kathara lab (zip)</CommandItem>
                <CommandItem onSelect={run(() => void exportLab('containerlab'))} disabled={!backendId}><Download /> Export ContainerLab topology (zip)</CommandItem>
                <CommandItem onSelect={run(() => st().setPurdueOpen(true))}><Layers3 /> Purdue model view</CommandItem>
                {manageImages ? <CommandItem onSelect={run(() => st().openImages())} keywords={['images', 'build', 'dockerfile', 'containers']}><Boxes /> Images</CommandItem> : null}
                <CommandItem onSelect={run(() => openTrafficPanel())} disabled={deployStatus !== 'deployed'} keywords={['iperf', 'traffic', 'load', 'throughput', 'performance']}><Activity /> New traffic run…</CommandItem>
                <CommandItem onSelect={run(() => openMonitorPanel())} disabled={deployStatus !== 'deployed'} keywords={['monitor', 'cpu', 'memory', 'resources', 'benchmark', 'stats']}><Gauge /> Start monitor…</CommandItem>
                <CommandItem onSelect={run(() => openScenarioPanel())} keywords={['scenario', 'steps', 'walkthrough', 'runbook', 'demo', 'phases', 'script']}><ListChecks /> Scenario runner…</CommandItem>
                <CommandItem onSelect={run(() => goToSection('Tutorials'))} keywords={['tutorial', 'lesson', 'guide', 'notebook', 'walkthrough', 'teach', 'class']}><BookOpen /> Tutorials…</CommandItem>
                <CommandItem onSelect={run(() => goToSection('Exercises'))} keywords={['exercise', 'goals', 'assess', 'practice', 'quiz', 'check', 'lesson', 'class']}><ClipboardCheck /> Exercises…</CommandItem>
                {datasets ? <CommandItem onSelect={run(() => goToSection('Datasets'))} keywords={['dataset', 'record', 'label', 'flows', 'features', 'ids', 'machine learning', 'pcap', 'nfstream']}><Database /> Datasets…</CommandItem> : null}
                <CommandItem onSelect={run(() => st().setRunsOpen(true))} disabled={!backendId} keywords={['capture', 'pcap', 'wireshark', 'traffic', 'runs', 'monitor']}><Radio /> Monitors, captures & traffic runs</CommandItem>
              </CommandGroup>

              <CommandSeparator />
              <CommandGroup heading="Go to">
                <CommandItem onSelect={goTo({ level: 'root' })} keywords={['network', 'overview', 'root']}><Network /> Network overview</CommandItem>
                <OtherPlaces places={places} />
              </CommandGroup>

              <CommandSeparator />
              <CommandGroup heading="View">
                <CommandItem onSelect={run(() => st().setSidebarOpen(!sidebarOpen))} shortcut={`${MOD}B`}><PanelLeft /> {sidebarOpen ? 'Hide' : 'Show'} sidebar</CommandItem>
                <CommandItem onSelect={run(() => st().setInspectorOpen(!inspectorOpen))} shortcut={`${MOD}I`}><PanelRight /> {inspectorOpen ? 'Hide' : 'Show'} inspector</CommandItem>
                {THEMES.map((t) => (
                  <CommandItem key={t.id} onSelect={run(() => st().setTheme(t.id))}><ThemeSwatch id={t.id} /> {t.label} theme</CommandItem>
                ))}
                <CommandItem onSelect={run(() => st().setTheme('system'))}><Monitor /> System theme</CommandItem>
                {ICON_STYLES.map((s) => (
                  <CommandItem key={s.id} onSelect={run(() => st().setIconStyle(s.id))}>
                    {glyphFor(s.id, 'router')({ color: 'currentColor', size: 14 })} {s.label} icons
                  </CommandItem>
                ))}
              </CommandGroup>

              <CommandSeparator />
              <CommandGroup heading="Topologies">
                <CommandItem onSelect={run(() => void navigate('/'))}><Library /> Open library</CommandItem>
                {!isStudent ? <CommandItem value="library running labs" onSelect={run(() => void navigate('/?s=running'))}><Activity /> Running labs</CommandItem> : null}
                {accounts ? <CommandItem value="library lessons" onSelect={run(() => void navigate(isStudent ? '/' : '/?s=lessons'))}><GraduationCap /> Lessons</CommandItem> : null}
                {accounts && manageClass ? <CommandItem value="library students class" onSelect={run(() => void navigate('/?s=students'))}><Users /> Students</CommandItem> : null}
                {accounts && manageUsers ? <CommandItem value="library staff admins instructors accounts" onSelect={run(() => void navigate('/?s=staff'))}><ShieldCheck /> Staff</CommandItem> : null}
                <CommandItem value="library presets templates" onSelect={run(() => void navigate('/?s=presets'))}><LayoutTemplate /> Presets</CommandItem>
                <CommandItem onSelect={run(() => { createNewTopology(); void navigate('/t/draft'); })}><Plus /> New topology</CommandItem>
              </CommandGroup>
            </CommandList>
          </Command>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
