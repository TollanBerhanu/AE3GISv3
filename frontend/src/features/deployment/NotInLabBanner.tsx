import { useMemo } from 'react';
import { Info } from 'lucide-react';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { Button } from '@/ui';
import { notInLab } from './notInLab';
import { useDeployedInterfaces } from './useDeployedInterfaces';

/** A lab stays as it was deployed: what was drawn since isn't in it, though it looks the same. */
export function NotInLabBanner() {
  const { topology, lab } = useAppShallow((s) => ({
    topology: s.topology,
    // Their ids only: how each one is changes all the time.
    lab: s.deployStatus === 'deployed' ? Object.keys(s.containerStatus).join(' ') : '',
  }));
  const deployed = useDeployedInterfaces();
  const { added, links, removed } = useMemo(
    () => notInLab(topology, new Set(lab.split(' ')), deployed?.mapping === 'deployed' ? new Set(deployed.links.map((l) => l.connection_id ?? '')) : null),
    [topology, lab, deployed],
  );
  if (!lab || !(added.length || links || removed)) return null;
  const names = added.slice(0, 3).map((n) => n.name).join(', ') + (added.length > 3 ? ` and ${added.length - 3} more` : '');
  const missing = [names, links ? `${links} link${links === 1 ? '' : 's'}` : ''].filter(Boolean).join(' and ');
  return (
    <div className="flex items-center gap-2 border-b border-border bg-info-soft px-3 py-1 text-xs text-info [&>svg]:size-3.5 [&>svg]:shrink-0" role="status">
      <Info />
      <span className="min-w-0 flex-1">
        {missing ? `${missing} ${added.length + links === 1 ? 'is' : 'are'} not in the running lab. ` : ''}
        {removed ? `${removed} device${removed === 1 ? '' : 's'} you deleted still run${removed === 1 ? 's' : ''} in it. ` : ''}
        Destroy and deploy it again to match the drawing.
      </span>
      <Button size="xs" variant="ghost" onClick={() => useAppStore.getState().setDestroyDialogOpen(true)}>Destroy…</Button>
    </div>
  );
}
