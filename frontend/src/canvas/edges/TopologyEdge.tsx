import { memo } from 'react';
import { BaseEdge, EdgeLabelRenderer, useInternalNode, type EdgeProps } from '@xyflow/react';
import { Radio } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Tooltip } from '@/ui';
import { openCaptureTab } from '@/features/capture/actions';
import type { CanvasEdge, EdgeVariant } from '../projection';
import { useLabelScale } from '../useZoomLevel';
import { floatingLine } from './geometry';
import { inSubnet, pathOf, pointAlong, shifted } from './routing';

// A line is solid unless it carries traffic: dashes are kept for that, so a
// variant shows through colour and width only. The colours are inline: React
// Flow's stylesheet, in no layer, wins over a utility class. None: the theme's.
const VARIANT: Record<EdgeVariant, { stroke?: string; width: number }> = {
  link: { width: 1.5 },
  uplink: { width: 1.75 },
  wan: { stroke: 'var(--accent)', width: 1.75 },
  site: { stroke: 'var(--accent)', width: 2.25 },
  attachment: { stroke: 'var(--warning)', width: 1.5 },
};
/** Dashes of a link carrying traffic; `ae-dash` moves them by two periods. */
const TRAFFIC_DASH = '6 4';
/** Room kept clear around a link between subnets or sites: where it crosses
 *  another link, that one is seen to pass under it. */
const CLEARANCE = 5;
/** Two-way traffic is two thin lines, this far either side of the link. */
const LANE_OFFSET = 2;
const LANE_THINNER = 0.5;

export const TopologyEdge = memo(function TopologyEdge({ id, source, target, data, selected }: EdgeProps<CanvasEdge>) {
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);
  if (!sourceNode || !targetNode) return null;

  const line = data?.route ?? floatingLine(sourceNode, targetNode);
  const path = pathOf(line);
  const { x: labelX, y: labelY } = data?.labelAt ?? pointAlong(line, 0.5);
  const variant = VARIANT[data?.variant ?? 'link'];
  const traffic = data?.traffic;
  // A link the marked dataset group captures on: its colour, a little wider.
  const mark = selected ? undefined : data?.mark;
  const width = (selected ? variant.width + 0.75 : variant.width) + (mark ? 1 : 0);
  // The link itself, and with two-way traffic the lane coming back beside it.
  const both = traffic === 'both';
  const lines = both
    ? [{ id, path: pathOf(shifted(line, LANE_OFFSET)), rev: false }, { id: `${id}-back`, path: pathOf(shifted(line, -LANE_OFFSET)), rev: true }]
    : [{ id, path, rev: traffic === 'rev' }];

  return (
    <>
      {data && !inSubnet(data) ? <BaseEdge id={`${id}-clear`} path={path} className="!stroke-canvas" style={{ strokeWidth: width + (both ? LANE_OFFSET * 2 : 0) + CLEARANCE }} interactionWidth={0} /> : null}
      {selected ? <BaseEdge id={`${id}-halo`} path={path} className="!stroke-accent/25" style={{ strokeWidth: variant.width + 6 }} interactionWidth={0} /> : null}
      {lines.map((l) => (
        <BaseEdge
          key={l.id}
          id={l.id}
          path={l.path}
          className={cn(
            'transition-[stroke] duration-100',
            selected && '!stroke-accent',
            // The dashes crawl the way the traffic flows.
            traffic && 'edge-traffic',
            both && 'edge-traffic-lane',
            l.rev && 'edge-traffic-rev',
          )}
          style={{
            strokeWidth: both ? width - LANE_THINNER : width,
            strokeDasharray: traffic ? TRAFFIC_DASH : undefined,
            stroke: mark ?? variant.stroke,
            opacity: data?.dimmed ? 0.25 : undefined,
          }}
          interactionWidth={16}
        />
      ))}
      {data?.captureJobId ? (
        <EdgeLabelRenderer>
          <Tooltip content="Capturing: click to view" side="top">
            <button
              type="button"
              aria-label="View capture"
              onClick={() => openCaptureTab(data.captureJobId!)}
              className="nodrag nopan pointer-events-auto absolute flex items-center gap-1 rounded-full border border-danger/40 bg-surface px-1.5 py-0.5 text-2xs font-medium text-danger shadow-sm hover:bg-danger-soft"
              style={{ transform: `translate(-50%, ${data.label ? '-160%' : '-50%'}) translate(${labelX}px, ${labelY}px)` }}
            >
              <span className="size-1.5 animate-pulse rounded-full bg-danger" />
              <Radio className="size-3" aria-hidden />
            </button>
          </Tooltip>
        </EdgeLabelRenderer>
      ) : null}
      {data?.label ? <LinkLabel text={data.label} x={labelX} y={labelY} selected={!!selected} dimmed={!!data.dimmed} /> : null}
    </>
  );
});

function LinkLabel({ text, x, y, selected, dimmed }: { text: string; x: number; y: number; selected: boolean; dimmed: boolean }) {
  const scale = useLabelScale();
  return (
    <EdgeLabelRenderer>
      <div
        className={cn(
          'nodrag nopan pointer-events-auto absolute whitespace-nowrap rounded-md border px-1.5 py-0.5 text-2xs font-medium shadow-sm',
          selected ? 'border-accent bg-surface text-accent' : 'border-border bg-surface text-fg-muted',
          dimmed && 'opacity-40',
        )}
        style={{ transform: `translate(-50%, -50%) translate(${x}px, ${y}px) scale(${scale})` }}
      >
        {text}
      </div>
    </EdgeLabelRenderer>
  );
}
