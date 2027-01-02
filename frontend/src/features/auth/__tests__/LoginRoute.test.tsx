import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { LoginRoute } from '@/app/routes/LoginRoute';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';

describe('the sign-in page', () => {
  afterEach(() => {
    cleanup();
    useAppStore.getState().setAuth({ authRequired: null, signupOpen: false, demo: null, user: null, authStatus: 'unknown' });
  });

  it('says what to do about a forgotten password, and what closing the tab does', () => {
    useAppStore.getState().setAuth({ authRequired: true, signupOpen: true, demo: null, user: null, authStatus: 'signedOut' });
    render(<TooltipProvider><MemoryRouter initialEntries={['/login']}><LoginRoute /></MemoryRouter></TooltipProvider>);
    expect(screen.getByText(/Forgot your password\? Ask your instructor for a new one\. Staff ask an admin\./)).toBeInTheDocument();
    expect(screen.getByText('Otherwise closing this tab signs you out.')).toBeInTheDocument();
  });
});
