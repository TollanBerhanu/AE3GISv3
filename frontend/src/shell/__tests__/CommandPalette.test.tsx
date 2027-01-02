import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { applyCatalog } from '@/catalog/catalog';
import { AddEntityContext } from '@/features/topology/AddEntityContext';
import { ROOT_SCOPE } from '@/lib/topology';
import { useAppStore } from '@/store';
import { CATALOG } from '@/test/catalogFixture';
import { CommandPalette } from '../CommandPalette';

const S = () => useAppStore.getState();
const onNavigate = vi.fn();

function open() {
  S().setCommandPaletteOpen(true);
  render(
    <MemoryRouter>
      <AddEntityContext value={{ requestAdd: vi.fn(), requestBulkDevices: vi.fn(), requestBulkConnections: vi.fn() }}>
        <CommandPalette scope={ROOT_SCOPE} onNavigate={onNavigate} onSave={vi.fn()} onDeploy={vi.fn()} />
        <section aria-label="Tutorials">steps</section>
        <textarea aria-label="terminal" />
      </AddEntityContext>
    </MemoryRouter>,
  );
}
const type = (value: string) => fireEvent.change(screen.getByRole('combobox'), { target: { value } });
const enter = () => fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });

beforeEach(() => {
  applyCatalog(CATALOG);
  S().newTopology('T');
  const siteId = S().addSite({ name: 'HQ' });
  const subnetId = S().addSubnet({ siteId, name: 'LAN', cidr: '10.0.1.0/24', autoInfra: false })!;
  for (const name of ['Host B2', 'Host B']) S().addContainer({ subnetId, type: 'workstation', name });
  useAppStore.setState({ deployStatus: 'deployed', tutorialsOpen: false });
  onNavigate.mockClear();
});

describe('the command palette', () => {
  it('has a device first when its name was typed, before any action', () => {
    open();
    type('host b');
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent(/^Host B 10/);
    expect(screen.getAllByRole('option', { name: /^Host B 10/ })).toHaveLength(1);
    enter();
    const device = S().topology.sites[0].subnets[0].containers.find((c) => c.name === 'Host B')!;
    expect(S().selection.nodeIds).toEqual([device.id]);
    expect(onNavigate).toHaveBeenCalledOnce();
  });

  it('says that nothing matches only when nothing does', () => {
    open();
    type('zzqx');
    expect(screen.getByText('Nothing matches.')).toBeInTheDocument();
    S().updateContainer(S().topology.sites[0].subnets[0].containers[0].id, { name: 'zzqx' });
    type('ZZQX');
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent(/^zzqx/);
    expect(screen.queryByText('Nothing matches.')).toBeNull();
  });

  it('puts the keyboard in the section it opens', async () => {
    open();
    type('tutorials');
    enter();
    expect(S().tutorialsOpen).toBe(true);
    await waitFor(() => expect(screen.getByRole('region', { name: 'Tutorials' })).toHaveFocus());
  });

  it('gives the keyboard back to where it was, a terminal for one', async () => {
    open();
    act(() => S().setCommandPaletteOpen(false));
    const terminal = screen.getByLabelText('terminal');
    act(() => terminal.focus());
    act(() => S().setCommandPaletteOpen(true));
    await waitFor(() => expect(screen.getByRole('combobox')).toHaveFocus());
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await waitFor(() => expect(terminal).toHaveFocus());
  });
});
