import { useState } from 'react';
import { Check, ChevronsUpDown, Plus } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import { labelColor } from './model';

/** Pick a label for an activity or a rule: one of the recipe's, none, or a new one typed in. */
export function LabelPicker({ value, order, defaultLabel, onChange, allowNone = true, className }: {
  value: string;
  order: readonly string[];
  defaultLabel: string;
  onChange: (label: string) => void;
  allowNone?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const typed = search.trim();
  const pick = (label: string) => {
    onChange(label);
    setOpen(false);
    setSearch('');
  };
  return (
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <button
          type="button"
          role="combobox"
          aria-expanded={open}
          aria-label="Label"
          className={cn(
            'inline-flex h-6 min-w-0 max-w-full items-center gap-1.5 rounded-md border border-border bg-surface px-2 text-xs outline-none hover:bg-hover focus-visible:ring-2 focus-visible:ring-accent/40',
            className,
          )}
        >
          <span className="size-2 shrink-0 rounded-full" style={{ background: value ? labelColor(order, value, defaultLabel) : 'transparent', boxShadow: value ? undefined : 'inset 0 0 0 1px var(--border-strong)' }} aria-hidden />
          <span className={cn('truncate', !value && 'text-fg-subtle')}>{value || 'Label…'}</span>
          <ChevronsUpDown className="size-3 shrink-0 text-fg-subtle" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-60 p-0" align="start">
        <Command>
          <CommandInput placeholder="Find or type a new label" value={search} onValueChange={setSearch} autoFocus />
          <CommandList>
            <CommandEmpty>{typed ? null : 'No labels yet: type one'}</CommandEmpty>
            <CommandGroup>
              {order.map((name) => (
                <CommandItem key={name} value={name} onSelect={() => pick(name)}>
                  <span className="size-2 shrink-0 rounded-full" style={{ background: labelColor(order, name, defaultLabel) }} aria-hidden />
                  <span className="truncate">{name}</span>
                  <Check className={cn('ml-auto size-3.5', name === value ? 'opacity-100' : 'opacity-0')} />
                </CommandItem>
              ))}
              {typed && !order.includes(typed) && typed !== defaultLabel ? (
                <CommandItem value={`create ${typed}`} onSelect={() => pick(typed)}>
                  <Plus className="size-3.5" aria-hidden /> Create “{typed}”
                </CommandItem>
              ) : null}
              {allowNone && value ? (
                <CommandItem value="__none__ no label" onSelect={() => pick('')} className="text-fg-muted">
                  No label
                </CommandItem>
              ) : null}
            </CommandGroup>
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
