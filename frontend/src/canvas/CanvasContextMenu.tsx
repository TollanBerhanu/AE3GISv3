import { useRef } from 'react';
import { Activity, ArrowDownRight, Boxes, Cable, Copy, Gauge, ListPlus, Maximize2, Minimize2, MousePointerSquareDashed, Plus, Radio, SlidersHorizontal, Sparkles, Square, Terminal, Trash2, Maximize } from 'lucide-react';
import { useReactFlow } from '@xyflow/react';
import type { Position } from '@/types/topology';
import type { Scope } from '@/lib/topology';
import { CONDITION_CHOICES, type ConditionChoice } from '@/lib/linkConditions';
import { colorFor } from '@/catalog/catalog';
import { useCatalogTree } from '@/catalog/useCatalogTree';
import { NodeGlyph } from '@/catalog/icons';
import {
  ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuLabel, ContextMenuRadioGroup, ContextMenuRadioItem, ContextMenuSeparator, ContextMenuSub,
  ContextMenuSubContent, ContextMenuSubTrigger, ContextMenuTrigger,
} from '@/ui';
import type { PaletteItem } from './interactions/dnd';
import type { CanvasNode } from './projection';
import { FIT } from './constants';

export type ContextTarget =
  | { kind: 'pane'; flowPosition: Position }
  | { kind: 'node'; node: CanvasNode }
  | { kind: 'edge'; id: string }
  | { kind: 'selection'; nodeIds: string[] };

export interface CanvasContextMenuProps {
  scope: Scope;
  target: ContextTarget | null;
  readOnly?: boolean;
  isExpanded: (id: string) => boolean;
  canOpenTerminal: boolean;
  /** Captures and traffic need a deployed lab. */
  canCapture: boolean;
  /** The capture running on this connection / node, if any (job id). */
  captureOf: (kind: 'edge' | 'node', id: string) => string | undefined;
  children: React.ReactNode;
  onAdd: (item: PaletteItem, at?: Position) => void;
  onDrill: (id: string) => void;
  onToggleExpand: (id: string) => void;
  onTerminal: (nodeId: string) => void;
  /** What a link's conditions are set to (undefined: it can't have any, e.g. an interface leg). */
  conditionsOf: (connectionId: string) => ConditionChoice | undefined;
  onConditions: (connectionId: string, choice: ConditionChoice) => void;
  onCaptureLink: (connectionId: string) => void;
  onCaptureNode: (nodeId: string) => void;
  onOpenCapture: (jobId: string) => void;
  onStopCapture: (jobId: string) => void;
  onTraffic: (nodeId: string) => void;
  onMonitor: (nodeId: string) => void;
  onDuplicate: (ids: string[]) => void;
  onDelete: (nodeIds: string[], edgeIds: string[]) => void;
  onSelectAll: () => void;
  onAutoLayout: () => void;
  onBulkDevices?: () => void;
  onBulkConnections?: () => void;
  /** The open dataset recipe's capture groups (while the Datasets panel shows one). */
  datasetGroups?: { id: string; name: string; color: string }[];
  /** Add these canvas items to a group (null: a new one). */
  onAddToGroup?: (groupId: string | null, nodeIds: string[]) => void;
}

export function CanvasContextMenu({
  scope, target, readOnly, isExpanded, canOpenTerminal, canCapture, captureOf, children,
  onAdd, onDrill, onToggleExpand, onTerminal, conditionsOf, onConditions, onCaptureLink, onCaptureNode, onOpenCapture, onStopCapture, onTraffic, onMonitor,
  onDuplicate, onDelete, onSelectAll, onAutoLayout, onBulkDevices, onBulkConnections, datasetGroups, onAddToGroup,
}: CanvasContextMenuProps) {
  const { fitView } = useReactFlow();
  const tree = useCatalogTree();
  // "Custom…" moves the focus to the inspector, so it waits until the menu has closed
  // (which would otherwise take the focus back).
  const customFor = useRef<string | null>(null);

  /** "Add to group ▸": the open dataset recipe's groups, and a new one. */
  const groupItems = (ids: string[]) =>
    datasetGroups && onAddToGroup ? (
      <ContextMenuSub>
        <ContextMenuSubTrigger><Boxes /> Add to capture group</ContextMenuSubTrigger>
        <ContextMenuSubContent className="min-w-48">
          {datasetGroups.map((g) => (
            <ContextMenuItem key={g.id} onSelect={() => onAddToGroup(g.id, ids)}>
              <span className="size-2 rounded-full" style={{ background: g.color }} aria-hidden /> {g.name}
            </ContextMenuItem>
          ))}
          {datasetGroups.length ? <ContextMenuSeparator /> : null}
          <ContextMenuItem onSelect={() => onAddToGroup(null, ids)}><Plus /> New group</ContextMenuItem>
        </ContextMenuSubContent>
      </ContextMenuSub>
    ) : null;

  const addItems = (at?: Position) => {
    const items: React.ReactNode[] = [];
    if (scope.level === 'root') items.push(<ContextMenuItem key="site" onSelect={() => onAdd({ kind: 'site' }, at)}><Plus /> Add site…</ContextMenuItem>);
    if (scope.level === 'site') items.push(<ContextMenuItem key="subnet" onSelect={() => onAdd({ kind: 'subnet' }, at)}><Plus /> Add subnet…</ContextMenuItem>);
    if (scope.level === 'subnet') {
      items.push(
        <ContextMenuSub key="device">
          <ContextMenuSubTrigger><Plus /> Add device</ContextMenuSubTrigger>
          <ContextMenuSubContent>
            {tree.map((cat) => (
              <ContextMenuSub key={cat.id}>
                <ContextMenuSubTrigger>{cat.label}</ContextMenuSubTrigger>
                <ContextMenuSubContent>
                  {cat.types.map(({ type, name }) => (
                    <ContextMenuItem key={type} onSelect={() => onAdd({ kind: 'device', type }, at)}>
                      <NodeGlyph type={type} size={14} color={colorFor(type)} />
                      {name}
                    </ContextMenuItem>
                  ))}
                </ContextMenuSubContent>
              </ContextMenuSub>
            ))}
          </ContextMenuSubContent>
        </ContextMenuSub>,
      );
    }
    return items;
  };

  let content: React.ReactNode = null;
  if (target?.kind === 'pane') {
    content = (
      <>
        {!readOnly ? addItems(target.flowPosition) : null}
        {!readOnly && onBulkDevices ? <ContextMenuItem onSelect={onBulkDevices}><ListPlus /> Bulk add devices…</ContextMenuItem> : null}
        {!readOnly && onBulkConnections ? <ContextMenuItem onSelect={onBulkConnections}><Cable /> Bulk connections…</ContextMenuItem> : null}
        {!readOnly ? <ContextMenuSeparator /> : null}
        <ContextMenuItem onSelect={onSelectAll} shortcut="⌘A"><MousePointerSquareDashed /> Select all</ContextMenuItem>
        <ContextMenuItem onSelect={() => void fitView({ ...FIT, duration: 200 })} shortcut="F"><Maximize /> Fit to view</ContextMenuItem>
        {!readOnly ? <ContextMenuItem onSelect={onAutoLayout} shortcut="L"><Sparkles /> Re-apply layout</ContextMenuItem> : null}
      </>
    );
  } else if (target?.kind === 'node') {
    const n = target.node;
    const isContainerNode = n.type === 'device';
    const expandable = n.type === 'site' || n.type === 'subnet' || n.type === 'group';
    const expanded = isExpanded(n.id);
    content = (
      <>
        <ContextMenuLabel className="truncate normal-case tracking-normal">
          {n.type === 'device' ? n.data.container.name : n.type === 'site' ? n.data.site.name : n.type === 'subnet' ? n.data.subnet.name : n.data.title}
        </ContextMenuLabel>
        {!isContainerNode ? <ContextMenuItem onSelect={() => onDrill(n.id)} shortcut="↵"><ArrowDownRight /> Open</ContextMenuItem> : null}
        {expandable ? (
          <ContextMenuItem onSelect={() => onToggleExpand(n.id)} shortcut="E">
            {expanded ? <Minimize2 /> : <Maximize2 />} {expanded ? 'Collapse' : 'Expand in place'}
          </ContextMenuItem>
        ) : null}
        {isContainerNode ? (
          <>
            <ContextMenuItem onSelect={() => onTerminal(n.id)} disabled={!canOpenTerminal}><Terminal /> Open terminal</ContextMenuItem>
            {captureOf('node', n.id) ? (
              <ContextMenuItem onSelect={() => onOpenCapture(captureOf('node', n.id)!)}><Radio /> View capture</ContextMenuItem>
            ) : null}
            <ContextMenuItem onSelect={() => onCaptureNode(n.id)} disabled={!canCapture}><Radio /> Capture packets…</ContextMenuItem>
            <ContextMenuItem onSelect={() => onTraffic(n.id)} disabled={!canCapture}><Activity /> Generate traffic from here…</ContextMenuItem>
            <ContextMenuItem onSelect={() => onMonitor(n.id)} disabled={!canCapture}><Gauge /> Monitor this node…</ContextMenuItem>
          </>
        ) : null}
        {n.type !== 'group' ? groupItems([n.id]) : null}
        {!readOnly ? (
          <>
            <ContextMenuSeparator />
            <ContextMenuItem onSelect={() => onDuplicate([n.id])} shortcut="⌘D"><Copy /> Duplicate</ContextMenuItem>
            <ContextMenuItem variant="danger" onSelect={() => onDelete([n.id], [])} shortcut="⌫"><Trash2 /> Delete</ContextMenuItem>
          </>
        ) : null}
      </>
    );
  } else if (target?.kind === 'edge') {
    const capture = captureOf('edge', target.id);
    const conditions = readOnly ? undefined : conditionsOf(target.id);
    content = (
      <>
        <ContextMenuLabel>Connection</ContextMenuLabel>
        {conditions ? (
          <ContextMenuSub>
            <ContextMenuSubTrigger><SlidersHorizontal /> Link conditions</ContextMenuSubTrigger>
            <ContextMenuSubContent className="min-w-44">
              <ContextMenuRadioGroup
                value={conditions}
                onValueChange={(v) => {
                  if (v === 'custom') customFor.current = target.id;
                  else if (v !== conditions) onConditions(target.id, v as ConditionChoice);
                }}
              >
                {CONDITION_CHOICES.map((c) => <ContextMenuRadioItem key={c.id} value={c.id}>{c.name}</ContextMenuRadioItem>)}
                <ContextMenuSeparator />
                <ContextMenuRadioItem value="custom">Custom…</ContextMenuRadioItem>
              </ContextMenuRadioGroup>
            </ContextMenuSubContent>
          </ContextMenuSub>
        ) : null}
        {capture ? (
          <>
            <ContextMenuItem onSelect={() => onOpenCapture(capture)}><Radio /> View capture</ContextMenuItem>
            <ContextMenuItem onSelect={() => onStopCapture(capture)}><Square /> Stop capture</ContextMenuItem>
          </>
        ) : (
          <ContextMenuItem onSelect={() => onCaptureLink(target.id)} disabled={!canCapture}><Radio /> Capture packets…</ContextMenuItem>
        )}
        {!readOnly ? (
          <>
            <ContextMenuSeparator />
            <ContextMenuItem variant="danger" onSelect={() => onDelete([], [target.id])} shortcut="⌫"><Trash2 /> Delete connection</ContextMenuItem>
          </>
        ) : null}
      </>
    );
  } else if (target?.kind === 'selection') {
    content = (
      <>
        <ContextMenuLabel>{target.nodeIds.length} selected</ContextMenuLabel>
        {groupItems(target.nodeIds)}
        {!readOnly ? (
          <>
            <ContextMenuItem onSelect={() => onDuplicate(target.nodeIds)} shortcut="⌘D"><Copy /> Duplicate</ContextMenuItem>
            <ContextMenuItem variant="danger" onSelect={() => onDelete(target.nodeIds, [])} shortcut="⌫"><Trash2 /> Delete</ContextMenuItem>
          </>
        ) : null}
      </>
    );
  }

  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>{children}</ContextMenuTrigger>
      <ContextMenuContent
        className="min-w-52"
        onCloseAutoFocus={(e) => {
          if (!customFor.current) return;
          e.preventDefault();
          onConditions(customFor.current, 'custom');
          customFor.current = null;
        }}
      >
        {content}
      </ContextMenuContent>
    </ContextMenu>
  );
}
