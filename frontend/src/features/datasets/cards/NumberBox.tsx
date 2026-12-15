import { useState } from 'react';
import { cn } from '@/lib/cn';

/** A small number field. What is typed stays as typed until Enter or leaving
 *  the field, then commits clamped to [min, max] (an empty or bad entry goes
 *  back to the value); so "0.5" can be typed even when 0 is below the minimum. */
export function NumberBox({ value, onChange, label, min = 0, max, step = 0.5, width = 'w-12', disabled }: {
  value: number;
  onChange: (v: number) => void;
  label: string;
  min?: number;
  max?: number;
  step?: number;
  width?: string;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft === null) return;
    const n = Number(draft);
    setDraft(null);
    if (!draft.trim() || !Number.isFinite(n)) return;
    const v = Math.min(Math.max(n, min), max ?? Infinity);
    if (v !== value) onChange(v);
  };
  return (
    <input
      type="number"
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      className={cn('h-6 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent disabled:opacity-50', width)}
      value={draft ?? String(value)}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') { e.preventDefault(); commit(); }
        if (e.key === 'Escape') setDraft(null);
      }}
      aria-label={label}
    />
  );
}
