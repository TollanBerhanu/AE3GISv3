import { Suspense, lazy, useCallback, useEffect, useMemo, useRef } from 'react';
import { useNavigate, useParams } from 'react-router';
import { editorLocked, useAppStore } from '@/store';
import { ROOT_SCOPE, defaultScopeFor, resolveScope, scopeEquals, scopePath, type Scope } from '@/lib/topology';
import { createNewTopology, deployFresh, deployTopology, exportLab, exportTopologyJson, loadTopology, requestDestroy, saveTopology } from '@/features/deployment/actions';
import { DestroyDialog } from '@/features/deployment/DestroyDialog';
import { useLinkSync } from '@/features/deployment/linkSync';
import { useExercises } from '@/features/exercises/useExercises';
import { useLessonStart } from '@/features/exercises/useLessonStart';
import { useTutorialProgress } from '@/features/tutorials/useTutorialProgress';
import { useServerValidation } from '@/features/deployment/useServerValidation';
import { useStayCurrent } from '@/features/deployment/useStayCurrent';
import { UnsavedChangesGuard } from '@/features/topology/UnsavedChangesGuard';
import { AddEntityProvider } from '@/features/topology/AddEntityProvider';
import { Dock } from '@/features/dock/Dock';
import { PurdueSheet } from '@/features/purdue/PurdueSheet';
import { ImagesSheet } from '@/features/images/ImagesSheet';
import { StartCaptureDialog } from '@/features/capture/StartCaptureDialog';
import { RunsSheet } from '@/features/runs/RunsSheet';
import { VisitBanner } from '@/features/class/now/VisitBanner';
import { RequiredImagesBanner } from '@/features/images/RequiredImagesBanner';
import { NotInLabBanner } from '@/features/deployment/NotInLabBanner';
import { RequiredRegistriesBanner } from '@/features/images/RequiredRegistriesBanner';
import { SourceBanner } from '@/features/topology/SourceBanner';
import { SubmissionBanner } from '@/features/exercises/SubmissionBanner';
import { AgentWorkingBanner } from '@/features/agent/AgentWorkingBanner';
import { TopologyCanvas } from '@/canvas/TopologyCanvas';
import { EditorShell } from '@/shell/EditorShell';
import { TopBar } from '@/shell/TopBar';
import { Breadcrumb } from '@/shell/Breadcrumb';
import { Sidebar } from '@/shell/Sidebar';
import { Inspector } from '@/shell/Inspector';
import { StatusBar } from '@/shell/StatusBar';
import { CommandPalette } from '@/shell/CommandPalette';
import { Spinner } from '@/ui';

// Markdown rendering loads with the first tutorial, not with the editor.
const TutorialsSection = lazy(() => import('@/features/tutorials/TutorialsSection').then((m) => ({ default: m.TutorialsSection })));
const ExercisesSection = lazy(() => import('@/features/exercises/ExercisesSection').then((m) => ({ default: m.ExercisesSection })));
const DatasetsSection = lazy(() => import('@/features/datasets/DatasetsSection').then((m) => ({ default: m.DatasetsSection })));

export function EditorRoute() {
  const { topologyId = 'draft', siteId, subnetId } = useParams();
  const navigate = useNavigate();
  const backendId = useAppStore((s) => s.backendId);
  const topology = useAppStore((s) => s.topology);
  // An agent run is editing this topology: the editor is read-only meanwhile.
  const locked = useAppStore((s) => editorLocked(s));
  const section = useAppStore((s) => (s.datasetsOpen ? 'datasets' : s.exercisesOpen ? 'exercises' : 'tutorials'));
  const inflight = useRef<string | null>(null);
  useServerValidation();
  useLinkSync();
  useExercises();
  useLessonStart();
  useTutorialProgress();

  const isDraft = topologyId === 'draft';
  const ready = isDraft ? backendId === null : backendId === topologyId;
  useStayCurrent(ready ? backendId : null); // not the last one's, which may be deleted by now

  // Make sure the topology in the store matches the URL.
  useEffect(() => {
    if (ready || inflight.current === topologyId) return;
    if (isDraft) {
      createNewTopology();
      return;
    }
    inflight.current = topologyId;
    const openedAtRoot = !siteId;
    void loadTopology(topologyId).then((loaded) => {
      if (inflight.current === topologyId) inflight.current = null;
      if (loaded === undefined) return; // nobody answered: the app waits for the server
      if (!loaded) {
        void navigate('/', { replace: true });
        return;
      }
      // A student who opened a published topology got their own copy.
      if (loaded !== topologyId) {
        void navigate(scopePath(loaded, defaultScopeFor(useAppStore.getState().topology)), { replace: true });
        return;
      }
      // Fresh open at the root URL: jump to the deepest single-child scope.
      if (openedAtRoot) {
        const def = defaultScopeFor(useAppStore.getState().topology);
        if (def.level !== 'root') void navigate(scopePath(topologyId, def), { replace: true });
      }
    });
    // `siteId` is only read at effect time to decide the auto-open; not a trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topologyId, isDraft, ready, navigate]);

  const requested = useMemo<Scope>(
    () => (siteId && subnetId ? { level: 'subnet', siteId, subnetId } : siteId ? { level: 'site', siteId } : ROOT_SCOPE),
    [siteId, subnetId],
  );
  const scope = useMemo(() => (ready ? resolveScope(topology, requested) : requested), [ready, topology, requested]);

  // A stale deep link (deleted site/subnet) falls back up the chain.
  useEffect(() => {
    if (ready && !scopeEquals(scope, requested)) void navigate(scopePath(topologyId, scope), { replace: true });
  }, [ready, scope, requested, topologyId, navigate]);

  const onNavigate = useCallback((s: Scope) => { void navigate(scopePath(topologyId, s)); }, [navigate, topologyId]);

  const save = useCallback(async () => {
    const id = await saveTopology();
    if (id && isDraft) void navigate(scopePath(id, scope), { replace: true });
    return !!id;
  }, [isDraft, navigate, scope]);

  const deploy = async () => {
    if (backendId || (await save())) await deployTopology(); // a new topology is saved first
  };

  if (!ready) {
    return (
      <div className="flex h-full items-center justify-center bg-app">
        <Spinner />
      </div>
    );
  }

  return (
    <AddEntityProvider>
      <EditorShell
        topBar={
          <TopBar
            onSave={() => void save()}
            onExport={exportTopologyJson}
            onExportLab={(f) => void exportLab(f)}
            onDeploy={() => void deploy()}
            onDestroy={requestDestroy}
            onDeployFresh={() => void deployFresh()}
            onLibrary={() => void navigate('/')}
            readOnly={locked}
          />
        }
        breadcrumb={<Breadcrumb scope={scope} onNavigate={onNavigate} />}
        notice={<><AgentWorkingBanner /><VisitBanner /><SourceBanner /><SubmissionBanner /><RequiredRegistriesBanner /><RequiredImagesBanner /><NotInLabBanner /></>}
        sidebar={<Sidebar scope={scope} onNavigate={onNavigate} />}
        canvas={<TopologyCanvas scope={scope} onNavigate={onNavigate} onSave={() => void save()} readOnly={locked} />}
        inspector={<Inspector scope={scope} onNavigate={onNavigate} />}
        section={
          <Suspense fallback={<div className="flex h-full items-center justify-center bg-surface"><Spinner /></div>}>
            {section === 'datasets' ? <DatasetsSection onSave={() => void save()} /> : section === 'exercises' ? <ExercisesSection onSave={() => void save()} /> : <TutorialsSection onSave={() => void save()} />}
          </Suspense>
        }
        dock={<Dock />}
        statusBar={<StatusBar scope={scope} />}
      />
      <PurdueSheet />
      <ImagesSheet />
      <RunsSheet />
      <StartCaptureDialog />
      <CommandPalette scope={scope} onNavigate={onNavigate} onSave={() => void save()} onDeploy={() => void deploy()} />
      <UnsavedChangesGuard onSave={save} />
      <DestroyDialog />
    </AddEntityProvider>
  );
}
