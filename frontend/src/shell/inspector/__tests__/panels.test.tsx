import { beforeEach, describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router';
import { fireEvent, render, screen } from '@testing-library/react';
import { applyCatalog } from '@/catalog/catalog';
import { useAppStore } from '@/store';
import { CATALOG } from '@/test/catalogFixture';
import { TooltipProvider } from '@/ui';
import { ConnectionPanel, DevicePanel } from '../panels';

const S = () => useAppStore.getState();
const ctx = { scope: { level: 'root' as const }, onNavigate: () => {} };
const show = (ui: React.ReactNode) => render(<MemoryRouter><TooltipProvider>{ui}</TooltipProvider></MemoryRouter>);
const edit = (label: string, value: string) => {
  const box = screen.getByLabelText(label, { selector: 'input' });
  fireEvent.change(box, { target: { value } });
  fireEvent.blur(box);
};

beforeEach(() => { applyCatalog(CATALOG); S().newTopology(); });

describe('the inspector’s fields', () => {
  const site = () => S().topology.sites[0];

  it('go by the labels beside them', () => {
    const subnetId = S().addSubnet({ siteId: S().addSite({ name: 'Plant' }), name: 'IT', cidr: '10.0.5.0/24', autoInfra: false })!;
    S().addContainer({ subnetId, type: 'workstation', name: 'ws1', ip: '10.0.5.10' });
    const subnet = site().subnets[0];
    show(<DevicePanel site={site()} subnet={subnet} container={subnet.containers[0]} ctx={ctx} />);
    expect(screen.getByLabelText('Type')).toBeInTheDocument();
    expect(screen.getByLabelText('Variant')).toBeInTheDocument();
    edit('Name', 'hmi');
    edit('IT', '10.0.5.20');
    expect(site().subnets[0].containers[0]).toMatchObject({ name: 'hmi', ip: '10.0.5.20' });
  });

  it('name the routers a link between two subnets connects', () => {
    const siteId = S().addSite({ name: 'Plant' });
    const [a, b] = ['A', 'B'].map((n, i) => S().addSubnet({ siteId, name: `Net ${n}`, cidr: `10.0.${i}.0/24`, autoInfra: false })!);
    S().addContainer({ subnetId: a, type: 'router', name: 'Router A', ip: '10.0.0.1' });
    S().addContainer({ subnetId: b, type: 'router', name: 'Router B', ip: '10.0.1.1' });
    const id = S().addConnection({ from: a, to: b })!;
    S().updateConnection(id, { fromContainer: undefined, toContainer: undefined }); // as in a file that leaves them out
    show(<ConnectionPanel id={id} />);
    expect(screen.getByText('Router A ↔ Router B')).toBeInTheDocument();
  });

  it('change the link they belong to', () => {
    const subnetId = S().addSubnet({ siteId: S().addSite({ name: 'Plant' }), name: 'IT', cidr: '10.0.5.0/24', autoInfra: false })!;
    const a = S().addContainer({ subnetId, type: 'workstation', name: 'a', ip: '10.0.5.10' })!;
    const b = S().addContainer({ subnetId, type: 'workstation', name: 'b', ip: '10.0.5.11' })!;
    S().addConnection({ from: a, to: b });
    const link = site().subnets[0].connections[0];
    show(<ConnectionPanel id={link.id!} />);
    edit('Label', 'uplink');
    expect(site().subnets[0].connections[0].label).toBe('uplink');
  });
});
