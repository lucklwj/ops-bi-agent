export interface DatasetColumn {
  name: string;
  label: string;
  type: string;
  null_ratio: number;
  distinct: number;
  samples: string[];
  is_constant: boolean;
}

export interface MetricDef {
  id: string;
  name: string;
  format: "number" | "currency" | "percent" | "integer";
  expression: string;
  caveats: string[];
  source: string;
  default_chart: string;
}

export interface QuestionCard {
  text: string;
  spec: Record<string, unknown>;
}

export interface Dataset {
  id: string;
  name: string;
  subtitle: string;
  table: string;
  views: string[];
  rows: number;
  anchor: string | null;
  capabilities: Record<string, string | boolean>;
  time_field: string;
  time_label: string;
  grain: string;
  unit: string;
  source: string;
  license: string;
  ready: boolean;
  missing_reason: string | null;
  traps: string[];
  columns: DatasetColumn[];
  questions: QuestionCard[];
  metrics: MetricDef[];
}

export interface LlmMode {
  mode: "mock" | "deepseek";
  model: string;
  message: string;
  fallback_reason?: string | null;
}

export interface HealthPayload {
  status: string;
  env?: string;
  auth_required?: boolean;
  storage?: string;
  upload_mode?: "direct" | "presigned";
  llm: LlmMode;
  datasets: Array<{ id: string; ready: boolean; rows: number }>;
}

export interface AuthUser {
  user_id: string;
  expires_at: number | null;
}

export interface ClarificationOption {
  label: string;
  description: string;
  spec: Record<string, unknown>;
  assumptions: string[];
}

export interface Clarification {
  question: string;
  options: ClarificationOption[];
  turn_id?: string;
}

export interface SemanticsTerm {
  term_id: string;
  dataset_id: string;
  term: string;
  definition: string;
  metric_id: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface SemanticsCustomMetric {
  metric_id: string;
  dataset_id: string;
  name: string;
  source: string;
  formula: Record<string, unknown>;
  format: string;
  default_chart: string;
  caveats: string[];
  synonyms: string[];
}

export interface SemanticsPayload {
  terms: SemanticsTerm[];
  custom_metrics: SemanticsCustomMetric[];
}

export type ExampleStatus = "pending" | "approved" | "rejected";

export interface ExampleItem {
  example_id: string;
  dataset_id: string;
  turn_id: string;
  question: string;
  spec: Record<string, unknown> | null;
  status: ExampleStatus;
  note: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ExampleListPayload {
  examples: ExampleItem[];
  count: number;
}

export type PlannerNoteStatus = "pending" | "approved" | "rejected";

export interface PlannerNoteItem {
  note_id: string;
  dataset_id: string;
  turn_id: string;
  question: string;
  reason: string;
  error_code: string | null;
  error_message: string | null;
  spec: Record<string, unknown> | null;
  spec_role: string | null;
  failed_spec: Record<string, unknown> | null;
  status: PlannerNoteStatus;
  note: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface PlannerNoteListPayload {
  notes: PlannerNoteItem[];
  count: number;
}

export interface InspectionAction {
  type: "run_spec" | "show_profile";
  title?: string;
  question?: string;
  spec?: Record<string, unknown>;
  field?: string;
}

export interface InspectionFinding {
  id: string;
  kind: string;
  severity: string;
  title: string;
  detail: string;
  evidence: Record<string, unknown>;
  action: InspectionAction;
}

export interface InspectionPayload {
  status: "disabled" | "pending" | "running" | "ok" | "error";
  findings: InspectionFinding[];
  error: string | null;
  updated_at?: string | null;
}

export interface ProjectFile {
  file_id: string;
  filename: string;
  table_name: string;
  status: "pending" | "processing" | "ready" | "error";
  rows: number;
  error: string | null;
  upload_url?: string | null;
  headers?: Record<string, string> | null;
  direct?: boolean | null;
}

export interface UploadProject {
  project_id: string;
  name: string | null;
  status: "pending" | "processing" | "ok" | "error";
  files: ProjectFile[];
  primary_table: string | null;
  relations_confirmed: boolean;
  needs_relations: boolean;
  error: string | null;
}

export interface RelationColumn {
  name: string;
  label: string;
  type: string;
  family: string | null;
}

export interface RelationSuggestion {
  left_table: string;
  left_column: string;
  right_table: string;
  right_column: string;
  left_type: string | null;
  right_type: string | null;
  eligible: boolean;
  reason: string;
  total_rows: number;
  non_null: number;
  unique: number;
  null_count: number;
  duplicate_count: number;
}

export interface RelationSuggestionList {
  primary_table: string;
  tables: string[];
  columns: Record<string, RelationColumn[]>;
  suggestions: RelationSuggestion[];
}

export interface RelationPreviewPayload {
  primary_table: string;
  left_column: string;
  right_table: string;
  right_column: string;
}

export interface UploadProjectSummary {
  project_id: string;
  name: string | null;
  status: string;
  needs_relations: boolean;
  error: string | null;
  created_at: string | null;
}

export interface UploadProjectList {
  projects: UploadProjectSummary[];
}

export interface ConfirmProjectRelationsPayload {
  primary_table: string;
  relations: Array<{
    right_table: string;
    left_column: string;
    right_column: string;
    join_type: "left" | "inner";
  }>;
}

export interface PresignPayload {
  upload_id: string;
  key: string;
  url: string;
  headers: Record<string, string>;
  expires_at: number;
}

export interface UploadJobPayload {
  upload_id: string;
  status: "pending" | "processing" | "ok" | "error";
  filename: string | null;
  dataset: Dataset | null;
  error: string | null;
}

export interface ReportImageTarget {
  card_id: string;
  key: string;
  url: string;
  headers: Record<string, string>;
}

export interface ReportImagePresignPayload {
  draft_id: string;
  images: ReportImageTarget[];
}

export interface UpdateTargetColumn {
  name: string;
  label: string;
  type: string;
}

export interface UpdateTarget {
  table: string;
  label: string;
  rows: number;
  columns: UpdateTargetColumn[];
  key_candidates: string[];
}

export interface UpdateTargets {
  dataset_id: string;
  kind: "single" | "project";
  data_version: number;
  targets: UpdateTarget[];
}

export interface DatasetUpdateFile {
  file_id: string;
  filename: string | null;
  target_table: string;
  mode: "overwrite" | "append" | "upsert";
  key_columns: string[];
  status: "pending" | "processing" | "ready" | "error";
  rows: number;
  error: string | null;
  upload_url?: string | null;
  headers?: Record<string, string> | null;
  direct?: boolean | null;
}

export interface DatasetUpdate {
  update_id: string;
  dataset_id: string;
  status: "pending" | "processing" | "ok" | "error";
  error: string | null;
  data_version: number | null;
  files: DatasetUpdateFile[];
}

export interface DatasetListPayload {
  mode: LlmMode;
  datasets: Dataset[];
  uploads_total: number;
  uploads_offset: number;
  uploads_limit: number;
  uploads_has_more: boolean;
}

export interface SessionPayload {
  session_id: string;
  dataset: Dataset;
  mode: LlmMode;
}

export interface UploadPayload {
  upload_id: string;
  dataset: Dataset;
}

export interface TurnSummary {
  turn_id: string;
  question: string;
  status: string;
  created_at: string;
  latency_ms: number;
  repairs: number;
  error: string | null;
  mode: string | null;
  has_chart: boolean;
}

export interface SessionTurnsPayload {
  session_id: string;
  turns: TurnSummary[];
}

export interface SessionSummary {
  session_id: string;
  title: string;
  dataset_id: string;
  dataset_name: string | null;
  kind: string | null;
  turn_count: number;
  created_at: string | null;
  last_activity_at: string | null;
  pinned_at: string | null;
}

export interface SessionListPayload {
  sessions: SessionSummary[];
}

export interface SessionPinPayload {
  session_id: string;
  pinned_at: string | null;
}

export interface StageEvent {
  stage: string;
  label: string;
  status: "start" | "done" | "retry" | "error" | "skip";
  detail?: string;
  attempt?: number;
  elapsed_ms?: number;
  latency_ms?: number;
  tokens_in?: number;
  tokens_out?: number;
  turn_id?: string;
}

export type TimeGrain = "day" | "week" | "month" | "quarter" | "year";

export interface ChartSpec {
  type: "line" | "bar" | "pie" | "kpi" | "table" | "funnel" | "heatmap" | "pareto";
  x: string | null;
  y: string[];
  series: string | null;
  grain?: TimeGrain | null;
  title: string | null;
  number_format: Record<string, string>;
  labels: Record<string, string>;
  unit: string | null;
  note: string | null;
  annotations?: Array<{ kind: string; value: number }>;
  analysis_kind?: "cohort" | "funnel" | "pareto" | "period_compare" | null;
  model_summary?: Record<string, unknown>;
}

export interface TurnStep {
  step_id: string;
  index: number;
  title: string;
  purpose: string;
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
  row_count: number;
  truncated?: boolean;
  sql: string;
  spec: Record<string, unknown>;
  status: string;
}

export interface DiagnosticMeta {
  anomaly: { period: string; start: string; end: string; pct: number | null };
  dimension: { field: string; label: string };
  metric: string;
}

export interface ChartPayload {
  turn_id: string;
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
  row_count: number;
  truncated: boolean;
  sql: string;
  spec: Record<string, unknown>;
  metric_names: string[];
  steps?: TurnStep[];
  diagnostic?: DiagnosticMeta;
}

export interface InsightFact {
  text: string;
  step_id?: string;
  evidence?: Record<string, unknown> | null;
}

export interface InsightHypothesis {
  text: string;
  basis?: string | null;
}

export interface Insight {
  headline: string;
  facts?: InsightFact[];
  hypotheses?: InsightHypothesis[];
  bullets?: Array<{ text: string; evidence?: Record<string, unknown> | null }>;
  caveats: string[];
  next_suggestions: string[];
  generated_by: string;
}

export interface DoneEvent {
  turn_id: string;
  status: string;
  repairs: number;
  latency_ms: number;
  tokens?: { in: number; out: number };
  result_url?: string;
}

export interface TurnDetail {
  turn_id: string;
  session_id: string | null;
  question: string;
  spec: Record<string, unknown> | null;
  sql: string | null;
  chart: ChartPayload | null;
  steps?: TurnStep[] | null;
  insight: Insight | null;
  clarification?: Clarification | null;
  result: { columns: string[]; rows: Array<Array<string | number | null>> } | null;
  status: string;
  error: string | null;
  repairs: number;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
  mode: string | null;
  feedback: string | null;
  created_at: string;
}

export interface BoardCard {
  card_id: string;
  title: string;
  dataset_id: string | null;
  dataset_name: string | null;
  spec: Record<string, unknown> | null;
  sql: string | null;
  chart: ChartSpec | null;
  insight: Insight | null;
  result: { columns: string[]; rows: Array<Array<string | number | null>> } | null;
  created_at: string;
}

export interface BoardListPayload {
  cards: BoardCard[];
  count: number;
}

export interface BoardReportRequest {
  card_ids: string[];
  title?: string;
  subtitle?: string;
  scenario?: string;
  images?: Record<string, string>;
  image_keys?: Record<string, string>;
  image_draft_id?: string;
  client_request_id?: string;
}

export type ReportStatus =
  | "queued"
  | "running"
  | "ok"
  | "error"
  | "cancelled"
  | "interrupted";

export interface ReportJob {
  report_id: string;
  status: ReportStatus;
  progress: string;
  download_url: string | null;
  error: string | null;
  model: string | null;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
  created_at: string | null;
}

export interface RefreshPayload {
  card_id: string;
  sql: string;
  columns: string[];
  rows: Array<Array<string | number | null>>;
  row_count: number;
  chart: ChartSpec;
  generated_at: string;
}

export interface MonitorSummary {
  range_days: number;
  total_turns: number;
  ok_rate: number;
  latency: { p50: number; p95: number; max: number };
  tokens: { in: number; out: number };
  first_pass_rate: number;
  self_heal_rate: number;
  stage_latency: Record<string, { p50: number; p95: number; count: number }>;
  errors: Record<string, number>;
  daily: Record<string, { turns: number; tokens_in: number; tokens_out: number }>;
  recent_failures: Array<{
    turn_id: string;
    question: string;
    status: string;
    error: string | null;
    created_at: string;
  }>;
}
