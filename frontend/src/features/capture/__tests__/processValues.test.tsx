import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { PacketSummary } from '@/api/client';
import { useAppStore } from '@/store';
import type { TopologyData } from '@/types/topology';
import { TooltipProvider } from '@/ui';
import { CaptureView } from '../CaptureView';
import { listed, namesByIp, withValues, type ProcessValue } from '../processValues';
import type { CaptureStream } from '../useCaptureStream';

const value = (over: Partial<ProcessValue> = {}): ProcessValue => ({
  device: '10.0.3.50', protocol: 'IEC-104', unit: 1, kind: 'Single point', number: 1001, value: 'On',
  seen_at: 5, before: null, changed_at: null, set_by: null, set_at: null, ...over,
});

const topology = {
  name: 'Plant',
  sites: [{
    id: 's', name: 'S', location: '', subnets: [{
      id: 'n', name: 'OT', cidr: '10.0.3.0/24', connections: [], containers: [
        { id: 'rtu', name: 'rtu', type: 'plc', ip: '10.0.3.50' },
        { id: 'bad', name: 'intruder', type: 'attacker', ip: '10.0.5.10', interfaces: [{ subnetId: 'n', ip: '10.0.3.99' }] },
      ],
    }], subnetConnections: [],
  }],
  siteConnections: [],
} as unknown as TopologyData;

const stream = vi.hoisted(() => ({ current: {} as unknown }));
vi.mock('../useCaptureStream', () => ({ useCaptureStream: () => stream.current }));

const packet = (n: number, info: string, command = false): PacketSummary => ({
  n, ts: n, len: 60, caplen: 60, src: '10.0.3.99', dst: '10.0.3.50', proto: 'IEC-104', sport: 40000, dport: 2404, info, command,
});

describe('process values', () => {
  it('replaces a value by the newer one, and what changed comes first', () => {
    const first = withValues(new Map(), [value({ number: 10 }), value({ number: 9 }), value({ device: '10.0.3.7' })]);
    const then = withValues(first, [value({ number: 10, value: 'Off', before: 'On', changed_at: 6 })]);
    const shown = (values: typeof first) => listed(values).map(({ value: v }) => [v.device, v.number, v.value]);
    expect(shown(first)).toEqual([['10.0.3.7', 1001, 'On'], ['10.0.3.50', 9, 'On'], ['10.0.3.50', 10, 'On']]);
    expect(shown(then)).toEqual([['10.0.3.50', 10, 'Off'], ['10.0.3.7', 1001, 'On'], ['10.0.3.50', 9, 'On']]);
    expect(withValues(then, [])).toBe(then);
  });

  it('knows a device by each of its addresses', () => {
    const names = namesByIp(topology);
    expect([names.get('10.0.3.50'), names.get('10.0.5.10'), names.get('10.0.3.99')]).toEqual(['rtu', 'intruder', 'intruder']);
  });
});

describe('CaptureView', () => {
  const show = (over: Partial<CaptureStream>) => {
    stream.current = { capture: null, status: null, rows: [], values: new Map(), commands: 0, dropped: 0, ended: false, connection: 'open', ...over };
    render(<TooltipProvider><CaptureView jobId="j" /></TooltipProvider>);
  };
  beforeEach(() => useAppStore.setState({ topology, backendId: 't' }));

  it('shows values by name, what they were and who set them', async () => {
    show({
      rows: [packet(1, 'Single command 5001 = Off', true)],
      values: withValues(new Map(), [value({ value: 'Off', before: 'On', changed_at: 4 }), value({ kind: 'Single command', number: 5001, value: 'Off', set_by: '10.0.3.99', set_at: 3 })]),
      commands: 1,
    });
    await userEvent.click(screen.getByRole('tab', { name: 'Values (2)' }));
    const [, command, breaker] = screen.getAllByRole('row');
    expect(command).toHaveTextContent(/rtu station 1Single command 5001Off.*intruder/);
    expect(breaker).toHaveTextContent(/Single point 1001OnOff/);
    await userEvent.type(screen.getByRole('textbox', { name: 'Filter values' }), 'intruder');
    expect(screen.getAllByRole('row')).toHaveLength(2);
  });

  it('can show the commands alone', async () => {
    show({ rows: [packet(1, 'Received'), packet(2, 'Single command 5001 = Off', true)], commands: 1 });
    const table = screen.getByRole('table');
    expect(within(table).getByText('Received')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '1 command' }));
    expect(within(table).queryByText('Received')).toBeNull();
    expect(within(table).getByText('Single command 5001 = Off')).toBeInTheDocument();
  });

  it('says nothing of values on a link without any', () => {
    show({ rows: [packet(1, 'x')] });
    expect(screen.queryByRole('tab')).toBeNull();
  });
});
