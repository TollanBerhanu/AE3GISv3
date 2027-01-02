import { afterEach, expect, it } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import type { ImagesReport } from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { RequiredRegistriesBanner } from '../RequiredRegistriesBanner';

const S = () => useAppStore.getState();
const report = (...namespaces: string[]) => ({ images: [], sources: [], registries: namespaces.map((namespace) => ({ namespace })) }) as unknown as ImagesReport;

afterEach(() => { S().setImagesReport(null as never); useAppStore.setState({ deployStatus: 'idle' }); });

it('a registry is missing only once the server said so, and only until the lab runs', () => {
  S().newTopology('T');
  const siteId = S().addSite({ name: 'S' });
  const subnetId = S().addSubnet({ siteId, name: 'N', cidr: '10.0.0.0/24', autoInfra: false })!;
  S().addContainer({ subnetId, type: 'plc', name: 'plc', ip: '10.0.0.2', image: 'tollan/plc:latest' });
  render(<TooltipProvider><RequiredRegistriesBanner /></TooltipProvider>);
  expect(screen.queryByRole('status')).not.toBeInTheDocument(); // the report is still on its way
  act(() => S().setImagesReport(report('tollan')));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  act(() => S().setImagesReport(report()));
  expect(screen.getByRole('status')).toHaveTextContent('tollan');
  // Only an admin can add it.
  const as = (role: 'instructor' | 'student') => act(() => useAppStore.setState({ user: { id: role, username: role, role, must_change_password: false, env_managed: false } }));
  as('instructor');
  expect(screen.getByRole('status')).toHaveTextContent('Ask an admin to add it.');
  as('student');
  expect(screen.getByRole('status')).toHaveTextContent('Ask your instructor to add it.');
  act(() => useAppStore.setState({ user: null }));
  act(() => useAppStore.setState({ deployStatus: 'deployed' }));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});
