import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactFlowProvider } from '@xyflow/react';
import { useCanvasHotkeys, type CanvasHotkeyHandlers } from '../useCanvasHotkeys';

const keys = Object.fromEntries(
  ['deleteSelection', 'duplicateSelection', 'selectAll', 'clearSelection', 'undo', 'redo', 'autoLayout', 'toggleExpandSelection', 'openSelection', 'commandPalette'].map((k) => [k, vi.fn()]),
) as unknown as CanvasHotkeyHandlers;

function Page() {
  useCanvasHotkeys(keys);
  return <><div>canvas</div><section data-own-keys>tutorial</section></>;
}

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
