import { useCallback, useEffect, useState } from 'react';
import { Power, RefreshCw, Trash2, Wrench } from 'lucide-react';
import * as api from '@/api/client';
import { ago } from '@/lib/time';
import { StatusBadge } from '@/features/library/TopologyCard';
import { Badge, Button, Dialog, IconButton, Spinner, toast } from '@/ui';

const POLL_MS = 5000;

type Lab = api.LabsReport['labs'][number];

/** What destroying a lab needs to know of its topology. */
export type LabOf = Pick<api.TopologySummary, 'id' | 'name' | 'status' | 'owner'> & { exercise?: string | null };

export interface LabsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** A topology's lab: the library asks as it does everywhere (whose it is, save it or not). */
  onDestroy: (lab: LabOf) => void;
  /** Called after a change, so the library can refresh statuses. */
  onChanged?: () => void;
}

/** Every lab on this machine, and the topology it belongs to. A lab without one is a
 *  leftover, and only those are removed from here. */
export function LabsDialog({ open, onOpenChange, onDestroy, onChanged }: LabsDialogProps) {
  const [report, setReport] = useState<api.LabsReport | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [leftover, setLeftover] = useState<Lab | null>(null);

  const refresh = useCallback(async (quiet = false) => {
    try {
      setReport(await api.listLabs());
    } catch (err) {
      if (quiet) return;
      toast.error('Could not list labs', { description: api.errorMessage(err) });
      setReport({ labs: [], stale: [] });
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setReport(null);
    void refresh();
    const timer = setInterval(() => void refresh(true), POLL_MS);
    return () => clearInterval(timer);
  }, [open, refresh]);

  const change = async (key: string, fn: () => Promise<void>, failure: string) => {
    setBusy(key);
    try {
      await fn();
      await refresh();
      onChanged?.();
    } catch (err) {
      toast.error(failure, { description: api.errorMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  const remove = (lab: Lab) => {
    setLeftover(null);
    void change(lab.lab_hash, async () => {
      await api.purgeLab(lab.lab_hash);
      toast.success('Leftover lab removed');
    }, 'Could not remove it');
  };

  const correct = () =>
    void change('stale', async () => {
      const { reset } = await api.reconcileLabs();
      toast.success(reset === 1 ? '1 topology can be deployed again' : `${reset} topologies can be deployed again`);
    }, 'Could not correct them');

  const leftovers = report?.labs.some((lab) => !lab.topology_id);
  return (
    <>
      <Dialog
        open={open}
        onOpenChange={onOpenChange}
        title="Labs on this host"
        description="Every lab on this machine, and the topology it belongs to."
        size="lg"
        footer={
          <>
            <IconButton label="Refresh" size="icon-sm" onClick={() => void refresh()}><RefreshCw /></IconButton>
            <Button variant="ghost" onClick={() => onOpenChange(false)}>Close</Button>
          </>
        }
      >
        {report === null ? (
          <div className="flex justify-center py-8"><Spinner /></div>
        ) : (
          <div className="flex flex-col gap-4 text-xs">
            {report.labs.length === 0 ? <p className="text-fg-muted">No labs on this machine.</p> : (
              <table className="w-full">
                <thead className="text-left text-2xs uppercase tracking-wide text-fg-subtle">
                  <tr><th className="pb-1 font-medium">Topology</th><th className="pb-1 font-medium">Lab</th><th className="pb-1 font-medium">Devices</th><th className="pb-1 text-right font-medium">Running</th><th /></tr>
                </thead>
                <tbody>
                  {report.labs.map((lab) => (
                    <tr key={lab.lab_hash} className="border-t border-border align-top">
                      <td className="py-2 pr-2">
                        {lab.topology_name ?? <span className="text-fg-subtle">None</span>}
                        {lab.owner ? <div className="mt-0.5 text-2xs text-fg-muted">{lab.owner.username} · {lab.owner_seen_at ? `seen ${ago(lab.owner_seen_at)}` : 'never signed in'}</div> : null}
                        {lab.exercise ? <div className="mt-0.5 text-2xs text-warning">In the exercise “{lab.exercise}”</div> : null}
                      </td>
                      <td className="py-2 pr-2">
                        {lab.topology_id ? <StatusBadge status={lab.topology_status ?? 'deployed'} /> : <Badge tone="warning">leftover</Badge>}
                        {lab.deployed_at ? <div className="mt-1 text-2xs text-fg-muted">deployed {ago(lab.deployed_at)}</div> : null}
                        <div className="mt-1 font-mono text-2xs text-fg-subtle">{lab.lab_hash}</div>
                      </td>
                      <td className="py-2 pr-2 font-mono text-2xs text-fg-muted">{lab.machines.join(', ')}</td>
                      <td className="py-2 text-right tabular">{lab.running}/{lab.total}</td>
                      <td className="py-2 pl-2 text-right">
                        {lab.topology_id ? (
                          <Button
                            size="xs"
                            variant="ghost"
                            aria-label={`Destroy the lab of ${lab.owner ? `${lab.owner.username}’s ` : ''}“${lab.topology_name ?? ''}”…`}
                            disabled={lab.topology_status === 'deploying' || lab.topology_status === 'destroying'}
                            onClick={() => onDestroy({ id: lab.topology_id!, name: lab.topology_name ?? '', status: lab.topology_status ?? 'deployed', owner: lab.owner, exercise: lab.exercise })}
                          >
                            <Power /> Destroy lab…
                          </Button>
                        ) : (
                          <Button size="xs" variant="danger-soft" onClick={() => setLeftover(lab)} loading={busy === lab.lab_hash} disabled={busy !== null}><Trash2 /> Remove…</Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {leftovers ? <p className="text-2xs text-fg-subtle">A leftover is a lab that no topology here uses. Usually its topology is gone, or AE3GIS was set up anew.</p>
              : report.labs.length ? <p className="text-2xs text-fg-subtle">No leftovers: every lab belongs to a topology.</p> : null}
            {report.stale.length > 0 ? (
              <div className="rounded-md bg-warning-soft p-3">
                <div className="mb-1 font-medium text-warning">Shown as running, but their lab is gone</div>
                <ul className="list-disc pl-4 text-fg-muted">
                  {report.stale.map((s) => <li key={s.topology_id}>{s.topology_name}</li>)}
                </ul>
                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
                  <p className="min-w-0 flex-1 text-2xs text-fg-muted">Marking them as not running lets them be deployed again. It stops and deletes nothing.</p>
                  <Button size="xs" variant="secondary" onClick={correct} loading={busy === 'stale'} disabled={busy !== null}><Wrench /> Mark as not running</Button>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </Dialog>

      <Dialog
        open={!!leftover}
        onOpenChange={(o) => !o && setLeftover(null)}
        title="Remove this leftover lab?"
        description={leftover ? `${leftover.total} device${leftover.total === 1 ? '' : 's'}: ${leftover.machines.join(', ')}` : undefined}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setLeftover(null)}>Cancel</Button>
            <Button variant="danger" onClick={() => leftover && remove(leftover)}>Remove</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">Its devices are deleted for good, with everything in them. If another AE3GIS runs on this machine, the lab may be in use there: check first.</p>
      </Dialog>
    </>
  );
}
