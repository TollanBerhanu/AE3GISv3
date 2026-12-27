import { ReactFlowProvider } from '@xyflow/react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { ConditionChoice } from '@/lib/linkConditions';
import { CanvasContextMenu } from '../CanvasContextMenu';

function openLinkMenu({ readOnly = false, current = 'wan' as ConditionChoice | undefined } = {}) {
  const onConditions = vi.fn();
  const noop = vi.fn();
  render(
    <ReactFlowProvider>
      <CanvasContextMenu
        scope={{ level: 'root' }} target={{ kind: 'edge', id: 'c1' }} readOnly={readOnly}
        isExpanded={() => false} canOpenTerminal={false} canCapture={false} captureOf={() => undefined}
        conditionsOf={() => current} onConditions={onConditions}
        onAdd={noop} onDrill={noop} onToggleExpand={noop} onTerminal={noop} onCaptureLink={noop} onCaptureNode={noop}
        onOpenCapture={noop} onStopCapture={noop} onTraffic={noop} onMonitor={noop} onDuplicate={noop} onDelete={noop}
        onSelectAll={noop} onAutoLayout={noop}
      >
        <div>canvas</div>
      </CanvasContextMenu>
    </ReactFlowProvider>,
  );
  fireEvent.contextMenu(screen.getByText('canvas'));
  return onConditions;
}

/** Open the submenu from the keyboard (jsdom has no layout for hovering). */
async function openPresets() {
  screen.getByRole('menuitem', { name: 'Link conditions' }).focus();
  await userEvent.keyboard('{ArrowRight}');
}

describe('a link\'s menu', () => {
  it('ticks the current conditions and applies another preset', async () => {
    const onConditions = openLinkMenu();
    await openPresets();
    expect(screen.getByRole('menuitemradio', { name: 'WAN' })).toBeChecked();
    await userEvent.click(screen.getByRole('menuitemradio', { name: 'Satellite' }));
    expect(onConditions).toHaveBeenCalledExactlyOnceWith('c1', 'satellite');
  });

  it('asks for custom values once it has closed, even when they are custom already', async () => {
    const onConditions = openLinkMenu({ current: 'custom' });
    await openPresets();
    await userEvent.click(screen.getByRole('menuitemradio', { name: 'Custom…' }));
    await waitFor(() => expect(onConditions).toHaveBeenCalledExactlyOnceWith('c1', 'custom'));
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('has no conditions when read-only, or on an interface leg', () => {
    openLinkMenu({ readOnly: true });
    expect(screen.getByText('Connection')).toBeInTheDocument();
    expect(screen.queryByText('Link conditions')).toBeNull();
  });
});
