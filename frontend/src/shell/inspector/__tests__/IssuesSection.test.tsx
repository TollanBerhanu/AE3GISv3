import { expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { useAppStore } from '@/store';
import { IssuesSection } from '../IssuesSection';

it('says which device an issue is about, unless the message does', () => {
  const s = useAppStore.getState();
  s.newTopology('T');
  s.addSubnet({ siteId: s.addSite({ name: 'HQ' }), name: 'LAN', cidr: '10.0.1.0/24' });
  const [router, sw] = useAppStore.getState().topology.sites[0].subnets[0].containers;
  const issue = (node_id: string | null, message: string) => ({ severity: 'error', code: 'c', path: null, node_id, message });
  s.setDiagnostics([issue(router.id, 'The image has no shell'), issue(sw.id, `'${sw.name}' has no link`), issue(null, 'No sites')] as never);
  render(<IssuesSection />);
  const rows = screen.getAllByRole('button').map((b) => b.textContent);
  expect(rows.some((r) => r?.startsWith(`${router.name}: The image has no shell`))).toBe(true);
  expect(rows.some((r) => r?.startsWith(`'${sw.name}' has no link`))).toBe(true);
  expect(rows.some((r) => r?.startsWith('No sites'))).toBe(true);
});
