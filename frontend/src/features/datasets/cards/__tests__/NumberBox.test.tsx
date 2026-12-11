import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { NumberBox } from '../NumberBox';

describe('NumberBox', () => {
  it('keeps what is typed until it commits, so a value starting below the minimum can be typed', () => {
    const onChange = vi.fn();
    render(<NumberBox value={5} min={0.1} onChange={onChange} label="Minutes" />);
    const box = screen.getByRole('spinbutton', { name: 'Minutes' });
    fireEvent.change(box, { target: { value: '0' } });
    fireEvent.change(box, { target: { value: '0.' } });
    fireEvent.change(box, { target: { value: '0.5' } });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.blur(box);
    expect(onChange).toHaveBeenCalledWith(0.5);
  });

  it('clamps on Enter and drops an empty entry', () => {
    const onChange = vi.fn();
    render(<NumberBox value={5} min={1} max={10} onChange={onChange} label="N" />);
    const box = screen.getByRole('spinbutton', { name: 'N' });
    fireEvent.change(box, { target: { value: '50' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith(10);
    fireEvent.change(box, { target: { value: '' } });
    fireEvent.blur(box);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(box).toHaveValue(5);
  });
});
