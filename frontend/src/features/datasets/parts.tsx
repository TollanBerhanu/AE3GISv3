// Small pieces the Datasets panel and the recording view share.
import { useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Badge, Tooltip } from '@/ui';
import { labelColor } from './model';

/** A field's name; hovering it explains the field (dotted underline when it does). */
export function FieldLabel({ children, tip, className: cls }: { children: React.ReactNode; tip?: React.ReactNode; className?: string }) {
  const text = (
    <span className={cn('text-2xs text-fg-muted', tip && 'cursor-help underline decoration-dotted decoration-fg-subtle underline-offset-2', cls)} tabIndex={tip ? 0 : undefined}>
      {children}
    </span>
  );
  return tip ? <Tooltip content={<span className="block max-w-64 whitespace-normal leading-snug">{tip}</span>} side="top" align="start">{text}</Tooltip> : text;
}

/** A labelled row: the name on the left (with its tooltip), the control on the right. */
export function Field({ label, tip, children, className: cls }: { label: string; tip?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn('flex items-start gap-2', cls)}>
      <div className="w-[4.25rem] shrink-0 pt-1 leading-4"><FieldLabel tip={tip}>{label}</FieldLabel></div>
      <div className="min-w-0 flex-1 space-y-1">{children}</div>
    </div>
  );
}

/** Settings folded away until asked for: a row with a chevron that opens and
 *  closes them, and how many inside are set. */
export function Disclosure({ label = 'More options', count = 0, defaultOpen = false, children }: {
  label?: string;
  count?: number;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex items-center gap-1 rounded text-2xs font-medium text-fg-muted outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/40"
      >
        {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
        {label}
        {count ? <span className="font-normal text-fg-subtle">· {count} set</span> : null}
      </button>
      {open ? <div className="mt-1.5 space-y-2 border-l border-border pl-2.5">{children}</div> : null}
    </div>
  );
}

/** A label as a dot and its name, in its colour. */
export function LabelChip({ label, order, defaultLabel, className: cls }: {
  label: string;
  order: readonly string[];
  defaultLabel?: string;
  className?: string;
}) {
  if (!label) return <span className={cn('text-2xs text-fg-subtle', cls)}>no label</span>;
  return (
    <span className={cn('inline-flex min-w-0 items-center gap-1 text-2xs font-medium text-fg', cls)} title={label}>
      <span className="size-2 shrink-0 rounded-full" style={{ background: labelColor(order, label, defaultLabel) }} aria-hidden />
      <span className="truncate">{label}</span>
    </span>
  );
}

/** One part of a dataset: a titled card, numbered when it is a step of the
 *  workflow, with a line saying what it is for (hovering the title says more,
 *  given a tip). */
export function Card({ title, step, subtitle, tip, hint, action, children, problem }: {
  title: string;
  step?: number;
  subtitle?: React.ReactNode;
  tip?: React.ReactNode;
  hint?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  problem?: boolean;
}) {
  const heading = (
    <h3 className={cn('shrink-0 whitespace-nowrap text-xs font-semibold text-fg', tip && 'cursor-help underline decoration-dotted decoration-fg-subtle underline-offset-2')} tabIndex={tip ? 0 : undefined}>
      {title}
    </h3>
  );
  return (
    <section aria-label={title} className={cn('rounded-lg border bg-surface', problem ? 'border-warning/50' : 'border-border')}>
      <header className="px-3 pb-1.5 pt-2.5">
        <div className="flex items-center gap-2">
          {step ? (
            <span className="flex size-4 shrink-0 items-center justify-center rounded-full bg-accent-soft text-[10px] font-semibold tabular-nums text-accent" aria-hidden>
              {step}
            </span>
          ) : null}
          {tip ? <Tooltip content={<span className="block max-w-64 whitespace-normal leading-snug">{tip}</span>} side="top" align="start">{heading}</Tooltip> : heading}
          {hint ? <span className="min-w-0 truncate text-2xs text-fg-muted">{hint}</span> : null}
          <span className="ml-auto flex shrink-0 items-center gap-1">{action}</span>
        </div>
        {subtitle ? <p className={cn('mt-0.5 text-2xs leading-snug text-fg-muted', step && 'pl-6')}>{subtitle}</p> : null}
      </header>
      <div className="space-y-2 px-3 pb-3">{children}</div>
    </section>
  );
}

/** A small heading over a few fields of an editor ("What", "When"). */
export function FieldGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5" role="group" aria-label={title}>
      <div className="text-[10px] font-semibold uppercase tracking-wide text-fg-subtle">{title}</div>
      {children}
    </div>
  );
}

/** What a card shows before it has anything: a line of guidance and its actions. */
export function EmptyHint({ text, children }: { text: string; children?: React.ReactNode }) {
  return (
    <div className="space-y-2 rounded-md border border-dashed border-border px-3 py-2.5">
      <p className="text-2xs text-fg-muted">{text}</p>
      {children ? <div className="flex flex-wrap gap-1.5">{children}</div> : null}
    </div>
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

/** Rows per label as one stacked bar, in priority order, with a legend. */
export function LabelBar({ counts, order, defaultLabel }: { counts: Record<string, number>; order: readonly string[]; defaultLabel?: string }) {
  const names = [...new Set([...order, ...Object.keys(counts)])].filter((n) => counts[n]);
  const total = names.reduce((n, k) => n + counts[k], 0);
  if (!total) return <span className="text-2xs text-fg-subtle">nothing</span>;
  return (
    <div className="space-y-1">
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-2" role="img" aria-label={names.map((k) => `${k} ${counts[k]}`).join(', ')}>
        {names.map((k) => <div key={k} style={{ width: `${(100 * counts[k]) / total}%`, background: labelColor(order, k, defaultLabel) }} />)}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-2xs text-fg-muted">
        {names.map((k) => (
          <span key={k} className="flex items-center gap-1 tabular-nums">
            <span className="size-1.5 rounded-full" style={{ background: labelColor(order, k, defaultLabel) }} aria-hidden />
            {k} {counts[k].toLocaleString()} <span className="text-fg-subtle">({Math.round((100 * counts[k]) / total)}%)</span>
          </span>
        ))}
      </div>
    </div>
  );
}

/** A small choice of two or three: buttons side by side, one pressed. */
export function Segmented<T extends string>({ value, options, onChange, label, className: cls }: {
  value: T;
  options: { value: T; label: string; title?: string; disabled?: boolean }[];
  onChange: (v: T) => void;
  label: string;
  className?: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className={cn('inline-flex rounded-md border border-border bg-surface-2/50 p-0.5', cls)}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          title={o.title}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={cn(
            'whitespace-nowrap rounded-[5px] px-2 py-0.5 text-2xs font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-accent/40 disabled:pointer-events-none disabled:opacity-40',
            value === o.value ? 'bg-surface text-fg shadow-sm' : 'text-fg-muted hover:text-fg',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
