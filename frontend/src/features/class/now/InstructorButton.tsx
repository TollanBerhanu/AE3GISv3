import { Hand } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useIsStudent } from '@/lib/permissions';
import { ago } from '@/lib/time';
import { Button, IconButton, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import { askForHelp, useClassNow } from './listen';

/** For a student: ask their instructor to come over, and read again what they said. */
export function InstructorButton() {
  const student = useIsStudent();
  const helpAt = useClassNow((s) => s.help_at ?? null);
  const messages = useClassNow((s) => s.messages);
  if (!student) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <IconButton label={helpAt ? 'You asked for help' : 'Ask your instructor for help'} size="icon-sm" className={cn(helpAt && 'bg-accent-soft text-accent')}>
          <Hand />
        </IconButton>
      </PopoverTrigger>
      <PopoverContent align="end" className="flex w-80 flex-col gap-3 text-xs">
        {helpAt ? (
          <div className="flex items-center justify-between gap-2">
            <span className="text-fg">Your instructor sees that you need help.</span>
            <Button size="xs" variant="ghost" onClick={() => void askForHelp(false)}>Never mind</Button>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            <p className="text-fg-muted">Stuck, or something looks broken? Your instructor sees your name on their screen, and can open your lab.</p>
            <Button size="sm" variant="primary" onClick={() => void askForHelp(true)}><Hand /> Ask for help</Button>
          </div>
        )}
        {messages.length ? (
          <div className="flex max-h-64 flex-col gap-2 overflow-y-auto border-t border-border pt-3">
            <h3 className="text-2xs font-medium uppercase tracking-wide text-fg-subtle">From your instructor</h3>
            {messages.map((m) => (
              <div key={m.id}>
                <p className="whitespace-pre-wrap break-words text-fg">{m.text}</p>
                <p className="text-2xs text-fg-subtle">{m.to_you ? 'To you · ' : ''}{ago(m.at)}</p>
              </div>
            ))}
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  );
}
