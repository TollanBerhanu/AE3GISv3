import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import * as api from '@/api/client';
import { LoginRoute } from '@/app/routes/LoginRoute';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';

const people: api.DemoSignIn[] = [
  { role: 'instructor', username: 'rivera', password: 'pw', about: 'A class' },
  { role: 'student', username: 'alex', password: 'pw', about: 'A lesson' },
];

function open(demo: api.DemoSignIn[] | null) {
  useAppStore.getState().setAuth({ authRequired: true, signupOpen: true, demo, user: null, authStatus: 'signedOut' });
  render(
    <TooltipProvider>
      <MemoryRouter initialEntries={['/login?next=/t/1']}>
        <Routes>
          <Route path="/login" element={<LoginRoute />} />
          <Route path="/t/1" element={<p>the lesson</p>} />
        </Routes>
      </MemoryRouter>
    </TooltipProvider>,
  );
}

describe('the demo on the sign-in page', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useAppStore.getState().setAuth({ authRequired: null, signupOpen: false, demo: null, user: null, authStatus: 'unknown' });
  });

  it('signs a visitor in with one click, and goes where they were headed', async () => {
    const login = vi.spyOn(api, 'login').mockResolvedValue({
      token: 't', expires_at: '', user: { id: 'u', username: 'alex', role: 'student', must_change_password: false, env_managed: false },
    } as api.SignIn);
    open(people);
    fireEvent.click(screen.getByRole('button', { name: /A student/ }));
    await waitFor(() => expect(screen.getByText('the lesson')).toBeTruthy());
    expect(login).toHaveBeenCalledWith('alex', 'pw');
  });

  it('says what went wrong, and lets them try again', async () => {
    vi.spyOn(api, 'login').mockRejectedValue(new Error('No such user'));
    open(people);
    const button = screen.getByRole('button', { name: /An instructor/ });
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('No such user'));
    expect((button as HTMLButtonElement).disabled).toBe(false);
  });

  it('is not there outside the demo', () => {
    open(null);
    expect(screen.queryByText('Look around')).toBeNull();
    expect(screen.getByText('Welcome')).toBeTruthy();
  });
});
