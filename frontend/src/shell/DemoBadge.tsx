import { useAppStore } from '@/store';
import { Badge, Tooltip } from '@/ui';

/** Says that this is the demo, wherever one works. */
export function DemoBadge() {
  const demo = useAppStore((s) => s.demo !== null);
  if (!demo) return null;
  return (
    <Tooltip content="Labs are simulated here; on a real host they run as containers. Sign out to look around as someone else.">
      <Badge tone="info" tabIndex={0}>Demo</Badge>
    </Tooltip>
  );
}
