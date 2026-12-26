// Frontend-owned topology types.
//
// These are the FRONTEND's own view of topology data and are deliberately NOT
// synced with the backend. The backend persists and serves topology `data` as
// opaque JSON (it does not model these fields), so this file can add, rename,
// or drop fields with no backend change. Entities carry an index signature so
// unknown fields coming from the backend round-trip through the editor
// untouched. The set of valid container types is data, served by the backend
// catalog (GET /api/catalog).
//
// Fields the deployment engine reads (backend/domain/plan.py): site/subnet/
// container `id`, container `name`/`type`/`ip`/`image`/`interfaces`/`mirrorTo`,
// subnet `cidr`/`gateway`, connection `from`/`to`/`fromContainer`/`toContainer`/
// `fromInterface`/`toInterface`/`conditions`, and topology `name`. Everything else is editor-only.
import type { components } from '@/api/schema';

export type ContainerType = string;

export interface Position {
  x: number;
  y: number;
}

/** The auto-layout last applied to a scope's children (editor-only), with a
 *  fingerprint of the positions it produced: once anything there moves, is
 *  added or removed, the fingerprint no longer matches and the scope reads as
 *  a custom layout (`canvas/layout/applied.ts`). */
export interface AppliedLayout {
  mode: string;
  footprint: string;
  [key: string]: unknown;
}

/** An extra network interface leg on a container (multi-homing): the node
 *  attaches to another subnet beyond its home, with its own IP there. */
export interface NetworkInterface {
  /** Id of the subnet this leg attaches to (a different subnet in the topology). */
  subnetId: string;
  /** This node's IP on that subnet (must be inside the subnet's CIDR). */
  ip: string;
  [key: string]: unknown;
}

export interface Container {
  id: string;
  name: string;
  type: ContainerType;
  ip: string;
  /** Extra interface legs beyond the home subnet. The home-subnet IP stays in
   *  `ip` (eth0); each leg becomes another addressed interface at deploy time. */
  interfaces?: NetworkInterface[];
  /** HTTP port this node serves a web UI on (process-sim, an HMI console).
   *  Relayed to the browser via GET /topologies/{id}/webui/{node}/. Falls back
   *  to the catalog type's webUiPort when unset. */
  webUiPort?: number;
  /** Open vSwitch switches only: mirror all bridge traffic to this node's port
   *  (SPAN), so a passive IDS on that link sees unicast it would otherwise miss. */
  mirrorTo?: string;
  kind?: string;
  image?: string;
  /** Legacy desired-state field; the engine ignores it and the editor no longer writes it. */
  status?: 'running' | 'stopped' | 'paused';
  config?: Record<string, unknown>;
  metadata?: Record<string, string>;
  /** Environment variables set on this node at deploy time, applied on top of
   *  the image's catalog env (the node's values win). e.g. point a client at a
   *  peer's IP where the lab has no cross-node name resolution. */
  env?: Record<string, string>;
  persistencePaths?: string[];
  /** Canvas position, relative to the enclosing subnet. Filled by normalizeTopology. */
  position?: Position;
  // Unknown fields from the backend pass through untouched (see header).
  [key: string]: unknown;
}

/** Network conditions of a link, each way (`lib/linkConditions.ts`). */
export interface LinkConditions {
  delayMs?: number;
  jitterMs?: number;
  lossPct?: number;
  rateMbit?: number;
}

export interface Connection {
  /** Stable editor id. Always present after normalizeTopology(); optional in
   *  the type only so hand-written/imported JSON without ids still loads. */
  id?: string;
  from: string;
  to: string;
  label?: string;
  fromInterface?: string;
  toInterface?: string;
  fromContainer?: string;
  toContainer?: string;
  /** Delay, jitter, loss and bandwidth; unset = an ordinary link. */
  conditions?: LinkConditions;
  [key: string]: unknown;
}

export interface Subnet {
  id: string;
  name: string;
  cidr: string;
  gateway?: string;
  containers: Container[];
  connections: Connection[];
  /** Canvas position, relative to the enclosing site. */
  position?: Position;
  /** Purdue level override (5, 4, 3.5 = DMZ, 3…0) for the Purdue layout;
   *  unset = inferred from its devices (`lib/purdue.ts`). */
  purdueLevel?: number;
  /** Auto-layout last applied to its devices. */
  layout?: AppliedLayout;
  [key: string]: unknown;
}

export interface Site {
  id: string;
  name: string;
  location: string;
  position: Position;
  subnets: Subnet[];
  subnetConnections: Connection[];
  /** Auto-layout last applied to its subnets. */
  layout?: AppliedLayout;
  [key: string]: unknown;
}

export interface ScriptExecution {
  containerId: string;
  script: string;
  args?: string[];
  // Unknown fields from the backend/old data pass through untouched.
  [key: string]: unknown;
}

export interface AttackPhase {
  id: string;
  name: string;
  description?: string;
  executions: ScriptExecution[];
  [key: string]: unknown;
}

export interface Scenario {
  id: string;
  name: string;
  description?: string;
  phases: AttackPhase[];
  [key: string]: unknown;
}

/** A note in a tutorial, written in Markdown. */
export interface TutorialMarkdownCell {
  id: string;
  kind: 'markdown';
  source: string;
  [key: string]: unknown;
}

/** A command a tutorial types into a node's terminal (its normal dock tab). */
export interface TutorialCommandCell {
  id: string;
  kind: 'command';
  containerId: string;
  command: string;
  /** What the command and its options do (Markdown), reviewed by the author.
   *  It belongs to this command: changing the command removes it. */
  explanation?: string;
  [key: string]: unknown;
}

export type TutorialCell = TutorialMarkdownCell | TutorialCommandCell;

/** A command the lab needs before a tutorial starts (run headless, in order). */
export interface TutorialSetupStep {
  id: string;
  containerId: string;
  command: string;
  [key: string]: unknown;
}

/** Background traffic a tutorial keeps running: every `from` node sends to
 *  every `to` node. `command` rows run a command line on each `from` node (once
 *  per destination, with `{to}` replaced by its IP; once in all when `to` is
 *  empty); `everyday` rows are ordinary requests at random moments to the
 *  services running on the `to` nodes; `iperf3` rows are throughput flows. */
export interface TutorialTraffic {
  id: string;
  label?: string;
  kind: 'command' | 'everyday' | 'iperf3';
  from: string[];
  to: string[];
  command?: string;
  protocol?: 'tcp' | 'udp';
  /** iperf3 target rate per flow, e.g. "1M". */
  bitrate?: string;
  /** What an `everyday` row asks for, and how often. */
  service?: 'web' | 'dns' | 'modbus';
  pace?: 'quiet' | 'normal' | 'busy';
  [key: string]: unknown;
}

/** What "Configure lab" does for a tutorial. */
export interface TutorialSetup {
  steps: TutorialSetupStep[];
  traffic: TutorialTraffic[];
  [key: string]: unknown;
}

/** A notebook of notes and commands, stepped through on the deployed lab.
 *  Editor-only: the backend never reads it; commands run in the browser's terminals
 *  (its setup runs through the scenario and background-run APIs, sent inline). */
export interface Tutorial {
  id: string;
  title: string;
  cells: TutorialCell[];
  setup?: TutorialSetup;
  [key: string]: unknown;
}

// The generated type leaves out fields that have a default; a stored recipe has them all.
type Full<T> = { [K in keyof T]-?: Exclude<T[K], undefined> };
type RawRecipe = components['schemas']['DatasetRecipe'];
export type DatasetBackground = Full<NonNullable<RawRecipe['background']>[number]>;
export type DatasetStep = Full<NonNullable<RawRecipe['steps']>[number]>;
type RawActivity = NonNullable<RawRecipe['activity']>[number];
/** Devices by id, every member of capture groups, every host of subnets. */
export type DatasetTargets = Full<NonNullable<RawActivity['on']>>;
/** One item of the recording's timeline: a command, iperf3 or everyday traffic, or a wait. */
export type DatasetActivity = Omit<Full<RawActivity>, 'on' | 'to' | 'also'> & { on: DatasetTargets; to: DatasetTargets; also: DatasetTargets };
type RawRule = NonNullable<RawRecipe['rules']>[number];
export type DatasetRule = Omit<Full<RawRule>, 'a' | 'b'> & { a: DatasetTargets; b: DatasetTargets };
export type DatasetCapture = Full<NonNullable<RawRecipe['capture']>[number]>;
export type DatasetLabel = Full<NonNullable<RawRecipe['labels']>[number]>;
export type DatasetOptions = Full<NonNullable<RawRecipe['options']>>;
type RawGroup = NonNullable<RawRecipe['groups']>[number];
export type DatasetMembers = Full<NonNullable<RawGroup['members']>>;
export type DatasetFilter = Full<NonNullable<RawGroup['filter']>>;
export type DatasetPeer = DatasetFilter['peers'][number];
export type DatasetProtocol = DatasetFilter['protocols'][number];
/** A capture group: devices captured together into their own folder of the dataset. */
export type DatasetGroup = Omit<Full<RawGroup>, 'members' | 'filter'> & { members: DatasetMembers; filter: DatasetFilter };

/** A dataset recipe, stored exactly as the backend's recording API takes it
 *  (the capture groups, the activity timeline, the labels); the type is
 *  generated from the backend's OpenAPI document. */
export type DatasetRecipe = Omit<Full<RawRecipe>, 'groups' | 'activity' | 'background' | 'steps' | 'rules' | 'capture' | 'labels' | 'options'> & {
  groups: DatasetGroup[];
  activity: DatasetActivity[];
  /** Before the timeline: what ran the whole time, then the steps (the editor turns them into activity). */
  background: DatasetBackground[];
  steps: DatasetStep[];
  rules: DatasetRule[];
  /** Before groups: capture points (the editor turns them into groups). */
  capture: DatasetCapture[];
  labels: DatasetLabel[];
  options: DatasetOptions;
  [key: string]: unknown;
};

/** Editor view preferences stored with the topology. */
export interface TopologyView {
  /** Position-format version; bumped when the coordinate model changes. */
  version?: number;
}

/** A traffic flow saved with the design (editor-only: the backend's run API
 *  takes flows inline). */
export interface SavedFlow {
  id: string;
  client: string; // node id
  server: string; // node id
  protocol: 'tcp' | 'udp';
  direction: 'forward' | 'reverse' | 'bidir';
  bitrate?: string | null;
  parallel?: number;
  length?: number | null;
  [key: string]: unknown;
}

export interface TopologyData {
  name?: string;
  description?: string;
  sites: Site[];
  siteConnections: Connection[];
  scenarios?: Scenario[];
  tutorials?: Tutorial[];
  datasets?: DatasetRecipe[];
  view?: TopologyView;
  /** Traffic flows kept with the design (run from the Traffic panel). */
  traffic?: { flows?: SavedFlow[]; [key: string]: unknown };
  /** Auto-layout last applied to its sites. */
  layout?: AppliedLayout;
  [key: string]: unknown;
}

// An empty topology — the default app state (no bundled demo network).
export const emptyTopology: TopologyData = { sites: [], siteConnections: [] };

export function createEmptyTopology(name?: string): TopologyData {
  return { name, sites: [], siteConnections: [], view: { version: 2 } };
}
