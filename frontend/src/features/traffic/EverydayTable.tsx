import type { EverydayPair, TrafficRun } from '@/api/client';
import { formatBytes } from '@/features/capture/packetBuffer';
import { serviceLabel } from './everyday';

/** Everyday traffic, one row per sender and receiver: how many requests were
 *  answered, how fast, or why they are not. The same table live and afterwards. */
export function EverydayTable({ run, pairs, nameOf }: { run: TrafficRun; pairs: readonly EverydayPair[]; nameOf: (id: string) => string }) {
  const seeds = [...new Set(run.everyday.map((e) => String(e.seed)))];
  const total = run.flows.filter((f) => f.generator === 'everyday').length;
  return (
    <section className="mb-4">
      <h3 className="mb-1.5 text-xs font-medium text-fg">
        Everyday traffic
        <span className="font-normal text-fg-subtle"> · seed {seeds.join(', ')}{total > pairs.length && pairs.length ? ` · ${pairs.length} of ${total} pairs, the ones with trouble first; every pair is in the export` : ''}</span>
      </h3>
      <table className="w-full max-w-4xl text-left text-2xs tabular-nums">
        <thead className="text-fg-muted">
          <tr className="border-b border-border">
            <th className="py-1 font-medium">From → to</th><th className="font-medium">What</th>
            <th className="text-right font-medium">Requests</th><th className="text-right font-medium">Answered</th>
            <th className="text-right font-medium">Data</th><th className="text-right font-medium">Reply ms</th>
          </tr>
        </thead>
        <tbody>
          {pairs.map((p) => (
            <tr key={p.id} className="border-b border-border/60 text-fg">
              <td className="py-1">
                {nameOf(p.client)} → {nameOf(p.server)}
                {p.problem ? <span className="text-danger"> · {p.problem}</span> : null}
              </td>
              <td className="text-fg-muted">{serviceLabel(p.service)}</td>
              <td className="text-right">{p.requests.toLocaleString()}</td>
              <td className="text-right">{p.answered.toLocaleString()}</td>
              <td className="text-right">{formatBytes(p.bytes)}</td>
              <td className="text-right">{p.ms != null ? p.ms.toFixed(1) : '–'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
