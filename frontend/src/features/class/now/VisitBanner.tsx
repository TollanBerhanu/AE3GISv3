import { Eye } from 'lucide-react';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { locate } from '@/lib/topology';
import { useClassNow } from './listen';

/** To a student: somebody has a terminal open in their lab, and what they do there is real. */
export function VisitBanner() {
  const topologyId = useAppStore((s) => s.backendId);
  const topology = useAppStore((s) => s.topology);
  const visits = useClassNow((s) => s.visits);
  const { student } = useAppShallow((s) => ({ student: s.user?.role === 'student' }));
  const here = (visits ?? []).filter((v) => v.topology_id === topologyId);
  if (!student || !here.length) return null;
  const names = [...new Set(here.map((v) => { const hit = locate(topology, v.node_id); return hit?.kind === 'container' ? hit.container.name : 'a device'; }))];
  return (
    <div className="flex items-center gap-2 border-b border-border bg-accent-soft px-3 py-1 text-xs text-accent [&>svg]:size-3.5 [&>svg]:shrink-0" role="status">
      <Eye aria-hidden />
      {here.every((v) => v.by_instructor) ? 'Your instructor' : 'An admin'} is in your lab, in a terminal on {names.join(', ')}.
    </div>
  );
}
