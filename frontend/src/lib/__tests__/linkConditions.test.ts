import { describe, expect, it } from 'vitest';
import type { TopologyData } from '@/types/topology';
import { CONDITION_CHOICES, CONDITION_PRESETS, conditionChanges, conditionsLabel, presetOf, withConditions } from '../linkConditions';

// Not an import: the image is built (and type-checked) from the frontend alone.
const [twoSubnets] = Object.values(import.meta.glob<{ topology: { tutorials: { cells: { source?: string }[] }[] } }>('../../../../backend/presets/two-subnet-demo.json', { eager: true }));

const wan = CONDITION_PRESETS[0].conditions;

function topology(conditions?: TopologyData['siteConnections'][number]['conditions']): TopologyData {
  return {
    sites: [],
    siteConnections: [
      { id: 'c1', from: 'a', to: 'b', ...(conditions ? { conditions } : {}) },
      { id: 'c2', from: 'b', to: 'c' },
    ],
  };
}

describe('link conditions', () => {
  it('labels a link by its preset, or by the values set', () => {
    expect(conditionsLabel(undefined)).toBeUndefined();
    expect(conditionsLabel({})).toBeUndefined();
    expect(CONDITION_PRESETS.map((p) => conditionsLabel(p.conditions))).toEqual(['WAN 40 ms', 'Satellite 300 ms', 'Radio 20 ms']);
    expect(conditionsLabel({ delayMs: 25, lossPct: 1, rateMbit: 5 })).toBe('25 ms · 1% loss · 5 Mbit/s');
  });

  it('recognizes a preset by its values, whatever zeros are stored', () => {
    expect(presetOf({ ...wan, lossPct: 0 })?.id).toBe('wan');
    expect(presetOf({ ...wan, delayMs: 41 })).toBeUndefined();
  });

  it('lists only links whose conditions differ, and applies just those', () => {
    const plain = topology();
    const slow = topology(wan);
    expect(conditionChanges(plain, slow)).toEqual({ c1: wan });
    expect(conditionChanges(slow, plain)).toEqual({ c1: null });
    expect(conditionChanges(plain, topology({ delayMs: 0 }))).toEqual({});
    // A link the other side doesn't have yet is saved with the design, not here.
    expect(conditionChanges({ sites: [], siteConnections: [] }, slow)).toEqual({});
    expect(withConditions(plain, { c1: wan })).toEqual(slow);
    expect(withConditions(slow, { c1: null })).toEqual(plain);
  });
});

it('is called in the first tutorial what the menu calls it', () => {
  const last = twoSubnets.topology.tutorials[0].cells.at(-1)!.source!;
  const names = CONDITION_CHOICES.map((c) => c.name);
  const said = names.filter((n) => last.includes(`*${n}*`)).sort((a, b) => last.indexOf(a) - last.indexOf(b));
  expect(said).toEqual(['Satellite', 'LAN (no limits)']); // on, and off again
});
