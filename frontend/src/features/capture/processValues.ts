import type { TopologyData } from '@/types/topology';

/** The last value of one point of an industrial device, as a capture's packets told it
 *  (`backend/domain/process_values.py: Value`). */
export interface ProcessValue {
  device: string;
  protocol: string;
  unit: number;
  kind: string;
  number: number;
  value: string;
  seen_at: number;
  before: string | null;
  changed_at: number | null;
  set_by: string | null;
  set_at: number | null;
}

export type ProcessValues = ReadonlyMap<string, ProcessValue>;

const moved = (v: ProcessValue) => v.set_by !== null || v.changed_at !== null;
const keyOf = (v: ProcessValue) => [v.device, v.protocol, v.unit, v.kind, v.number].join('|');

/** With the newer values in place of the ones they follow. */
export function withValues(values: ProcessValues, incoming: readonly ProcessValue[] = []): ProcessValues {
  if (!incoming.length) return values;
  const next = new Map(values);
  for (const v of incoming) next.set(keyOf(v), v);
  return next;
}

/** What somebody set or what changed comes first: a busy link can tell hundreds of values
 *  that never move. Else by device and number, so that rows stay put while values change. */
export function listed(values: ProcessValues): { key: string; value: ProcessValue }[] {
  const byText = new Intl.Collator('en', { numeric: true }).compare;
  return [...values]
    .map(([key, value]) => ({ key, value }))
    .sort(({ value: a }, { value: b }) =>
      Number(moved(b)) - Number(moved(a)) || byText(a.device, b.device) || byText(a.protocol, b.protocol) || a.unit - b.unit || byText(a.kind, b.kind) || a.number - b.number);
}

/** Who holds which address, the ones on other subnets included. */
export function namesByIp(topology: TopologyData): Map<string, string> {
  const names = new Map<string, string>();
  for (const site of topology.sites)
    for (const subnet of site.subnets)
      for (const c of subnet.containers)
        for (const ip of [c.ip, ...(c.interfaces ?? []).map((leg) => leg.ip)]) if (ip) names.set(ip, c.name);
  return names;
}
