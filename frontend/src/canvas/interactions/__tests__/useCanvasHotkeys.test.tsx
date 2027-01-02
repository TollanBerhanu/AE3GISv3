import { beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactFlowProvider } from '@xyflow/react';
import { useCanvasHotkeys, type CanvasHotkeyHandlers } from '../useCanvasHotkeys';

const keys = Object.fromEntries(
  ['deleteSelection', 'duplicateSelection', 'selectAll', 'clearSelection', 'undo', 'redo', 'autoLayout', 'toggleExpandSelection', 'openSelection', 'commandPalette'].map((k) => [k, vi.fn()]),
) as unknown as CanvasHotkeyHandlers;

function Page({ panel = true }) {
  useCanvasHotkeys(keys);
  return <><div>canvas</div>{panel ? <section data-own-keys>tutorial</section> : null}</>;
}
beforeEach(() => vi.clearAllMocks());

it('has its keys back when the panel clicked last is closed', () => {
  const { rerender } = render(<ReactFlowProvider><Page /></ReactFlowProvider>);
  fireEvent.pointerDown(screen.getByText('tutorial'));
  rerender(<ReactFlowProvider><Page panel={false} /></ReactFlowProvider>);
  fireEvent.keyDown(document.body, { key: 'Delete' });
  expect(keys.deleteSelection).toHaveBeenCalledOnce();
});

it('leaves what is typed after a click in a panel alone, wherever the focus went', () => {
  render(<ReactFlowProvider><Page /></ReactFlowProvider>);
  const type = (key: string, more = {}) => fireEvent.keyDown(document.body, { key, ...more });
  fireEvent.pointerDown(screen.getByText('tutorial'));
  type('Backspace');
  type('l');
  expect(keys.deleteSelection).not.toHaveBeenCalled();
  expect(keys.autoLayout).not.toHaveBeenCalled();
  type('k', { ctrlKey: true, metaKey: true });
  expect(keys.commandPalette).toHaveBeenCalledOnce();
  fireEvent.pointerDown(screen.getByText('canvas'));
  type('Backspace');
  expect(keys.deleteSelection).toHaveBeenCalledOnce();
});
