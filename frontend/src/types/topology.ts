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
// `fromInterface`/`toInterface`, and topology `name`. Everything else is editor-only.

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
 *  empty); `iperf3` rows are throughput flows. */
export interface TutorialTraffic {
  id: string;
  label?: string;
  kind: 'command' | 'iperf3';
  from: string[];
  to: string[];
  command?: string;
  protocol?: 'tcp' | 'udp';
  /** iperf3 target rate per flow, e.g. "1M". */
  bitrate?: string;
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

/** Where a dataset recording captures: a link (from one of its ends), one
 *  interface of a node, or every interface of a node. */
export type DatasetTarget =
  | { kind: 'link'; connection_id: string; endpoint?: 'from' | 'to' | null }
  | { kind: 'interface'; node_id: string; interface: string }
  | { kind: 'node'; node_id: string };

export interface DatasetPoint {
  id: string;
  target: DatasetTarget;
  /** A tcpdump/BPF filter (empty: everything). */
  filter?: string;
  /** Keep only the first bytes of each packet (headers), else whole packets. */
  headersOnly?: boolean;
  [key: string]: unknown;
}

export type DatasetBlockKind = 'command' | 'loop' | 'steps' | 'traffic' | 'wait';
export type DatasetLabel = 'attack' | 'benign' | 'none';

/** When a block runs: after the previous stage, or with the previous block
 *  (same stage), `offsetS` later; until its command is done, for `seconds`,
 *  or until the recording ends. */
export interface DatasetTiming {
  start: 'after' | 'with';
  offsetS?: number;
  run: 'done' | 'for' | 'until_end';
  seconds?: number;
  [key: string]: unknown;
}

/** Traffic a block causes beyond its own nodes (e.g. historian → plc tcp/2404
 *  when the attacker drives the historian over ssh). */
export interface DatasetDeclaredFlow {
  id: string;
  from: string;
  to: string;
  protocol: 'tcp' | 'udp' | 'icmp' | 'any';
  port?: number | null;
  [key: string]: unknown;
}

/** Which flows are a block's: started by its origins (default: the nodes its
 *  commands run on) while it runs, narrowed to targets/ports, plus declared flows. */
export interface DatasetAttribution {
  origins?: string[] | null;
  scope?: 'initiated' | 'any';
  targets?: string[];
  /** e.g. "tcp/2404, udp/53". */
  ports?: string;
  flows?: DatasetDeclaredFlow[];
  [key: string]: unknown;
}

export interface DatasetStepRow { id: string; containerId: string; command: string; [key: string]: unknown }

export interface DatasetTrafficFlow {
  id: string;
  client: string;
  server: string;
  protocol: 'tcp' | 'udp';
  /** e.g. "1M"; empty: as fast as the path allows (TCP). */
  bitrate?: string;
  [key: string]: unknown;
}

/** One activity of a recording, with the label its traffic gets. */
export interface DatasetBlock {
  id: string;
  kind: DatasetBlockKind;
  name: string;
  timing: DatasetTiming;
  label: DatasetLabel;
  className?: string;
  attribution?: DatasetAttribution;
  /** command / loop */
  containerId?: string;
  command?: string;
  everyS?: number;
  /** steps (e.g. a scenario phase's, copied in) */
  steps?: DatasetStepRow[];
  phaseName?: string;
  /** traffic */
  flows?: DatasetTrafficFlow[];
  [key: string]: unknown;
}

/** A label for traffic no block starts (an HMI polling its PLC, routing). */
export interface DatasetRule {
  id: string;
  label: 'attack' | 'benign';
  className?: string;
  /** null: any node */
  from?: string[] | null;
  to?: string[] | null;
  protocol: 'tcp' | 'udp' | 'icmp' | 'icmp6' | 'ospf' | 'igmp' | 'any';
  port?: number | null;
  [key: string]: unknown;
}

export interface DatasetLabeling {
  enabled: boolean;
  rules: DatasetRule[];
  guardPreS?: number;
  guardPostS?: number;
  [key: string]: unknown;
}

export interface DatasetOutputs {
  flows: boolean;
  windows: boolean;
  counts: boolean;
  windowS: number;
  formats: ('csv' | 'parquet')[];
  /** First-packets features (NFStream SPLT), 0 = off. */
  splt?: number;
  idleTimeoutS?: number;
  activeTimeoutS?: number;
  [key: string]: unknown;
}

/** A dataset recipe: where to capture, what runs when (each block labelled),
 *  how traffic is labelled, and what to build. Editor-owned like tutorials:
 *  the backend gets it inline when a recording starts. */
export interface DatasetRecipe {
  id: string;
  name: string;
  notes?: string;
  points: DatasetPoint[];
  blocks: DatasetBlock[];
  labeling: DatasetLabeling;
  outputs: DatasetOutputs;
  warmupS?: number;
  tailS?: number;
  /** Seconds of activity; null: until the last finite block ends. */
  durationS?: number | null;
  [key: string]: unknown;
}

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
