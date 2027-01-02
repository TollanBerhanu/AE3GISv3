import { afterEach, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { UserMenu } from '../UserMenu';

afterEach(() => useAppStore.setState({ authRequired: null, user: null }));

const changePassword = async (env_managed: boolean) => {
  useAppStore.setState({ authRequired: true, user: { id: 'root', username: 'root', role: 'admin', must_change_password: false, env_managed } });
  render(<TooltipProvider><MemoryRouter><UserMenu /></MemoryRouter></TooltipProvider>);
  fireEvent.keyDown(screen.getByRole('button', { name: 'Signed in as root' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Change password…' }));
  return screen.getByRole('dialog', { name: 'Change password' });
};

it('tells the environment’s admin where their password is changed', async () => {
  const dialog = await changePassword(true);
  expect(dialog).toHaveTextContent(/set on the server, not here.*AE3GIS_ADMIN_PASSWORD/);
  expect(dialog.querySelector('input')).toBeNull();
});

it('lets everybody else change it here', async () => {
  const dialog = await changePassword(false);
  expect(dialog.querySelectorAll('input[type=password]').length).toBeGreaterThan(1);
});
