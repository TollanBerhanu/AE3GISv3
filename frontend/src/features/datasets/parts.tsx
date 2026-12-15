// Small pieces the Datasets panel and the recording view share.
import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import type { DatasetLabel } from '@/types/topology';
import { cn } from '@/lib/cn';
import { Badge } from '@/ui';
import { LABEL_TEXT } from './model';
import { LABEL_BAR } from './view';

export function LabelPill({ label, className: cls }: { label: DatasetLabel | string; className?: string }) {
  const tone = label === 'attack' ? 'danger' : label === 'benign' ? 'success' : label === 'ambiguous' ? 'warning' : 'neutral';
  const text = label in LABEL_TEXT ? LABEL_TEXT[label as DatasetLabel] : label;
  return <Badge tone={tone} className={cls}>{text}</Badge>;
}

/** Attack / Benign / No label, as one segmented control. */
export function LabelPicker({ value, onChange, size = 'sm' }: { value: DatasetLabel; onChange: (v: DatasetLabel) => void; size?: 'sm' | 'xs' }) {
  const items: { v: DatasetLabel; on: string }[] = [
    { v: 'attack', on: 'bg-danger-soft text-danger border-danger/40' },
    { v: 'benign', on: 'bg-success-soft text-success border-success/40' },
    { v: 'none', on: 'bg-surface-2 text-fg border-border-strong' },
  ];
  return (
    <div role="radiogroup" aria-label="Label" className="inline-flex shrink-0 overflow-hidden rounded-md border border-border">
      {items.map(({ v, on }) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          className={cn(
            'border-l border-transparent px-2 font-medium outline-none first:border-l-0 focus-visible:ring-2 focus-visible:ring-accent/40',
            size === 'xs' ? 'h-5 text-2xs' : 'h-6 text-xs',
            value === v ? on : 'text-fg-muted hover:bg-hover hover:text-fg',
          )}
        >
          {LABEL_TEXT[v]}
        </button>
      ))}
    </div>
  );
}

/** A numbered, collapsible section of the recipe. */
export function Section({ index, title, summary, action, children, defaultOpen = true, problem }: {
  index: number;
  title: string;
  summary?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
  problem?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section aria-label={title} className="border-b border-border last:border-b-0">
      <div className="flex items-center gap-2 px-3 py-2">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
        >
          <ChevronRight className={cn('size-3.5 shrink-0 text-fg-subtle transition-transform', open && 'rotate-90')} aria-hidden />
          <span className={cn('flex size-4 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold tabular-nums', problem ? 'bg-warning-soft text-warning' : 'bg-surface-2 text-fg-muted')}>{index}</span>
          <span className="text-xs font-semibold text-fg">{title}</span>
          {summary ? <span className="min-w-0 truncate text-2xs text-fg-muted">{summary}</span> : null}
        </button>
        {action}
      </div>
      {open ? <div className="space-y-2 px-3 pb-3">{children}</div> : null}
    </section>
  );
}

export function StatusBadge({ status, live }: { status: string; live?: boolean }) {
  if (live || status === 'running') return <Badge tone="success" dot="pulse">{status === 'queued' ? 'Queued' : 'Running'}</Badge>;
  if (status === 'queued') return <Badge tone="info">Queued</Badge>;
  if (status === 'failed') return <Badge tone="danger">Failed</Badge>;
  if (status === 'cancelled') return <Badge tone="warning">Cancelled</Badge>;
  return <Badge tone="neutral">Done</Badge>;
}

/** A block's state in the recording view. */
export function BlockState({ status }: { status: string | undefined }) {
  const map: Record<string, { tone: 'neutral' | 'success' | 'danger' | 'warning' | 'info'; text: string; pulse?: boolean }> = {
    pending: { tone: 'neutral', text: 'Waiting' },
    running: { tone: 'success', text: 'Running', pulse: true },
    ok: { tone: 'neutral', text: 'Done' },
    cut: { tone: 'info', text: 'Ended' },
    failed: { tone: 'danger', text: 'Failed' },
    timeout: { tone: 'warning', text: 'Timed out' },
    error: { tone: 'danger', text: 'Error' },
    unknown: { tone: 'warning', text: 'Unknown' },
    skipped: { tone: 'neutral', text: 'Skipped' },
  };
  const m = map[status ?? 'pending'] ?? map.pending;
  return <Badge tone={m.tone} dot={m.pulse ? 'pulse' : undefined}>{m.text}</Badge>;
}

/** A stacked bar of label counts, with a legend. */
export function LabelBar({ counts, total: givenTotal }: { counts: Record<string, number>; total?: number }) {
  const order = ['attack', 'benign', 'ambiguous', 'unlabeled'];
  const total = givenTotal ?? order.reduce((n, k) => n + (counts[k] ?? 0), 0);
  if (!total) return <span className="text-2xs text-fg-subtle">nothing</span>;
  return (
    <div className="space-y-1">
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-2" role="img" aria-label={order.map((k) => `${k} ${counts[k] ?? 0}`).join(', ')}>
        {order.map((k) => (counts[k] ? <div key={k} className={LABEL_BAR[k]} style={{ width: `${(100 * counts[k]) / total}%` }} /> : null))}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-fg-muted">
        {order.map((k) => (counts[k] ? (
          <span key={k} className="flex items-center gap-1 tabular-nums">
            <span className={cn('size-1.5 rounded-full', LABEL_BAR[k])} aria-hidden />
            {k} {counts[k].toLocaleString()} <span className="text-fg-subtle">({Math.round((100 * counts[k]) / total)}%)</span>
          </span>
        ) : null))}
      </div>
    </div>
  );
}
