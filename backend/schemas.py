"""HTTP contracts: every route declares its response model and error envelope.

The handbook requires each API to define request, response and error shapes, and
requires one uniform error structure: ``{"error": {"code": ..., "message": ...}}``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .models import ChartSpec, Clarification, Insight

# ---------------------------------------------------------------------------
# Error envelope
# ---------------------------------------------------------------------------


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorEnvelope, "description": "请求不合法"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源未就绪"},
    410: {"model": ErrorEnvelope, "description": "资源已过期"},
    413: {"model": ErrorEnvelope, "description": "上传内容过大"},
    422: {"model": ErrorEnvelope, "description": "参数校验失败"},
    429: {"model": ErrorEnvelope, "description": "请求过于频繁"},
    500: {"model": ErrorEnvelope, "description": "服务内部错误"},
    503: {"model": ErrorEnvelope, "description": "依赖服务暂不可用"},
}


# ---------------------------------------------------------------------------
# LLM / datasets
# ---------------------------------------------------------------------------


class LlmModeOut(BaseModel):
    mode: Literal["mock", "deepseek"]
    model: str
    message: str
    fallback_reason: str | None = None


class DatasetColumnOut(BaseModel):
    name: str
    label: str
    type: str = ""
    null_ratio: float = 0.0
    distinct: int = 0
    samples: list[str] = Field(default_factory=list)
    is_constant: bool = False


class MetricOut(BaseModel):
    id: str
    name: str
    format: str
    expression: str
    caveats: list[str] = Field(default_factory=list)
    source: str
    default_chart: str


class QuestionOut(BaseModel):
    text: str
    spec: dict[str, Any]


class DatasetCardOut(BaseModel):
    id: str
    name: str
    subtitle: str = ""
    table: str
    views: list[str] = Field(default_factory=list)
    rows: int
    anchor: str | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)
    time_field: str = ""
    time_label: str = ""
    grain: str = ""
    unit: str = ""
    source: str = ""
    license: str = ""
    ready: bool
    missing_reason: str | None = None
    traps: list[str] = Field(default_factory=list)
    columns: list[DatasetColumnOut] = Field(default_factory=list)
    questions: list[QuestionOut] = Field(default_factory=list)
    metrics: list[MetricOut] = Field(default_factory=list)


class DatasetHealthOut(BaseModel):
    id: str
    ready: bool
    rows: int


class HealthOut(BaseModel):
    status: str
    env: str = "dev"
    auth_required: bool = False
    storage: str = "local"
    upload_mode: str = "direct"
    llm: LlmModeOut
    datasets: list[DatasetHealthOut]


class DatasetListOut(BaseModel):
    mode: LlmModeOut
    datasets: list[DatasetCardOut]
    uploads_total: int = 0
    uploads_offset: int = 0
    uploads_limit: int = 24
    uploads_has_more: bool = False


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


class CreateSessionRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=64)


class SessionPinRequest(BaseModel):
    pinned: bool


class AuthLoginRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class AuthMeOut(BaseModel):
    user_id: str
    expires_at: int | None = None


class PresignRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=1, le=50 * 1024 * 1024)
    content_type: str = Field(default="application/octet-stream", max_length=100)


class PresignOut(BaseModel):
    upload_id: str
    key: str
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    expires_at: int


class ReportImagePresignRequest(BaseModel):
    card_ids: list[str] = Field(min_length=1, max_length=20)


class ReportImageTarget(BaseModel):
    card_id: str
    key: str
    url: str
    headers: dict[str, str] = Field(default_factory=dict)


class ReportImagePresignOut(BaseModel):
    draft_id: str
    images: list[ReportImageTarget]


class ProjectFileCreateRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)


class UploadProjectCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    files: list[ProjectFileCreateRequest] = Field(min_length=1)


class ProjectFileOut(BaseModel):
    file_id: str
    filename: str
    table_name: str
    status: str
    rows: int = 0
    error: str | None = None
    upload_url: str | None = None
    headers: dict[str, str] | None = None
    direct: bool | None = None


class UploadProjectOut(BaseModel):
    project_id: str
    name: str | None = None
    status: str
    files: list[ProjectFileOut] = Field(default_factory=list)
    primary_table: str | None = None
    relations_confirmed: bool = False
    needs_relations: bool = False
    error: str | None = None


class UploadProjectSummaryOut(BaseModel):
    project_id: str
    name: str | None = None
    status: str
    needs_relations: bool = False
    error: str | None = None
    created_at: str | None = None


class UploadProjectListOut(BaseModel):
    projects: list[UploadProjectSummaryOut] = Field(default_factory=list)


class RelationSuggestionOut(BaseModel):
    left_table: str
    left_column: str
    right_table: str
    right_column: str
    left_type: str | None = None
    right_type: str | None = None
    eligible: bool = False
    reason: str = ""
    total_rows: int = 0
    non_null: int = 0
    unique: int = 0
    null_count: int = 0
    duplicate_count: int = 0


class RelationColumnOut(BaseModel):
    name: str
    label: str
    type: str
    family: str | None = None


class RelationSuggestionListOut(BaseModel):
    primary_table: str
    tables: list[str] = Field(default_factory=list)
    columns: dict[str, list[RelationColumnOut]] = Field(default_factory=dict)
    suggestions: list[RelationSuggestionOut] = Field(default_factory=list)


class RelationPreviewRequest(BaseModel):
    primary_table: str | None = Field(default=None, max_length=64)
    left_column: str = Field(min_length=1, max_length=128)
    right_table: str = Field(min_length=1, max_length=64)
    right_column: str = Field(min_length=1, max_length=128)


class RelationConfirmItem(BaseModel):
    right_table: str = Field(min_length=1, max_length=64)
    left_column: str = Field(min_length=1, max_length=128)
    right_column: str = Field(min_length=1, max_length=128)
    join_type: Literal["left", "inner"] = "left"


class RelationsConfirmRequest(BaseModel):
    primary_table: str = Field(min_length=1, max_length=64)
    relations: list[RelationConfirmItem] = Field(default_factory=list)


class UpdateTargetColumnOut(BaseModel):
    name: str
    label: str
    type: str


class UpdateTargetOut(BaseModel):
    table: str
    label: str
    rows: int
    columns: list[UpdateTargetColumnOut] = Field(default_factory=list)
    key_candidates: list[str] = Field(default_factory=list)


class UpdateTargetsOut(BaseModel):
    dataset_id: str
    kind: str
    data_version: int
    targets: list[UpdateTargetOut] = Field(default_factory=list)


class UpdateFileCreateRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    target_table: str = Field(min_length=1, max_length=64)
    mode: Literal["overwrite", "append", "upsert"] = "overwrite"
    key_columns: list[str] = Field(default_factory=list)


class DatasetUpdateCreateRequest(BaseModel):
    files: list[UpdateFileCreateRequest] = Field(min_length=1)


class UpdateFileOut(BaseModel):
    file_id: str
    filename: str | None = None
    target_table: str
    mode: str
    key_columns: list[str] = Field(default_factory=list)
    status: str
    rows: int = 0
    error: str | None = None
    upload_url: str | None = None
    headers: dict[str, str] | None = None
    direct: bool | None = None


class DatasetUpdateOut(BaseModel):
    update_id: str
    dataset_id: str
    status: str
    error: str | None = None
    data_version: int | None = None
    files: list[UpdateFileOut] = Field(default_factory=list)


class DatasetUpdateSummaryOut(BaseModel):
    update_id: str
    status: str
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class DatasetUpdateListOut(BaseModel):
    updates: list[DatasetUpdateSummaryOut] = Field(default_factory=list)


class UploadJobOut(BaseModel):
    upload_id: str
    status: str
    filename: str | None = None
    dataset: DatasetCardOut | None = None
    error: str | None = None


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=500)
    spec: dict[str, Any] | None = None


class FeedbackRequest(BaseModel):
    value: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=500)


class FeedbackOut(BaseModel):
    status: str
    example_status: str | None = None
    note_status: str | None = None


class TermOut(BaseModel):
    term_id: str
    dataset_id: str
    term: str
    definition: str
    metric_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class TermCreateRequest(BaseModel):
    term: str = Field(min_length=1, max_length=60)
    definition: str = Field(min_length=1, max_length=300)
    metric_id: str | None = Field(default=None, max_length=120)


class CustomMetricOut(BaseModel):
    metric_id: str
    dataset_id: str
    name: str
    source: str
    formula: dict[str, Any]
    format: str = "number"
    default_chart: str = "bar"
    caveats: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)


class CustomMetricCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    formula: dict[str, Any]
    format: Literal["number", "currency", "percent", "integer"] = "number"
    default_chart: Literal["bar", "line", "pie", "kpi", "table"] = "bar"
    caveats: list[str] = Field(default_factory=list, max_length=5)
    synonyms: list[str] = Field(default_factory=list, max_length=8)


class SemanticsOut(BaseModel):
    terms: list[TermOut] = Field(default_factory=list)
    custom_metrics: list[CustomMetricOut] = Field(default_factory=list)


class ExampleOut(BaseModel):
    example_id: str
    dataset_id: str
    turn_id: str
    question: str
    spec: dict[str, Any] | None = None
    status: str
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ExampleListOut(BaseModel):
    examples: list[ExampleOut] = Field(default_factory=list)
    count: int = 0


class PlannerNoteOut(BaseModel):
    note_id: str
    dataset_id: str
    turn_id: str
    question: str
    reason: str
    error_code: str | None = None
    error_message: str | None = None
    spec: dict[str, Any] | None = None
    spec_role: str | None = None
    failed_spec: dict[str, Any] | None = None
    status: str
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class PlannerNoteListOut(BaseModel):
    notes: list[PlannerNoteOut] = Field(default_factory=list)
    count: int = 0


class PlannerNoteUpdate(BaseModel):
    note: str = Field(default="", max_length=500)


class InspectionFindingOut(BaseModel):
    id: str
    kind: str
    severity: str = "info"
    title: str
    detail: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)
    action: dict[str, Any] = Field(default_factory=dict)


class InspectionOut(BaseModel):
    status: str
    findings: list[InspectionFindingOut] = Field(default_factory=list)
    error: str | None = None
    updated_at: str | None = None


class PinRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=80)
    step_id: str | None = Field(default=None, max_length=32)


class CardExportRequest(BaseModel):
    image: str | None = Field(default=None, max_length=3_000_000)


class BoardReportRequest(BaseModel):
    card_ids: list[str] = Field(min_length=1, max_length=20)
    title: str | None = Field(default=None, max_length=100)
    subtitle: str | None = Field(default=None, max_length=120)
    scenario: str | None = Field(default=None, max_length=120)
    images: dict[str, str] = Field(default_factory=dict)
    image_keys: dict[str, str] = Field(default_factory=dict)
    image_draft_id: str | None = Field(default=None, max_length=64)
    client_request_id: str | None = Field(default=None, max_length=64)

    @field_validator("card_ids")
    @classmethod
    def _unique_cards(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("card_ids 不能重复")
        return value

    @field_validator("images")
    @classmethod
    def _bound_images(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 20:
            raise ValueError("images 最多 20 张")
        total = 0
        for key, image in value.items():
            if not key or len(key) > 64:
                raise ValueError("图片 key 非法")
            if not isinstance(image, str) or len(image) > 3_000_000:
                raise ValueError("单张图片不能超过 3MB data URL")
            total += len(image)
        if total > 12_000_000:
            raise ValueError("图片总大小超过限制")
        return value

    @field_validator("image_keys")
    @classmethod
    def _bound_image_keys(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 20:
            raise ValueError("image_keys 最多 20 张")
        for key, object_key in value.items():
            if not key or len(key) > 64:
                raise ValueError("图片 key 非法")
            if not isinstance(object_key, str) or not object_key.startswith("report-images/"):
                raise ValueError("image_keys 必须是 TOS 直传对象 key")
            if ".." in object_key or len(object_key) > 512:
                raise ValueError("image_keys 路径非法")
        return value

    @model_validator(mode="after")
    def _require_image_draft(self):
        if self.image_keys and not self.image_draft_id:
            raise ValueError("使用 image_keys 时必须提供 image_draft_id")
        return self


class ReportJobOut(BaseModel):
    report_id: str
    status: str
    progress: str
    download_url: str | None = None
    error: str | None = None
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    created_at: str | None = None


class ReportListOut(BaseModel):
    reports: list[ReportJobOut] = Field(default_factory=list)
    count: int = 0


# ---------------------------------------------------------------------------
# Sessions / uploads
# ---------------------------------------------------------------------------


class SessionOut(BaseModel):
    session_id: str
    dataset: DatasetCardOut
    mode: LlmModeOut


class SessionSummaryOut(BaseModel):
    session_id: str
    title: str
    dataset_id: str
    dataset_name: str | None = None
    kind: str | None = None
    turn_count: int = 0
    created_at: str | None = None
    last_activity_at: str | None = None
    pinned_at: str | None = None


class SessionListOut(BaseModel):
    sessions: list[SessionSummaryOut]


class SessionPinOut(BaseModel):
    session_id: str
    pinned_at: str | None = None


class SessionDeleteOut(BaseModel):
    status: str


class TurnSummaryOut(BaseModel):
    turn_id: str
    question: str
    status: str
    created_at: str
    latency_ms: int = 0
    repairs: int = 0
    error: str | None = None
    mode: str | None = None
    has_chart: bool = False


class SessionTurnsOut(BaseModel):
    session_id: str
    turns: list[TurnSummaryOut]


class UploadOut(BaseModel):
    upload_id: str
    dataset: DatasetCardOut


class OkOut(BaseModel):
    status: str


class PinOut(BaseModel):
    card_id: str


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------


class ResultPayloadOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]


class TurnChartOut(BaseModel):
    turn_id: str
    chart: ChartSpec
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False
    sql: str
    spec: dict[str, Any]
    metric_names: list[str] = Field(default_factory=list)


class TurnStepOut(BaseModel):
    step_id: str
    index: int
    title: str
    purpose: str = ""
    chart: ChartSpec
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False
    sql: str
    spec: dict[str, Any]
    status: str = "ok"


class TurnOut(BaseModel):
    turn_id: str
    session_id: str | None = None
    question: str
    spec: dict[str, Any] | None = None
    sql: str | None = None
    chart: TurnChartOut | None = None
    steps: list[TurnStepOut] | None = None
    insight: Insight | None = None
    clarification: Clarification | None = None
    result: ResultPayloadOut | None = None
    status: str
    error: str | None = None
    repairs: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    mode: str | None = None
    feedback: str | None = None
    created_at: str


# ---------------------------------------------------------------------------
# Boards
# ---------------------------------------------------------------------------


class BoardCardOut(BaseModel):
    card_id: str
    title: str
    dataset_id: str | None = None
    dataset_name: str | None = None
    spec: dict[str, Any] | None = None
    sql: str | None = None
    chart: ChartSpec | None = None
    insight: Insight | None = None
    result: ResultPayloadOut | None = None
    created_at: str


class BoardListOut(BaseModel):
    cards: list[BoardCardOut]
    count: int


class RefreshOut(BaseModel):
    card_id: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    chart: ChartSpec
    generated_at: str


class RefreshAllRequest(BaseModel):
    card_ids: list[str] = Field(default_factory=list)


class RefreshFailureOut(BaseModel):
    card_id: str
    error: str


class RefreshAllOut(BaseModel):
    cards: list[RefreshOut] = Field(default_factory=list)
    failures: list[RefreshFailureOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------


class LatencyOut(BaseModel):
    p50: int
    p95: int
    max: int


class StageLatencyOut(BaseModel):
    p50: int
    p95: int
    count: int


class DailyOut(BaseModel):
    turns: int
    tokens_in: int
    tokens_out: int


class FailureOut(BaseModel):
    turn_id: str
    question: str
    status: str
    error: str | None = None
    created_at: str


class MonitorOut(BaseModel):
    range_days: int
    total_turns: int
    ok_rate: float
    latency: LatencyOut
    tokens: dict[str, int]
    first_pass_rate: float
    self_heal_rate: float
    stage_latency: dict[str, StageLatencyOut]
    errors: dict[str, int]
    daily: dict[str, DailyOut]
    recent_failures: list[FailureOut]
