// All REST/WebSocket calls to the backend. Types come from the backend's
// OpenAPI document (npm run api:types -> ./schema.d.ts), so the backend is the
// typed source of truth for the API; only `TopologyData` is frontend-owned.
import type { components } from './schema';
import type { LinkConditions, TopologyData } from '../types/topology';
import { browserId, getToken, notifyUnauthorized } from './session';

type S = components['schemas'];

export type Diagnostic = S['Diagnostic'];
export type DiagnosticsSummary = S['DiagnosticsSummary'];
export type ValidationResult = S['ValidationResult'];
export type TopologySummary = S['TopologySummary'];
export type TopologyRecord = Omit<S['TopologyRecord'], 'data'> & { data: TopologyData };
export type JobStep = S['JobStep'];
export type Job = S['JobOut'];
export type NodeState = S['NodeState'];
export type Runtime = S['RuntimeOut'];
export type SavedState = S['SavedStateOut'];
export type Checkpoint = S['CheckpointOut'];
/** What a student's copy can take from its lesson, which changed since. */
export type LessonUpdate = S['LessonUpdate'];
/** An exercise as whoever works on it sees it: no checks, no answers. */
export type ExerciseView = S['ExerciseView'];
export type GoalView = S['GoalView'];
/** The whole exercise, for whoever writes it. */
export type ExerciseDetail = S['ExerciseDetail'];
export type ExerciseInput = S['ExerciseIn'];
export type ExerciseGoal = S['ExerciseGoal'];
export type ExerciseValue = S['ExerciseValue'];
export type ExerciseSetup = S['ExerciseSetup'];
export type ExerciseTraffic = S['ExerciseTraffic'];
export type SetupCommand = S['SetupCommand'];
export type NodeCommand = S['NodeCommand'];
export type GoalCheck = S['ReachCheck'] | S['CommandCheck'];
export type CheckResult = S['CheckResultOut'];
export type ExerciseTest = S['ExerciseTestOut'];
/** An AI student's go at an exercise, and its report. */
export type AiTry = S['AiTryOut'];
export type ExerciseProgress = S['ExerciseProgressOut'];
export type StudentProgress = S['StudentProgress'];
export type ProgressTry = S['ProgressTry'];
export type ProgressGoal = S['ProgressGoal'];
export type SubmissionOf = S['SubmissionOf'];
export type TopologyEvent = S['EventOut'];
export type PlanOut = S['PlanOut'];
export type LabsReport = S['LabsReport'];
export type Lab = S['LabOut'];
export type Health = S['HealthOut'];
export type DemoSignIn = S['DemoSignIn'];
export type PresetSummary = S['PresetSummary'];
export type ContextOut = S['ContextOut'];
export type Catalog = S['Catalog'];
export type JobLog = S['JobLogOut'];
export type ImagesReport = S['ImagesReport'];
export type ImageStatus = S['ImageStatusOut'];
export type ImageSource = S['SourceOut'];
export type Registry = S['RegistryOut'];
export type RegistryImage = S['RegistryImageOut'];
export type Activity = S['ActivityOut'];
export type Artifact = S['ArtifactOut'];
export type DeployedInterfaces = S['DeployedInterfacesOut'];
export type OpenTerminal = S['OpenTerminalOut'];
export type DeployedInterface = S['InterfaceOut'];
export type CaptureRequest = S['CaptureRequest'];
export type Capture = S['CaptureOut'];
export type PacketSummary = S['PacketSummaryOut'];
export type PacketPage = S['PacketPageOut'];
export type TrafficRunRequest = S['TrafficRunRequest'];
export type Iperf3Flow = S['Iperf3Flow'];
export type EverydayTraffic = S['EverydayTraffic'];
export type EverydayPair = S['EverydayPairOut'];
export type TrafficRun = S['TrafficRunOut'];
export type FlowSample = S['FlowSampleOut'];
export type TrafficTotals = S['TrafficTotalsOut'];
export type TrafficPattern = S['TrafficPattern'];
export type TrafficSamples = S['TrafficSamplesOut'];
export type ScenarioStepRequest = S['ScenarioStepRequest'];
export type ScenarioRunRequest = S['ScenarioRunRequest'];
export type BackgroundRunRequest = S['BackgroundRunRequest'];
export type BackgroundRun = S['BackgroundRunOut'];
export type BackgroundItem = S['BackgroundItemOut'];
export type ScenarioRun = S['ScenarioRunOut'];
export type ScenarioStepResult = S['ScenarioStepResult'];
export type ScenarioSamples = S['ScenarioSamplesOut'];
export type MonitorRequest = S['MonitorRequest'];
export type Monitor = S['MonitorOut'];
export type NodeSelector = S['NodeSelector'];
export type MonitorSamples = S['MonitorSamplesOut'];
export type SessionUser = S['UserOut'];
export type SignIn = S['SessionOut'];
export type Me = S['MeOut'];
export type Owner = S['OwnerOut'];
export type ClassSettings = S['ClassSettingsOut'];
/** The class at work, as its instructor watches it. */
export type LiveClass = S['LiveClassOut'];
export type LiveStudent = S['LiveStudentOut'];
export type LiveExercise = S['LiveExerciseOut'];
/** What a student's instructor says: messages, a pause. */
export type ClassNow = S['ClassNowOut'];
export type Feedback = S['FeedbackOut'];
export type Student = S['StudentOut'];
export type Students = S['StudentsOut'];
export type Role = SessionUser['role'];
export type StaffRole = S['StaffOut']['role'];
export type StaffMember = S['StaffOut'];
export type StaffCreated = S['StaffCreatedOut'];
export type AgentStatus = S['AgentStatusOut'];
export type AgentChat = S['AgentChatOut'];
export type AgentChatDetail = S['AgentChatDetail'];
export type AgentMessage = S['AgentMessageOut'];
export type AgentContext = S['AgentContext'];
export type AgentStepContext = S['AgentStepContext'];
export type AgentSendResult = S['AgentSendOut'];
export type AgentApproval = S['AgentApprovalOut'];
export type ApiToken = S['ApiTokenOut'];
export type ApiTokenCreated = S['ApiTokenCreated'];
export type DatasetRecipe = S['DatasetRecipe'];
export type DatasetRecordingRequest = S['DatasetRecordingRequest'];
export type DatasetBuildRequest = S['DatasetBuildRequest'];
export type DatasetRecording = S['DatasetRecordingOut'];
export type DatasetBuild = S['DatasetBuildOut'];
export type DatasetFile = S['DatasetFileOut'];
export type DatasetFilterCheck = S['DatasetFilterCheck'];
export type DatasetFilterCheckOut = S['DatasetFilterCheckOut'];

export type ExportFormat = 'labspec' | 'kathara' | 'containerlab';

export class ApiError extends Error {
  status: number;
  code: string;
  /** Extra fields from the error envelope (e.g. `diagnostics`, `current_version`). */
  data: Record<string, unknown>;
  constructor(status: number, message: string, code = 'error', data: Record<string, unknown> = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

/** Nobody answered: offline, or the server is down or restarting. Not a "no". */
export const isUnreachable = (err: unknown): boolean => err instanceof ApiError && err.code === 'unreachable';

/** Readable message for any thrown error. */
export function errorMessage(err: unknown, fallback = 'Something went wrong'): string {
  if (err instanceof ApiError) return err.message || fallback;
  if (err instanceof Error) return err.message || fallback;
  return fallback;
}

// ── Auth token ─────────────────────────────────────────────────────
// With accounts off (the default) the backend needs no token. In classroom
// mode the sign-in's token (api/session.ts) rides every request: as a bearer
// header, and as `?token=` on WebSocket and plain-link URLs (GET only).

/** WebSocket URL with the session token as a query param (browsers can't set
 *  headers on WS upgrades). */
export function wsUrl(path: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const base = `${protocol}//${window.location.host}${path}`;
  const token = getToken();
  return token ? `${base}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}` : base;
}

// ── Transport ──────────────────────────────────────────────────────
const V1 = '/api/v1';

function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function toApiError(res: Response): Promise<ApiError> {
  const text = await res.text().catch(() => '');
  try {
    const body = JSON.parse(text) as { detail?: unknown; code?: string } & Record<string, unknown>;
    const { detail, code, ...rest } = body;
    const message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => (d as { msg?: string }).msg ?? String(d)).join('; ')
          : res.statusText;
    return new ApiError(res.status, message, code ?? 'error', rest);
  } catch {
    // Not from the backend: a proxy saying it can't reach it (a page of HTML, or nothing).
    if ([502, 503, 504].includes(res.status) || (res.status === 500 && !text)) {
      return new ApiError(res.status, "The server isn't answering right now", 'unreachable');
    }
    return new ApiError(res.status, text && !text.trimStart().startsWith('<') ? text : `The server had a problem (${res.status})`);
  }
}

async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(url, { ...init, headers: { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) } })
    .catch((err: unknown) => {
      if (err instanceof Error && err.name === 'AbortError') throw err;
      throw new ApiError(0, "Can't reach the server. Check your connection", 'unreachable');
    });
  if (!res.ok) {
    const err = await toApiError(res);
    // "Sign in required" (not e.g. a wrong password on the login form).
    if (err.status === 401 && err.code === 'unauthorized') notifyUnauthorized();
    throw err;
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

function json(body: unknown, method = 'POST'): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

// ── Accounts ──────────────────────────────────────
export function login(username: string, password: string): Promise<SignIn> {
  return request(`${V1}/auth/login`, json({ username, password }));
}
export function signup(username: string, password: string, joinCode: string): Promise<SignIn> {
  return request(`${V1}/auth/signup`, json({ username, password, join_code: joinCode }));
}
export function logout(): Promise<void> {
  return request(`${V1}/auth/logout`, { method: 'POST' });
}
export function getMe(): Promise<Me> {
  return request(`${V1}/auth/me`);
}
export function changePassword(current: string, next: string): Promise<void> {
  return request(`${V1}/auth/password`, json({ current, new: next }));
}
/** Let a node web-UI iframe authenticate (it cannot send a header): sets a
 *  cookie only the relay accepts. Call before showing one. */
export function issueWebUiCookie(): Promise<void> {
  return request(`${V1}/auth/webui-cookie`, { method: 'POST' });
}
// A class: the caller's own, or (`instructor`, for an admin) that staff member's.
const ofClass = (instructor?: string | null) => (instructor ? `?instructor=${encodeURIComponent(instructor)}` : '');
export function getClassSettings(instructor?: string | null): Promise<ClassSettings> {
  return request(`${V1}/class${ofClass(instructor)}`);
}
export function updateClassSettings(patch: { signup_open?: boolean; rotate_join_code?: boolean; tutor_enabled?: boolean }, instructor?: string | null): Promise<ClassSettings> {
  return request(`${V1}/class${ofClass(instructor)}`, json(patch, 'PUT'));
}
export function listStudents(): Promise<Students> {
  return request(`${V1}/class/students`);
}
export function resetStudentPassword(userId: string): Promise<{ password: string }> {
  return request(`${V1}/class/students/${encodeURIComponent(userId)}/reset-password`, { method: 'POST' });
}
export function removeStudent(userId: string): Promise<void> {
  return request(`${V1}/class/students/${encodeURIComponent(userId)}`, { method: 'DELETE' });
}

// The class at work.
export function getLiveClass(instructor?: string | null): Promise<LiveClass> {
  return request(`${V1}/class/live${ofClass(instructor)}`);
}
export function pauseClass(paused: boolean, instructor?: string | null): Promise<S['ClassPauseOut']> {
  return request(`${V1}/class/live/pause${ofClass(instructor)}`, json({ paused }, 'PUT'));
}
export function stopClassLabs(save: boolean, instructor?: string | null): Promise<S['StopLabsOut']> {
  return request(`${V1}/class/live/stop-labs${ofClass(instructor)}`, json({ save }));
}
export function sayToClass(text: string, studentId?: string | null, instructor?: string | null): Promise<LiveClass> {
  return request(`${V1}/class/live/messages${ofClass(instructor)}`, json({ text, student_id: studentId ?? null }));
}
export function takeBackMessage(id: number, instructor?: string | null): Promise<void> {
  return request(`${V1}/class/live/messages/${id}${ofClass(instructor)}`, { method: 'DELETE' });
}
export function markHelped(userId: string, instructor?: string | null): Promise<void> {
  return request(`${V1}/class/live/help/${encodeURIComponent(userId)}${ofClass(instructor)}`, { method: 'DELETE' });
}
/** A student's side of it. */
export function getClassNow(): Promise<ClassNow> {
  return request(`${V1}/class/now`);
}
export function askForHelp(asking: boolean): Promise<ClassNow> {
  return request(`${V1}/class/now/help`, json({ asking }, 'PUT'));
}
/** They read what their instructor said about a try. */
export function readFeedback({ exercise_id, number, at }: Feedback): Promise<ClassNow> {
  return request(`${V1}/class/now/feedback`, json({ exercise_id, number, until: at }, 'PUT'));
}
/** How far this student is in a tutorial, for their instructor. */
export function followTutorial(title: string, run: number, total: number): Promise<void> {
  return request(`${V1}/class/now/tutorial`, json({ title, run, total }, 'PUT'));
}
/** Staff accounts (admins only). */
export function listStaff(): Promise<StaffMember[]> {
  return request<{ staff: StaffMember[] }>(`${V1}/users`).then((r) => r.staff);
}
export function createStaff(username: string, role: StaffRole): Promise<StaffCreated> {
  return request(`${V1}/users`, json({ username, role }));
}
export function setStaffRole(userId: string, role: StaffRole): Promise<StaffMember> {
  return request(`${V1}/users/${encodeURIComponent(userId)}`, json({ role }, 'PATCH'));
}
export function resetStaffPassword(userId: string): Promise<{ password: string }> {
  return request(`${V1}/users/${encodeURIComponent(userId)}/reset-password`, { method: 'POST' });
}
/** Remove a staff member; their topologies and students go to `transferTo` (default: you). */
export function deleteStaff(userId: string, transferTo?: string): Promise<void> {
  const q = transferTo ? `?transfer_to=${encodeURIComponent(transferTo)}` : '';
  return request(`${V1}/users/${encodeURIComponent(userId)}${q}`, { method: 'DELETE' });
}

// ── Catalog ────────────────────────────────────────────────────────
export function fetchCatalog(): Promise<Catalog> {
  return request(`${V1}/catalog`);
}

// ── Topologies ─────────────────────────────────────────────────────
export function listTopologies(): Promise<TopologySummary[]> {
  return request(`${V1}/topologies`);
}
export function createTopology(name: string, data: TopologyData): Promise<TopologyRecord> {
  return request(`${V1}/topologies`, json({ name, data }));
}
export function getTopology(id: string): Promise<TopologyRecord> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}`);
}
export function updateTopology(id: string, patch: { name?: string; data?: TopologyData; version?: number | null }): Promise<TopologyRecord> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}`, json(patch, 'PUT'));
}
export function deleteTopology(id: string): Promise<void> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}`, { method: 'DELETE' });
}
export async function importJsonTopology(file: File): Promise<TopologyRecord> {
  const form = new FormData();
  form.append('file', file);
  return request(`${V1}/topologies/import-json`, { method: 'POST', body: form });
}
/** A copy for the caller: a student's lesson copy of a published topology
 *  (the one they started, if any), else a duplicate they own. `duplicate`
 *  always makes an unlinked duplicate (it outlives the lesson). */
export function copyTopology(id: string, opts: { duplicate?: boolean } = {}): Promise<TopologyRecord> {
  const q = opts.duplicate ? '?duplicate=true' : '';
  return request(`${V1}/topologies/${encodeURIComponent(id)}/copy${q}`, { method: 'POST' });
}
/** Replace a copy's design with its source's latest (the lab must be down). */
export function resetTopology(id: string): Promise<TopologyRecord> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/reset`, { method: 'POST' });
}
/** Take the lesson's new words into a copy of it, whatever its lab is doing. */
export function takeLessonText(id: string): Promise<TopologyRecord> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/lesson-text`, { method: 'PUT' });
}
/** Publish a topology to students, or stop (instructor). */
export function setPublished(id: string, published: boolean): Promise<TopologyRecord> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/published`, json({ published }, 'PUT'));
}
export function validateTopology(data: TopologyData): Promise<ValidationResult> {
  return request(`${V1}/topologies/validate`, json({ data }));
}
export function getPlan(id: string): Promise<PlanOut> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/plan`);
}
export function getContext(id: string): Promise<ContextOut> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/context`);
}
export function listEvents(id: string, after = 0, limit = 200): Promise<TopologyEvent[]> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/events?after=${after}&limit=${limit}`);
}

/** Fetch a file from the API and hand it to the browser as a download
 *  (named by the server's Content-Disposition, else `fallbackName`). */
export async function downloadUrl(url: string, fallbackName: string): Promise<void> {
  const res = await fetch(url, { headers: authHeaders() });
  if (!res.ok) {
    const err = await toApiError(res);
    if (err.status === 401 && err.code === 'unauthorized') notifyUnauthorized();
    throw err;
  }
  const blob = await res.blob();
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = /filename="?([^";]+)"?/.exec(disposition);
  const a = document.createElement('a');
  const href = URL.createObjectURL(blob);
  a.href = href;
  a.download = match?.[1] ?? fallbackName;
  a.click();
  URL.revokeObjectURL(href);
}

/** Fetch an export and hand it to the browser as a download. */
export function downloadExport(id: string, format: ExportFormat): Promise<void> {
  return downloadUrl(
    `${V1}/topologies/${encodeURIComponent(id)}/export?format=${format}`,
    `topology.${format === 'labspec' ? 'json' : 'zip'}`,
  );
}

// ── Deployment (jobs) ──────────────────────────────────────────────
export function deployTopology(id: string): Promise<Job> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/deploy`, { method: 'POST' });
}
/** `save`: commit every node's filesystem first; the next deploy resumes from it.
 *  `reset`: a copy of a lesson then starts again from the lesson as it is now. */
export function destroyTopology(id: string, opts: { save?: boolean; reset?: boolean } = {}): Promise<Job> {
  const q = opts.reset ? '?reset=true' : opts.save ? '?save=true' : '';
  return request(`${V1}/topologies/${encodeURIComponent(id)}/destroy${q}`, { method: 'POST' });
}
/** Forget a topology's saved lab state: the next deploy starts fresh. */
export function discardSavedState(id: string): Promise<void> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/saved-state`, { method: 'DELETE' });
}
/** Save the conditions of some links (null: none), and nothing else of the
 *  design; a running lab gets them at once. */
export function setLinkConditions(id: string, connections: Record<string, LinkConditions | null>): Promise<S['LinkConditionsOut']> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/link-conditions`, json({ connections }, 'PUT'));
}
export function getRuntime(id: string): Promise<Runtime> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/runtime`);
}
/** What ran on a topology, the newest first. */
export function listTopologyJobs(id: string, kinds: readonly string[]): Promise<Job[]> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/jobs?${new URLSearchParams(kinds.map((k) => ['kind', k]))}`);
}
export function getJob(jobId: string): Promise<Job> {
  return request(`${V1}/jobs/${encodeURIComponent(jobId)}`);
}
/** A line-aligned slice of a job's log; omit `offset` to read the tail. */
export function getJobLog(jobId: string, offset?: number, limit?: number): Promise<JobLog> {
  const q = new URLSearchParams();
  if (offset !== undefined) q.set('offset', String(offset));
  if (limit !== undefined) q.set('limit', String(limit));
  const qs = q.toString();
  return request(`${V1}/jobs/${encodeURIComponent(jobId)}/log${qs ? `?${qs}` : ''}`);
}
export function cancelJob(jobId: string): Promise<Job> {
  return request(`${V1}/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
}
/** Stop an open-ended job (capture, traffic run): it keeps what it recorded. */
export function stopJob(jobId: string): Promise<Job> {
  return request(`${V1}/jobs/${encodeURIComponent(jobId)}/stop`, { method: 'POST' });
}
/** A topology's named checkpoints, newest first. */
export function listCheckpoints(id: string): Promise<Checkpoint[]> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/checkpoints`);
}
/** Save the running lab under a name; it keeps running. */
export function saveCheckpoint(id: string, name: string): Promise<Job> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/checkpoints`, json({ name }));
}
/** Go back to a checkpoint: the lab is redeployed from it. `save` first keeps the
 *  current state as a checkpoint of its own. */
export function restoreCheckpoint(id: string, checkpointId: string, opts: { save?: boolean } = {}): Promise<Job> {
  const q = opts.save ? '?save=true' : '';
  return request(`${V1}/topologies/${encodeURIComponent(id)}/checkpoints/${encodeURIComponent(checkpointId)}/restore${q}`, { method: 'POST' });
}
export function deleteCheckpoint(id: string, checkpointId: string): Promise<void> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/checkpoints/${encodeURIComponent(checkpointId)}`, { method: 'DELETE' });
}

// ── Exercises ─────────────────────────────────────
const exercisesOf = (topologyId: string) => `${V1}/topologies/${encodeURIComponent(topologyId)}/exercises`;
const exerciseAt = (topologyId: string, id: string) => `${exercisesOf(topologyId)}/${encodeURIComponent(id)}`;
/** A topology's exercises (a lesson copy's: the lesson's) with its owner's current try. */
export function listExercises(topologyId: string): Promise<ExerciseView[]> {
  return request(exercisesOf(topologyId));
}
export function getExercise(topologyId: string, id: string): Promise<ExerciseView> {
  return request(exerciseAt(topologyId, id));
}
/** Start the clock (after a lab setup, if it has one), or start over after submitting. */
export function startExercise(topologyId: string, id: string): Promise<ExerciseView> {
  return request(`${exerciseAt(topologyId, id)}/start`, { method: 'POST' });
}
/** Check the lab goals that aren't met; `busy` until it is done. */
export function checkExercise(topologyId: string, id: string): Promise<ExerciseView> {
  return request(`${exerciseAt(topologyId, id)}/check`, { method: 'POST' });
}
/** `keepalive`: sent even as the page goes away. A server that hangs counts as
 *  unreachable: whoever waits for this to be saved gets to try again. */
export function answerGoal(topologyId: string, id: string, goalId: string, answer: string, keepalive = false): Promise<ExerciseView> {
  return request(`${exerciseAt(topologyId, id)}/goals/${encodeURIComponent(goalId)}/answer`, { ...json({ answer }), keepalive, signal: AbortSignal.timeout(15_000) });
}
export function openGoalHint(topologyId: string, id: string, goalId: string): Promise<ExerciseView> {
  return request(`${exerciseAt(topologyId, id)}/goals/${encodeURIComponent(goalId)}/hint`, { method: 'POST' });
}
/** `busy` while the lab is looked at once more; not submitted if that finds a goal
 *  unmet, no longer true or impossible to check, unless `anyway`. */
export function submitExercise(topologyId: string, id: string, anyway: boolean): Promise<ExerciseView> {
  return request(`${exerciseAt(topologyId, id)}/submit`, json({ anyway }));
}
export function createExercise(topologyId: string, exercise: ExerciseInput): Promise<ExerciseDetail> {
  return request(exercisesOf(topologyId), json(exercise));
}
export function getExerciseDetail(id: string): Promise<ExerciseDetail> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}`);
}
export function updateExercise(id: string, exercise: ExerciseInput, version: number): Promise<ExerciseDetail> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}`, json({ ...exercise, version }, 'PUT'));
}
export function deleteExercise(id: string): Promise<void> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}`, { method: 'DELETE' });
}
/** Run one goal's check now on the author's own running lab, saved or not. */
export function tryGoal(topologyId: string, goal: ExerciseGoal, per_student: ExerciseValue[] = []): Promise<CheckResult> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/exercise-check`, json({ goal, per_student }));
}
/** Prove that every goal can be met (setup, then each solution and its check). */
export function testExercise(topologyId: string, exercise: ExerciseInput): Promise<ExerciseTest> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/exercise-test`, json(exercise));
}
export function getExerciseTest(topologyId: string): Promise<ExerciseTest | null> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/exercise-test`);
}
const aiTryOf = (id: string) => `${V1}/exercises/${encodeURIComponent(id)}/ai-try`;
/** The AI student at work on an exercise, else the last one's report (null: none yet). */
export function getAiTry(id: string): Promise<AiTry | null> {
  return request(aiTryOf(id));
}
/** Let one try it, in a lab of its own; the one at work if there is one. */
export function startAiTry(id: string): Promise<AiTry> {
  return request(aiTryOf(id), { method: 'POST' });
}
export function stopAiTry(id: string): Promise<AiTry | null> {
  return request(`${aiTryOf(id)}/stop`, { method: 'POST' });
}
/** Every student of the class with their tries, the first one first. */
export function getExerciseProgress(id: string): Promise<ExerciseProgress> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}/progress`);
}
export function reviewGoal(id: string, userId: string, goalId: string, review: S['GoalReviewIn']): Promise<void> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}/progress/${encodeURIComponent(userId)}/goals/${encodeURIComponent(goalId)}`, json(review, 'PUT'));
}
/** The lab as a student submitted it, as a topology of the caller's own. */
export function openSubmittedLab(id: string, userId: string, number: number): Promise<TopologyRecord> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}/progress/${encodeURIComponent(userId)}/tries/${number}/lab`, { method: 'POST' });
}
export function clearExerciseProgress(id: string, userId: string): Promise<void> {
  return request(`${V1}/exercises/${encodeURIComponent(id)}/progress/${encodeURIComponent(userId)}`, { method: 'DELETE' });
}
export function listArtifacts(jobId: string): Promise<Artifact[]> {
  return request(`${V1}/jobs/${encodeURIComponent(jobId)}/artifacts`);
}
/** A JSON artifact of a job (e.g. a run's run.json). */
export function getArtifactJson<T>(jobId: string, name: string): Promise<T> {
  return request(artifactUrl(jobId, name));
}
export function artifactUrl(jobId: string, name: string): string {
  return `${V1}/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(name)}`;
}
/** The deployed lab's interfaces (what captures can target). */
export function getInterfaces(id: string): Promise<DeployedInterfaces> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/interfaces`);
}
/** A terminal on a device: the shell this browser has there already, else a new one. */
export function execWsPath(id: string, containerId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(id)}/exec/${encodeURIComponent(containerId)}?browser=${browserId()}`;
}
/** The devices this browser has a shell on, and whether a tab shows it now. */
export function getOpenTerminals(id: string): Promise<OpenTerminal[]> {
  return request(`${V1}/topologies/${encodeURIComponent(id)}/terminals?browser=${browserId()}`);
}

// ── Images ─────────────────────────────────────────────────────────
/** Build support, image sources, and the status of every catalog image
 *  (or only those a topology uses). */
export function getImages(topologyId?: string): Promise<ImagesReport> {
  return request(`${V1}/images${topologyId ? `?topology_id=${encodeURIComponent(topologyId)}` : ''}`);
}
/** Start builds (an image already building returns its running job). */
export function buildImages(refs: string[], fresh = false): Promise<Job[]> {
  return request(`${V1}/images/builds`, json({ refs, fresh }));
}
export function syncSource(name: string): Promise<Job> {
  return request(`${V1}/sources/${encodeURIComponent(name)}/sync`, { method: 'POST' });
}

// ── Registries (Docker Hub namespaces whose standard images join the catalog)
/** Add a namespace by Docker Hub URL or name; its first sync starts right away. */
export function addRegistry(url: string): Promise<Registry> {
  return request(`${V1}/registries`, json({ url }));
}
export function syncRegistry(id: string): Promise<Job> {
  return request(`${V1}/registries/${encodeURIComponent(id)}/sync`, { method: 'POST' });
}
export function removeRegistry(id: string): Promise<void> {
  return request(`${V1}/registries/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

// ── Presets ────────────────────────────────────────────────────────
export function listPresets(): Promise<{ presets: PresetSummary[] }> {
  return request(`${V1}/presets`);
}
export function loadPreset(presetId: string): Promise<TopologyRecord> {
  return request(`${V1}/presets/${encodeURIComponent(presetId)}/load`, { method: 'POST' });
}

// ── System ─────────────────────────────────────────────────────────
export function getHealth(): Promise<Health> {
  return request(`${V1}/system/health`);
}
export function listLabs(): Promise<LabsReport> {
  return request(`${V1}/system/labs`);
}
export function reconcileLabs(): Promise<{ reset: number; orphans: number }> {
  return request(`${V1}/system/reconcile`, { method: 'POST' });
}
export function purgeLab(labHash: string): Promise<{ lab_hash: string; topology_id: string | null }> {
  return request(`${V1}/system/labs/${encodeURIComponent(labHash)}/purge`, { method: 'POST' });
}

// ── Packet capture ─────────────────────────────────────────────────
/** Start a capture (or get the one already running on that interface). */
export function startCapture(topologyId: string, body: CaptureRequest): Promise<Capture> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/captures`, json(body));
}
export function listCaptures(topologyId: string, limit = 50): Promise<Capture[]> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/captures?limit=${limit}`);
}
export function getCapture(jobId: string): Promise<Capture> {
  return request(`${V1}/captures/${encodeURIComponent(jobId)}`);
}
export function getPackets(jobId: string, after = 0, limit = 500): Promise<PacketPage> {
  return request(`${V1}/captures/${encodeURIComponent(jobId)}/packets?after=${after}&limit=${limit}`);
}
/** Absolute URL of a capture's pcap; `follow` streams it live (for Wireshark).
 *  With auth on, the token goes in the query so a pasted curl command works. */
export function pcapUrl(jobId: string, follow = false): string {
  const q = new URLSearchParams();
  if (follow) q.set('follow', 'true');
  const token = getToken();
  if (token) q.set('token', token);
  const qs = q.toString();
  return `${window.location.origin}${V1}/captures/${encodeURIComponent(jobId)}/pcap${qs ? `?${qs}` : ''}`;
}

// ── Traffic ────────────────────────────────────────────────────────
export function startTrafficRun(topologyId: string, body: TrafficRunRequest): Promise<TrafficRun> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/traffic/runs`, json(body));
}
export function listTrafficRuns(topologyId: string, limit = 50): Promise<TrafficRun[]> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/traffic/runs?limit=${limit}`);
}
export function getTrafficRun(jobId: string): Promise<TrafficRun> {
  return request(`${V1}/traffic/runs/${encodeURIComponent(jobId)}`);
}
export function trafficExportUrl(jobId: string): string {
  return `${V1}/traffic/runs/${encodeURIComponent(jobId)}/export`;
}

// ── Scenario runner ────────────────────────────────────────────────
export function runScenarioStep(topologyId: string, body: ScenarioStepRequest): Promise<ScenarioRun> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/scenario/steps/run`, json(body));
}
/** Several commands in order as one run (a tutorial's lab setup). */
export function runScenarioSteps(topologyId: string, body: ScenarioRunRequest): Promise<ScenarioRun> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/scenario/run`, json(body));
}
export function runScenarioPhase(topologyId: string, phaseId: string, label = ''): Promise<ScenarioRun> {
  return request(
    `${V1}/topologies/${encodeURIComponent(topologyId)}/scenario/phases/${encodeURIComponent(phaseId)}/run`,
    json({ label }),
  );
}
export function listScenarioRuns(topologyId: string, limit = 50): Promise<ScenarioRun[]> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/scenario/runs?limit=${limit}`);
}
export function getScenarioRun(jobId: string): Promise<ScenarioRun> {
  return request(`${V1}/scenario/runs/${encodeURIComponent(jobId)}`);
}
export function scenarioSamples(jobId: string): Promise<ScenarioSamples> {
  return request(`${V1}/scenario/runs/${encodeURIComponent(jobId)}/samples`);
}
// ── Background runs (a tutorial's background traffic) ──────────────
/** Start commands that keep running in their nodes until stopped (`stopJob`). */
export function startBackgroundRun(topologyId: string, body: BackgroundRunRequest): Promise<BackgroundRun> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/background/runs`, json(body));
}
export function getBackgroundRun(jobId: string): Promise<BackgroundRun> {
  return request(`${V1}/background/runs/${encodeURIComponent(jobId)}`);
}

export function scenarioExportUrl(jobId: string): string {
  return `${V1}/scenario/runs/${encodeURIComponent(jobId)}/export`;
}

// ── Datasets ───────────────────────────────────────────────────────
export function startRecording(topologyId: string, body: DatasetRecordingRequest): Promise<DatasetRecording> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/datasets/recordings`, json(body));
}
export function listRecordings(topologyId: string, limit = 50): Promise<DatasetRecording[]> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/datasets/recordings?limit=${limit}`);
}
export function getRecording(jobId: string): Promise<DatasetRecording> {
  return request(`${V1}/datasets/recordings/${encodeURIComponent(jobId)}`);
}
export function deleteRecording(jobId: string): Promise<void> {
  return request(`${V1}/datasets/recordings/${encodeURIComponent(jobId)}`, { method: 'DELETE' });
}
/** Build (again) from a recording's pcaps; left-out options come from its recipe. */
export function startBuild(recordingId: string, body: DatasetBuildRequest = {}): Promise<DatasetBuild> {
  return request(`${V1}/datasets/recordings/${encodeURIComponent(recordingId)}/builds`, json(body));
}
export function getBuild(jobId: string): Promise<DatasetBuild> {
  return request(`${V1}/datasets/builds/${encodeURIComponent(jobId)}`);
}
/** Compile a recipe group's filter as a recording would, and check it (and a display filter). */
export function checkDatasetFilters(topologyId: string, body: DatasetFilterCheck): Promise<DatasetFilterCheckOut> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/datasets/filters/check`, json(body));
}
/** A plain link to a build's bundle (streamed by the server; the token rides
 *  in the query so the browser downloads it directly, however big): the whole
 *  dataset, one group's (`group`), with or without pcaps, or only its tables. */
export function datasetDownloadHref(buildId: string, pcaps = true, opts: { group?: string; tablesOnly?: boolean } = {}): string {
  const q = new URLSearchParams();
  if (!pcaps) q.set('pcaps', 'false');
  if (opts.group) q.set('group', opts.group);
  if (opts.tablesOnly) q.set('tables_only', 'true');
  const token = getToken();
  if (token) q.set('token', token);
  const qs = q.toString();
  return `${V1}/datasets/builds/${encodeURIComponent(buildId)}/download${qs ? `?${qs}` : ''}`;
}
/** A plain link to one file of a job (a pcap, a table). */
export function artifactHref(url: string): string {
  const token = getToken();
  return token ? `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}` : url;
}

// ── Monitors ───────────────────────────────────────────────────────
export function startMonitor(topologyId: string, body: MonitorRequest): Promise<Monitor> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/monitors`, json(body));
}
export function listMonitors(topologyId: string, limit = 50): Promise<Monitor[]> {
  return request(`${V1}/topologies/${encodeURIComponent(topologyId)}/monitors?limit=${limit}`);
}
export function getMonitor(jobId: string): Promise<Monitor> {
  return request(`${V1}/monitors/${encodeURIComponent(jobId)}`);
}
/** Recorded sweeps; `every` keeps every n-th one (long monitors). */
export function monitorSamples(jobId: string, opts: { since?: number; nodes?: string[]; every?: number; hostOnly?: boolean } = {}): Promise<MonitorSamples> {
  const q = new URLSearchParams();
  if (opts.hostOnly) q.set('host_only', 'true');
  if (opts.since !== undefined) q.set('since', String(opts.since));
  if (opts.nodes?.length) q.set('nodes', opts.nodes.join(','));
  if (opts.every && opts.every > 1) q.set('every', String(opts.every));
  const qs = q.toString();
  return request(`${V1}/monitors/${encodeURIComponent(jobId)}/samples${qs ? `?${qs}` : ''}`);
}
export function monitorExportUrl(jobId: string): string {
  return `${V1}/monitors/${encodeURIComponent(jobId)}/export`;
}

// ── Live channels (WebSocket paths; open with `wsUrl`) ─────────────
export function captureWsPath(topologyId: string, jobId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/captures/${encodeURIComponent(jobId)}`;
}
export function trafficWsPath(topologyId: string, jobId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/traffic/${encodeURIComponent(jobId)}`;
}
/** ``pins``: nodes whose rows a partial sweep (a lab over the live limit) should carry too. */
export function monitorWsPath(topologyId: string, jobId: string, pins: readonly string[] = []): string {
  const path = `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/monitors/${encodeURIComponent(jobId)}`;
  return pins.length ? `${path}?pins=${encodeURIComponent(pins.join(','))}` : path;
}
/** Relay URL for a node's own web UI (an iframe src). Served through the same
 *  /api proxy, so it works in dev and prod without a host port. */
export function webUiUrl(topologyId: string, nodeId: string): string {
  return `${V1}/topologies/${encodeURIComponent(topologyId)}/webui/${encodeURIComponent(nodeId)}/`;
}
/** The live lab view: links carrying traffic and what runs in each node. */
export function pulseWsPath(topologyId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/pulse`;
}
/** A dataset recording or build, live. */
export function datasetWsPath(topologyId: string, jobId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/datasets/${encodeURIComponent(jobId)}`;
}
export function scenarioWsPath(topologyId: string, jobId: string): string {
  return `${V1}/topologies/ws/${encodeURIComponent(topologyId)}/scenario/${encodeURIComponent(jobId)}`;
}

// ── The agent ─────────────────────────────────────
export function getAgentStatus(): Promise<AgentStatus> {
  return request(`${V1}/agent/status`);
}
export function listAgentChats(params: { topologyId?: string; owner?: string } = {}): Promise<AgentChat[]> {
  const q = new URLSearchParams();
  if (params.topologyId) q.set('topology_id', params.topologyId);
  if (params.owner) q.set('owner', params.owner);
  const qs = q.toString();
  return request(`${V1}/agent/chats${qs ? `?${qs}` : ''}`);
}
export function createAgentChat(body: { topology_id?: string | null; title?: string } = {}): Promise<AgentChat> {
  return request(`${V1}/agent/chats`, json(body));
}
export function getAgentChat(chatId: string, after = 0): Promise<AgentChatDetail> {
  return request(`${V1}/agent/chats/${encodeURIComponent(chatId)}${after ? `?after=${after}` : ''}`);
}
export function updateAgentChat(chatId: string, patch: { title?: string; auto_approve?: boolean }): Promise<AgentChat> {
  return request(`${V1}/agent/chats/${encodeURIComponent(chatId)}`, json(patch, 'PATCH'));
}
export function deleteAgentChat(chatId: string): Promise<void> {
  return request(`${V1}/agent/chats/${encodeURIComponent(chatId)}`, { method: 'DELETE' });
}
export function sendAgentMessage(chatId: string, text: string, context?: AgentContext): Promise<AgentSendResult> {
  return request(`${V1}/agent/chats/${encodeURIComponent(chatId)}/messages`, json({ text, context }));
}
/** What a tutorial's command and its options do (Markdown). `before`: the
 *  commands already typed into the same terminal, oldest first. */
export function explainCommand(command: string, before: string[], topologyId?: string | null): Promise<string> {
  return request<S['AgentExplainOut']>(`${V1}/agent/explain`, json({ command, before, topology_id: topologyId ?? null })).then((r) => r.explanation);
}
export function decideAgentApproval(chatId: string, callId: string, approve: boolean): Promise<void> {
  return request(
    `${V1}/agent/chats/${encodeURIComponent(chatId)}/approvals/${encodeURIComponent(callId)}`,
    json({ approve }),
  );
}
export function agentWsPath(chatId: string, jobId: string): string {
  return `${V1}/agent/ws/${encodeURIComponent(chatId)}/${encodeURIComponent(jobId)}`;
}
export function listApiTokens(): Promise<ApiToken[]> {
  return request(`${V1}/auth/tokens`);
}
export function createApiToken(label: string): Promise<ApiTokenCreated> {
  return request(`${V1}/auth/tokens`, json({ label }));
}
export function revokeApiToken(tokenId: string): Promise<void> {
  return request(`${V1}/auth/tokens/${encodeURIComponent(tokenId)}`, { method: 'DELETE' });
}
