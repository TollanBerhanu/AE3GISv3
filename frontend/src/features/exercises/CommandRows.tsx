import { Infinity as Forever, Plus, Trash2 } from 'lucide-react';
import type { SetupCommand } from '@/api/client';
import { cn } from '@/lib/cn';
import { Button, IconButton, Select, type SelectOption } from '@/ui';
import { GrowingText } from './GrowingText';

export interface CommandRowsProps {
  rows: SetupCommand[];
  onChange: (rows: SetupCommand[]) => void;
  nodes: SelectOption[];
  placeholder: string;
  /** Rows may keep running in the background (a setup's). */
  keep?: boolean;
  /** Beside the add button. */
  more?: React.ReactNode;
}

/** Commands, each on a device, run in order. */
export function CommandRows({ rows, onChange, nodes, placeholder, keep, more }: CommandRowsProps) {
  const set = (i: number, patch: Partial<SetupCommand>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-1.5">
      {rows.map((row, i) => (
        <div key={i} className="rounded-md border border-border bg-surface">
          <div className="flex items-center gap-1 border-b border-border/70 py-1 pl-1.5 pr-1">
            <DeviceSelect value={row.node} onChange={(node) => set(i, { node })} nodes={nodes} label={`Command ${i + 1}: device`} className="max-w-[60%]" />
            <span className="ml-auto flex items-center">
              {keep ? (
                <IconButton
                  label="Keep it running"
                  tooltip={row.keep ? 'Keeps running as long as the lab is up' : 'Runs once. Click to keep it running'}
                  size="icon-xs"
                  variant={row.keep ? 'secondary' : 'ghost'}
                  aria-pressed={row.keep}
                  onClick={() => set(i, { keep: !row.keep })}
                >
                  <Forever />
                </IconButton>
              ) : null}
              <IconButton label={`Delete command ${i + 1}`} tooltip="Delete" size="icon-xs" onClick={() => onChange(rows.filter((_, j) => j !== i))}><Trash2 /></IconButton>
            </span>
          </div>
          <div className="p-1">
            <GrowingText mono className="border-transparent bg-transparent hover:border-border focus:bg-surface" value={row.command} maxLength={4000} onValueChange={(command) => set(i, { command })} placeholder={placeholder} aria-label={`Command ${i + 1}`} />
          </div>
        </div>
      ))}
      <div className="flex gap-1.5">
        {/* Like a tutorial's new step: start on the device of the one before. */}
        <Button size="xs" variant="outline" onClick={() => onChange([...rows, { node: rows.at(-1)?.node ?? '', command: '', keep: false }])}><Plus /> Command</Button>
        {more}
      </div>
    </div>
  );
}

export function DeviceSelect({ value, onChange, nodes, label, className, placeholder = 'Device' }: {
  value: string;
  onChange: (id: string) => void;
  nodes: SelectOption[];
  label: string;
  className?: string;
  placeholder?: string;
}) {
  const known = nodes.some((n) => n.value === value);
  return (
    <Select
      size="sm"
      className={cn('h-6 w-auto min-w-20 text-xs', className)}
      value={known ? value : undefined}
      onValueChange={onChange}
      options={nodes}
      placeholder={value ? 'Device removed' : placeholder}
      aria-label={label}
    />
  );
}
