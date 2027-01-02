import { useEffect, useRef } from 'react';
import { useAppShallow } from '@/store/selectors';
import { ResizableGroup, ResizableHandle, ResizablePanel, usePanelRef, type ResizableGroupProps } from '@/ui';

const MAIN_MIN = 360;
const WIDTH = { sidebar: 272, inspector: 340 };

export interface EditorShellProps {
  topBar: React.ReactNode;
  breadcrumb: React.ReactNode;
  /** Optional strip over the canvas (e.g. images that still need building). It takes its room
   *  from the canvas: the dock, with a terminal someone types in, stays where it is. */
  notice?: React.ReactNode;
  canvas: React.ReactNode;
  sidebar?: React.ReactNode;
  inspector?: React.ReactNode;
  /** Shown above the inspector in the right column while Tutorials, Datasets or Exercises are open
   *  (one at a time; the route passes whichever is open). */
  section?: React.ReactNode;
  dock?: React.ReactNode;
  statusBar?: React.ReactNode;
}

/** The side columns keep the width they were given. Where there is no room for it (the
 *  agent panel beside the editor, a smaller window) they are narrower only while that
 *  lasts. `shown`: which of them there are. */
function useColumnWidths(shown: string) {
  const group = useRef<HTMLDivElement>(null);
  const sidebar = usePanelRef();
  const inspector = usePanelRef();
  const given = useRef({ ...WIDTH });

  useEffect(() => {
    let frame = 0;
    const restore = () => {
      const columns = ([['sidebar', sidebar.current], ['inspector', inspector.current]] as const).flatMap(([id, panel]) => (panel ? [{ panel, px: given.current[id] }] : []));
      const needed = columns.reduce((sum, c) => sum + c.px, MAIN_MIN);
      if ((group.current?.clientWidth ?? 0) < needed) return;
      for (const { panel, px } of columns) if (Math.abs(panel.getSize().inPixels - px) >= 1) panel.resize(px);
    };
    // A frame later: the group has taken in its own new width by then.
    const later = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(restore); };
    const resized = new ResizeObserver(later);
    if (group.current) resized.observe(group.current);
    later();
    return () => { cancelAnimationFrame(frame); resized.disconnect(); };
  }, [shown, sidebar, inspector]);

  const onLayoutChanged: ResizableGroupProps['onLayoutChanged'] = (_, { isUserInteraction }) => {
    if (!isUserInteraction) return;
    given.current.sidebar = sidebar.current?.getSize().inPixels ?? given.current.sidebar;
    given.current.inspector = inspector.current?.getSize().inPixels ?? given.current.inspector;
  };
  return { group, sidebar, inspector, onLayoutChanged };
}

/** Fixed frame: top bar / [sidebar | breadcrumb + canvas + dock | tutorials, datasets or exercises over inspector] / status bar. */
export function EditorShell({ topBar, breadcrumb, notice, canvas, sidebar, inspector, section, dock, statusBar }: EditorShellProps) {
  const { sidebarOpen, inspectorOpen, sectionOpen, dockMode } = useAppShallow((s) => ({
    sidebarOpen: s.sidebarOpen,
    inspectorOpen: s.inspectorOpen,
    sectionOpen: s.tutorialsOpen || s.datasetsOpen || s.exercisesOpen,
    dockMode: s.dockTabs.length === 0 ? 'hidden' : s.dockMinimized ? 'minimized' : 'open',
  }));
  const showSidebar = !!sidebar && sidebarOpen;
  const showInspector = !!inspector && inspectorOpen;
  const showSection = !!section && sectionOpen;
  const columns = useColumnWidths(`${showSidebar} ${showInspector || showSection}`);

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-app text-fg">
      <header className="flex h-12 shrink-0 items-center border-b border-border bg-surface px-2">{topBar}</header>
      <ResizableGroup orientation="horizontal" className="min-h-0 flex-1" elementRef={columns.group} onLayoutChanged={columns.onLayoutChanged}>
        {showSidebar ? (
          <>
            <ResizablePanel id="sidebar" panelRef={columns.sidebar} groupResizeBehavior="preserve-pixel-size" defaultSize={WIDTH.sidebar} minSize={220} maxSize={440}>{sidebar}</ResizablePanel>
            <ResizableHandle id="h-sidebar" />
          </>
        ) : null}
        <ResizablePanel id="main" minSize={MAIN_MIN}>
          <main className="flex h-full min-w-0 flex-col">
            <div className="flex h-9 shrink-0 items-center border-b border-border bg-surface px-2">{breadcrumb}</div>
            <ResizableGroup orientation="vertical" className="min-h-0 flex-1">
              <ResizablePanel id="canvas" minSize={160}>
                <div className="flex h-full flex-col">
                  {notice}
                  <div className="min-h-0 flex-1">{canvas}</div>
                </div>
              </ResizablePanel>
              {dock && dockMode === 'open' ? (
                <>
                  <ResizableHandle id="h-dock" />
                  <ResizablePanel id="dock" defaultSize={280} minSize={120} maxSize="75%">{dock}</ResizablePanel>
                </>
              ) : null}
            </ResizableGroup>
            {dock && dockMode === 'minimized' ? <div className="h-8 shrink-0">{dock}</div> : null}
          </main>
        </ResizablePanel>
        {showInspector || showSection ? (
          <>
            <ResizableHandle id="h-inspector" />
            <ResizablePanel id="inspector" panelRef={columns.inspector} groupResizeBehavior="preserve-pixel-size" defaultSize={WIDTH.inspector} minSize={260} maxSize={640}>
              {/* One structure for every combination, so toggling one section never remounts the other. */}
              <ResizableGroup orientation="vertical" className="min-h-0">
                {showSection ? (
                  <>
                    {/* Id kept from when only Tutorials lived here, so saved sizes survive. */}
                    <ResizablePanel id="tutorials" defaultSize="60%" minSize={160} className="border-l border-border">{section}</ResizablePanel>
                    {showInspector ? <ResizableHandle id="v-right" /> : null}
                  </>
                ) : null}
                {showInspector ? <ResizablePanel id="inspector-body" minSize={120}>{inspector}</ResizablePanel> : null}
              </ResizableGroup>
            </ResizablePanel>
          </>
        ) : null}
      </ResizableGroup>
      {statusBar ? <footer className="flex h-6 shrink-0 items-center border-t border-border bg-surface px-3 text-2xs text-fg-muted">{statusBar}</footer> : null}
    </div>
  );
}
