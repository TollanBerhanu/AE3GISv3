import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import * as api from '@/api/client';
import type { ExerciseView, Job } from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { TopBar } from '../TopBar';

const S = () => useAppStore.getState();
const on = { onSave: vi.fn(), onExport: vi.fn(), onExportLab: vi.fn(), onDeploy: vi.fn(), onDestroy: vi.fn(), onLibrary: vi.fn() };
const show = () => render(<MemoryRouter><TooltipProvider delayDuration={0}><TopBar {...on} /></TooltipProvider></MemoryRouter>);
const deploy = () => screen.getByRole('button', { name: 'Deploy' });

beforeEach(() => {
  vi.clearAllMocks();
  S().newTopology('Test');
  S().clearBackend();
  useAppStore.setState({ authRequired: false, user: null, owner: null, diagnostics: [], containerStatus: {}, exercises: [], exercisesFor: null, tutorialsOpen: false, exercisesOpen: false, jobDetailsOpen: false });
});
afterEach(() => vi.restoreAllMocks());

const withDevices = () => {
  const siteId = S().addSite({ name: 'HQ' });
  S().addSubnet({ siteId, name: 'LAN', cidr: '10.0.1.0/24' });
  return S().topology.sites[0].subnets[0].containers;
};

describe('Deploy', () => {
  it('works on a topology that was never saved, once it has a device', async () => {
    show();
    expect(deploy()).toBeDisabled();
    fireEvent.pointerMove(deploy().parentElement!, { pointerType: 'mouse' });
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Add a device first');
    act(() => void withDevices());
    fireEvent.click(deploy());
    expect(on.onDeploy).toHaveBeenCalledOnce();
  });

  it('says why it is off when there are errors', async () => {
    withDevices();
    S().setDiagnostics([{ severity: 'error', code: 'x', message: 'Bad' }] as never);
    show();
    expect(deploy()).toBeDisabled();
    fireEvent.pointerMove(deploy().parentElement!, { pointerType: 'mouse' });
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Fix 1 issue before deploying');
  });
});

it('says a device is down, which one and what brings it back', () => {
  const [router, sw] = withDevices();
  S().setBackendInfo({ id: 't1', name: 'Test', status: 'deployed', version: 1 } as never);
  useAppStore.setState({ containerStatus: { [router.id]: 'running', [sw.id]: 'running' } });
  show();
  expect(screen.getByRole('button', { name: 'Deployed: details' })).toBeInTheDocument();
  act(() => useAppStore.setState({ containerStatus: { [router.id]: 'running', [sw.id]: 'stopped' } }));
  const badge = screen.getByRole('button', { name: 'Deployed · 1 stopped: details' });
  expect(badge.title).toBe(`Stopped: ${sw.name}. Destroy and deploy the lab to bring it back.`);
});

it('opens the tutorials and exercises a topology has, and offers nothing it has not', () => {
  S().setBackendInfo({ id: 't1', name: 'Test', status: 'idle', version: 1 } as never);
  show();
  expect(screen.queryByRole('button', { name: /tutorial|exercise/i })).not.toBeInTheDocument();
  act(() => {
    useAppStore.setState({ topology: { ...S().topology, tutorials: [{ id: 'a', title: 'Intro', cells: [] }] } as never, exercises: [{ id: 'e1' }, { id: 'e2' }] as ExerciseView[], exercisesFor: 't1' });
  });
  fireEvent.click(screen.getByRole('button', { name: 'Tutorial' }));
  expect(S().tutorialsOpen).toBe(true);
  expect(screen.queryByRole('button', { name: 'Tutorial' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '2 exercises' }));
  expect(S().exercisesOpen).toBe(true);
});

describe('the status details', () => {
  const job = { id: 'j1', kind: 'deploy', status: 'succeeded', steps: [{ name: 'deploy', status: 'succeeded', message: null }], params: {}, created_at: '2026-12-26T10:00:00Z' } as unknown as Job;
  const open = () => fireEvent.click(screen.getByRole('button', { name: /: details$/ }));

  it('after a reload, are the last deploy the server knows of', async () => {
    const list = vi.spyOn(api, 'listTopologyJobs').mockResolvedValue([job]);
    vi.spyOn(api, 'getJobLog').mockResolvedValue({ text: '', offset: 0, size: 0 } as never);
    S().setBackendInfo({ id: 't1', name: 'Test', status: 'deployed', version: 1 } as never);
    show();
    open();
    expect((await within(await screen.findByRole('dialog')).findAllByText(/deploy/i)).length).toBeGreaterThan(0);
    expect(list).toHaveBeenCalledWith('t1', ['deploy', 'destroy', 'restore']);
  });

  it('say so when there was none', async () => {
    vi.spyOn(api, 'listTopologyJobs').mockResolvedValue([]);
    S().setBackendInfo({ id: 't1', name: 'Test', status: 'idle', version: 1 } as never);
    show();
    open();
    expect(await screen.findByText('This lab was never deployed.')).toBeInTheDocument();
  });
});
