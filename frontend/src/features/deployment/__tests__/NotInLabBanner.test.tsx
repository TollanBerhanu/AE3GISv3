import { beforeEach, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import * as api from '@/api/client';
import { TooltipProvider } from '@/ui';
import { useAppStore } from '@/store';
import { NotInLabBanner } from '../NotInLabBanner';

const device = (id: string, name: string) => ({ id, name, ip: '', type: 'workstation', position: { x: 0, y: 0 } });
const S = () => useAppStore.getState();

beforeEach(() => {
  S().loadTopology({
    sites: [{ id: 's', name: 'S', location: '', position: { x: 0, y: 0 }, subnetConnections: [], subnets: [{ id: 'n', name: 'N', cidr: '10.0.1.0/24', gateway: '', position: { x: 0, y: 0 }, containers: [device('a', 'A'), device('b', 'B')], connections: [{ id: 'c1', from: 'a', to: 'b' }] }] }],
    siteConnections: [],
  } as never);
  useAppStore.setState({ backendId: 't1', deployStatus: 'deployed', containerStatus: { a: 'running', b: 'running' } });
  vi.spyOn(api, 'getInterfaces').mockResolvedValue({ deployed: true, mapping: 'deployed', nodes: {}, links: [{ connection_id: 'c1' }] } as never);
});

it('says what was drawn or deleted since the lab was deployed, and nothing otherwise', async () => {
  render(<TooltipProvider><NotInLabBanner /></TooltipProvider>);
  await act(async () => {});
  expect(screen.queryByRole('status')).toBeNull();
  let spare = '';
  act(() => { spare = S().addContainer({ subnetId: 'n', type: 'workstation', name: 'Spare PC' })!; });
  expect(screen.getByRole('status')).toHaveTextContent('Spare PC is not in the running lab. Destroy and deploy it again');
  act(() => S().addConnection({ from: 'a', to: spare })); // goes without saying
  expect(screen.getByRole('status')).toHaveTextContent('Spare PC is not in the running lab.');
  act(() => { S().deleteItems([spare], []); S().addConnection({ from: 'b', to: 'a' }); });
  act(() => S().deleteItems(['b'], []));
  expect(screen.getByRole('status')).toHaveTextContent('1 device you deleted still runs in it.');
  act(() => useAppStore.setState({ deployStatus: 'idle' }));
  expect(screen.queryByRole('status')).toBeNull();
});
