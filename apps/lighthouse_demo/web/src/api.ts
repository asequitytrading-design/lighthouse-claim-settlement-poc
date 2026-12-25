// Client for lighthouse-api (/api/*). Chat streams Server-Sent Events from a POST request.
import { PRODUCT } from "./brand";
import type { components } from "./generated/openapi";
import { scopedSignal } from "./lib/abortScope.ts";
import { sendChange } from "./lib/csrf.ts";
import { reportRefused } from "./lib/session.ts";

/** A request body as the API's OpenAPI schema defines it (openapi.json → src/generated/openapi.ts, Q12). A request
 *  model that changes in the API changes this type, so a call that no longer matches fails the build. */
export type RequestBody<K extends keyof components["schemas"]> = components["schemas"][K];
const send = <K extends keyof components["schemas"]>(value: RequestBody<K>): string => JSON.stringify(value);
/** An event of a chat stream: its ``type`` decides which other fields it has. */
export type AgentEvent = { type: string; [key: string]: any };

/** A JSON object whose keys the platform does not fix (record inputs, scorer settings, step details). */
export type JsonObject = Record<string, unknown>;

/** What a saved chat message carries besides its text. */
export type MessageMeta = {
  citations?: { [key: string]: unknown }[];
  usage?: JsonObject;
  guardrails?: string[];
  tools?: { name: string; status: string; summary?: string; latency_ms?: number }[];
};
/** A golden record's expected answer and its labels; the keys beyond these are the use case's own. */
export type Expectations = { expected_fields?: JsonObject; guidelines?: string[]; [key: string]: unknown };
export type RecordTags = { case_id: string; [key: string]: string | undefined };

/** Usage in the last ``hours`` (``/api/usage/summary``). */
export type UsageSummary = {
  hours: number;
  by_model: {
    model_key: string;
    calls: number;
    errors: number | null;
    p50_ms: number | null;
    p95_ms: number | null;
    input_tokens: number | null;
    output_tokens: number | null;
    cost_usd: number | null;
  }[];
  by_activity: { activity: string; purpose: string; calls: number; cost_usd: number | null }[];
  timeline: { hour: string; model_key: string; calls: number; cost_usd: number | null }[];
  dashboard_url: string | null;
};

export type RecentCall = {
  event_time: string;
  activity: string;
  purpose: string;
  model_key: string;
  status: string;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: number | null;
  run_id: string | null;
  case_id: string | null;
};

export type ReleaseDecision = { decision: string; reviewer: string; decided_at: string; prompt_version: string };

/** One evaluation run as the runs table and a prompt's history list it. */
export type EvalRun = {
  run_id: string;
  experiment_id: string | null;
  use_case_id?: string | null;
  prompt_name: string;
  prompt_version: string | number;
  model_key: string;
  model_service?: string | null;
  judge_model_key: string | null;
  dataset_name: string | null;
  dataset_version: string | null;
  eval_spec?: string | null;
  scorer_version: string | null;
  cases: number;
  combined_score: number | null;
  verdict: string;
  git_commit?: string | null;
  started_at?: string | null;
  finished_at: string;
  mlflow_url: string | null;
  review: ReleaseDecision | null;
};

export type CriterionRate = { kind: string; criterion: string; cases: number; pass_rate: number | null; mean_score: number | null };

export type CaseScores = {
  case_id: string;
  trace_id: string | null;
  combined: number | null;
  hard_pass: boolean;
  failed: string[];
  scores: Record<string, { value: unknown; score: number | null; passed: boolean | null }>;
};

/** One run in full (``/api/evals/runs/{id}``). */
export type EvalRunDetail = {
  run: EvalRun & { dataset_version_label?: string | null; scorers?: string | null };
  cases: {
    case_id: string;
    criterion: string;
    kind: string;
    value: unknown;
    score: number | null;
    passed: boolean | null;
    trace_id: string | null;
  }[];
  criteria: CriterionRate[];
  per_case: CaseScores[];
  mlflow: {
    status: string;
    detail?: string;
    run_name?: string;
    state?: string;
    params?: Record<string, string>;
    metrics?: Record<string, number>;
    tags?: Record<string, string>;
    start_ms?: number;
    end_ms?: number | null;
  };
  findings?: { level: "ok" | "warn" | "bad"; text: string }[];
};

/** A chart row: its axis value and one number per series. */
export type ChartRow = Record<string, string | number | boolean | null>;

export type DashboardKpis = {
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  avg_latency_ms: number | null;
  gateway_confirmed: number;
};

/** One model call in the drill-down table. */
export type DashboardCall = {
  event_time: string;
  model_key: string;
  use_case_id: string | null;
  activity: string | null;
  purpose: string | null;
  status: string;
  status_code: number | string | null;
  error_category: string | null;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_cost_usd: number | null;
  prompt_version: string | number | null;
  case_id: string | null;
  run_id: string | null;
  gateway_confirmed: boolean | null;
  app_recorded: boolean | null;
};

type DashboardCommon = {
  page: string;
  facets: Record<string, string[]>;
  filters: Filters;
  rows_in_window: number;
  rows_filtered: number;
  truncated: boolean;
  kpis: DashboardKpis;
  org_id: string | null;
  window: { days: number | null; start: string | null; end: string | null };
  dashboard_url: string | null;
};
export type DashboardOverview = DashboardCommon & {
  models: string[];
  statuses: string[];
  calls_daily: ChartRow[];
  cost_daily: ChartRow[];
  by_status: ChartRow[];
  by_model: (ChartRow & { model_key: string; calls: number })[];
  latency: ChartRow[];
  chargeback: ChartRow[];
  rate_card: ChartRow[];
};
export type DashboardDrilldown = DashboardCommon & {
  cost_by_purpose: ChartRow[];
  purpose_models: string[];
  calls_by_use_case: ChartRow[];
  activities: string[];
  calls_by_status_code: ChartRow[];
  code_models: string[];
  tokens_hourly: ChartRow[];
  latency_hourly: ChartRow[];
  hour_models: string[];
  calls: DashboardCall[];
  calls_total: number;
};
/** The page asked for fills its own fields; the other page's are absent. */
export type DashboardData = DashboardOverview & DashboardDrilldown;

/** Why a version may or may not be approved (``…/review``). */
export type ReviewCheck = { name: string; passed: boolean; detail: string };
export type ReviewResult = {
  decision: string;
  allowed: boolean;
  checks: ReviewCheck[];
  evidence: JsonObject & { run_id: string };
  current_champion: unknown;
};
/** ``recorded: false``: the evidence does not support the decision and nothing was written. */
export type DecisionResult = {
  recorded: boolean;
  checks: ReviewCheck[];
  message?: string;
  record_id: string;
  decision: string;
  reviewer: string;
  decided_at: string;
  published: boolean;
  previous_version: string | number | null;
  release?: unknown;
};
export type PublishResult = { version: string | number; previous_version: string | number | null; release?: unknown };
export type DatasetDiff = {
  from: string | number;
  to: string | number;
  from_ref: string;
  to_ref: string;
  added: (DatasetRecord & { key: string })[];
  removed: (DatasetRecord & { key: string })[];
  changed: { key: string; before: DatasetRecord; after: DatasetRecord }[];
  unchanged: number;
};

export type Model = {
  key: string;
  model_service: string;
  family: string | null;
  status: string;
  input_usd_per_1m: number | null;
  output_usd_per_1m: number | null;
  default: boolean;
};

/** One case's trace of an evaluation run, as the results page shows it. */
export type Trace = {
  case_id: string;
  trace_id: string;
  state: string;
  latency_ms: number | null;
  request: unknown;
  response: { summary?: string; [key: string]: unknown } | string | null;
  assessments: { name: string; value: unknown; rationale?: string | null; source?: string; kind?: string; error?: string | null }[];
};

/** A run's traces as the results page reads them (Q6): from the run's eval.traces job. */
export type RunTraces = {
  status: string; // loading | ok | skipped
  detail?: string;
  traces: Trace[];
  job_id?: string;
  expected?: number | null;
  unreadable?: number;
  complete?: boolean;
  can_reload?: boolean;
};

/** A failed request as people should see it: the server's catalogued notice (api/errors.py), or a
 *  client-side one when the server could not be reached or answered without one. */
export type Notice = {
  code: string;
  title: string;
  message: string;
  action: string;
  retryable: boolean;
  reference?: string;
  status?: number;
  severity?: "info"; // info: an expected limit of this environment, nothing failed
  errors?: string[];
}; // the points to correct, or what changed

export class ApiError extends Error {
  constructor(
    public status: number,
    public notice: Notice | null,
    public detail: string,
  ) {
    super(notice ? `${notice.title}. ${notice.message}` : detail);
  }
}

const ADMIN = "your workspace administrator";
/** Shown when the response has no catalogued notice (proxy pages, the app being stopped, offline). */
function clientNotice(status: number): Notice | null {
  if (status === 0)
    return {
      code: "offline",
      title: "The app cannot be reached",
      retryable: true,
      message: `Your browser could not connect to ${PRODUCT}. It may be restarting, stopped, or your network may be offline. Nothing was changed.`,
      action: `Please check your connection and try again in a minute. If the app stays unavailable, please contact ${ADMIN}.`,
    };
  if (status === 401 || status === 403)
    return {
      code: "signed_out",
      title: "Your session needs to be renewed",
      retryable: false,
      message: "The workspace did not accept this request for your session, so nothing was loaded or changed.",
      action: `Please refresh the page to sign in again. If it keeps happening, please contact ${ADMIN}.`,
    };
  if (status === 502 || status === 503 || status === 504)
    return {
      code: "app_unavailable",
      title: "The app is not available right now",
      retryable: true,
      message: `${PRODUCT} is starting, stopped or busy and could not answer this request. Nothing was changed.`,
      action: `Please try again in a minute or two. If it does not come back, please ask ${ADMIN} to check that the app is running.`,
    };
  if (status >= 500)
    return {
      code: "unexpected",
      title: "Something went wrong on our side",
      retryable: true,
      message: "The app ran into an unexpected problem while handling your request. Nothing was changed.",
      action: `Please try again. If it happens again, please contact ${ADMIN}.`,
    };
  return null;
}

/** Turns a failed fetch Response into an ApiError (FastAPI {"detail": notice | text}). */
export async function apiError(response: Response): Promise<ApiError> {
  const text = await response.text().catch(() => "");
  let detail: unknown = text;
  try {
    detail = JSON.parse(text).detail ?? detail;
  } catch {
    /* not JSON: proxy or HTML page */
  }
  if (detail && typeof detail === "object" && "title" in detail && "message" in detail) {
    reportRefused(response.status, (detail as Notice).code); // the session may have ended while the page was open (X-69)
    return new ApiError(response.status, detail as Notice, detail.message as string);
  }
  const plain = typeof detail === "string" ? detail : JSON.stringify(detail);
  const looksLikeText = plain && plain.length < 400 && !/^\s*</.test(plain) && !/Internal Server Error/i.test(plain);
  return new ApiError(
    response.status,
    looksLikeText && response.status < 500 ? null : clientNotice(response.status),
    looksLikeText ? plain : `Request failed (${response.status})`,
  );
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  const method = (init?.method ?? "GET").toUpperCase();
  const headers = { "Content-Type": "application/json", ...(init?.headers as Record<string, string>) };
  const signal = init?.signal ?? scopedSignal(); // read before the first await: a card's calls are cancelled with it (PF4)
  try {
    const request = { ...init, headers, ...(signal ? { signal } : {}) };
    response = method === "GET" ? await fetch(path, request) : await sendChange(path, request);
  } catch (e) {
    if ((e as Partial<Error> | null)?.name === "AbortError") throw e;
    throw new ApiError(0, clientNotice(0), String((e as Partial<Error> | null)?.message ?? e));
  }
  if (!response.ok) throw await apiError(response);
  return response.json() as Promise<T>;
}

// ------------------------------------------------------------ access control (ADR-028)
export type Org = { org_id: string; slug: string; name: string; status: string; self_approval?: "allowed" | "blocked" };
export type Me = {
  signed_in: boolean;
  access_mode: "off" | "audit" | "enforce";
  principal?: { principal_id: string; display_name: string | null; email: string | null; kind: string };
  active_org?: Org | null;
  orgs?: Org[];
  platform_roles?: string[];
  roles?: string[];
  permissions?: { all: string[]; own: string[]; roles: string[] };
};
export type Providers = {
  access_mode: string;
  provider: string | null;
  available: boolean;
  sso: boolean;
  personas: { key: string; name: string; title?: string | null }[];
};
/** `/api/bootstrap` (PF4): everything the shell waits for, in one call. */
export type Bootstrap = { me: Me; providers: Providers; features: Record<string, boolean>; profile: string };
export type Member = {
  binding_id: string;
  principal_id: string;
  role: string;
  source: string;
  expires_at: string | null;
  email: string | null;
  display_name: string | null;
  kind: string | null;
  principal_status: string | null;
};
export type Mapping = { mapping_id: string; issuer: string; group: string; role: string };
export type PersonRole = { binding_id: string; role: string; source: string };
export type PersonStatus = "active" | "invited" | "suspended";
export type Person = {
  principal_id: string;
  display_name: string | null;
  email: string | null;
  kind: string;
  status: PersonStatus;
  last_sign_in_at: string | null;
  roles: PersonRole[];
  /** Holds a platform role, so only superadmins edit, suspend, reactivate or remove them (UM-D6, X-58); never which role. */
  managed_by_superadmins: boolean;
};
/** ``manage``: what the signed-in person may do with these people (UM-D6): everything, suspend only, or nothing. */
export type PeoplePage = {
  people: Person[];
  total: number;
  counts: { people: number; invited: number; suspended: number };
  has_org_admin: boolean;
  manage: "org_admin" | "org_without_admin" | "suspend" | null;
};
export type PersonChange = { outcome: string; person: Person };
/** A move's impact (UM4, UM-D12): blockers and effects, the person's organization, and who may own what they own next. */
export type MoveImpact = {
  blockers: string[];
  next: string[];
  effects: string[];
  from_org: Org;
  owns: number;
  owners: { principal_id: string; display_name: string }[];
};
/** One row of an uploaded people file (UM3): what will happen (preview) and what did (after applying). */
export type ImportRow = {
  row: number;
  email: string;
  display_name: string;
  roles: string;
  fault: string | null;
  outcome: "add" | "update roles" | "unchanged" | "fault";
  applied: "added" | "roles added" | "unchanged" | "not added" | null;
};
export type ImportResult = {
  checked: boolean;
  rows: ImportRow[];
  csv: string;
  summary: { rows: number; add: number; update: number; unchanged: number; faults: number };
};
export type AuditEvent = {
  event_id: string;
  occurred_at: string;
  actor_principal_id: string | null;
  action: string;
  org_id: string | null;
  target_type: string | null;
  target_id: string | null;
  outcome: string;
  reason: string | null;
};
export type ErrorDetail = {
  reference: string;
  occurred_at: string;
  code: string;
  status: number;
  method: string;
  path: string;
  org_id: string | null;
  principal_id: string | null;
  error: string[];
  traceback: string[];
  log_lines: string[];
};
export type RoleInfo = { name: string; scope: "platform" | "org"; description: string; permissions?: string[]; own_permissions?: string[] };
const page = (limit: number, offset: number) => `limit=${limit}&offset=${offset}`;

export const access = {
  bootstrap: () => json<Bootstrap>("/api/bootstrap"),
  me: () => json<Me>("/api/me"),
  devLogin: (persona: string) => json<Me>("/auth/dev/login", { method: "POST", body: JSON.stringify({ persona }) }),
  logout: () => json<{ signed_in: false }>("/auth/logout", { method: "POST" }),
  switchOrg: (org_id: string) => json<Me>("/api/me/org", { method: "POST", body: JSON.stringify({ org_id }) }),
  roles: () => json<{ roles: RoleInfo[] }>("/api/access/roles").then((r) => r.roles),
  orgs: (limit: number, offset: number) => json<{ orgs: Org[]; total: number }>(`/api/access/orgs?${page(limit, offset)}`),
  createOrg: (org_id: string, name: string) => json<Org>("/api/access/orgs", { method: "POST", body: JSON.stringify({ org_id, name }) }),
  setSelfApproval: (org_id: string, self_approval: "allowed" | "blocked") =>
    json<Org>(`/api/access/orgs/${enc(org_id)}/settings`, { method: "POST", body: JSON.stringify({ self_approval }) }),
  renameOrg: (org_id: string, name: string) =>
    json<Org>(`/api/access/orgs/${enc(org_id)}/name`, { method: "POST", body: JSON.stringify({ name }) }),
  setOrgStatus: (org_id: string, status: string) =>
    json<Org>(`/api/access/orgs/${enc(org_id)}/status`, { method: "POST", body: JSON.stringify({ status }) }),
  members: (org: string, limit: number, offset: number) =>
    json<{ members: Member[]; total: number }>(`/api/access/orgs/${enc(org)}/members?${page(limit, offset)}`),
  people: (org: string, limit: number, offset: number, q = "", status = "") =>
    json<PeoplePage>(
      `/api/access/orgs/${enc(org)}/people?${page(limit, offset)}${q ? `&q=${enc(q)}` : ""}${status ? `&status=${enc(status)}` : ""}`,
    ),
  addPerson: (org: string, email: string, display_name: string, roles: string[]) =>
    json<PersonChange>(`/api/access/orgs/${enc(org)}/people`, { method: "POST", body: JSON.stringify({ email, display_name, roles }) }),
  editPerson: (org: string, id: string, display_name: string, roles: string[], email?: string) =>
    json<PersonChange>(`/api/access/orgs/${enc(org)}/people/${enc(id)}`, {
      method: "POST",
      body: JSON.stringify({ display_name, roles, ...(email ? { email } : {}) }),
    }),
  setPersonStatus: (org: string, id: string, status: "active" | "suspended") =>
    json<Person>(`/api/access/orgs/${enc(org)}/people/${enc(id)}/status`, { method: "POST", body: JSON.stringify({ status }) }),
  personImpact: (org: string, id: string, action: "suspend" | "remove") =>
    json<Impact>(`/api/access/orgs/${enc(org)}/people/${enc(id)}/impact?action=${action}`),
  removePerson: (org: string, id: string) =>
    json<{ removed: string }>(`/api/access/orgs/${enc(org)}/people/${enc(id)}`, { method: "DELETE" }),
  /** The file goes up as multipart; ``check`` only previews. The server keeps nothing of it (UM3). */
  importPeople: async (org: string, file: File, check: boolean, onStarted?: (id: string) => void): Promise<ImportResult> => {
    const body = new FormData();
    body.append("file", file);
    let response: Response;
    try {
      response = await sendChange(`/api/access/orgs/${enc(org)}/people/import${check ? "?check=1" : ""}`, { method: "POST", body });
    } catch (e) {
      throw new ApiError(0, clientNotice(0), String((e as Partial<Error> | null | undefined)?.message ?? e));
    }
    if (!response.ok) throw await apiError(response);
    const answer = await response.json();
    if (!isStarted(answer)) return answer;
    // Q9: a large file is applied in the background; its rows come back from the audit once it ended
    onStarted?.(answer.job_id);
    return ended<ImportResult & { status: JobStatus; notice: Notice | null }>(
      `/api/access/orgs/${enc(org)}/people/import/${enc(answer.job_id)}`,
    );
  },
  /** UM4 (superadmins): what moving a person changes; without ``to`` also who may own what they own next. */
  moveImpact: (id: string, to = "") => json<MoveImpact>(`/api/access/people/${enc(id)}/move/impact${to ? `?to_org_id=${enc(to)}` : ""}`),
  movePerson: (id: string, body: { from_org_id: string; to_org_id: string; roles: string[]; new_owner_id?: string; reason: string }) =>
    json<{ moved: string; to_org_id: string; person: Person }>(`/api/access/people/${enc(id)}/move`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  platformPeople: (limit: number, offset: number, q = "") =>
    json<{ people: Person[]; total: number }>(`/api/access/platform/people?${page(limit, offset)}${q ? `&q=${enc(q)}` : ""}`),
  addPlatformPerson: (email: string, display_name: string, role: string) =>
    json<PersonChange>("/api/access/platform/people", { method: "POST", body: JSON.stringify({ email, display_name, role }) }),
  bindingImpact: (binding_id: string) => json<Impact>(`/api/access/bindings/${enc(binding_id)}/impact`),
  orgImpact: (org_id: string) => json<Impact>(`/api/access/orgs/${enc(org_id)}/impact`),
  revoke: (binding_id: string) => json<{ revoked: string }>(`/api/access/bindings/${enc(binding_id)}`, { method: "DELETE" }),
  mappings: (org: string) => json<{ mappings: Mapping[] }>(`/api/access/orgs/${enc(org)}/mappings`).then((r) => r.mappings),
  addMapping: (org: string, group: string, role: string) =>
    json<Mapping>(`/api/access/orgs/${enc(org)}/mappings`, { method: "POST", body: JSON.stringify({ group, role }) }),
  removeMapping: (org: string, id: string) =>
    json<{ removed: string }>(`/api/access/orgs/${enc(org)}/mappings/${enc(id)}`, { method: "DELETE" }),
  errorDetails: (reference: string) => json<ErrorDetail>(`/api/errors/${enc(reference)}`),
  audit: (limit: number, offset: number, org?: string) =>
    json<{ events: AuditEvent[]; total: number }>(`/api/access/audit?${page(limit, offset)}${org ? `&org_id=${enc(org)}` : ""}`),
};

/** What stands in the way of retiring or revoking something, what to do first, and what else it changes. */
export type Impact = { blockers: string[]; next: string[]; effects: string[] };

/** Background jobs (spec-async-jobs Q4/Q5): the queue's view of one job, as `/api/jobs` gives it. */
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type QueueJob = {
  job_id: string;
  kind: string;
  /** What people read (e.g. "Setup check"); the kind's name when it has none. */
  label: string;
  status: JobStatus;
  org_id: string | null;
  principal_id: string | null;
  resource_type: string | null;
  resource_id: string | null;
  progress: number | null;
  message: string | null;
  attempts: number;
  notice_code: string | null;
  /** The catalogued notice of a job that ended badly (reference: the job ID). */
  notice?: Notice | null;
  result_ref: string | null;
  result: unknown;
  cancel_requested: boolean;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string | null;
};
export type QueueJobDetail = QueueJob & {
  events: { seq: number; kind: string; at: string | null; progress: number | null; message: string | null }[];
  /** Jobs of the same kind waiting before this one. */
  ahead: number;
};
/** What a route that started a job answers (202). */
/** A route that started a job answers 202 with this (QD-1); `new` is false when the same request already had one. */
export type JobStarted = { job_id: string; status: JobStatus; label: string; new?: boolean };
/** One of the person's own Studio or scorer jobs (Q8): how it stands and, once it ended, its whole result. */
export type OwnJob<T> = {
  job_id: string;
  kind: string;
  status: JobStatus;
  progress: number | null;
  message: string | null;
  notice: Notice | null;
  result: T | null;
};

/** Waits for a job the person started: reads it with a growing pause (0.4 s to 2 s) until it ended. Resolves with
 *  its result; a job that failed or was cancelled throws its catalogued notice, like a route that refused. */
async function settle<T>(started: Promise<JobStarted>, path: (id: string) => string, onStarted?: (id: string) => void): Promise<T> {
  const { job_id } = await started;
  onStarted?.(job_id);
  const found = await ended<OwnJob<T>>(path(job_id), (f) => f.result != null);
  return found.result as T;
}

/** Reads a job's reader with a growing pause until it ended; returns what the reader gave once it succeeded. */
async function ended<F extends { status: JobStatus; notice: Notice | null }>(
  path: string,
  complete: (found: F) => boolean = () => true,
): Promise<F> {
  let pause = 400;
  for (;;) {
    const found = await json<F>(path);
    if (found.status === "succeeded" && complete(found)) return found;
    if (found.status !== "queued" && found.status !== "running") {
      throw new ApiError(409, found.notice, found.notice ? found.notice.message : `The job ended ${found.status}`);
    }
    await new Promise((done) => setTimeout(done, pause));
    pause = Math.min(pause * 1.5, 2000);
  }
}

const isStarted = (answer: unknown): answer is JobStarted =>
  !!answer && typeof (answer as { job_id?: unknown }).job_id === "string" && typeof (answer as { label?: unknown }).label === "string";

/** A request that answers at once when small and with a job when large (Q9, ``jobs.inline``): either way the answer. */
async function orJob<T>(answer: Promise<T | JobStarted>, onStarted?: (id: string) => void): Promise<T> {
  const found = await answer;
  if (!isStarted(found)) return found as T;
  return settle<T>(Promise.resolve(found), (id) => `/api/datasets/jobs/${enc(id)}`, onStarted);
}
/** One of the person's own Playground runs as listed (Q7): no text, the models and how each did. */
export type PlaygroundRunRow = {
  job_id: string;
  status: JobStatus;
  notice_code: string | null;
  queued_at: string | null;
  finished_at: string | null;
  summary: {
    mode: "text" | "prompt";
    prompt_name: string | null;
    prompt_version: string | null;
    case_id: string | null;
    models: { model: string; status: string }[];
  } | null;
};
/** A stored run: its mode and one answer per model asked (each answer's fields are the model's). */
export type PlaygroundResult = { mode?: string; results?: { [key: string]: any }[]; [key: string]: any };
/** A run reopened: what each model answered (with the use case's gates on a prompt run); null while it runs or after
 * its result was cleared (kept_days). */
export type PlaygroundRunItem = Omit<PlaygroundRunRow, "summary"> & { result: PlaygroundResult | null; kept_days?: number };
export type JobCounts = Record<JobStatus, number>;

/** Job limits (X-68): what superadmins may change; empty (null) means the deployment's value. */
export type JobLimitValues = {
  per_person?: number | null;
  per_org?: number | null;
  queued_per_person?: number | null;
  max_concurrent?: number | null;
};
export type JobLimitRow = {
  kind: string; // "*": every kind
  label: string;
  saved: JobLimitValues;
  deployment: JobLimitValues;
  in_force?: JobLimitValues;
  updated_by?: string;
  updated_at?: string;
};

export const jobs = {
  limits: () => json<{ editable: boolean; kinds: JobLimitRow[] }>("/api/platform/job-limits"),
  saveLimits: (kind: string, values: JobLimitValues) =>
    json<{ editable: boolean; kinds: JobLimitRow[] }>(`/api/platform/job-limits/${encodeURIComponent(kind)}`, {
      method: "PUT",
      body: JSON.stringify(values),
    }),
  list: (limit: number, offset: number, status?: JobStatus[]) =>
    json<{ items: QueueJob[]; total: number; limit: number; offset: number }>(
      `/api/jobs?${page(limit, offset)}${status?.length ? `&status=${status.join(",")}` : ""}`,
    ),
  get: (id: string) => json<QueueJobDetail>(`/api/jobs/${encodeURIComponent(id)}`),
  /** Score cards: queued and running now; finished since `since` (the person's local midnight). */
  summary: (since: string) => json<{ counts: JobCounts; since: string }>(`/api/jobs/summary?since=${encodeURIComponent(since)}`),
  cancelImpact: (id: string) => json<Impact>(`/api/jobs/${encodeURIComponent(id)}/impact`),
  cancel: (id: string) => json<QueueJob>(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
};

export const api = {
  /** The full check (live settings, model connection, conversation store); never on the way to the shell (PF4). */
  healthDeep: () => json<JsonObject>("/api/health/deep"),
  warmup: () =>
    json<{ steps: Record<string, { status: string; ms: number; detail: unknown }>; ready: boolean }>("/api/warmup", { method: "POST" }),
  models: () => json<{ models: Model[] }>("/api/models").then((r) => r.models),
  sessions: (agent?: string) =>
    json<{ sessions: SessionSummary[] }>(`/api/sessions${agent ? `?agent=${encodeURIComponent(agent)}` : ""}`).then((r) => r.sessions),
  session: (id: string) =>
    json<{
      session_id: string;
      title: string;
      agent_id: string;
      messages: { role: string; content: string; meta: MessageMeta | null }[];
      /** A reply still being made in the background (Q11). */
      turn: { turn_id: string; status: string; events: number } | null;
    }>(`/api/sessions/${id}`),
  deleteSession: (id: string) => json(`/api/sessions/${id}`, { method: "DELETE" }),
  // Q7: a Playground run is a background job (202 with its ID); its result opens from the person's history
  playground: (models: string[], prompt: string, system?: string) =>
    json<JobStarted>("/api/playground", {
      method: "POST",
      body: send<"PlaygroundRequest">({ models, prompt, system: system || null }),
    }),
  playgroundHistory: (limit: number, offset: number) =>
    json<{ runs: PlaygroundRunRow[]; total: number }>(`/api/playground/history?limit=${limit}&offset=${offset}`),
  playgroundRun: (jobId: string) => json<PlaygroundRunItem>(`/api/playground/history/${enc(jobId)}`),
  usage: (hours: number) => json<UsageSummary>(`/api/usage/summary?hours=${hours}`),
  cache: () => json<{ entries?: number; hits?: number; backend: string }>("/api/cache"),
  recent: (limit = 25) => json<{ calls: RecentCall[] }>(`/api/usage/recent?limit=${limit}`).then((r) => r.calls),
  // One page of the runs table: filters apply on the server before paging (R14)
  evalRunsPage: (limit: number, offset: number, filters: Filters) => {
    const q = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    Object.entries(filters).forEach(([k, vs]) => vs.forEach((v) => q.append(k, v)));
    return json<{ runs: EvalRun[]; total: number; limit: number; offset: number; facets: Record<string, string[]> }>(
      `/api/evals/runs?${q}`,
    );
  },
  evalRun: (id: string) => json<EvalRunDetail>(`/api/evals/runs/${id}`),
  /** Q6: read from the run's `eval.traces` job; while it loads, `status: "loading"` and its `job_id` to follow. */
  evalTraces: (id: string, reload = false) =>
    reload ? json<RunTraces>(`/api/evals/runs/${id}/traces/reload`, { method: "POST" }) : json<RunTraces>(`/api/evals/runs/${id}/traces`),
  dashboard: (page: string, window: DashWindow, filters: Filters) => {
    const q = new URLSearchParams({ page });
    if (window.start || window.end) {
      if (window.start) q.set("start", window.start);
      if (window.end) q.set("end", window.end);
    } else q.set("days", String(window.days ?? 7));
    Object.entries(filters).forEach(([k, vs]) => vs.forEach((v) => q.append(k, v)));
    return json<DashboardData>(`/api/dashboard?${q}`);
  },
  dashboardCalls: (window: DashWindow, filters: Filters, limit: number, offset: number) => {
    const q = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (window.start || window.end) {
      if (window.start) q.set("start", window.start);
      if (window.end) q.set("end", window.end);
    } else q.set("days", String(window.days ?? 7));
    Object.entries(filters).forEach(([k, vs]) => vs.forEach((v) => q.append(k, v)));
    return json<{ calls: DashboardCall[]; total: number; limit: number; offset: number }>(`/api/dashboard/calls?${q}`);
  },
  prompts: () => json<{ prompts: PromptSummary[] }>("/api/prompts").then((r) => r.prompts),
  promptShares: (name: string) => json<PromptShares>(`/api/prompts/${enc(name)}/shares`),
  sharePrompt: (name: string, body: ShareWith) =>
    json<PromptShares>(`/api/prompts/${enc(name)}/shares`, { method: "POST", body: JSON.stringify(body) }),
  stopSharing: (name: string, id: string) => json<PromptShares>(`/api/prompts/${enc(name)}/shares/${enc(id)}`, { method: "DELETE" }),
  setPromptOwner: (name: string, principal_id: string) =>
    json<PromptShares>(`/api/prompts/${enc(name)}/owner`, { method: "PUT", body: send<"OwnerRequest">({ principal_id }) }),
  cloneOptions: (name: string) => json<{ records: number }>(`/api/prompts/${enc(name)}/clone`),
  clonePrompt: (name: string, body: RequestBody<"CloneRequest">) =>
    json<CloneResult>(`/api/prompts/${enc(name)}/clone`, { method: "POST", body: send<"CloneRequest">(body) }),
  promptsPage: () => json<{ prompts: PromptSummary[]; sees_all?: boolean; filters?: StatusFilters }>("/api/prompts"),
  reviewQueue: () => json<ReviewQueue>("/api/review/queue"),
  recentTraces: (refresh = false) => json<RecentTraces>(`/api/traces/recent${refresh ? "?refresh=true" : ""}`),
  agents: () => json<{ agents: AgentInfo[]; registry: AgentRegistryStatus }>("/api/agents"),
  marketplace: () =>
    json<
      {
        agents: MarketplaceAgent[];
        registry: AgentRegistryStatus;
        shared_prompts: Record<string, string[]>;
        prompt_lookup_timeout_s: number;
        filters?: StatusFilters;
        protect_default_agent?: boolean;
      } & StatusDisplay
    >("/api/agents/marketplace"),
  marketplacePrompt: (agentId: string) =>
    json<{ agent_id: string; prompt: AgentPrompt | null; error: { code: string; detail: string } | null }>(
      `/api/agents/marketplace/${enc(agentId)}/prompt`,
    ),
  marketplaceOptions: () => json<MarketplaceOptions>("/api/agents/marketplace/options"),
  createAgent: (form: AgentForm) =>
    json<{ agent_id: string; version: number }>("/api/agents/marketplace", { method: "POST", body: JSON.stringify(form) }),
  updateAgent: (agentId: string, form: AgentForm) =>
    json<{ agent_id: string; version: number; new_version: boolean }>(`/api/agents/marketplace/${enc(agentId)}`, {
      method: "PUT",
      body: JSON.stringify(form),
    }),
  retireAgent: (agentId: string) =>
    json<{ agent_id: string; retired: boolean; from_config: boolean }>(`/api/agents/marketplace/${enc(agentId)}/retire`, {
      method: "POST",
    }),
  platformModels: () => json<ModelList>("/api/platform/models"),
  addModel: (body: ModelFields) =>
    json<{ key: string }>("/api/platform/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  editModel: (key: string, body: ModelFields) =>
    json<{ key: string }>(`/api/platform/models/${enc(key)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  modelImpact: (key: string) => json<Impact>(`/api/platform/models/${enc(key)}/impact`),
  modelDependents: (key: string, q: { kind?: DependentKind | null; limit: number; offset: number }) =>
    json<ModelDependents>(
      `/api/platform/models/${enc(key)}/dependents?${new URLSearchParams({
        ...(q.kind ? { kind: q.kind } : {}),
        limit: String(q.limit),
        offset: String(q.offset),
      })}`,
    ),
  modelRegister: (limit: number, offset: number, filters: { q?: string; status?: string; provider?: string } = {}) => {
    const q = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    for (const [k, v] of Object.entries(filters)) if (v) q.set(k, v);
    return json<RegisterList>(`/api/platform/model-register?${q}`);
  },
  modelRegisterEntry: (id: string) => json<RegisterDetail>(`/api/platform/model-register/${enc(id)}`),
  proposeRegisterEntry: (body: RegisterFields) =>
    json<RegisterSaved>("/api/platform/model-register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  /** MM9: check a register file (``check``: nothing is written) or import its rows without a fault in one step. */
  importRegister: async (file: File, check: boolean): Promise<RegisterImportResult> => {
    const body = new FormData();
    body.append("file", file);
    let response: Response;
    try {
      response = await sendChange(`/api/platform/model-register/import?check=${check ? 1 : 0}`, { method: "POST", body });
    } catch (e) {
      throw new ApiError(0, clientNotice(0), String((e as Partial<Error> | null)?.message ?? e));
    }
    if (!response.ok) throw await apiError(response);
    return response.json();
  },
  /** MM11: the council allows, rejects or withdraws an entry; ``version`` is the one the dialog showed. */
  decideRegisterEntry: (id: string, body: CouncilDecisionForm) =>
    json<{ register_id: string; status: string; overridden: boolean }>(`/api/platform/model-register/${enc(id)}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  /** MM11: confirm many imported approvals (MG-D7) with one reason; each with the version shown, each its own outcome. */
  confirmApprovals: (entries: { register_id: string; version: string }[], rationale: string) =>
    json<CouncilConfirmResult>("/api/platform/model-register/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ entries, rationale }),
    }),
  registerImpact: (id: string) => json<RegisterImpact>(`/api/platform/model-register/${enc(id)}/impact`),
  editRegisterEntry: (id: string, body: RegisterFields) =>
    json<RegisterSaved>(`/api/platform/model-register/${enc(id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  modelParameters: () => json<ParameterList>("/api/platform/model-parameters"),
  changeParameter: (key: string, body: { limit?: number | string; requirement?: string }) =>
    json<{ key: string; version: number; changed: boolean }>(`/api/platform/model-parameters/${enc(key)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  addFactParameter: (body: { key: string; name: string; requirement: string; choices: string[] }) =>
    json<{ key: string }>("/api/platform/model-parameters", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  modelAssessments: (registerId: string | null, limit: number, offset: number) =>
    json<AssessmentList>(
      `/api/platform/model-assessments?limit=${limit}&offset=${offset}${registerId ? `&register_id=${enc(registerId)}` : ""}`,
    ),
  modelAssessment: (id: string) => json<AssessmentDetail>(`/api/platform/model-assessments/${enc(id)}`),
  estimateAssessment: (body: AssessmentRequest) =>
    json<AssessmentEstimate>("/api/platform/model-assessments/estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  startAssessment: (body: AssessmentRequest) =>
    json<JobStarted & { assessment_id: string }>("/api/platform/model-assessments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  cancelAssessment: (id: string) => json<{ status: string }>(`/api/platform/model-assessments/${enc(id)}/cancel`, { method: "POST" }),
  enterFacts: (id: string, model_key: string, facts: Record<string, { value: string; source: string }>) =>
    json<{ saved: number }>(`/api/platform/model-assessments/${enc(id)}/facts`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_key, facts }),
    }),
  recordModelNotice: (key: string, body: NoticeFields) =>
    json<{ key: string; notice: ModelNotice | null }>(`/api/platform/models/${enc(key)}/notice`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  modelNoticeImpact: (key: string) => json<Impact>(`/api/platform/models/${enc(key)}/notice/impact`),
  withdrawModelNotice: (key: string) => json<{ key: string }>(`/api/platform/models/${enc(key)}/notice`, { method: "DELETE" }),
  agentImpact: (agentId: string) => json<Impact>(`/api/agents/marketplace/${enc(agentId)}/impact`),
  promptImpact: (name: string, versions?: string[]) =>
    json<Impact>(`/api/prompts/${enc(name)}/impact${versions ? `?versions=${versions.join(",")}` : ""}`),
  useCaseImpact: (name: string) => json<Impact>(`/api/usecases/${enc(name)}/impact`),
  scorerImpact: (useCase: string, name: string, version: number) =>
    json<Impact>(`/api/usecases/${enc(useCase)}/scorers/${enc(name)}/versions/${version}/impact`),
  retireModel: (key: string) => json<{ key: string }>(`/api/platform/models/${enc(key)}/retire`, { method: "POST" }),
  gateway: () => json<GatewayInfo>("/api/platform/gateway"),
  gatewayConnection: () => json<GatewayConnection>("/api/platform/gateway/connection"),
  testGatewayConnection: (body: ConnectionFields) =>
    json<{ passed: boolean; checks: ConnectionCheck[] }>("/api/platform/gateway/connection/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  saveGatewayConnection: (body: ConnectionFields) =>
    json<GatewayConnection>("/api/platform/gateway/connection", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  resetGatewayConnection: () => json<GatewayConnection>("/api/platform/gateway/connection", { method: "DELETE" }),
  gatewayModels: () => json<GatewayModels>("/api/platform/gateway/models"),
  changeGatewayModel: (route: string, model: string) =>
    json<{ status: string }>(`/api/platform/gateway/models/${enc(route)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model }),
    }),
  allowGatewayModels: (agentId: string, models: string[] | null) =>
    json<{ status: string }>(`/api/agents/marketplace/${enc(agentId)}/gateway-models`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ models }),
    }),
  stopAgentCalls: (agentId: string, reason: string) =>
    json<{ status: string }>(`/api/agents/marketplace/${enc(agentId)}/gateway-stop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    }),
  resumeAgentCalls: (agentId: string) =>
    json<{ status: string }>(`/api/agents/marketplace/${enc(agentId)}/gateway-resume`, { method: "POST" }),
  gatewayAgents: () => json<GatewayAgents>("/api/platform/gateway/agents"),
  /** Q6: a `platform.gateway_check` job (202); the page follows it and reads the result in `last_check`. */
  checkGateway: () => json<JobStarted>("/api/platform/gateway/check", { method: "POST" }),
  createGatewayKey: (agentId: string) => json<NewGatewayKey>(`/api/agents/marketplace/${enc(agentId)}/gateway-key`, { method: "POST" }),
  removeGatewayKey: (agentId: string) =>
    json<{ removed: boolean }>(`/api/agents/marketplace/${enc(agentId)}/gateway-key`, { method: "DELETE" }),
  doctor: () => json<DoctorResult & { job?: QueueJob }>("/api/platform/doctor"),
  /** Q5: a run is a background job (202 with its ID), or the reason it cannot run here. */
  runDoctor: () => json<JobStarted | Extract<DoctorResult, { available: false }>>("/api/platform/doctor/run", { method: "POST" }),
  promptVersions: (name: string) => json<PromptVersions>(`/api/prompts/${enc(name)}/versions`),
  retireVersions: (name: string, versions: string[]) =>
    json<{ name: string; versions: string[]; retired: boolean; unpublished: boolean }>(`/api/prompts/${enc(name)}/versions/retire`, {
      method: "POST",
      body: send<"RetireVersionsRequest">({ versions }),
    }),
  retirePrompt: (name: string) =>
    json<{ name: string; versions: string[]; retired: boolean }>(`/api/prompts/${enc(name)}/retire`, { method: "POST" }),
  review: (name: string, version: string, run_id: string, decision = "approved") =>
    json<ReviewResult>(`/api/prompts/${enc(name)}/versions/${version}/review`, {
      method: "POST",
      body: send<"ReviewRequest">({ run_id, decision }),
    }),
  decide: (name: string, version: string, body: RequestBody<"DecisionRequest">) =>
    json<DecisionResult>(`/api/prompts/${enc(name)}/versions/${version}/decision`, { method: "POST", body: send<"DecisionRequest">(body) }),
  publish: (name: string, version: string) =>
    json<PublishResult>(`/api/prompts/${enc(name)}/versions/${version}/publish`, { method: "POST" }),
  registerVersion: (name: string, body: RequestBody<"RegisterRequest">) =>
    json<{ name: string; version: string; base_version: string | null }>(`/api/prompts/${enc(name)}/versions`, {
      method: "POST",
      body: send<"RegisterRequest">(body),
    }),
  evalOptions: (promptName?: string) => json<EvalOptions>(`/api/evals/options${promptName ? `?prompt_name=${enc(promptName)}` : ""}`),
  /** Q6: an `eval.run` job (202); follow it in Activity (`useJob`, the tray). */
  startEval: (body: RequestBody<"EvalJobRequest">) =>
    json<JobStarted>("/api/evals/jobs", { method: "POST", body: send<"EvalJobRequest">(body) }),
  evalCheck: (promptName: string, version: string, dataset?: string | null) =>
    json<{ ok: boolean; errors: string[]; warnings: string[]; prompt_variables: string[]; dataset_inputs: string[]; cases: number }>(
      `/api/evals/check?prompt_name=${enc(promptName)}&version=${enc(version)}${dataset ? `&dataset=${enc(dataset)}` : ""}`,
    ),
  datasets: () => json<{ datasets: DatasetInfo[] }>("/api/datasets").then((r) => r.datasets),
  /** datasets plus a notice when the Unity Catalog part could not be read (seed files still listed). */
  datasetsListing: () => json<{ datasets: DatasetInfo[]; use_cases: UseCaseShape[]; notice: Notice | null }>("/api/datasets"),
  /** A file with example records in the format the upload reads, for this use case. */
  datasetTemplate: (useCase: string, format: "csv" | "json" | "jsonl") =>
    json<{ filename: string; content: string }>(`/api/usecases/${enc(useCase)}/dataset-template?format=${format}`),
  /** A sample (or edited records) as records with what is wrong or worth a look; nothing is stored. */
  previewDataset: (
    body: {
      use_case: string;
      text?: string;
      records?: DatasetRecord[];
      roles?: Record<string, string>;
      dataset?: string;
    },
    onStarted?: (id: string) => void,
  ) =>
    orJob<SampleReview>(
      json<SampleReview | JobStarted>("/api/datasets/preview", { method: "POST", body: JSON.stringify(body) }),
      onStarted,
    ),
  datasetRecords: (name: string) =>
    json<{
      label: string;
      version: string;
      records: { case_id: string; inputs: JsonObject; expectations: Expectations; tags: RecordTags }[];
    }>(`/api/datasets/${enc(name)}`),
  createDataset: (body: { use_case: string; name: string; records: DatasetRecord[]; note?: string }, onStarted?: (id: string) => void) =>
    orJob<{ name: string; records: number }>(json("/api/datasets", { method: "POST", body: JSON.stringify(body) }), onStarted),
  addRecords: (name: string, records: DatasetRecord[], note?: string, base_version?: string, onStarted?: (id: string) => void) =>
    orJob<{ name: string; added: number; version?: number }>(
      json(`/api/datasets/${enc(name)}/records`, { method: "POST", body: JSON.stringify({ records, note, base_version }) }),
      onStarted,
    ),
  datasetVersions: (name: string) => json<{ versions: DatasetVersion[] }>(`/api/datasets/${enc(name)}/versions`).then((r) => r.versions),
  datasetDiff: (name: string, from: string, to: string) =>
    json<DatasetDiff>(`/api/datasets/${enc(name)}/diff?from=${enc(from)}&to=${enc(to)}`),
  datasetChange: (name: string, body: { note: string; add: unknown[]; update: unknown[]; delete: string[]; base_version?: string }) =>
    json<{ version: number; added: number; updated: number; removed: number }>(`/api/datasets/${enc(name)}/changes`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  adoptGolden: (useCase: string, onStarted?: (id: string) => void) =>
    orJob<{ name: string; version: number; records: number }>(
      json(`/api/usecases/${enc(useCase)}/golden/adopt`, { method: "POST" }),
      onStarted,
    ),
  cliContext: () => json<Record<string, string | null>>("/api/cli/context"),
  publishedPrompts: () => json<{ prompts: PublishedPrompt[] }>("/api/playground/prompts").then((r) => r.prompts),
  playgroundPrompts: () => json<{ prompts: PublishedPrompt[]; development: DevPrompt[] }>("/api/playground/prompts"),
  cases: (promptName?: string) =>
    json<{ cases: { case_id: string; label: string; inputs?: JsonObject }[] }>(
      `/api/playground/cases${promptName ? `?prompt_name=${enc(promptName)}` : ""}`,
    ).then((r) => r.cases),
  useCases: () => json<{ use_cases: UseCase[] }>("/api/usecases").then((r) => r.use_cases),
  useCaseList: () => json<UseCaseList>("/api/usecases"),
  retireUseCase: (name: string) => json<{ name: string; retired: boolean }>(`/api/usecases/${enc(name)}/retire`, { method: "POST" }),
  experiments: (q: string, limit: number, offset: number) =>
    json<ExperimentList>(`/api/experiments?${new URLSearchParams({ q, limit: String(limit), offset: String(offset) })}`),
  labelExperiment: (id: string, label: string) =>
    json<Experiment>(`/api/experiments/${enc(id)}/label`, { method: "POST", body: JSON.stringify({ label }) }),
  assignExperiment: (id: string, org_id: string) =>
    json<Experiment>(`/api/experiments/${enc(id)}/assign`, { method: "POST", body: JSON.stringify({ org_id }) }),
  scorerFormat: () => json<{ starters: Record<string, string>; schema: unknown; builtin: Record<string, string> }>("/api/scorers/format"),
  validateScorer: (content: string) =>
    json<{ valid: boolean; errors: string[]; name?: string; content?: string; fields?: ScorerFields }>("/api/scorers/validate", {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
  scorerLibrary: () => json<ScorerLibrary>("/api/scorer-library"),
  scorers: (useCase: string) => json<ScorerListing>(`/api/usecases/${enc(useCase)}/scorers`),
  saveScorer: (useCase: string, content: string, change_note: string, ai_drafted = false) =>
    json<ScorerVersion & { name: string }>(`/api/usecases/${enc(useCase)}/scorers`, {
      method: "POST",
      body: JSON.stringify({ content, change_note, ai_drafted }),
    }),
  studio: (useCase: string) => json<StudioInfo>(`/api/usecases/${enc(useCase)}/studio`),
  /** Q8: the drafts run as background jobs; each call starts one, tells `onStarted` its ID (for the banner) and resolves
   *  with the draft when the job ends, or throws its catalogued notice. */
  studioScorer: (useCase: string, body: { request: string; kind: string; current: string }, onStarted?: (id: string) => void) =>
    settle<{ status: "draft" | "cannot" | "invalid"; explanation: string; errors: string[]; content: string | null }>(
      json<JobStarted>(`/api/usecases/${enc(useCase)}/studio/scorers`, { method: "POST", body: JSON.stringify(body) }),
      (id) => `/api/usecases/${enc(useCase)}/studio/jobs/${enc(id)}`,
      onStarted,
    ),
  studioRecords: (
    useCase: string,
    body: { scenario: string; count: number; records: DatasetRecord[]; dataset?: string; drafted: DatasetRecord[]; request: string },
    onStarted?: (id: string) => void,
  ) =>
    settle<{ status: "draft" | "cannot" | "invalid"; explanation: string; errors: string[]; asked: number; records: ReviewedRecord[] }>(
      json<JobStarted>(`/api/usecases/${enc(useCase)}/studio/records`, { method: "POST", body: JSON.stringify(body) }),
      (id) => `/api/usecases/${enc(useCase)}/studio/jobs/${enc(id)}`,
      onStarted,
    ),
  scorerVersions: (useCase: string, name: string) =>
    json<{ kind: string; versions: ScorerVersion[] }>(`/api/usecases/${enc(useCase)}/scorers/${enc(name)}`),
  scorerContent: (useCase: string, name: string, v: number) =>
    json<{ content: string }>(`/api/usecases/${enc(useCase)}/scorers/${enc(name)}/versions/${v}`),
  checkScorer: (useCase: string, name: string, v: number, onStarted?: (id: string) => void) =>
    settle<{ results: ScorerCheckResult[] }>(
      json<JobStarted>(`/api/usecases/${enc(useCase)}/scorers/${enc(name)}/versions/${v}/check`, { method: "POST" }),
      (id) => `/api/usecases/${enc(useCase)}/scorers/jobs/${enc(id)}`,
      onStarted,
    ),
  tryScorer: (useCase: string, content: string, onStarted?: (id: string) => void) =>
    settle<ScorerTrial>(
      json<JobStarted>(`/api/usecases/${enc(useCase)}/scorers/trial`, { method: "POST", body: JSON.stringify({ content }) }),
      (id) => `/api/usecases/${enc(useCase)}/scorers/jobs/${enc(id)}`,
      onStarted,
    ),
  decideScorer: (useCase: string, name: string, v: number, decision: string, note: string) =>
    json<{ version: ScorerVersion; mlflow: { status: string; detail: string; name?: string } | null }>(
      `/api/usecases/${enc(useCase)}/scorers/${enc(name)}/versions/${v}/decision`,
      { method: "POST", body: JSON.stringify({ decision, note }) },
    ),
  createUseCase: (body: { name: string; label: string } & UseCaseSettings) =>
    json<Experiment>("/api/usecases", { method: "POST", body: JSON.stringify(body) }),
  useCaseSettings: (name: string, body: UseCaseSettings) =>
    json<unknown>(`/api/usecases/${enc(name)}/settings`, { method: "POST", body: JSON.stringify(body) }),
  configurations: (useCase: string) => json<{ configurations: EvalConfiguration[] }>(`/api/usecases/${enc(useCase)}/configurations`),
  configurationOptions: (useCase: string) => json<ConfigurationOptions>(`/api/usecases/${enc(useCase)}/configurations/options`),
  saveConfiguration: (useCase: string, body: NewConfiguration) =>
    json<EvalConfiguration>(`/api/usecases/${enc(useCase)}/configurations`, { method: "POST", body: JSON.stringify(body) }),
  runConfiguration: (useCase: string, id: string) =>
    json<{ jobs: JobStarted[] }>(`/api/usecases/${enc(useCase)}/configurations/${enc(id)}/run`, { method: "POST" }),
  archiveConfiguration: (useCase: string, id: string) =>
    json<unknown>(`/api/usecases/${enc(useCase)}/configurations/${enc(id)}/archive`, { method: "POST" }),
  unassignExperiment: (id: string) => json<Experiment>(`/api/experiments/${enc(id)}/unassign`, { method: "POST" }),
  dataset: (name: string) =>
    json<{
      spec: string;
      label: string;
      version: string;
      records: { case_id: string; inputs: JsonObject; expectations: Expectations; tags: RecordTags }[];
    }>(`/api/usecases/${enc(name)}/dataset`),
  promptUseCases: () => json<{ use_cases: PromptUseCase[]; notice: Notice | null }>("/api/prompts/usecases"),
  createPrompt: (body: { use_case: string; template: string; change_note: string }) =>
    json<{ name: string; version: string }>("/api/prompts", { method: "POST", body: JSON.stringify(body) }),
  runPrompt: (body: {
    model: string;
    prompt_name: string;
    version?: string | null;
    case_id?: string | null;
    input?: string | null;
    variables?: Record<string, string> | null;
  }) => json<JobStarted>("/api/playground/run", { method: "POST", body: JSON.stringify(body) }),
};

const enc = encodeURIComponent;
export type Filters = Record<string, string[]>;
export type DashWindow = { days?: number | null; start?: string | null; end?: string | null };
export type PromptSummary = {
  name: string;
  short_name: string;
  versions: number;
  latest_version: string | null;
  updated_ms: number | null;
  published_version: string | null;
  approved_versions: string[];
  pending_versions: string[];
  configured: boolean;
  error?: string;
  can_edit?: boolean;
  can_retire?: boolean;
  can_retire_prompt?: boolean; // for the signed-in person on this prompt (buttons only)
  created_by?: string | null; // its owner, else the name on its first version
  can_share?: boolean;
  access?: PromptAccess;
  owner?: string | null;
  from_org?: string | null;
  retired?: boolean;
  retired_info?: RetiredInfo | null; // every version retired (ADR-037): retired is final
};
// How the signed-in person comes to see a prompt (ADR-043). all: their role sees every prompt; outside: shared from
// another organization, always view only; null: no sign-in, nothing is restricted.
export type PromptAccess = "owner" | "all" | "edit" | "view" | "outside" | null;
export type PromptShares = {
  name: string;
  org: { org_id: string; name: string };
  owner: { principal_id: string; name: string } | null;
  can_assign_owner: boolean;
  shares: {
    share_id: string;
    grantee_type: "person" | "org";
    grantee_id: string;
    name: string;
    email: string | null;
    access: "view" | "edit";
    outside: boolean;
    can_edit: boolean;
    active: boolean;
  }[];
  people: { principal_id: string; name: string; email: string | null; roles: string[]; can_edit: boolean }[];
};
export type ShareWith = { access: "view" | "edit"; principal_id?: string; email?: string; everyone?: boolean };
export type CloneResult = { name: string; version: string; use_case: string; records: number; records_note: string | null };
export type RetiredInfo = { by: string | null; at: string | null };
// a list's status filter from config/lifecycle.yaml (ADR-037): the choices in order and the one the page opens on
export type StatusFilters = { options: string[]; default: string };
// how each status looks (config/lifecycle.yaml statuses): label and badge tone; columns a list shows
export type StatusDisplay = { statuses?: Record<string, { label: string; tone: string }>; columns?: { use_cases?: { status?: boolean } } };
export type QueueEvidence = {
  run_id: string;
  verdict: string | null;
  combined_score: number | null;
  model_key: string | null;
  dataset_name: string | null;
  dataset_version: string | null;
  cases: number | null;
  finished_at: string | null;
};
export type QueueEntry = {
  name: string;
  short_name: string;
  version: string;
  status: PromptVersion["status"];
  created_ms: number | null;
  commit_message: string | null;
  review: Record<string, string> | null;
  evidence?: QueueEvidence | null;
  runs?: number;
  evidence_error?: string | null;
  author_principal_id?: string | null;
  yours?: boolean;
  can_decide?: boolean;
  can_evaluate?: boolean;
}; // AC13: what the signed-in person may decide
/** Queue items the signed-in person may act on: approve a pending version or publish an approved one (AC13). */
export const forMe = (entries: QueueEntry[] | undefined) => (entries ?? []).filter((e) => e.can_decide !== false);
export type ReviewQueue = {
  pending: QueueEntry[];
  approved: QueueEntry[];
  decided: QueueEntry[];
  unavailable: { name: string; short_name: string; detail: string }[];
};
export type TraceSummary = {
  trace_id: string;
  name: string | null;
  case_id: string | null;
  prompt_version: string | null;
  model: string | null;
  run_id: string | null;
  experiment_id: string | null;
  state: string;
  latency_ms: number | null;
  time_ms: number | null;
  assessments: number;
  assessments_failed: number;
  mlflow_url: string | null;
};
export type RecentTraces = { status: "ok" | "skipped"; detail?: string; traces: TraceSummary[]; window: number; experiments?: string[] };
export type SessionSummary = { session_id: string; title: string; updated_at: string; model?: string | null; agent_id?: string };
export type AgentTool = {
  name: string;
  label: string;
  purpose: string;
  backend: string;
  backend_kind: string;
  requires: string;
  enabled: boolean;
  note: string | null;
};
export type AgentInfo = {
  id: string;
  name: string;
  status: string;
  summary: string;
  agent_type: string;
  use_case_id: string | null;
  owner_team: string | null;
  risk_tier: string | null;
  is_default: boolean;
  runnable: boolean;
  opens_in: string | null;
  interface: string;
  version: number | null;
  default_model: string;
  model_source: string;
  default_model_routed: boolean;
  judge_model: string | null;
  eval_spec: string | null;
  prompt_name: string | null;
  prompt_alias: string | null;
  published_version: string | null;
  prompt_error: string | null;
  tool_provider: string;
  tools: AgentTool[];
  guardrails: string[];
  settings: Record<string, string>;
};
export type AgentRegistryStatus = { source: "registry" | "built-in"; detail: string | null };
// Agent Registry Marketplace: an agent with the one prompt it runs. The list names the prompt (registry tables);
// marketplacePrompt reads it from the Prompt Registry: the version the alias points to, else the latest.
export type AgentPromptRef = { name: string; short_name: string; alias: string; shared_with: string[] };
export type AgentPrompt = {
  name: string;
  alias: string;
  published_version?: string | null;
  alias_version?: string | null;
  latest_version?: string | null;
  versions?: number;
  shown_version?: string | null;
  shown_status?: string | null;
  template?: string | null;
  is_chat?: boolean;
  variables?: string[];
  commit_message?: string | null;
  registered?: boolean;
};
export type ToolSpec = { tool_name: string; label: string; purpose: string; backend_kind: string; required_feature: string };
export type MarketplaceAgent = Omit<AgentInfo, "published_version" | "prompt_error"> & {
  runtime: string;
  current_version: number | null;
  version_status: string | null;
  version_notes: string | null;
  prompt: AgentPromptRef | null;
  model_key: string | null;
  judge_model_key: string | null;
  org_id: string | null;
  owner_principal_id: string | null;
  retired_at?: string | null;
  retired_by?: string | null;
  tool_specs: ToolSpec[];
};
// Create / edit form (POST, PUT /api/agents/marketplace): choices come from configuration and the platform.
export type OptionChoice = { code: string; label: string; description: string };
export type CatalogChoice = { key: string; status: string; family: string | null; routed: boolean };
export type MarketplaceOptions = {
  types: OptionChoice[];
  statuses: OptionChoice[];
  risk_tiers: { tiers: OptionChoice[]; how_to_choose: string; factors: { name: string; low: string; medium: string; high: string }[] };
  app_interfaces: string[];
  suggested_agent_id: string;
  owner_team: string | null;
  owner_team_from: string | null;
  runtimes: string[];
  runtime_interfaces: Record<string, string>;
  use_cases: string[];
  models: CatalogChoice[];
  judge_models: CatalogChoice[];
  eval_specs: { name: string; prompt_name: string | null; guardrails: string[] }[];
  prompts: {
    name: string;
    short_name: string;
    alias: string;
    published_version: string | null;
    latest_version: string | null;
    used_by: string | null;
  }[];
  prompts_error: string | null;
  config_agents: string[];
  tool_backend_kinds: string[];
  tool_required_features: string[];
};
export type AgentForm = {
  agent_id?: string;
  display_name: string;
  description: string;
  agent_type: string;
  status: string;
  current_version: number | string;
  use_case_id: string;
  owner_team?: string;
  risk_tier: string;
  runs_in_app: boolean | null;
  runtime: string;
  interface: string;
  model_key: string;
  judge_model_key: string;
  eval_spec: string;
  prompt_name: string;
  guardrails: string[];
  notes: string;
  tools: ToolSpec[];
};
/** A provider's announcement that a model is deprecated or ends (MM1). Information only: nothing is retired by it. */
export type ModelNotice = {
  kind: "deprecated" | "retiring";
  cutoff_on: string | null;
  days_left: number | null;
  ended: boolean;
  replacement_key: string | null;
  source: string | null;
  note: string | null;
  edited_by: string | null; // only for people who may edit the catalog
  valid_from: string | null;
  replacement_ends_on?: string | null; // the replacement has a notice of its own that ends it
  replacement_retired?: boolean;
};
export type NoticeFields = {
  kind: string;
  cutoff_on: string | null;
  replacement_key: string | null;
  source: string | null;
  note: string | null;
};
export type ModelInfo = {
  key: string;
  task: string;
  roles: string[];
  status: string;
  family: string | null;
  provider: string | null;
  catalog_service: string | null;
  embedding_dimensions: number | null;
  verified: string | null;
  notes: string | null;
  routed: boolean;
  via_gateway: boolean;
  route: string | null;
  upstream_model: string | null;
  input_usd_per_1m: number | null;
  output_usd_per_1m: number | null;
  price_from: string | null;
  price_source: string | null;
  default_app: boolean;
  default_judge: boolean;
  in_catalog: boolean;
  gateway_route: string | null;
  changed_by: string | null;
  changed_at: string | null;
  notice: ModelNotice | null;
  register_id: string | null; // the register entry that allows this model (MM8)
  model_version: string | null;
  platform: string | null;
  register_label: string | null;
  register_retires_on: string | null; // the day the register says the model ends: suggested as a notice
  allowed: { state: "allowed" | "not_allowed" | "cannot_tell"; reason: string } | null; // null: the register is off
  retire_note: string | null;
}; // why it cannot be retired now
/** Who depends on a model (MM2): one row per thing that uses it; only the person's own organization's rows. */
export type DependentKind = "agent" | "default" | "configuration" | "published_prompt";
export type ModelDependent = {
  kind: DependentKind;
  id: string;
  name: string;
  used_as: string; // model | judge | model_and_judge | follows_default | default_chat | default_app | default_judge | embeddings
  use_case_id: string | null;
  org_id: string | null; // null: the whole platform (a default)
  org_name: string | null;
  owner: string | null;
  version: string | null;
  agent_id: string | null;
  blocks_retire: boolean;
  replaceable: boolean; // an upgrade can replace it (app chat models only)
  note: string | null;
  prompt_hidden?: boolean; // a published prompt not shared with the person: counted, its name and version not sent
};
export type ModelDependents = {
  model_key: string;
  rows: ModelDependent[];
  total: number;
  limit: number;
  offset: number;
  counts: Record<DependentKind, number>;
  blocks_retire: number;
  missing: string[]; // agents | configurations | published_prompts: parts that could not be read
  by_org: { org_id: string; name: string | null; count: number }[] | null; // catalog editors only
};
export type RegisterChoice = {
  register_id: string;
  label: string;
  provider: string;
  type: string;
  status: string;
  versions: string;
  platforms: string[];
};
export type ModelOptions = {
  gateway: string;
  tasks: string[];
  statuses: string[];
  price_sources: string[];
  register: RegisterChoice[];
  register_mode: string;
};
/** The model register (MM8): which models may be used. The council decides; people propose and edit. */
export type RegisterEntry = {
  register_id: string;
  provider: string;
  model: string;
  versions: string;
  platforms: string[];
  type: string;
  released_on: string | null;
  retires_on: string | null;
  status: "proposed" | "to_confirm" | "allowed" | "rejected" | "withdrawn"; // to_confirm: an imported approval (MM9)
  uses: string[];
  conditions: string | null;
  review_on: string | null;
  review_overdue: boolean;
  reference: string | null;
  note: string | null;
  proposed_by: string | null;
  valid_from: string | null;
};
export type RegisterList = {
  entries: RegisterEntry[];
  total: number;
  limit: number;
  offset: number;
  counts: {
    proposed: number;
    to_confirm: number;
    allowed: number;
    rejected: number;
    withdrawn: number;
    all: number;
    review_overdue: number;
    ending_soon: number; // MM11: allowed, and the provider retires it within 90 days
  };
  providers: string[];
  mode: "off" | "warn" | "enforce";
  can_edit: boolean;
  can_decide: boolean; // MM11: model.register.decide in Platform Team
  form: { types: string[]; uses: string[]; uses_of_type: Record<string, string[]>; statuses: string[]; modes: string[] };
};
/** MM9: what each row of a register file would do, or did. */
export type RegisterImportRow = {
  row: number;
  provider: string;
  model: string;
  versions: string;
  outcome: "add" | "update" | "unchanged" | "approval to confirm" | "fault";
  status: string | null;
  fault: string | null;
  register_id: string | null;
  applied: "added" | "updated" | "unchanged" | "waits for confirmation" | "not imported" | null;
};
export type RegisterImportResult = {
  checked: boolean;
  council: boolean;
  summary: { rows: number; add: number; update: number; unchanged: number; to_confirm: number; faults: number };
  rows: RegisterImportRow[];
  csv: string;
};
export type RegisterDecision = {
  decision_id: string;
  register_id: string;
  /** The entry as it was decided (review of #279): never today's entry. Null when that version is not in the history. */
  as_decided: { provider: string; model: string; versions: string; type: string; platforms: string[] } | null;
  decision: string;
  uses: string[];
  conditions: string | null;
  rationale: string | null;
  reference: string | null;
  review_on: string | null;
  source: string;
  decided_by: string;
  decided_at: string | null;
};
/** MM11: what the dialog sends. ``uses`` only when allowing; ``version``: the entry's ``valid_from`` as shown. */
export type CouncilDecisionForm = {
  decision: "allow" | "reject" | "withdraw";
  rationale: string;
  uses?: string[];
  conditions?: string;
  review_on?: string;
  version: string;
};
export type CouncilConfirmResult = {
  confirmed: number;
  results: {
    register_id: string;
    outcome: "confirmed" | "no_longer_waiting" | "changed_meanwhile" | "own_proposal" | "not_found";
    label: string;
  }[];
};
/** MM11: what rejecting or withdrawing an entry changes; nothing blocks it (the council may withdraw a model in use). */
export type RegisterImpact = Impact & {
  models: { key: string; agents: number; configurations: number; published_prompts: number; unreadable: string[] }[];
};
export type RegisterDetail = {
  entry: RegisterEntry;
  history: (RegisterEntry & { valid_to: string | null })[];
  decisions: RegisterDecision[];
  can_edit: boolean;
  can_decide: boolean;
};
export type RegisterFields = {
  provider: string;
  model: string;
  versions: string;
  platforms: string[];
  type: string;
  uses: string[];
  released_on: string | null;
  retires_on: string | null;
  review_on: string | null;
  reference: string | null;
  conditions: string | null;
  note: string | null;
};
/** Model assessment (MM10): what a model is measured against, and one assessment's scorecard. */
export type Parameter = {
  key: string;
  version: number;
  name: string;
  group: string;
  unit: string;
  kind: "measure" | "fact";
  measure: string | null;
  direction: "at_least" | "at_most";
  limit: number | null;
  requirement: "required" | "information";
  choices: string[];
  description: string;
};
export type ParameterList = { parameters: Parameter[]; can_edit: boolean };
export type AssessmentRequest = {
  register_id: string;
  model_key: string;
  compare_key: string | null;
  judge: string | null;
  datasets: { prompt_name: string; version: string }[];
};
export type AssessmentEstimate = {
  screening_calls: number;
  evaluations: number;
  golden_set_cases: number;
  golden_calls: number;
  estimated_cost: number | null;
  cost_note: string;
  models: string[];
  quality_note: string | null;
};
export type Assessment = {
  assessment_id: string;
  register_id: string;
  model_key: string;
  compare_key: string | null;
  judge_key: string | null;
  job_id: string | null;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  calls_planned: number | null;
  estimated_cost: number | null;
  started_by_name: string | null;
  created_at: string | null;
  finished_at: string | null;
};
export type AssessmentList = { assessments: Assessment[]; total: number; limit: number; offset: number };
export type ScoreCell = {
  value: string | null;
  state: "met" | "not_met" | "missing" | "information";
  cases: number | null;
  run_id: string | null;
  reason: string | null;
  source: string | null;
  entered_by: string | null;
  entered_at: string | null;
  parameter_version: number;
  limit_value: string | null;
};
export type ScoreRow = {
  key: string;
  name: string;
  group: string;
  unit: string;
  kind: "measure" | "fact";
  choices: string[];
  requirement: "required" | "information";
  direction: "at_least" | "at_most";
  limit: string | null;
  cells: Record<string, ScoreCell>;
};
export type AssessmentDetail = {
  assessment: Assessment;
  job: { job_id: string; status: JobStatus; progress: number | null; message: string | null } | null;
  models: string[];
  rows: ScoreRow[];
  verdicts: Record<string, "meets" | "does_not_meet" | "incomplete">;
  can_start: boolean;
};
export type RegisterSaved = { register_id: string; status: string; changed: boolean; reset: boolean };
export type ModelList = { models: ModelInfo[]; can_edit: boolean; form: ModelOptions };
/** What the form saves (ADR-041); the prices are US dollars per 1 million tokens. */
export type ModelFields = {
  key: string;
  model_service: string;
  task: string;
  roles: string[];
  status: string;
  family: string | null;
  provider: string | null;
  notes: string | null;
  gateway_route: string | null;
  gateway_model: string | null;
  register_id: string | null; // MM8: the register entry, version and platform the model names
  model_version: string | null;
  platform: string | null;
  embedding_dimensions: number | null;
  input_usd_per_1m: number | null;
  output_usd_per_1m: number | null;
  price_source: string;
};
export type GatewayInfo = {
  kind: string;
  base_url: string | null;
  auth_type: string;
  auth_header: string | null;
  timeout_seconds: number;
  max_retries: number;
  profile: string;
  environment: string;
  can_configure: boolean;
};
/** The connection to Kong (ADR-042). A secret's state, never its value. */
type SecretState = "stored" | "deployment" | "missing" | "unreadable" | "none";
export type ConnectionCheck = { name: string; status: "ok" | "warning" | "failed" | "skipped"; detail: string };
export type GatewayConnection = {
  source: "app" | "deployment";
  updated_by: string | null;
  updated_at: string | null;
  base_url: string | null;
  key_header: string;
  key_state: SecretState;
  managed: boolean;
  admin_url: string | null;
  token_state: SecretState;
  workspace: string | null;
  environment: string;
  models: string[];
  agents: number;
  can_store_secrets: boolean;
  checks?: ConnectionCheck[];
  written?: { agents: number; failed: number | null } | null;
};
export type ConnectionFields = {
  base_url: string;
  key_header: string;
  key: string;
  managed: boolean;
  admin_url: string;
  token: string;
  no_token: boolean;
  workspace: string;
  environment: string;
  models: string;
};
// Agents in the AI gateway (ADR-039): the state of each, and a new key (only in the answer that creates it)
export type GatewayAgent = {
  agent_id: string;
  name: string;
  status: "in_sync" | "failed" | "waiting";
  reason: string | null;
  key: "active" | "lost" | "none";
  key_created_at: string | null;
  calls: number | null;
  errors: number | null;
  prompt_seen: string | null; // last 7 days, from the gateway's log
  prompt_behind: string | null;
  models: string[] | null; // the aliases it may call; null: every one
  runs_in_app: boolean;
  paused: boolean;
  stopped_at: string | null;
  stop_reason: string | null;
};
/** The model behind each gateway alias (AG4). `wanted` differs from `model` until the gateway has taken the change. */
export type GatewayAlias = {
  route: string;
  names: string[];
  model: string | null;
  wanted: string | null;
  status: "in_sync" | "waiting" | "failed";
  reason: string | null;
  changeable: boolean;
  fixed: boolean;
  changed_at: string | null;
};
export type GatewayModels = { enabled: boolean; aliases: GatewayAlias[]; choices: string[]; judges: string[] }; // the published prompt, when the agent reports another one
export type GatewayAgents = {
  enabled: boolean;
  gateway: string;
  base_url: string | null;
  key_header: string | null;
  prompt_header: string | null;
  aliases: string[];
  agents: GatewayAgent[];
  last_check: { at: string | null; error: string | null; changes: number; failed: number } | null;
};
export type NewGatewayKey = { agent_id: string; key: string; created_at: string; replaced: boolean; old_key_removed: boolean };
export type DoctorStatus = "MISSING" | "UNKNOWN" | "OK";
export type DoctorFinding = {
  status: DoctorStatus;
  item: string;
  group: "access" | "config" | "code";
  file: string;
  line: number | null;
  value_in_file: string;
  found_in_workspace: string;
  replace_with: string;
  ask: string;
};
export type DoctorResult =
  | { available: false; reason: string }
  | { available: true; ran: false }
  | {
      available: true;
      ran: true;
      generated_at: string;
      runs_as: string;
      ok: boolean;
      counts: Record<DoctorStatus, number>;
      findings: DoctorFinding[];
      asks: { status: DoctorStatus; item: string; ask: string }[];
      suggested_yaml: string;
    };
export type PromptVersion = {
  version: string;
  status: "published" | "approved" | "rejected" | "pending review" | "retired";
  aliases: string[];
  created_ms: number | null;
  commit_message: string | null;
  template: string;
  is_chat: boolean;
  variables: string[];
  tags: Record<string, string>;
  review: Record<string, string> | null;
  latest?: boolean;
  retired?: RetiredInfo | null;
};
// can_edit / can_retire: what the signed-in person may do on this prompt (its org and owner), for buttons only.
// deleted_versions: removed from the registry before retiring replaced deleting; their history stays.
export type PromptVersions = {
  versions: PromptVersion[];
  eval_runs: EvalRun[];
  deleted_versions?: { version: string; by: string | null; at: string | null }[];
  can_edit?: boolean;
  can_retire?: boolean;
  can_retire_prompt?: boolean;
  created_by?: string | null;
  retired?: boolean;
  can_share?: boolean;
  access?: PromptAccess;
  owner?: string | null;
  from_org?: string | null;
  used_by_agents?: string[];
}; // live agents running it: retire or move them before the prompt is retired
export type EvalJob = {
  job_id: string;
  prompt_name: string;
  version: string;
  model: string | null;
  judges: boolean;
  limit: number | null;
  dataset?: string | null;
  config_id?: string | null;
  config_name?: string | null;
  status: "queued" | "running" | "finished" | "blocked" | "failed" | "cancelled";
  phase: string;
  done: boolean;
  /** 0..1 (Q6: the queue's progress). */
  progress: number | null;
  elapsed_s: number | null;
  created_at: number;
  run_id: string | null;
  verdict: string | null;
  combined_score: number | null;
  hard_gate_pass_rate: number | null;
  cases: number | null;
  error: string | null;
};
// ref: where the version's records are read from (v<n> own snapshot, d<n> Delta time travel; null: not readable)
export type DatasetVersion = {
  version: number | null;
  delta_version: number | null;
  ref: string | null;
  snapshot?: boolean;
  note: string;
  by?: string;
  at?: string;
  added?: number;
  updated?: number;
  removed?: number;
  records?: number;
  digest?: string;
  source: "app" | "delta";
};
// what a record of a use case must fit; seed: it has a reviewed seed file to adopt as its golden set
// ``name`` is the evaluation spec (one prompt); ``use_case`` the use case it belongs to, which may have several
export type UseCaseShape = {
  name: string;
  use_case: string;
  label: string | null;
  input_variables: string[];
  output_fields: string[];
  seed: boolean;
};
export type DatasetRecord = {
  dataset_record_id?: string;
  inputs: JsonObject;
  expectations: Expectations;
  tags: RecordTags;
};
// What a prompt of this use case must use and contain. name_taken: another organization has a prompt of this name.
export type PromptUseCase = UseCaseShape & {
  adapter: string;
  prompt_name: string;
  registered: boolean;
  name_taken: boolean;
  prompt_hidden?: boolean;
  versions: number;
  gates: string[];
  decision_field: string | null;
  field_meanings?: Record<string, string>;
  retired?: boolean;
};
export type ReviewedRecord = { record: DatasetRecord; errors: string[]; warnings: string[]; picked: boolean; reason?: string };
export type ScorerFields = {
  format: string;
  name: string;
  kind: "rubric" | "judge";
  description?: string;
  weight?: number;
  criterion?: { type: string; field?: string; fields?: string[]; value?: unknown; [key: string]: unknown };
  judge?: { type: string; guidelines?: string[]; instructions?: string };
  examples: { expected: "pass" | "fail"; inputs?: unknown; outputs: unknown }[];
};
type StudioReady = { can_draft: boolean; notice: Notice | null; prompt_version: string | null };
export type StudioInfo = StudioReady & {
  model: string;
  starters: { kind: "rubric" | "judge"; content: string; explanation: string }[];
  suggestion: { kind: "rubric" | "judge"; content: string; explanation: string } | null; // fits the use case's records
  records: StudioReady & { max_count: number; scenarios: { name: string; label: string; explanation: string }[] };
};
export type SampleReview = { advice?: string[]; columns: string[]; roles: Record<string, string> | null; records: ReviewedRecord[] };
export type DatasetInfo = {
  name: string;
  short_name: string;
  use_case: string;
  source: "golden_set" | "unity_catalog" | "platform";
  records?: number;
  version?: string;
  path?: string;
  updated?: string;
  owner?: string;
  golden?: boolean;
  adopted?: boolean;
  changed_by?: string;
};
export type EvalOptions = {
  prompt_name: string;
  profile: string;
  default_model: string;
  judge_model: string;
  models: Model[];
  datasets: DatasetInfo[];
  spec: {
    name: string;
    available: boolean;
    reason?: string;
    configurations?: string;
    dataset?: string;
    dataset_version?: string;
    cases?: number | null;
    hard_gates?: string[];
    rubric?: string[];
    judges?: string[];
    pass_threshold?: number;
    scorer_version?: string;
    /** The golden set belongs to another organization and is left out. */
    golden_unavailable?: boolean;
    golden?: {
      available?: boolean;
      name: string | null;
      exists: boolean;
      adopted: boolean;
      version?: string | null;
      records?: number | null;
    };
  };
};
export type DevPrompt = {
  name: string;
  short_name: string;
  version: string;
  status: string;
  commit_message: string | null;
  variables: string[];
  latest: boolean;
};
export type UseCase = {
  use_case?: string; // the use case: one MLflow experiment, one or more prompts
  name: string;
  adapter: string;
  prompt_name: string;
  scorer_version: string;
  source: string;
  error?: string;
  prompt: { registered: boolean; versions: number; published_version: string | null };
  golden?: {
    available?: boolean;
    name: string | null;
    exists: boolean;
    adopted: boolean;
    version?: string | null;
    records?: number | null;
  };
  prompt_hidden?: boolean; // it has a prompt that is not shared with the person (ADR-043)
  can_evaluate?: boolean;
  latest_version?: string | null;
  latest_run?: {
    prompt_version: string;
    run_id: string;
    verdict: string;
    combined_score: number | null;
    cases: number;
    model_key: string;
    dataset_name: string;
    finished_at: string;
  } | null;
  dataset: { label: string; version: string; cases: number; source: string; input_variables: string[]; expectation_keys: string[] };
  output_fields: string[];
  hard_gates: (JsonObject & { name: string; type: string })[];
  rubric: (JsonObject & { name: string; type: string; weight: number })[];
  judges: JsonObject;
  scoring: { rubric_weight: number; judge_weight: number; pass_threshold: number };
};
// A use case is an MLflow experiment (ADR-030). kind: spec = defined in the evaluation specs; system = the
// platform's own (never assigned); external = made outside the platform, until an administrator assigns it.
export type Experiment = {
  experiment_id: string;
  name: string;
  kind: "spec" | "system" | "external";
  updated_ms: number | null;
  use_case_id: string | null;
  label: string | null;
  managed: boolean;
  org_id: string;
  assignable: boolean;
  url?: string | null;
  prompt_hidden?: boolean;
};
// field_meanings: output field -> what belongs in it, in the developer's words
export type UseCaseSettings = {
  variables: string[];
  output_fields: string[];
  decision_field: string | null;
  field_meanings: Record<string, string>;
};
// How a scorer does on the correct answers of the use case's own records; advice only (X-26)
export type ScorerTrial = {
  level: "ok" | "warn" | "bad" | "none";
  message: string;
  tried: number;
  passed: number;
  failures: { case_id: string; answer: string; rationale: string }[];
};
// Every scorer of the organization (X-27). pass_rate: in the latest run that had it
export type LibraryScorer = {
  use_case: string;
  use_case_label: string;
  kind: "gate" | "rubric" | "judge";
  name: string;
  source: "custom" | "configured" | "built_in";
  status: "active" | ScorerVersion["status"];
  latest_version: number | null;
  approved_version: number | null;
  own: boolean;
  pass_rate: number | null;
  cases: number | null;
  run_id: string | null;
  run_at: string | null;
};
export type ScorerLibrary = { scorers: LibraryScorer[]; use_cases: { name: string; label: string }[]; notice: Notice | null };
export type ScorerListing = {
  custom: {
    name: string;
    kind: string;
    latest_version: number;
    latest_status: string;
    approved_version: number | null;
    can_edit: boolean;
  }[];
  builtin: { name: string; description: string; fields?: string[] }[];
  settings: UseCaseSettings | null; // null: the evaluation spec holds them
};
export type ScorerVersion = {
  version: number;
  status: "draft" | "approved" | "rejected" | "retired";
  ai_drafted: boolean;
  change_note: string | null;
  created_at: string;
  check_status: "passed" | "failed" | null;
  check_summary: string | null;
  check_model: string | null;
  checked_at: string | null;
  decided_at: string | null;
  self_approved: boolean | null;
  decision_note: string | null;
  can_approve: boolean;
  can_reject: boolean;
  own: boolean;
};
export type ScorerCheckResult = { example: number; expected: string; actual: string; correct: boolean; rationale: string };
// A saved selection; a run uses exactly this (ADR-030). prompts: version numbers, "latest" or "@champion"
type Scoring = { rubric_weight: number; judge_weight: number; pass_threshold: number };
type ScorerChoice = { source: "spec" | "custom"; kind: "rubric" | "judge"; name: string };
export type EvalConfiguration = {
  config_id: string;
  name: string;
  prompt_name: string;
  prompts: string[];
  models: string[];
  judge_model: string;
  dataset_name: string;
  dataset_version: string;
  scorers: (ScorerChoice & { version: number | null })[];
  scoring: Scoring;
  created_at: string;
  can_archive: boolean;
  runs: {
    run_id: string;
    prompt_version: string;
    model_key: string;
    cases: number;
    combined_score: number;
    verdict: string;
    finished_at: string;
  }[];
};
export type NewConfiguration = {
  name: string;
  prompt_name: string;
  prompts: string[];
  models: string[];
  dataset_name: string;
  dataset_version: string;
  scorers: ScorerChoice[];
} & Scoring;
export type ConfigurationOptions = {
  prompts: { name: string; versions: string[]; published_version: string | null }[];
  datasets: { name: string; label: string; versions: { version: string; records: number | null }[] }[];
  scorers: (ScorerChoice & { version?: number; weight?: number })[];
  always: string[];
  models: string[];
  judge_model: string;
  scoring: Scoring;
  min_threshold: number;
  max_runs: number;
};
export type ExperimentList = { experiments: Experiment[]; total: number; truncated: boolean; orgs: { org_id: string; name: string }[] };
// lifecycle: per use case (ADR-037), its status and the Edit / Retire buttons for the signed-in person
export type UseCaseLifecycle = {
  status: "active" | "paused" | "retired";
  retired_at: string | null;
  retired_by: string | null;
  can_edit: boolean;
  edit_note: string | null;
  can_retire: boolean;
  retire_note: string | null;
};
export type UseCaseList = {
  use_cases: UseCase[];
  managed: Experiment[];
  spec_experiments: Record<string, { experiment_id: string; url: string | null }>;
  can_assign: boolean;
  notice: Notice | null;
  lifecycle?: Record<string, UseCaseLifecycle>;
  filters?: StatusFilters;
} & StatusDisplay;
export type PublishedPrompt = {
  name: string;
  short_name: string;
  version: string;
  commit_message: string | null;
  variables: string[];
  approved_by?: string;
};

/** The notice to show for any caught error (ApiError, a chat error event, a network failure, text). */
export function noticeOf(e: unknown): Notice | string {
  if (e instanceof ApiError) return e.notice ?? e.detail;
  if (e && typeof e === "object" && "title" in e && "message" in e) return e as Notice;
  const text = String((e as { message?: unknown } | null | undefined)?.message ?? e);
  if (/failed to fetch|networkerror|load failed|network request failed/i.test(text)) return clientNotice(0)!;
  return text;
}

/** One line for places that show text only (toasts, inline checks); pages use <ErrorNotice>. */
export function errorText(e: unknown): string {
  const n = noticeOf(e);
  return typeof n === "string" ? n : `${n.title}. ${n.message} ${n.action}`.trim();
}

export async function streamChat(
  body: { message: string; model?: string; session_id?: string | null; agent_id?: string },
  onEvent: (e: AgentEvent) => void,
  signal?: AbortSignal,
) {
  const response = await sendChange("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  await readEvents(response, onEvent);
}

/** A reply of the person's own conversation from its first event on, as it comes (Q11): one left or still running. */
export async function followTurn(sessionId: string, turnId: string, onEvent: (e: AgentEvent) => void, signal?: AbortSignal) {
  const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}?after=0`, { signal });
  await readEvents(response, onEvent);
}

async function readEvents(response: Response, onEvent: (e: AgentEvent) => void) {
  if (!response.ok || !response.body) throw await apiError(response);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      const data = chunk.split("\n").find((line) => line.startsWith("data: "));
      if (data) onEvent(JSON.parse(data.slice(6)));
    }
  }
}

export const fmt = {
  ms: (v?: number | null) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`),
  usd: (v?: number | null) => (v == null ? "–" : v < 0.01 ? `$${v.toFixed(5)}` : `$${v.toFixed(3)}`),
  int: (v?: number | null) => (v == null ? "–" : Intl.NumberFormat().format(v)),
  pct: (v?: number | null) => (v == null ? "–" : `${(Number(v) * 100).toFixed(1)}%`),
  when: (v?: string | number | null) => {
    if (v == null || v === "") return "–";
    const d = typeof v === "number" ? new Date(v) : new Date(String(v).replace(" ", "T"));
    return isNaN(d.getTime()) ? String(v) : d.toISOString().slice(0, 16).replace("T", " ");
  },
};
