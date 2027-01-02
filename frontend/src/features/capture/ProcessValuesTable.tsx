import { useMemo } from 'react';
import { ArrowRight } from 'lucide-react';
import { listed, type ProcessValues } from './processValues';

const clock = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleTimeString() : '');

/** What the devices on a link last said about the process, and who changed it. */
export function ProcessValuesTable({ values, names, filter }: { values: ProcessValues; names: ReadonlyMap<string, string>; filter: string }) {
  const rows = useMemo(() => listed(values), [values]);
  const nameOf = (ip: string) => names.get(ip) ?? ip;
  const terms = filter.trim().toLowerCase().split(/\s+/);
  const shown = rows.filter(({ value: v }) => {
    const text = [v.device, nameOf(v.device), v.protocol, v.kind, v.number, v.value, v.set_by ?? '', v.set_by ? nameOf(v.set_by) : ''].join(' ').toLowerCase();
    return terms.every((term) => text.includes(term));
  });
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-surface-2 text-2xs text-fg-muted">
          <tr>
            {['Device', 'What', 'Value', 'Changed', 'Set by', 'Last seen'].map((h) => <th key={h} className="h-6 px-3 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {shown.map(({ key, value: v }) => (
            <tr key={key} className="border-b border-border/60 hover:bg-hover">
              <td className="px-3 py-1" title={`${v.device} · ${v.protocol}`}>
                <span className="text-fg">{nameOf(v.device)}</span>{' '}
                <span className="text-2xs text-fg-subtle">{v.protocol === 'IEC-104' ? 'station' : 'unit'} {v.unit}</span>
              </td>
              <td className="px-3 text-fg-muted">{v.kind} {v.number}</td>
              <td className="px-3 font-mono tabular-nums">
                {v.before !== null ? (
                  <>
                    <span className="text-fg-subtle">{v.before}</span>
                    <ArrowRight className="mx-1 inline size-3 text-fg-subtle" aria-label="then" />
                  </>
                ) : null}
                <span className="font-medium text-fg">{v.value}</span>
              </td>
              <td className="px-3 tabular-nums text-fg-muted">{clock(v.changed_at)}</td>
              <td className="px-3" title={v.set_by ?? undefined}>
                {v.set_by ? <><span className="font-medium text-fg">{nameOf(v.set_by)}</span> <span className="tabular-nums text-fg-muted">{clock(v.set_at)}</span></> : null}
              </td>
              <td className="px-3 tabular-nums text-fg-subtle">{clock(v.seen_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {shown.length ? null : <p className="p-4 text-center text-xs text-fg-muted">No value matches this filter.</p>}
    </div>
  );
}
