// Everyday traffic (web, DNS, Modbus requests at random moments), as the
// Traffic panel, a tutorial's setup and a dataset recipe describe it.
import type { EverydayPair, EverydayTraffic, NodeSelector } from '@/api/client';

export type Service = EverydayTraffic['service'];
export type Pace = NonNullable<EverydayTraffic['pace']>;

export const SERVICES: { value: Service; label: string }[] = [
  { value: 'web', label: 'Web pages' },
  { value: 'dns', label: 'DNS lookups' },
  { value: 'modbus', label: 'Modbus polling' },
];
export const PACES: { value: Pace; label: string }[] = [
  { value: 'quiet', label: 'Quiet' },
  { value: 'normal', label: 'Normal' },
  { value: 'busy', label: 'Busy' },
];

/** On average, per sender and receiver (the backend's domain/traffic/everyday.PACES). */
const EVERY: Record<Service, { what: string } & Record<Pace, string>> = {
  web: { what: 'A page', quiet: 'minute', normal: '15 seconds', busy: '3 seconds' },
  dns: { what: 'A lookup', quiet: '30 seconds', normal: '8 seconds', busy: 'second' },
  modbus: { what: 'A round of reads', quiet: '10 seconds', normal: '2 seconds', busy: 'half second' },
};
export const paceHint = (service: Service, pace: Pace) => `${EVERY[service].what} about every ${EVERY[service][pace]}`;

export const serviceLabel = (service: Service | undefined) => SERVICES.find((s) => s.value === (service ?? 'web'))!.label;
/** "Web pages · normal". */
export const everydayWhat = (service: Service | undefined, pace: Pace | undefined) => `${serviceLabel(service)} · ${pace ?? 'normal'}`;

/** The Traffic panel's draft. */
export interface EverydayDraft {
  senderSet: 'hosts' | 'pick';
  senders: string[];
  receivers: string[];
  service: Service;
  pace: Pace;
  /** Empty: a new pattern every run. */
  seed: string;
}

export const newEveryday = (): EverydayDraft => ({ senderSet: 'hosts', senders: [], receivers: [], service: 'web', pace: 'normal', seed: '' });

export function toEveryday(d: EverydayDraft, id = 'e1'): EverydayTraffic {
  const senders: string[] | NodeSelector = d.senderSet === 'hosts' ? { roles: ['host'] } : d.senders;
  return { id, senders, receivers: d.receivers, service: d.service, pace: d.pace, seed: d.seed.trim() ? Number(d.seed) : null };
}

/** What stops the draft from running, if anything. `senders`: the running devices that would send. */
export function everydayError(d: EverydayDraft, senders: readonly string[]): string | null {
  if (!d.receivers.length) return 'Pick at least one receiver';
  if (!senders.some((s) => d.receivers.some((r) => r !== s))) return 'Pick a sender other than the receiver';
  if (!/^\d{0,9}$/.test(d.seed.trim())) return 'The seed is a whole number';
  return null;
}

/** Receivers that answered nobody, and why: "PLC 1 doesn't answer: nothing listens on port 502". */
export function silentReceivers(pairs: readonly EverydayPair[], nameOf: (id: string) => string): string[] {
  const answered = new Set(pairs.filter((p) => p.answered).map((p) => p.server));
  const out = new Map<string, string>();
  for (const p of pairs) if (p.requests && p.problem && !answered.has(p.server) && !out.has(p.server)) out.set(p.server, `${nameOf(p.server)} doesn't answer: ${p.problem}`);
  return [...out.values()];
}
