import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { TooltipProvider } from '@/ui';
import { ClassBar } from '../ClassBar';
import type { ClassState } from '../useClass';

it('asks before the join code is replaced', () => {
  const cls = { settings: { signup_open: true, join_code: 'r3j2-jfbw' }, busy: null, rotate: vi.fn(), setSignup: vi.fn(), copyCode: vi.fn() } as unknown as ClassState;
  render(<TooltipProvider><ClassBar cls={cls} /></TooltipProvider>);
  fireEvent.click(screen.getByRole('button', { name: 'Class settings' }));
  fireEvent.click(screen.getByRole('button', { name: 'New code' }));
  expect(screen.getByRole('alert')).toHaveTextContent(/stops working at once/);
  expect(cls.rotate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'New code' }));
  fireEvent.click(screen.getByRole('button', { name: 'Replace it' }));
  expect(cls.rotate).toHaveBeenCalledOnce();
});
