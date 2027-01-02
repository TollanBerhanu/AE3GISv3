import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow, ReactFlowProvider, Background, BackgroundVariant, MiniMap, Controls,
  applyNodeChanges, applyEdgeChanges, useReactFlow, useNodesInitialized, useStoreApi,
  SelectionMode, ConnectionMode,
  type NodeChange, type EdgeChange, type Connection, type OnConnectEnd, type OnNodeDrag, type NodeMouseHandler, type EdgeMouseHandler,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { Plus } from 'lucide-react';
import type { Position } from '@/types/topology';
import { areLinked, locate, locateConnection, type Scope } from '@/lib/topology';
import { choiceOf, CONDITION_CHOICES } from '@/lib/linkConditions';
import { applySelectChanges } from './interactions/selection';
import { useAppStore, undo, redo } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { colorFor } from '@/catalog/catalog';
import { useResolvedTheme } from '@/app/theme';
import { Button, EmptyState, toast } from '@/ui';
import { openCaptureTab, stopCapture } from '@/features/capture/actions';
import { openTrafficPanel } from '@/features/traffic/actions';
import { openMonitorPanel } from '@/features/monitor/actions';
import { activityIndex, liveIndex, project, expandableIds, toStoredPosition, type CanvasEdge, type CanvasNode, type GroupNodeData } from './projection';
import { nodeColors } from '@/features/tutorials/colors';
import { complete as completeRecipe, groupMarks } from '@/features/datasets/model';
import { useDeployedInterfaces } from '@/features/deployment/useDeployedInterfaces';
import { groupColor } from '@/features/datasets/groups';
import { addToGroup } from '@/features/datasets/actions';
import { nodeTypes } from './nodes';
import { edgeTypes, ConnectionLine } from './edges';
import { routed } from './edges/routing';
import { useLabelScale } from './useZoomLevel';
import { CanvasActionsContext, type CanvasActions } from './CanvasContext';
import { CanvasToolbar } from './CanvasToolbar';
import { CanvasContextMenu, type ContextTarget } from './CanvasContextMenu';
import { useCanvasHotkeys } from './interactions/useCanvasHotkeys';
import { readDragPayload, type PaletteItem } from './interactions/dnd';
import { GRID, NODE_SIZE } from './constants';
import { lastLayout, type LayoutMode } from './layout';
import { useAddEntity } from '@/features/topology/AddEntityContext';

export interface TopologyCanvasProps {
  scope: Scope;
  onNavigate: (scope: Scope) => void;
  onSave?: () => void;
  readOnly?: boolean;
}

export function TopologyCanvas(props: TopologyCanvasProps) {
  return (
    <ReactFlowProvider>
      <CanvasInner {...props} />
    </ReactFlowProvider>
  );
}

const scopeKeyOf = (s: Scope) => (s.level === 'root' ? 'root' : s.level === 'site' ? `site:${s.siteId}` : `subnet:${s.siteId}:${s.subnetId}`);

function CanvasInner({ scope, onNavigate, onSave, readOnly = false }: TopologyCanvasProps) {
  const rf = useReactFlow<CanvasNode, CanvasEdge>();
  const theme = useResolvedTheme();
  const topology = useAppStore((s) => s.topology);
  const expanded = useAppStore((s) => s.expanded);
  const containerStatus = useAppStore((s) => s.containerStatus);
  const selection = useAppStore((s) => s.selection);
  const { tool, snapToGrid, showMinimap, deployStatus } = useAppShallow((s) => ({
    tool: s.tool, snapToGrid: s.snapToGrid, showMinimap: s.showMinimap, deployStatus: s.deployStatus,
  }));

  // Captures/traffic in progress. /runtime returns a new array every poll, so
  // re-index only when what the canvas shows changes.
  const activityList = useAppStore((s) => s.activity);
  const activityKey = activityList.map((a) => `${a.kind}:${a.job_id}:${(a.node_ids ?? []).join(',')}:${(a.connection_ids ?? []).join(',')}`).join('|');
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const activity = useMemo(() => activityIndex(activityList), [activityKey]);

  // The live lab view, while the Tutorials, Datasets or Exercises panel is open:
  // links carrying traffic, and nodes with something running in the open tutorial's colours.
  const { tutorialsOpen, datasetsOpen, exercisesOpen, activeTutorialId, activeRecipeId, activeGroupId, previewGroupId, groupFocus, linkTraffic, nodeProcesses, busyTerminals } = useAppShallow((s) => ({
    tutorialsOpen: s.tutorialsOpen,
    datasetsOpen: s.datasetsOpen,
    exercisesOpen: s.exercisesOpen,
    activeTutorialId: s.activeTutorialId,
    activeRecipeId: s.activeRecipeId,
    activeGroupId: s.activeGroupId,
    previewGroupId: s.previewGroupId,
    groupFocus: s.groupFocus,
    linkTraffic: s.linkTraffic,
    nodeProcesses: s.nodeProcesses,
    busyTerminals: s.busyTerminals,
  }));
  const activeTutorial = useMemo(() => topology.tutorials?.find((t) => t.id === activeTutorialId), [topology.tutorials, activeTutorialId]);
  const live = useMemo(
    () => ((tutorialsOpen || datasetsOpen || exercisesOpen) && deployStatus === 'deployed'
      ? liveIndex({ linkTraffic, nodeProcesses, busyTerminals, colors: tutorialsOpen ? nodeColors(activeTutorial) : undefined })
      : undefined),
    [tutorialsOpen, datasetsOpen, exercisesOpen, deployStatus, linkTraffic, nodeProcesses, busyTerminals, activeTutorial],
  );
  // The open dataset recipe's groups, for "Add to capture group".
  const datasetGroups = useMemo(() => {
    if (!datasetsOpen || !activeRecipeId || readOnly) return undefined;
    const stored = topology.datasets?.find((r) => r.id === activeRecipeId);
    if (!stored) return undefined;
    const r = completeRecipe(stored);
    return r.groups.map((g) => ({ id: g.id, name: g.name, color: groupColor(r.groups, g.id) }));
  }, [datasetsOpen, activeRecipeId, topology.datasets, readOnly]);
  // The dataset group being edited (else the one the pointer rests on in the
  // list): its members wear its colour, its capture links too, the rest fades.
  const deployedInterfaces = useDeployedInterfaces();
  const shownGroupId = activeGroupId ?? previewGroupId;
  const groupMarked = useMemo(
    () => (datasetsOpen && activeRecipeId && shownGroupId ? groupMarks(topology, activeRecipeId, shownGroupId, deployedInterfaces) : undefined),
    [datasetsOpen, activeRecipeId, shownGroupId, topology, deployedInterfaces],
  );
  const marks = groupMarked?.nodes;
  const markLinks = groupMarked?.links;

  // ── Projection → local React Flow state (local keeps in-flight drags) ──
  const projection = useMemo(
    () => project({ topology, scope, expanded, containerStatus, selection, activity, live, marks, markLinks }),
    [topology, scope, expanded, containerStatus, selection, activity, live, marks, markLinks],
  );
  const [nodes, setNodes] = useState<CanvasNode[]>(projection.nodes);
  const [edges, setEdges] = useState<CanvasEdge[]>(projection.edges);
  const [seen, setSeen] = useState(projection);
  if (seen !== projection) {
    setSeen(projection);
    setNodes((prev) => {
      const prevById = new Map(prev.map((n) => [n.id, n]));
      return projection.nodes.map((n) => {
        const p = prevById.get(n.id);
        if (!p) return n;
        return { ...n, position: p.dragging ? p.position : n.position, dragging: p.dragging, measured: p.measured } as CanvasNode;
      });
    });
    setEdges(projection.edges);
  }

  // No link lies on top of another, also while a card is dragged.
  const labelScale = useLabelScale();
  const drawnEdges = useMemo(() => routed(nodes, edges, labelScale), [nodes, edges, labelScale]);

  // Selection has one writer: select changes go to the store, and the
  // projection sets `selected` from it (see interactions/selection.ts). Every
  // other change (dimensions, positions while dragging) stays local.
  //
  // React Flow also reads `selected` from its own lookups within the same
  // gesture: a marquee first deselects everything, then selects what's inside
  // by comparing with those flags. They only catch up with the store on the
  // next render, so a node that was already selected would stay deselected.
  // Mirror each change into them right away, as React Flow does for nodes
  // itself ("the onNodesChange callback comes too late here").
  //
  // A select change is a gesture on this canvas, so the result keeps only what
  // the canvas draws: a click on a device selects that device alone, not also
  // the subnet that was selected before drilling into it.
  const flowStore = useStoreApi<CanvasNode, CanvasEdge>();
  const onNodesChange = useCallback((changes: NodeChange<CanvasNode>[]) => {
    const select = changes.filter((c) => c.type === 'select');
    if (select.length) {
      const { nodeLookup, edgeLookup } = flowStore.getState();
      for (const c of select) {
        const n = nodeLookup.get(c.id);
        if (n) n.selected = c.selected;
      }
      const st = useAppStore.getState();
      st.setSelection(applySelectChanges(st.selection, 'nodeIds', select, { nodes: nodeLookup, edges: edgeLookup }));
    }
    const rest = changes.filter((c) => c.type !== 'remove' && c.type !== 'select');
    if (rest.length) setNodes((nds) => applyNodeChanges(rest, nds));
  }, [flowStore]);
  const onEdgesChange = useCallback((changes: EdgeChange<CanvasEdge>[]) => {
    const select = changes.filter((c) => c.type === 'select');
    if (select.length) {
      const { nodeLookup, edgeLookup } = flowStore.getState();
      for (const c of select) {
        const e = edgeLookup.get(c.id);
        if (e) e.selected = c.selected;
      }
      const st = useAppStore.getState();
      st.setSelection(applySelectChanges(st.selection, 'edgeIds', select, { nodes: nodeLookup, edges: edgeLookup }));
    }
    const rest = changes.filter((c) => c.type !== 'remove' && c.type !== 'select');
    if (rest.length) setEdges((eds) => applyEdgeChanges(rest, eds));
  }, [flowStore]);

  // ── Fit when the scope changes (after the new nodes are measured) ──
  const scopeKey = scopeKeyOf(scope);
  const nodesInitialized = useNodesInitialized();
  const [fitKey, setFitKey] = useState(0);
  const [lastScope, setLastScope] = useState(scopeKey);
  if (lastScope !== scopeKey) {
    setLastScope(scopeKey);
    setFitKey((k) => k + 1);
  }
  const fittedKey = useRef(-1);
  useEffect(() => {
    if (nodesInitialized && fittedKey.current !== fitKey) {
      fittedKey.current = fitKey;
      void rf.fitView({ padding: 0.2, maxZoom: 1.25, duration: 0 });
    }
  }, [fitKey, nodesInitialized, rf]);

  // ── "Show on canvas": fit the view to the open group's members (or the
  // collapsed cards that hold them) ──
  const fittedGroup = useRef(groupFocus);
  useEffect(() => {
    if (fittedGroup.current === groupFocus) return;
    fittedGroup.current = groupFocus;
    const ids = projection.nodes.filter((n) => (n.data.kind === 'device' && n.data.mark) || ((n.data.kind === 'subnet' || n.data.kind === 'site') && n.data.marked)).map((n) => ({ id: n.id }));
    if (ids.length) void rf.fitView({ nodes: ids, padding: 0.3, maxZoom: 1.25, duration: 300 });
  }, [groupFocus, projection, rf]);

  // ── Mutations ──
  const removeItems = useCallback((ids: string[], edgeIds: string[]) => {
    if (readOnly) return;
    // Guests (leg-attached devices shown in another subnet's view) live elsewhere:
    // deleting one here would remove a device from a subnet that isn't on screen.
    const guests = new Set(rf.getNodes().filter((n) => n.type === 'device' && n.data.guest).map((n) => n.id));
    const nodeIds = ids.filter((id) => !guests.has(id));
    if (nodeIds.length < ids.length) toast("A device joining through a leg is deleted in its own subnet", { description: 'Or remove its leg in the inspector.' });
    const count = nodeIds.length + edgeIds.length;
    if (!count) return;
    const st = useAppStore.getState();
    st.deleteItems(nodeIds, edgeIds);
    st.clearSelection();
    toast(`Deleted ${count} item${count === 1 ? '' : 's'}`, { action: { label: 'Undo', onClick: () => undo() } });
  }, [readOnly, rf]);

  const drillInto = useCallback((id: string) => {
    const hit = locate(useAppStore.getState().topology, id);
    if (hit?.kind === 'site') onNavigate({ level: 'site', siteId: id });
    else if (hit?.kind === 'subnet') onNavigate({ level: 'subnet', siteId: hit.site.id, subnetId: id });
  }, [onNavigate]);

  /** Expand/collapse in place; when expanding, nudge siblings so the grown group does not cover them. */
  const toggleExpand = useCallback((id: string) => {
    const st = useAppStore.getState();
    const wasExpanded = !!st.expanded[id];
    st.toggleExpanded(id);
    if (wasExpanded || readOnly) return;
    const before = rf.getNodes().find((n) => n.id === id);
    const after = project({ topology: st.topology, scope, expanded: { ...st.expanded, [id]: true } }).nodes.find((n) => n.id === id);
    if (!before || !after) return;
    const oldW = before.width ?? 0, oldH = before.height ?? 0;
    const newW = after.width ?? 0, newH = after.height ?? 0;
    const dx = newW - oldW, dy = newH - oldH;
    if (dx <= 0 && dy <= 0) return;
    const gx = before.position.x, gy = before.position.y;
    const moves: { id: string; position: Position }[] = [];
    for (const n of rf.getNodes()) {
      if (n.id === id || n.parentId !== before.parentId) continue;
      const w = n.width ?? 0, h = n.height ?? 0;
      const overlapsX = n.position.x < gx + newW && n.position.x + w > gx;
      const overlapsY = n.position.y < gy + newH && n.position.y + h > gy;
      let nx = n.position.x, ny = n.position.y;
      if (dy > 0 && n.position.y >= gy + oldH - 1 && overlapsX) ny += dy;
      else if (dx > 0 && n.position.x >= gx + oldW - 1 && overlapsY) nx += dx;
      if (nx !== n.position.x || ny !== n.position.y) moves.push({ id: n.id, position: toStoredPosition({ position: { x: nx, y: ny }, parentId: n.parentId }, rf.getNodes()) });
    }
    if (moves.length) st.moveNodes(moves);
  }, [rf, scope, readOnly]);

  const actions = useMemo<CanvasActions>(() => ({
    drillInto,
    openTerminal: (c) => useAppStore.getState().openTerminal(c),
    toggleExpand,
    duplicate: (ids) => {
      if (readOnly) return;
      const st = useAppStore.getState();
      const created = st.duplicateNodes(ids);
      if (created.length) st.selectNodes(created);
    },
    remove: (ids) => removeItems(ids, []),
    inspect: (id) => {
      const st = useAppStore.getState();
      st.selectNodes([id]);
      st.setInspectorOpen(true);
    },
    canOpenTerminal: deployStatus === 'deployed',
    readOnly,
  }), [drillInto, removeItems, deployStatus, readOnly, toggleExpand]);

  /** Lay out the scope's top-level nodes using their rendered sizes (expanded
   *  groups included). Without a mode: the scope's last layout, else the last one used anywhere. */
  const autoLayout = useCallback((expandedOverride?: Record<string, true>, mode?: LayoutMode) => {
    if (readOnly) return;
    const st = useAppStore.getState();
    const expanded = expandedOverride ?? st.expanded;
    const top = project({ topology: st.topology, scope, expanded }).nodes.filter((n) => !n.parentId);
    const sizes = new Map(top.map((n) => [n.id, { width: n.width ?? 0, height: n.height ?? 0 }]));
    // Asked for, it arranges what is inside the expanded groups too; expanding
    // everything only makes room and leaves that as it was.
    st.applyLayout(scope, mode ?? lastLayout(st.topology, scope) ?? st.layoutMode, sizes, expanded, !expandedOverride);
    window.setTimeout(() => void rf.fitView({ padding: 0.2, maxZoom: 1.25, duration: 200 }), 30);
  }, [scope, rf, readOnly]);

  // ── Adding entities (toolbar, context menu, drop) ──
  const { requestAdd, requestBulkDevices, requestBulkConnections } = useAddEntity();

  /** Resolve where an "add" lands: inside an expanded group under `at`, or at the scope's own level. */
  const resolveTarget = useCallback((at?: Position) => {
    let siteId = scope.level !== 'root' ? scope.siteId : undefined;
    let subnetId = scope.level === 'subnet' ? scope.subnetId : undefined;
    let stored = at;
    if (at) {
      const groups = rf.getNodes().filter((n): n is Extract<CanvasNode, { type: 'group' }> => n.type === 'group');
      // deepest first: subnet groups beat site groups
      const hits = groups
        .map((g) => ({ g, abs: rf.getInternalNode(g.id)?.internals.positionAbsolute }))
        .filter(({ g, abs }) => abs && at.x >= abs.x && at.y >= abs.y && at.x <= abs.x + g.data.width && at.y <= abs.y + g.data.height)
        .sort((a) => (a.g.data.entity === 'subnet' ? -1 : 1));
      const hit = hits[0];
      if (hit && hit.abs) {
        const data = hit.g.data as GroupNodeData;
        stored = { x: at.x - hit.abs.x + data.origin.x, y: at.y - hit.abs.y + data.origin.y };
        if (data.entity === 'subnet') { subnetId = hit.g.id; siteId = data.siteId; }
        else { siteId = hit.g.id; subnetId = undefined; }
      }
    }
    return { siteId, subnetId, at: stored };
  }, [scope, rf]);

  const centerOn = (at: Position | undefined, size: { width: number; height: number }): Position | undefined =>
    at ? { x: Math.round((at.x - size.width / 2) / GRID) * GRID, y: Math.round((at.y - size.height / 2) / GRID) * GRID } : undefined;

  const handleAdd = useCallback((item: PaletteItem, at?: Position, immediate = false) => {
    if (readOnly) return;
    const target = resolveTarget(at);
    const size = item.kind === 'site' ? NODE_SIZE.site : item.kind === 'subnet' ? NODE_SIZE.subnet : NODE_SIZE.device;
    // A click-to-add at the scope level: sites need no container; subnets/devices use the scope's own site/subnet.
    requestAdd(item, { siteId: item.kind === 'site' ? undefined : target.siteId, subnetId: item.kind === 'device' ? target.subnetId : undefined, at: centerOn(target.at, size) }, { immediate });
  }, [readOnly, resolveTarget, requestAdd]);

  // ── Hotkeys ──
  useCanvasHotkeys(useMemo(() => ({
    deleteSelection: () => { const s = useAppStore.getState().selection; removeItems(s.nodeIds, s.edgeIds); },
    duplicateSelection: () => actions.duplicate(useAppStore.getState().selection.nodeIds),
    selectAll: () => useAppStore.getState().selectNodes(rf.getNodes().map((n) => n.id)),
    clearSelection: () => useAppStore.getState().clearSelection(),
    undo: () => { if (!readOnly) undo(); },
    redo: () => { if (!readOnly) redo(); },
    save: onSave,
    autoLayout: () => autoLayout(),
    toggleExpandSelection: () => {
      const st = useAppStore.getState();
      const ok = new Set(expandableIds(st.topology, scope));
      for (const id of st.selection.nodeIds) if (ok.has(id)) toggleExpand(id);
    },
    openSelection: () => {
      const ids = useAppStore.getState().selection.nodeIds;
      if (ids.length === 1) drillInto(ids[0]);
    },
    commandPalette: () => useAppStore.getState().setCommandPaletteOpen(true),
    toggleSidebar: () => { const st = useAppStore.getState(); st.setSidebarOpen(!st.sidebarOpen); },
    toggleInspector: () => { const st = useAppStore.getState(); st.setInspectorOpen(!st.inspectorOpen); },
  }), [removeItems, actions, rf, readOnly, onSave, autoLayout, scope, drillInto, toggleExpand]));

  // ── React Flow event handlers ──
  const link = useCallback((from: string, to: string) => {
    if (readOnly || from === to) return;
    const st = useAppStore.getState();
    if (areLinked(st.topology, from, to)) { toast.info('These are already linked'); return; }
    if (!st.addConnection({ from, to })) toast.error("These can't be linked directly", { description: 'Hosts link within their subnet; routers link subnets and sites.' });
  }, [readOnly]);
  const onConnect = useCallback((c: Connection) => link(c.source, c.target), [link]);
  // Released on a card, away from its handles, counts as well.
  const onConnectEnd = useCallback<OnConnectEnd>((e, state) => {
    if (state.toHandle || !state.fromNode) return;
    const at = 'changedTouches' in e ? e.changedTouches[0] : e;
    const target = document.elementFromPoint(at.clientX, at.clientY)?.closest<HTMLElement>('.react-flow__node')?.dataset.id;
    if (target) link(state.fromNode.id, target);
  }, [link]);

  const onNodeDragStop = useCallback<OnNodeDrag<CanvasNode>>((_e, _node, dragged) => {
    const all = rf.getNodes();
    useAppStore.getState().moveNodes(dragged.map((n) => ({ id: n.id, position: toStoredPosition(n, all) })));
  }, [rf]);

  const onNodeDoubleClick = useCallback<NodeMouseHandler<CanvasNode>>((_e, node) => {
    if (node.type === 'device') {
      if (deployStatus === 'deployed') useAppStore.getState().openTerminal(node.data.container);
      else actions.inspect(node.id);
    } else {
      drillInto(node.id);
    }
  }, [deployStatus, actions, drillInto]);

  // React Flow deselects only what it draws; a click on empty canvas also
  // clears what is selected elsewhere (e.g. the subnet this view opened).
  const onPaneClick = useCallback(() => useAppStore.getState().clearSelection(), []);

  const [ctxTarget, setCtxTarget] = useState<ContextTarget | null>(null);
  const onPaneContextMenu = useCallback((e: MouseEvent | React.MouseEvent) => {
    setCtxTarget({ kind: 'pane', flowPosition: rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }) });
  }, [rf]);
  const onNodeContextMenu = useCallback<NodeMouseHandler<CanvasNode>>((_e, node) => {
    const sel = useAppStore.getState().selection.nodeIds;
    if (sel.length > 1 && sel.includes(node.id)) setCtxTarget({ kind: 'selection', nodeIds: sel });
    else setCtxTarget({ kind: 'node', node });
  }, []);
  const onEdgeContextMenu = useCallback<EdgeMouseHandler<CanvasEdge>>((_e, edge) => setCtxTarget({ kind: 'edge', id: edge.id }), []);
  const onSelectionContextMenu = useCallback((_e: React.MouseEvent, sel: CanvasNode[]) => setCtxTarget({ kind: 'selection', nodeIds: sel.map((n) => n.id) }), []);

  const onDragOver = useCallback((e: React.DragEvent) => {
    if (readOnly) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  }, [readOnly]);
  const onDrop = useCallback((e: React.DragEvent) => {
    const item = readDragPayload(e);
    if (!item) return;
    e.preventDefault();
    handleAdd(item, rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }), true);
  }, [handleAdd, rf]);

  const zoomFrame = useRef<number | null>(null);
  const onViewportChange = useCallback((vp: { zoom: number }) => {
    if (zoomFrame.current !== null) return;
    zoomFrame.current = requestAnimationFrame(() => {
      zoomFrame.current = null;
      useAppStore.getState().setZoom(vp.zoom);
    });
  }, []);

  // ── Derived bits for chrome ──
  const expandable = useMemo(() => expandableIds(topology, scope), [topology, scope]);
  const expandedCount = expandable.filter((id) => expanded[id]).length;
  const emptyLabel = scope.level === 'root' ? 'site' : scope.level === 'site' ? 'subnet' : 'device';

  return (
    <CanvasActionsContext.Provider value={actions}>
      <CanvasContextMenu
        scope={scope}
        target={ctxTarget}
        readOnly={readOnly}
        isExpanded={(id) => !!expanded[id]}
        canOpenTerminal={deployStatus === 'deployed'}
        canCapture={deployStatus === 'deployed'}
        captureOf={(kind, id) => (kind === 'edge' ? activity.captureConnections.get(id) : activity.captureNodes.get(id))}
        conditionsOf={(id) => { const hit = locateConnection(topology, id); return hit ? choiceOf(hit.connection.conditions) : undefined; }}
        onConditions={(id, choice) => {
          const st = useAppStore.getState();
          if (choice === 'custom') st.openLinkConditions(id);
          else st.updateConnection(id, { conditions: CONDITION_CHOICES.find((c) => c.id === choice)?.conditions });
        }}
        onCaptureLink={(connectionId) => useAppStore.getState().openCaptureDialog({ kind: 'link', connectionId })}
        onCaptureNode={(nodeId) => useAppStore.getState().openCaptureDialog({ kind: 'interface', nodeId })}
        onOpenCapture={(jobId) => openCaptureTab(jobId)}
        onStopCapture={(jobId) => void stopCapture(jobId)}
        onTraffic={(nodeId) => openTrafficPanel({ client: nodeId })}
        onMonitor={(nodeId) => openMonitorPanel({ nodes: [nodeId] })}
        onAdd={(item, at) => handleAdd(item, at)}
        onDrill={drillInto}
        onToggleExpand={actions.toggleExpand}
        onTerminal={(id) => { const hit = locate(topology, id); if (hit?.kind === 'container') actions.openTerminal(hit.container); }}
        onDuplicate={actions.duplicate}
        onDelete={removeItems}
        onSelectAll={() => useAppStore.getState().selectNodes(rf.getNodes().map((n) => n.id))}
        onAutoLayout={() => autoLayout()}
        onBulkDevices={scope.level === 'subnet' ? () => requestBulkDevices(scope.subnetId) : undefined}
        onBulkConnections={() => requestBulkConnections(scope)}
        datasetGroups={datasetGroups}
        onAddToGroup={activeRecipeId ? (groupId, nodeIds) => {
          const sel = useAppStore.getState().selection;
          addToGroup(activeRecipeId, groupId, { nodeIds, edgeIds: nodeIds.length > 1 ? sel.edgeIds : [] });
        } : undefined}
      >
        <div className="relative h-full w-full" data-testid="topology-canvas">
          <ReactFlow<CanvasNode, CanvasEdge>
            nodes={nodes}
            edges={drawnEdges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            colorMode={theme.scheme}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onConnectEnd={onConnectEnd}
            onNodeDragStop={onNodeDragStop}
            onNodeDoubleClick={onNodeDoubleClick}
            onPaneClick={onPaneClick}
            onPaneContextMenu={onPaneContextMenu}
            onNodeContextMenu={onNodeContextMenu}
            onEdgeContextMenu={onEdgeContextMenu}
            onSelectionContextMenu={onSelectionContextMenu}
            onDragOver={onDragOver}
            onDrop={onDrop}
            onViewportChange={onViewportChange}
            connectionMode={ConnectionMode.Loose}
            connectionLineComponent={ConnectionLine}
            connectionRadius={28}
            isValidConnection={(c) => c.source !== c.target}
            nodesDraggable={!readOnly}
            nodesConnectable={!readOnly}
            selectionOnDrag={tool === 'select'}
            selectionMode={SelectionMode.Partial}
            // The wheel zooms (toward the pointer); pan by dragging with the
            // middle button, or the left one with the Pan tool.
            panOnDrag={tool === 'select' ? [1] : true}
            zoomOnScroll
            zoomOnDoubleClick={false}
            snapToGrid={snapToGrid}
            snapGrid={[GRID, GRID]}
            deleteKeyCode={null}
            multiSelectionKeyCode={['Meta', 'Control', 'Shift']}
            minZoom={0.15}
            maxZoom={2.5}
            proOptions={{ hideAttribution: true }}
            className={tool === 'pan' ? 'cursor-grab' : undefined}
          >
            <Background variant={BackgroundVariant.Dots} gap={GRID * 2} size={1.2} />
            <Controls position="bottom-left" showInteractive={false} className="!m-3" />
            {showMinimap ? (
              <MiniMap
                position="bottom-right"
                className="!m-3"
                pannable
                zoomable
                nodeStrokeWidth={0}
                nodeBorderRadius={4}
                nodeColor={(n) => (n.type === 'device' ? colorFor((n as CanvasNode & { type: 'device' }).data.container.type) : n.type === 'site' ? 'var(--accent)' : n.type === 'group' ? 'transparent' : 'var(--info)')}
              />
            ) : null}
            <CanvasToolbar
              scope={scope}
              readOnly={readOnly}
              onAdd={(item) => handleAdd(item)}
              onBulkDevices={scope.level === 'subnet' ? () => requestBulkDevices(scope.subnetId) : undefined}
              onBulkConnections={() => requestBulkConnections(scope)}
              onApplyLayout={(mode) => autoLayout(undefined, mode)}
              expandableCount={expandable.length}
              expandedCount={expandedCount}
              onExpandAll={() => {
                const st = useAppStore.getState();
                st.setExpanded(expandable, true);
                const next: Record<string, true> = { ...st.expanded };
                for (const id of expandable) next[id] = true;
                autoLayout(next);
              }}
              onCollapseAll={() => useAppStore.getState().setExpanded(expandable, false)}
            />
          </ReactFlow>

          {projection.nodes.length === 0 ? (
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
              <EmptyState
                className="pointer-events-auto rounded-xl border border-dashed border-border-strong bg-surface/80 backdrop-blur-sm"
                title={`No ${emptyLabel}s yet`}
                description={
                  scope.level === 'root'
                    ? 'Sites group subnets by location. Add one to begin, or drag from the palette.'
                    : scope.level === 'site'
                      ? 'Each subnet gets a gateway router and a switch automatically.'
                      : 'Add devices here and link them to the switch.'
                }
                action={
                  !readOnly ? (
                    <Button variant="primary" size="sm" onClick={() => handleAdd({ kind: scope.level === 'root' ? 'site' : scope.level === 'site' ? 'subnet' : 'device', ...(scope.level === 'subnet' ? { type: 'workstation' } : {}) } as PaletteItem)}>
                      <Plus /> Add {emptyLabel}
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : null}
        </div>
      </CanvasContextMenu>

    </CanvasActionsContext.Provider>
  );
}
