import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { Button } from '../Button';

describe('Button', () => {
  it('exposes its variant for themes (default secondary)', () => {
    render(<><Button>Save</Button><Button variant="primary">Deploy</Button></>);
    expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('data-variant', 'secondary');
    expect(screen.getByRole('button', { name: 'Deploy' })).toHaveAttribute('data-variant', 'primary');
  });

  it('keeps the keyboard while it works, and does nothing more', () => {
    const press = vi.fn();
    const sent = vi.fn((e: React.FormEvent) => e.preventDefault());
    const form = (loading: boolean) => <form onSubmit={sent}><Button type="submit" loading={loading} disabled={loading} onClick={press}>Save</Button></form>;
    const view = render(form(false));
    screen.getByRole('button').focus();
    view.rerender(form(true));
    expect(screen.getByRole('button')).toHaveFocus();
    expect(screen.getByRole('button')).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(screen.getByRole('button'));
    expect(press).not.toHaveBeenCalled();
    expect(sent).not.toHaveBeenCalled();
    view.rerender(form(false));
    fireEvent.click(screen.getByRole('button'));
    expect(press).toHaveBeenCalledOnce();
    expect(sent).toHaveBeenCalledOnce();
  });
});
