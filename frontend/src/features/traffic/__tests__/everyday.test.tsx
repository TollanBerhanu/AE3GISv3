import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { EverydayPair, TrafficRun } from '@/api/client';
import { applyCatalog } from '@/catalog/catalog';
import { useAppStore } from '@/store';
import { CATALOG } from '@/test/catalogFixture';
import { TooltipProvider } from '@/ui';
import { everydayError, everydayWhat, newEveryday, paceHint, silentReceivers, toEveryday } from '../everyday';
import { EverydayTable } from '../EverydayTable';
import { TrafficForm } from '../TrafficForm';

const startTrafficRun = vi.fn();
vi.mock('../actions', () => ({ startTrafficRun: (...args: unknown[]) => startTrafficRun(...args) }));

const S = () => useAppStore.getState();
const pair = (over: Partial<EverydayPair>): EverydayPair => ({ id: 'e1.1', client: 'a', server: 'b', service: 'web', port: 80, requests: 4, answered: 4, bytes: 900, ms: 1.25, problem: null, ...over });

describe('everyday traffic drafts', () => {
  it('turn into a request, with a new pattern every run unless a seed is set', () => {
    const d = { ...newEveryday(), receivers: ['b'] };
    expect(toEveryday(d)).toEqual({ id: 'e1', senders: { roles: ['host'] }, receivers: ['b'], service: 'web', pace: 'normal', seed: null });
    expect(toEveryday({ ...d, senderSet: 'pick', senders: ['a'], service: 'dns', pace: 'busy', seed: '42' })).toMatchObject({ senders: ['a'], service: 'dns', pace: 'busy', seed: 42 });
  });

  it('say what keeps them from running', () => {
    const d = newEveryday();
    expect(everydayError(d, ['a'])).toBe('Pick at least one receiver');
    expect(everydayError({ ...d, receivers: ['a'] }, ['a'])).toMatch(/other than the receiver/);
    expect(everydayError({ ...d, receivers: ['a'] }, ['a', 'b'])).toBeNull();
    expect(everydayError({ ...d, receivers: ['b'], seed: 'x' }, ['a'])).toMatch(/whole number/);
  });

  it('read in words', () => {
    expect(everydayWhat('modbus', 'quiet')).toBe('Modbus polling · quiet');
    expect(everydayWhat(undefined, undefined)).toBe('Web pages · normal');
    expect(paceHint('web', 'normal')).toBe('A page about every 15 seconds');
  });

  it('name only the receivers that answered nobody', () => {
    const pairs = [
      pair({ client: 'a', server: 'b', answered: 0, problem: 'no reply from port 80' }), // but it answered c
      pair({ client: 'c', server: 'b' }),
      pair({ client: 'a', server: 'd', answered: 0, problem: 'nothing listens on port 80' }),
      pair({ client: 'c', server: 'd', answered: 0, problem: 'nothing listens on port 80' }),
    ];
    expect(silentReceivers(pairs, (id) => id.toUpperCase())).toEqual(["D doesn't answer: nothing listens on port 80"]);
  });
});

describe('everyday traffic in the panel', () => {
  beforeEach(() => {
    applyCatalog(CATALOG);
    startTrafficRun.mockReset();
    S().newTopology('Test');
  });

  it('swaps iperf3 settings for a seed, and starts from every host', async () => {
    const siteId = S().addSite({ name: 'S' });
    const sn = S().addSubnet({ siteId, name: 'OT', cidr: '10.0.3.0/24', autoInfra: false })!;
    const hmi = S().addContainer({ subnetId: sn, type: 'workstation', name: 'hmi', ip: '10.0.3.30' })!;
    const web = S().addContainer({ subnetId: sn, type: 'workstation', name: 'web', ip: '10.0.3.50' })!;
    act(() => { useAppStore.setState({ deployStatus: 'deployed', containerStatus: { [hmi]: 'running', [web]: 'running' } }); });
    render(<TooltipProvider><TrafficForm tabId="t" /></TooltipProvider>);
    expect(screen.queryByLabelText('Seed')).toBeNull();

    fireEvent.keyDown(screen.getByRole('combobox', { name: 'How flows are chosen' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('option', { name: 'Everyday traffic' }));
    expect(screen.queryByLabelText('Report interval in seconds')).toBeNull();
    expect(screen.queryByLabelText('Ramp-up in seconds')).toBeNull();
    const start = screen.getByRole('button', { name: /Start run/ });
    expect(start).toBeDisabled();
    expect(screen.getByText('Pick at least one receiver')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('combobox', { name: 'Receivers' }));
    fireEvent.click(await screen.findByRole('option', { name: /web/ }));
    fireEvent.change(screen.getByLabelText('Seed'), { target: { value: '7' } });
    expect(start).toBeEnabled();
    await act(async () => { fireEvent.click(start); });
    expect(startTrafficRun.mock.calls[0][1]).toMatchObject({
      flows: [], patterns: [], duration_s: 30, interval_s: 1, ramp_s: 0,
      everyday: [{ id: 'e1', senders: { roles: ['host'] }, receivers: [web], service: 'web', pace: 'normal', seed: 7 }],
    });
  });

  it('shows each pair, and why one is not answered', () => {
    const run = { everyday: [{ id: 'e1', seed: 48213 }], flows: [{ id: 'e1.1', generator: 'everyday' }, { id: 'e1.2', generator: 'everyday' }] } as unknown as TrafficRun;
    render(<EverydayTable run={run} nameOf={(id) => `node ${id}`} pairs={[pair({}), pair({ id: 'e1.2', server: 'c', answered: 0, bytes: 0, ms: null, problem: 'nothing listens on port 80' })]} />);
    expect(screen.getByText(/seed 48213/)).toBeInTheDocument();
    const rows = screen.getAllByRole('row').slice(1);
    expect(within(rows[0]).getByText('node a → node b')).toBeInTheDocument();
    expect(within(rows[0]).getByText('1.3')).toBeInTheDocument();
    expect(rows[1]).toHaveTextContent('nothing listens on port 80');
  });
});
