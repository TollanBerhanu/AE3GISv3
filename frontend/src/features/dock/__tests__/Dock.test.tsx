import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';

vi.mock('@/features/terminal/TerminalSession', () => ({
  TerminalSession: ({ name, hintId, onLeave }: { name: string; hintId: string; onLeave: () => void }) => (
    <textarea aria-label={`in ${name}`} aria-describedby={hintId} onKeyDown={onLeave} />
  ),
}));

import { Dock } from '../Dock';

const S = () => useAppStore.getState();
const tab = (name: string | RegExp) => screen.getByRole('tab', { name });
const device = (id: string, name: string, ip: string) => ({ id, name, ip, type: 'pc', position: { x: 0, y: 0 } });

beforeEach(() => {
  S().closeAllDockTabs();
  S().terminalFocused();
  const containers = [device('h1', 'Host A', '10.0.1.2'), device('h2', 'Host B', '10.0.1.3')];
  S().loadTopology({
    sites: [{ id: 's', name: 'S', location: '', position: { x: 0, y: 0 }, subnetConnections: [], subnets: [{ id: 'n', name: 'N', cidr: '10.0.1.0/24', gateway: '', position: { x: 0, y: 0 }, containers, connections: [] }] }],
    siteConnections: [],
  } as never);
  S().openTerminal({ id: 'h1', name: 'Host A', ip: '10.0.1.2' });
  S().openTerminal({ id: 'h2', name: 'Host B', ip: '10.0.1.3' });
  render(<TooltipProvider><Dock /></TooltipProvider>);
});

describe('the dock', () => {
  it('is a tab list: Tab reaches the tab shown, arrows move to the others', async () => {
    expect(tab(/Host B/)).toHaveAttribute('aria-selected', 'true');
    expect([tab(/Host A/).tabIndex, tab(/Host B/).tabIndex]).toEqual([-1, 0]);
    expect(await screen.findByRole('tabpanel', { name: /Host B/ })).toBeInTheDocument();
    tab(/Host B/).focus();
    fireEvent.keyDown(tab(/Host B/), { key: 'ArrowRight' }); // round to the first
    expect(S().activeDockTabId).toBe('term:h1');
    expect(tab(/Host A/)).toHaveFocus();
    fireEvent.keyDown(tab(/Host A/), { key: 'End' });
    expect(tab(/Host B/)).toHaveFocus();
  });

  it('closes a tab with Delete, which goes no further, and moves on to its neighbour', () => {
    const canvas = vi.fn();
    window.addEventListener('keydown', canvas);
    tab(/Host B/).focus();
    fireEvent.keyDown(tab(/Host B/), { key: 'Delete' });
    window.removeEventListener('keydown', canvas);
    expect(canvas).not.toHaveBeenCalled();
    expect(screen.queryByRole('tab', { name: /Host B/ })).toBeNull();
    expect(tab(/Host A/)).toHaveFocus();
  });

  it('says what a close button closes', () => {
    fireEvent.click(screen.getByRole('button', { name: 'Close the terminal on Host A' }));
    expect(S().dockTabs.map((t) => t.id)).toEqual(['term:h2']);
    act(() => S().openDockTab({ kind: 'monitor', id: 'm1', title: 'Monitor', jobId: 'j' }));
    expect(screen.getByRole('button', { name: 'Close Monitor' })).toBeInTheDocument();
  });

  it('goes into the terminal on Enter, and back to its tab on the way out', async () => {
    act(() => S().terminalFocused());
    fireEvent.click(tab(/Host B/), { detail: 0 }); // Enter or Space
    expect([S().terminalToFocus, S().dockMinimized]).toEqual(['term:h2', false]);
    const terminal = await screen.findByLabelText('in Host B');
    expect(terminal).toHaveAccessibleDescription(/leaves the terminal/);
    terminal.focus();
    fireEvent.keyDown(terminal, { key: 'E' });
    expect(tab(/Host B/)).toHaveFocus();
    act(() => S().terminalFocused());
    fireEvent.click(tab(/Host B/), { detail: 1 }); // and on a click, rather than away
    expect([S().terminalToFocus, S().dockMinimized]).toEqual(['term:h2', false]);
    act(() => S().openDockTab({ kind: 'monitor', id: 'm1', title: 'Monitor', jobId: 'j' }));
    fireEvent.click(tab('Monitor'));
    expect(S().dockMinimized).toBe(true);
  });

  it('asks before it closes a terminal something runs in', () => {
    act(() => S().setTerminalBusy('h1', true));
    fireEvent.click(screen.getByRole('button', { name: 'Close the terminal on Host A' }));
    fireEvent.click(screen.getByRole('button', { name: 'Keep it open' }));
    expect(S().dockTabs).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Close the terminal on Host A' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close it' }));
    expect(S().dockTabs.map((t) => t.id)).toEqual(['term:h2']);
    act(() => S().setTerminalBusy('h1', false));
  });

  it('calls a terminal by its device, also once that has another name', async () => {
    act(() => S().updateContainer('h1', { name: 'Web server', ip: '10.0.1.9' }));
    expect(tab(/Web server.*10\.0\.1\.9/)).toBeInTheDocument();
    expect(await screen.findByLabelText('in Web server')).toBeInTheDocument();
    act(() => S().deleteItems(['h1'], []));
    expect(tab(/Host A/)).toBeInTheDocument(); // as it was when it was opened
  });
});
