import { useAppStore } from '@/store';
import { Button, IconButton, Tooltip } from '@/ui';
import { MOD } from '@/lib/keyboard';
import { cn } from '@/lib/cn';
import { useAgentStore } from './agentStore';
import { AgentMark } from './AgentMark';

/** Opens and closes the agent panel (hidden when the caller has no agent). A dot
 *  while one of their runs is going. */
export function AgentButton() {
  const open = useAppStore((s) => s.agentOpen);
  const mode = useAgentStore((s) => s.status?.mode ?? null);
  const busy = useAgentStore((s) => Object.values(s.byId).some((c) => !!c.run));
  if (!mode) return null;
  const toggle = () => useAppStore.getState().toggleAgent();
  const dot = <span className={cn('absolute right-1 top-1 size-1.5 rounded-full bg-accent', !busy && 'hidden')} />;
  // Staff know the sign; a student who is stuck looks for a word.
  if (mode === 'tutor') {
    return (
      <Tooltip content={open ? 'Hide the tutor' : 'Ask the AI tutor'} shortcut={`${MOD}J`}>
        <Button size="sm" variant={open ? 'secondary' : 'ghost'} aria-label={open ? 'Hide the tutor' : 'Ask the tutor'} aria-pressed={open} onClick={toggle} className="relative">
          <AgentMark /> <span className="hidden @4xl:inline">Tutor</span>
          {dot}
        </Button>
      </Tooltip>
    );
  }
  return (
    <IconButton
      label={open ? 'Hide the agent' : 'Ask the agent'}
      shortcut={`${MOD}J`}
      size="icon-sm"
      variant={open ? 'secondary' : 'ghost'}
      onClick={toggle}
      className="relative"
    >
      <AgentMark />
      {dot}
    </IconButton>
  );
}
