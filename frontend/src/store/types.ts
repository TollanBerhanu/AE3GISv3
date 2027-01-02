import type { StateCreator } from 'zustand';
import type { AttackPhase, Connection, Container, DatasetRecipe, LinkConditions, Position, SavedFlow, Scenario, ScriptExecution, Site, Subnet, TopologyData, Tutorial, TutorialCell, TutorialSetup } from '@/types/topology';
import type { Catalog } from '@/catalog/catalog';
import type { Activity, DemoSignIn, Diagnostic, ImagesReport, Job, LessonUpdate, Owner, SavedState, SessionUser, ExerciseInput, ExerciseView, SubmissionOf } from '@/api/client';
import type { LayoutMode } from '@/canvas/layout';
import type { Scope } from '@/lib/topology';
import type { ThemePref } from '@/app/themes';
import type { IconStyleId } from '@/catalog/icons/registry';
import type { LibraryLayout, LibrarySort } from '@/features/library/model';

export type DeployStatus = 'idle' | 'deploying' | 'deployed' | 'destroying' | 'error';
export type RuntimeStatus = 'running' | 'stopped' | 'paused';
export type Tool = 'select' | 'pan';
export type SidebarTab = 'palette' | 'explorer';

/** A link (by connection id) or a node (optionally one interface of it). */
export type CaptureDialogTarget =
  | { kind: 'link'; connectionId: string }
  | { kind: 'interface'; nodeId: string; interface?: string };

export interface Selection {
  nodeIds: string[];
  edgeIds: string[];
}

export interface AddSiteInput { name: string; location?: string; position?: Position }
export interface AddSubnetInput { siteId: string; name: string; cidr: string; position?: Position; /** Create the gateway router + switch (default true). */ autoInfra?: boolean }
export interface AddContainerInput {
  subnetId: string;
  type: string;
  name?: string;
  ip?: string;
  image?: string;
  position?: Position;
  metadata?: Record<string, string>;
  persistencePaths?: string[];
  config?: Record<string, unknown>;
}
export interface AddConnectionInput { from: string; to: string; label?: string }
/** Editable fields of a tutorial cell; each kind takes its own (source | containerId, command,
 *  explanation: a new command drops the old one's, an empty text removes it). */
export interface TutorialCellPatch { source?: string; containerId?: string; command?: string; explanation?: string }
export interface NodeMove { id: string; position: Position }

export interface TopologySlice {
  topology: TopologyData;
  dirty: boolean;
  /** Reference to the topology object as last saved/loaded; used to recompute `dirty` after undo/redo. */
  savedTopology: TopologyData | null;

  loadTopology: (data: unknown) => void;
  newTopology: (name?: string) => void;
  setTopologyMeta: (meta: { name?: string; description?: string }) => void;
  markClean: () => void;
  /** Those link conditions were saved on their own: only other edits are still unsaved. */
  markConditionsSaved: (changes: Record<string, LinkConditions | null>) => void;
  /** Take the server's copy of the open topology (e.g. the agent edited it) as
   *  one undoable step; the editor is clean afterwards. */
  applyRemoteTopology: (data: unknown) => void;

  addSite: (input: AddSiteInput) => string;
  updateSite: (siteId: string, updates: Partial<Omit<Site, 'id' | 'subnets' | 'subnetConnections'>>) => void;
  addSubnet: (input: AddSubnetInput) => string | null;
  updateSubnet: (subnetId: string, updates: Partial<Omit<Subnet, 'id' | 'containers' | 'connections'>>) => void;
  addContainer: (input: AddContainerInput) => string | null;
  updateContainer: (containerId: string, updates: Partial<Omit<Container, 'id'>>) => void;
  /** Attach a container to another subnet (multi-homing); the leg's IP is the
   *  next free address in that subnet. No-op if already attached or it's home. */
  addInterface: (containerId: string, subnetId: string) => void;
  updateInterfaceIp: (containerId: string, subnetId: string, ip: string) => void;
  removeInterface: (containerId: string, subnetId: string) => void;
  addConnection: (input: AddConnectionInput) => string | null;
  updateConnection: (id: string, updates: Partial<Omit<Connection, 'id'>>) => void;
  deleteNodes: (ids: string[]) => void;
  deleteConnections: (ids: string[]) => void;
  /** Delete nodes and connections in one undoable step. */
  deleteItems: (nodeIds: string[], edgeIds: string[]) => void;
  duplicateNodes: (ids: string[]) => string[];
  moveNodes: (moves: NodeMove[]) => void;
  /** Lay out a scope's children (`sizes`: rendered sizes; `expanded`: defaults to the view's). One undo step. */
  applyLayout: (scope: Scope, mode: LayoutMode, sizes?: ReadonlyMap<string, { width: number; height: number }>, expanded?: Record<string, true>, inside?: boolean) => void;
  /** Replace the traffic flows saved with the design (undoable). */
  setTrafficFlows: (flows: SavedFlow[]) => void;

  // ── Scenarios (classroom step-through; part of the saved design, undoable) ──
  addScenario: (name?: string) => string;
  updateScenario: (scenarioId: string, updates: Partial<Pick<Scenario, 'name' | 'description'>>) => void;
  removeScenario: (scenarioId: string) => void;
  addPhase: (scenarioId: string, name?: string) => string | null;
  updatePhase: (phaseId: string, updates: Partial<Pick<AttackPhase, 'name' | 'description'>>) => void;
  removePhase: (phaseId: string) => void;
  /** Append a step (command on a node) to a phase. */
  addStep: (phaseId: string, step: ScriptExecution) => void;
  updateStep: (phaseId: string, index: number, updates: Partial<ScriptExecution>) => void;
  removeStep: (phaseId: string, index: number) => void;
  /** Reorder a step within its phase. */
  moveStep: (phaseId: string, from: number, to: number) => void;

  // ── Tutorials (notes + commands typed into node terminals; part of the saved design, undoable) ──
  addTutorial: (title?: string) => string;
  updateTutorial: (tutorialId: string, updates: Partial<Pick<Tutorial, 'title'>>) => void;
  removeTutorial: (tutorialId: string) => void;
  /** Copy a tutorial (new ids) right after it; returns the copy's id. */
  duplicateTutorial: (tutorialId: string) => string | null;
  /** Edit a tutorial's lab setup in place (created on first use; one undo step). */
  updateTutorialSetup: (tutorialId: string, recipe: (setup: TutorialSetup) => void) => void;
  /** Insert a cell at `index` (default: the end); returns its id. */
  addTutorialCell: (tutorialId: string, kind: TutorialCell['kind'], index?: number, init?: TutorialCellPatch) => string | null;
  updateTutorialCell: (tutorialId: string, cellId: string, updates: TutorialCellPatch) => void;
  removeTutorialCell: (tutorialId: string, cellId: string) => void;
  moveTutorialCell: (tutorialId: string, from: number, to: number) => void;
  // ── Dataset recipes (part of the saved design, undoable; recorded through the datasets API) ──
  /** Add a recipe (a fresh one, or `recipe` as given); returns its id. */
  addDatasetRecipe: (recipe: DatasetRecipe) => string;
  /** Change a recipe in place (one undo step per call). */
  editDatasetRecipe: (recipeId: string, change: (recipe: DatasetRecipe) => void) => void;
  removeDatasetRecipe: (recipeId: string) => void;
  /** A copy right after it (new ids throughout); returns its id. */
  duplicateDatasetRecipe: (recipeId: string) => string | null;
}

export interface DocumentSlice {
  backendId: string | null;
  backendName: string | null;
  /** Server-side revision of the saved record; sent back on save for conflict detection. */
  version: number | null;
  deployStatus: DeployStatus;
  /** Live container state from the engine, keyed by container id. Never persisted in the topology. */
  containerStatus: Record<string, RuntimeStatus>;
  /** Links of the running lab without the conditions the design gives them, and why, by connection id. */
  linkErrors: Record<string, string>;
  /** The deploy/destroy job currently running on the backend, with its steps. */
  activeJob: Job | null;
  /** The most recent deploy/destroy job once it finished (for its log and steps). */
  lastJob: Job | null;
  /** Backend validation of the current design (errors block deploy). */
  diagnostics: Diagnostic[];
  lastError: string | null;
  /** A save/load/deploy/destroy request is in flight. */
  busy: boolean;
  /** The lab state saved by "save & destroy": the next deploy resumes it. */
  savedState: SavedState | null;
  /** While deployed: when the running lab's deploy finished (ISO, from /runtime). */
  deployedAt: string | null;
  /** The destroy dialog (keep running / save & destroy / destroy) is open. */
  destroyDialogOpen: boolean;
  /** Who owns the loaded topology (null with accounts off). */
  owner: Owner | null;
  /** Students can see it (and open their own copy). */
  published: boolean;
  /** The published topology this one is a student's copy of. */
  sourceId: string | null;
  /** What there is to take from that one, which changed since. */
  lessonUpdate: LessonUpdate | null;
  submission: SubmissionOf | null;

  setBackendInfo: (info: { id: string; name: string; status: string; version?: number }) => void;
  setVersion: (version: number) => void;
  setDeployStatus: (status: DeployStatus, error?: string | null) => void;
  setLinkErrors: (errors: Record<string, string>) => void;
  setContainerStatuses: (statuses: Record<string, RuntimeStatus>) => void;
  clearContainerStatuses: () => void;
  setActiveJob: (job: Job | null) => void;
  setLastJob: (job: Job | null) => void;
  setDiagnostics: (diagnostics: Diagnostic[]) => void;
  clearBackend: () => void;
  setBusy: (busy: boolean) => void;
  setSavedState: (saved: SavedState | null) => void;
  setDeployedAt: (deployedAt: string | null) => void;
  setDestroyDialogOpen: (open: boolean) => void;
  setRecordMeta: (meta: Partial<RecordMeta>) => void;
}

/** The account fields of a topology record (classroom mode). */
export interface RecordMeta {
  owner: Owner | null;
  published: boolean;
  sourceId: string | null;
  lessonUpdate: LessonUpdate | null;
  /** Whose submitted lab this is, when their instructor opened one. */
  submission: SubmissionOf | null;
}

/** unreachable: nobody answered, so who this tab is stays open (and its sign-in kept). */
export type AuthStatus = 'unknown' | 'unreachable' | 'signedOut' | 'signedIn';

/** Who is signed in (classroom mode); see features/auth/actions.ts. Not persisted:
 *  the token lives in api/session.ts. */
export interface AuthSlice {
  /** Accounts are on (classroom mode); null until the backend answered. */
  authRequired: boolean | null;
  /** Students can sign themselves up right now. */
  signupOpen: boolean;
  /** The demo: who a visitor can sign in as. Null: not a demo. */
  demo: DemoSignIn[] | null;
  /** The signed-in caller (an admin while accounts are off). */
  user: SessionUser | null;
  authStatus: AuthStatus;
  setAuth: (patch: Partial<Pick<AuthSlice, 'authRequired' | 'signupOpen' | 'demo' | 'user' | 'authStatus'>>) => void;
}

export interface ViewSlice {
  theme: ThemePref;
  /** Device glyph set (independent of the theme). */
  iconStyle: IconStyleId;
  tool: Tool;
  snapToGrid: boolean;
  showMinimap: boolean;
  layoutMode: LayoutMode;
  sidebarTab: SidebarTab;
  sidebarOpen: boolean;
  inspectorOpen: boolean;
  /** Ids drawn expanded in place (group nodes). Per session, not persisted. */
  expanded: Record<string, true>;
  selection: Selection;
  /** The connection whose conditions the inspector should put the cursor in, once. */
  conditionsFocus: string | null;
  /** Current canvas zoom (for the status bar). */
  zoom: number;
  purdueOpen: boolean;
  commandPaletteOpen: boolean;
  imagesOpen: boolean;
  /** Image ref to select when the Images sheet opens. */
  imagesFocus: string | null;
  /** Palette categories the user collapsed (persisted). */
  collapsedCategories: string[];
  /** The deploy/destroy job details popover (top bar). */
  jobDetailsOpen: boolean;
  /** The checkpoints list (top bar) is open. */
  checkpointsOpen: boolean;
  /** What the "Capture packets" dialog is about to capture (null: closed). */
  captureDialog: CaptureDialogTarget | null;
  /** The captures & traffic runs sheet. */
  runsOpen: boolean;
  /** The library's cards or dense list (persisted). */
  libraryLayout: LibraryLayout;
  /** How library sections are ordered (persisted). */
  librarySort: LibrarySort;

  setConditionsFocus: (connectionId: string | null) => void;
  /** Select a link and open the inspector at its conditions. */
  openLinkConditions: (connectionId: string) => void;
  setZoom: (zoom: number) => void;
  setPurdueOpen: (open: boolean) => void;
  setCommandPaletteOpen: (open: boolean) => void;
  openImages: (focusRef?: string | null) => void;
  setImagesOpen: (open: boolean) => void;
  toggleCategory: (id: string) => void;
  setJobDetailsOpen: (open: boolean) => void;
  setCheckpointsOpen: (open: boolean) => void;
  openCaptureDialog: (target: CaptureDialogTarget) => void;
  closeCaptureDialog: () => void;
  setRunsOpen: (open: boolean) => void;
  setLibraryLayout: (layout: LibraryLayout) => void;
  setLibrarySort: (sort: LibrarySort) => void;
  setTheme: (theme: ThemePref) => void;
  setIconStyle: (iconStyle: IconStyleId) => void;
  setTool: (tool: Tool) => void;
  setSnapToGrid: (on: boolean) => void;
  setShowMinimap: (on: boolean) => void;
  setLayoutMode: (mode: LayoutMode) => void;
  setSidebarTab: (tab: SidebarTab) => void;
  setSidebarOpen: (open: boolean) => void;
  setInspectorOpen: (open: boolean) => void;
  toggleExpanded: (id: string) => void;
  setExpanded: (ids: string[], expanded: boolean) => void;
  collapseAll: () => void;
  setSelection: (selection: Selection) => void;
  selectNodes: (ids: string[]) => void;
  clearSelection: () => void;
}

/** A tab in the bottom dock. Ids are namespaced: term:<container>, cap:<job>, traffic:<job>|traffic:new, monitor:<job>|monitor:new, scenario:<job>|scenario:new. */
export type DockTab =
  | { kind: 'terminal'; id: string; containerId: string; name: string; ip?: string }
  | { kind: 'capture'; id: string; jobId: string; title: string }
  | { kind: 'traffic'; id: string; jobId: string | null; title: string; seed?: { client?: string; nonce: number } }
  | { kind: 'monitor'; id: string; jobId: string | null; title: string; seed?: { nodes?: string[]; nonce: number } }
  | { kind: 'scenario'; id: string; jobId: string | null; title: string; seed?: { phaseId?: string; nonce: number } }
  | { kind: 'webui'; id: string; nodeId: string; title: string }
  | { kind: 'dataset'; id: string; jobId: string; title: string };

export interface DockSlice {
  dockTabs: DockTab[];
  activeDockTabId: string | null;
  dockMinimized: boolean;
  /** The terminal that takes the keyboard as soon as it is shown: one just opened. */
  terminalToFocus: string | null;
  /** Open (or focus, updating it) a tab and show the dock. */
  openDockTab: (tab: DockTab) => void;
  /** Swap a tab for another in place (e.g. a new traffic run once it has a job). */
  replaceDockTab: (id: string, tab: DockTab) => void;
  closeDockTab: (id: string) => void;
  /** Another topology opens: these belong to the one before (`disposeAllSessions` first,
   *  or the terminals' shells end). */
  closeAllDockTabs: () => void;
  /** `focus`: and put the keyboard in it, if it is a terminal. */
  setActiveDockTab: (id: string, opts?: { focus?: boolean }) => void;
  setDockMinimized: (minimized: boolean) => void;
  /** Open a terminal and put the keyboard in it. Not `focus` when one goes on working
   *  somewhere else, as with a tutorial's steps. */
  openTerminal: (container: { id: string; name: string; ip?: string }, opts?: { focus?: boolean }) => void;
  /** Terminals that were still there when the topology opened, as the dock had them. */
  restoreTerminals: (containers: { id: string; name: string; ip?: string }[], as?: { active?: string | null; minimized?: boolean }) => void;
  terminalFocused: () => void;
  closeTerminal: (containerId: string) => void;
}

/** A command cell's last run. `running` and `done` come from the shell's prompt
 *  markers; `sent` means it was typed but the shell can't say how it went (no
 *  markers, or it went into something already running there, e.g. an ssh). */
export interface CellStatus {
  state: 'sent' | 'running' | 'done';
  /** `done` only: the exit code, null when the shell doesn't report one. */
  exit?: number | null;
  /** `done` only: it ended because Stop was pressed (so its exit code is no failure). */
  stopped?: boolean;
}

/** Tutorials UI: which are open as tabs, and which commands ran this session.
 *  Not saved and not undoable; reset when another topology is opened. */
export interface TutorialSlice {
  /** The Tutorials section of the right column is shown. */
  tutorialsOpen: boolean;
  /** Tutorials open as tabs, in tab order. */
  openTutorialIds: string[];
  /** The tab shown; null shows the list of this topology's tutorials. */
  activeTutorialId: string | null;
  /** Tutorials whose Edit toggle is on. */
  editingTutorials: Record<string, true>;
  /** Commands run this session: tutorial id → cell id → when (epoch ms). */
  tutorialProgress: Record<string, Record<string, number>>;
  /** How each command run this session is doing: tutorial id → cell id → status. */
  cellStatus: Record<string, Record<string, CellStatus>>;
  /** Explanations a student asked the tutor for (cell id → the command and its
   *  text): theirs, for this session. An author's are saved with the cell. */
  tutorExplanations: Record<string, { command: string; text: string }>;
  /** The tutor chat opened by a question under a step (cell id → chat id), shown
   *  there for this session. The chat itself is saved like any other. */
  stepChats: Record<string, string>;
  /** Nodes whose terminal is running a command right now (by container id). */
  busyTerminals: Record<string, true>;
  /** What the instructor's last change added or rewrote (by cell id), marked until the
   *  tutorials are closed. */
  rewrittenCells: Record<string, 'new' | 'changed'>;
  setTutorialsOpen: (open: boolean) => void;
  /** Show a tutorial's tab (opening the section), optionally in edit mode. */
  openTutorial: (tutorialId: string, options?: { edit?: boolean }) => void;
  closeTutorial: (tutorialId: string) => void;
  setActiveTutorial: (tutorialId: string | null) => void;
  setTutorialEditing: (tutorialId: string, editing: boolean) => void;
  markCellRun: (tutorialId: string, cellId: string, at?: number) => void;
  setCellStatus: (tutorialId: string, cellId: string, status: CellStatus) => void;
  setTutorExplanation: (cellId: string, explanation: { command: string; text: string }) => void;
  setStepChat: (cellId: string, chatId: string) => void;
  setTerminalBusy: (containerId: string, busy: boolean) => void;
  /** The steps run before this tab was opened (`features/tutorials/useTutorialProgress`). */
  setTutorialProgress: (progress: Record<string, Record<string, number>>, statuses?: Record<string, Record<string, CellStatus>>) => void;
  resetTutorialProgress: (tutorialId: string) => void;
  /** Close every tab and forget progress (another topology was opened). */
  resetTutorialSession: () => void;
}

/** The Datasets section: which recipes are open as tabs. Not saved, not
 *  undoable; reset when another topology is opened. */
export interface DatasetSlice {
  /** The Datasets section of the right column is shown (it takes the Tutorials' place). */
  datasetsOpen: boolean;
  openRecipeIds: string[];
  /** The tab shown; null shows the list of recipes and recordings. */
  activeRecipeId: string | null;
  /** The capture group open for editing in that recipe: the canvas marks its
   *  members, and a canvas selection can be added to it. */
  activeGroupId: string | null;
  /** A group the pointer rests on in the list: the canvas previews it while no group is open. */
  previewGroupId: string | null;
  /** Bumped to ask the canvas to fit its view to the open group's members. */
  groupFocus: number;
  setDatasetsOpen: (open: boolean) => void;
  openRecipe: (recipeId: string) => void;
  closeRecipe: (recipeId: string) => void;
  setActiveRecipe: (recipeId: string | null) => void;
  setActiveGroup: (groupId: string | null) => void;
  setPreviewGroup: (groupId: string | null) => void;
  /** Open a group and fit the canvas to its members. */
  focusGroup: (groupId: string) => void;
  resetDatasetSession: () => void;
}

/** An exercise being written: what is in the form, and what was opened. */
export interface ExerciseDraft {
  /** Null: a new one. */
  id: string | null;
  version: number;
  value: ExerciseInput;
  opened: ExerciseInput;
  /** The agent wrote it, and nobody saved it yet. */
  byAgent?: boolean;
  /** Students who were in the middle of it when it was opened. */
  working?: number;
}

/** The Exercises section. The exercises are the server's (never the saved
 *  topology's, which students can read): this holds the open topology's as the
 *  caller sees them, and the one being written. */
export interface ExerciseSlice {
  /** The Exercises section of the right column is shown (it takes the Tutorials' place). */
  exercisesOpen: boolean;
  /** Of `exercisesFor`; empty until loaded. */
  exercises: ExerciseView[];
  exercisesFor: string | null;
  /** Server clock minus this one, ms: timers count on the server's. */
  exerciseSkew: number;
  /** The exercise shown; null shows the list. */
  activeExerciseId: string | null;
  exerciseDraft: ExerciseDraft | null;
  setExercisesOpen: (open: boolean) => void;
  setExercises: (topologyId: string, exercises: ExerciseView[]) => void;
  /** A newer view of one of them. */
  putExercise: (topologyId: string, exercise: ExerciseView) => void;
  setActiveExercise: (id: string | null) => void;
  setExerciseDraft: (draft: ExerciseDraft | null) => void;
  editExerciseDraft: (recipe: (exercise: ExerciseInput) => void) => void;
  /** Another topology was opened. */
  resetExerciseSession: () => void;
}

/** Which way a link's traffic flows, relative to its connection's from → to. */
export type TrafficDir = 'fwd' | 'rev' | 'both';

/** Something running in a node (started since the lab was deployed). */
export interface NodeProcess {
  name: string;
  args: string;
}

/** The live lab view, from the backend's collector (`features/pulse`). */
export interface PulseSlice {
  /** off: not watching; unavailable: the collector cannot run on this host. */
  pulseState: 'off' | 'connecting' | 'live' | 'unavailable';
  /** Connections carrying traffic right now (others are absent). Interface
   *  legs are keyed like their canvas edge: `leg:<device>:<subnet>`. */
  linkTraffic: Record<string, TrafficDir>;
  /** Nodes with something running, and what. */
  nodeProcesses: Record<string, NodeProcess[]>;
  setPulseState: (state: PulseSlice['pulseState']) => void;
  setPulse: (links: Record<string, TrafficDir>, nodes: Record<string, NodeProcess[]>) => void;
}

export interface ActivitySlice {
  /** Captures and traffic runs running on the loaded topology (from /runtime). */
  activity: Activity[];
  setActivity: (activity: Activity[]) => void;
}

export interface CatalogSlice {
  catalog: Catalog | null;
  catalogStatus: 'idle' | 'loading' | 'ready' | 'error';
  /** Load once at startup (a no-op once loaded). */
  loadCatalog: () => Promise<void>;
  /** Re-fetch it, e.g. after a registry sync changed its types and images. */
  refreshCatalog: () => Promise<void>;
}

export interface ImagesSlice {
  /** Build support, sources and per-image status (null until first fetched). */
  images: ImagesReport | null;
  imagesError: string | null;
  setImagesReport: (report: ImagesReport | null, error?: string | null) => void;
}

/** A running agent run that is working in a topology: while it is the open
 *  one, the editor is read-only (the agent's edits arrive live). */
export interface AgentLock {
  topologyId: string;
  chatId: string;
  jobId: string;
}

export type AgentListScope = 'all' | 'here' | 'owner';

/** The agent sidebar's frame: open or not, which chat, the editor lock. The
 *  chats themselves (messages, live run state) live in features/agent's own
 *  store: they change with every streamed token. */
export interface AgentSlice {
  agentOpen: boolean;
  agentChatId: string | null;
  /** The panel shows the chat list instead of a chat. */
  agentListing: boolean;
  /** Which chats the list shows: yours, yours on the open topology, or (staff,
   *  on someone else's topology) its owner's there. */
  agentListScope: AgentListScope;
  agentLock: AgentLock | null;
  setAgentOpen: (open: boolean) => void;
  toggleAgent: () => void;
  /** Show a chat (null: a new one), opening the panel and leaving the chat list. */
  openAgentChat: (chatId: string | null) => void;
  setAgentListing: (listing: boolean) => void;
  setAgentListScope: (scope: AgentListScope) => void;
  /** Open the panel on the open topology's owner's chats (a student's, for staff). */
  openOwnerChats: () => void;
  setAgentLock: (lock: AgentLock | null) => void;
}

export type AppState = TopologySlice & DocumentSlice & ViewSlice & DockSlice & TutorialSlice & DatasetSlice & ExerciseSlice & PulseSlice & ActivitySlice & CatalogSlice & ImagesSlice & AuthSlice & AgentSlice;

export type Mutators = [['zustand/devtools', never], ['zustand/persist', unknown], ['temporal', unknown], ['zustand/immer', never]];

export type SliceCreator<T> = StateCreator<AppState, Mutators, [], T>;
