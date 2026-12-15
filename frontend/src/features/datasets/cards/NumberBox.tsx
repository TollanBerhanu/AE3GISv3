import { cn } from '@/lib/cn';

/** A small number field that only commits sensible values. */
export function NumberBox({ value, onChange, label, min = 0, step = 0.5, width = 'w-12' }: {
  value: number;
  onChange: (v: number) => void;
  label: string;
  min?: number;
  step?: number;
  width?: string;
}) {
  return (
    <input
      type="number"
      min={min}
      step={step}
      className={cn('h-6 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent', width)}
      value={value}
      onChange={(e) => {
        const n = Number(e.target.value);
        if (e.target.value.trim() && Number.isFinite(n) && n >= min) onChange(n);
      }}
      aria-label={label}
    />
  );
}
