import { cn } from '@/lib/cn';
import { formatDuration, labelColor, type TimelineBar } from './model';

/** A recording's activity on a time axis: one lane per block, coloured by its
 *  label. Before a block starts its bar is planned ("until done" ones are a
 *  guess and hatched; "until the end" ones fade out); during and after one
 *  they are what happened, with a playhead. */
export function TimelinePreview({ bars, total, order, defaultLabel, playhead, className, emptyText = 'No activity', compact, onSelect }: {
  bars: TimelineBar[];
  order: readonly string[];
  defaultLabel?: string;
  total: number;
  playhead?: number | null;
  className?: string;
  emptyText?: string;
  /** A narrow place: three ticks, not five. */
  compact?: boolean;
  /** Given, each lane is a button that picks its block. */
  onSelect?: (id: string) => void;
}) {
  if (!bars.length) {
    return <div className={cn('rounded-md border border-dashed border-border px-3 py-3 text-center text-2xs text-fg-subtle', className)}>{emptyText}</div>;
  }
  const span = Math.max(total, playhead ?? 0, 1);
  const pct = (t: number) => `${Math.min(100, Math.max(0, (100 * t) / span))}%`;
  const ticks = compact ? [0, span / 2, span] : [0, span / 4, span / 2, (3 * span) / 4, span];
  return (
    <div className={cn('rounded-md border border-border bg-surface-2/40 p-2', className)}>
      <div className="relative max-h-44 space-y-1 overflow-y-auto pr-0.5">
        {bars.map((b) => {
          const width = Math.max(b.end - b.start, 0);
          const title = `${b.name}: ${formatDuration(b.start)} → ${b.open ? 'the end' : formatDuration(b.end)}${b.estimated ? ' (estimated)' : ''}`;
          const Lane = onSelect ? 'button' : 'div';
          return (
            <Lane
              key={b.id}
              {...(onSelect ? { type: 'button' as const, onClick: () => onSelect(b.id), 'aria-label': `Open ${b.name}` } : {})}
              className={cn('flex w-full items-center gap-2 text-left', onSelect && 'rounded-sm outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-accent/40')}
              title={title}
            >
              <span className="w-24 shrink-0 truncate text-2xs text-fg-muted">{b.name}</span>
              <span className="relative block h-3 min-w-0 flex-1 rounded-sm bg-surface">
                <span
                  className={cn('absolute inset-y-0 block rounded-sm', b.estimated && 'opacity-60')}
                  style={{
                    left: pct(b.start),
                    background: b.label ? labelColor(order, b.label, defaultLabel) : 'var(--border-strong)',
                    width: width > 0 ? `max(3px, calc(${pct(width)}))` : '3px',
                    backgroundImage: b.estimated
                      ? 'repeating-linear-gradient(135deg, transparent 0 4px, color-mix(in srgb, var(--surface) 45%, transparent) 4px 7px)'
                      : undefined,
                    maskImage: b.open ? 'linear-gradient(to right, black 70%, transparent)' : undefined,
                  }}
                />
              </span>
            </Lane>
          );
        })}
        {playhead != null ? (
          <div className="pointer-events-none absolute inset-y-0 left-26 right-0.5" aria-hidden>
            <span className="absolute inset-y-0 w-px bg-accent shadow-[0_0_0_1px_var(--surface)]" style={{ left: pct(playhead) }} />
          </div>
        ) : null}
      </div>
      <div className="relative ml-26 mt-1 h-3 text-[10px] tabular-nums text-fg-subtle">
        {ticks.map((t, i) => (
          <span key={i} className={cn('absolute whitespace-nowrap', i === 0 ? '' : i === ticks.length - 1 ? '-translate-x-full' : '-translate-x-1/2')} style={{ left: pct(t) }}>
            {formatDuration(t)}
          </span>
        ))}
      </div>
    </div>
  );
}
