// A link's network conditions: delay, jitter, loss and bandwidth, each way.
// Stored on the connection (`conditions`); the backend puts them on both ends of
// the deployed link (backend/domain/link_conditions.py, which also has the limits).
import type { Connection, LinkConditions, TopologyData } from '@/types/topology';
import { cloneTopology } from '@/store/normalize';

export interface ConditionPreset {
  id: 'wan' | 'satellite' | 'radio';
  name: string;
  /** Short name for the label on the link. */
  tag: string;
  conditions: LinkConditions;
}

/** Typical values. A LAN is a link without conditions, so it is not one of them. */
export const CONDITION_PRESETS: readonly ConditionPreset[] = [
  // A leased line across a continent.
  { id: 'wan', name: 'WAN', tag: 'WAN', conditions: { delayMs: 40, jitterMs: 2, rateMbit: 100 } },
  // Up to a geostationary satellite and back down.
  { id: 'satellite', name: 'Satellite', tag: 'Satellite', conditions: { delayMs: 300, jitterMs: 10, lossPct: 0.1, rateMbit: 25 } },
  // A long-range industrial (900 MHz class) radio at the edge of its range.
  { id: 'radio', name: 'Lossy radio', tag: 'Radio', conditions: { delayMs: 20, jitterMs: 10, lossPct: 3, rateMbit: 1 } },
];

const FIELDS = ['delayMs', 'jitterMs', 'lossPct', 'rateMbit'] as const;

export function sameConditions(a: LinkConditions | undefined, b: LinkConditions | undefined): boolean {
  return FIELDS.every((f) => (a?.[f] || 0) === (b?.[f] || 0));
}

/** The conditions without zero fields; undefined when none are left. */
export function cleanConditions(c: LinkConditions | undefined): LinkConditions | undefined {
  const entries = FIELDS.flatMap((f) => (c?.[f] ? [[f, c[f]] as const] : []));
  return entries.length ? Object.fromEntries(entries) : undefined;
}

export function presetOf(c: LinkConditions | undefined): ConditionPreset | undefined {
  return CONDITION_PRESETS.find((p) => sameConditions(p.conditions, c));
}

/** What a link is set to, as the menus list it: nothing ("lan"), a preset, or other values. */
export type ConditionChoice = 'lan' | ConditionPreset['id'] | 'custom';

/** The choices to pick from; "custom" is reached by typing values. */
export const CONDITION_CHOICES: readonly { id: Exclude<ConditionChoice, 'custom'>; name: string; conditions?: LinkConditions }[] = [
  { id: 'lan', name: 'LAN (no limits)' },
  ...CONDITION_PRESETS,
];

export function choiceOf(c: LinkConditions | undefined): ConditionChoice {
  return cleanConditions(c) ? (presetOf(c)?.id ?? 'custom') : 'lan';
}

/** What the link's label says: "WAN 40 ms", "25 ms · 1% loss · 5 Mbit/s"; undefined without conditions. */
export function conditionsLabel(c: LinkConditions | undefined): string | undefined {
  const preset = presetOf(c);
  if (preset) return `${preset.tag} ${preset.conditions.delayMs} ms`;
  const parts = [
    c?.delayMs ? `${c.delayMs} ms` : null,
    c?.lossPct ? `${c.lossPct}% loss` : null,
    c?.rateMbit ? `${c.rateMbit} Mbit/s` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(' · ') : undefined;
}

function connectionsOf(t: TopologyData): Connection[] {
  return [
    ...t.siteConnections,
    ...t.sites.flatMap((s) => [...s.subnetConnections, ...s.subnets.flatMap((n) => n.connections)]),
  ];
}

/** Connections of both topologies whose conditions differ, with `next`'s (null: none). */
export function conditionChanges(prev: TopologyData, next: TopologyData): Record<string, LinkConditions | null> {
  const before = new Map(connectionsOf(prev).map((c) => [c.id, c]));
  const out: Record<string, LinkConditions | null> = {};
  for (const c of connectionsOf(next)) {
    const was = before.get(c.id);
    if (c.id && was && was !== c && !sameConditions(was.conditions, c.conditions)) out[c.id] = cleanConditions(c.conditions) ?? null;
  }
  return out;
}

/** A copy of the topology with those connections' conditions replaced. */
export function withConditions(t: TopologyData, changes: Record<string, LinkConditions | null>): TopologyData {
  const copy = cloneTopology(t);
  for (const c of connectionsOf(copy)) {
    if (!c.id || !(c.id in changes)) continue;
    const next = changes[c.id];
    if (next) c.conditions = next;
    else delete c.conditions;
  }
  return copy;
}
