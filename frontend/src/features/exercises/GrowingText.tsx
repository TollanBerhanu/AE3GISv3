import { useEffect, useLayoutEffect, useRef } from 'react';
import { cn } from '@/lib/cn';
import { Textarea } from '@/ui';

function fit(el: HTMLTextAreaElement | null): void {
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight + 2}px`;
}

/** A text box as tall as its text. */
export function GrowingText({ value, onValueChange, className, mono, ...props }: Omit<React.ComponentProps<'textarea'>, 'value' | 'onChange'> & {
  value: string;
  onValueChange: (value: string) => void;
  mono?: boolean;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => fit(ref.current), [value]);
  // Narrower (a badge beside it, the panel dragged), the same text takes more lines.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let width = el.clientWidth;
    const seen = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fit(el);
    });
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return (
    <Textarea
      ref={ref}
      rows={1}
      spellCheck={mono ? false : undefined}
      {...props}
      className={cn('min-h-0 resize-none overflow-hidden px-2 py-1 text-xs', mono && 'font-mono', className)}
      value={value}
      onChange={(e) => onValueChange(e.target.value)}
    />
  );
}
