"""Pydantic models for RasterGator API."""
from __future__ import annotations

from typing import Any, Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator
import uuid

from .engine.adjust import default_adjustments


def new_id(prefix: str = "") -> str:
    return (prefix + uuid.uuid4().hex[:12])


class Layer(BaseModel):
    id: str = Field(default_factory=lambda: new_id("l_"))
    type: Literal["adjustment", "sky", "image"] = "adjustment"
    name: str = "Adjustment"
    visible: bool = True
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    blend_mode: str = "normal"
    mask: Optional[str] = None
    adjustments: dict = Field(default_factory=default_adjustments)
    reference_asset: Optional[str] = None
    sky_asset: Optional[str] = None
    sky_strength: float = Field(default=100.0, ge=0, le=100)
    sky_feather: float = Field(default=1.2, ge=0, le=12)
    sky_flip: bool = False
    image_asset: Optional[str] = None
    auto_enhance: Optional[dict[str, Any]] = None

    @field_validator("blend_mode")
    @classmethod
    def _blend(cls, v: str) -> str:
        allowed = {"normal", "multiply", "screen", "overlay", "soft_light", "darken", "lighten", "luminosity", "color"}
        return v if v in allowed else "normal"


class Transform(BaseModel):
    rotate: int = 0
    flip_h: bool = False
    flip_v: bool = False
    crop: Optional[list[float]] = None


class StateUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    layers: list[Layer]
    selected_layer: Optional[str] = None
    transform: Transform = Field(default_factory=Transform)
    base_asset: Optional[str] = None
    auto_enhance: Optional[dict[str, Any]] = None
    # Optional revision metadata used by the persistent history client; older clients remain valid.
    operation: Optional[str] = Field(default=None, max_length=48)
    label: Optional[str] = Field(default=None, max_length=80)
    operation_id: Optional[str] = Field(default=None, max_length=80)
    finalize: bool = True
    expected_head_revision_id: Optional[str] = Field(default=None, max_length=80)


class AutoEnhancePreferences(BaseModel):
    """User-facing controls for the automatic pass (validated; texture preservation is mandatory)."""
    model_config = ConfigDict(extra="forbid")

    intent: Literal["natural", "balanced", "vivid"] = "natural"
    amount: float = Field(default=100.0, ge=0.0, le=100.0, allow_inf_nan=False)
    preserve_mood: bool = True
    protect_skin: bool = True
    preserve_texture: bool = True

    @field_validator("preserve_texture")
    @classmethod
    def _texture_required(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("preserve_texture is always on; texture and fine detail cannot be disabled")
        return v


class EnhanceAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preferences: AutoEnhancePreferences = Field(default_factory=AutoEnhancePreferences)


class AutoEnhanceDecision(BaseModel):
    key: str
    value: Union[float, int, str]
    base_value: Union[float, int, str]
    reason: str
    confidence: float = Field(ge=0.0, le=1.0)
    status: Literal["applied", "abstained", "neutral"]
    protection: str = ""


class AutoEnhancePlan(BaseModel):
    engine_version: str
    intent: Literal["natural", "balanced", "vivid"]
    amount: float
    preferences: dict[str, Any]
    base_values: dict[str, Union[float, int, str]]
    values: dict[str, Union[float, int, str]]
    decisions: list[AutoEnhanceDecision]
    summary: str
    abstentions: list[str]
    protections: list[str]
    regional: dict[str, Any]


class EnhanceAnalyzeResponse(BaseModel):
    engine_version: str
    source_hash: str
    analysis_id: str
    cached: bool
    preferences: AutoEnhancePreferences
    analysis: dict[str, Any]
    plan: AutoEnhancePlan


class EnhanceApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_hash: str = Field(min_length=16, max_length=128)
    engine_version: str = Field(min_length=1, max_length=40)
    analysis_id: Optional[str] = Field(default=None, max_length=64)
    preferences: AutoEnhancePreferences = Field(default_factory=AutoEnhancePreferences)


class EnhanceApplyResponse(BaseModel):
    project: dict[str, Any]
    changed: bool
    layer_id: str
    analysis_id: str
    engine_version: str
    source_hash: str
    summary: str
    values: dict[str, Union[float, int, str]]


class EnhanceRemoveResponse(BaseModel):
    project: dict[str, Any]
    removed: bool
    changed: bool


class EnhanceWbPickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    radius: float = Field(default=0.03, ge=0.006, le=0.25)
    layer_id: Optional[str] = Field(default=None, max_length=64)
    apply: bool = True
    strength: float = Field(default=0.85, ge=0.1, le=1.0)


class WbPickSample(BaseModel):
    x: float
    y: float
    radius: float
    rgb_mean: list[float]
    spread: float
    saturation: float
    chroma: float
    clipped_fraction: float
    neutral_confidence: float
    width: int
    height: int


class EnhanceWbPickResponse(BaseModel):
    project: dict[str, Any]
    applied: bool
    layer_id: str
    delta: dict[str, int]
    values: dict[str, Union[float, int, str]]
    sample: WbPickSample
    confidence: float
    message: str


class ScopeRegionInfo(BaseModel):
    key: str
    kind: Literal["image", "mask", "auto_region"]
    label: str
    coverage: float = Field(ge=0.0, le=1.0)


class ScopesResponse(BaseModel):
    """Explicit response for GET /api/projects/{pid}/scopes.

    waveform.data is rows x cols (row 0 = highlights, col 0 = left edge).
    parade.channels.{r,g,b} are rows x cols. vectorscope.data is bins x bins (row 0 = high Cr / red up).
    Densities are normalised 0..1 deterministically for plotting; pixel data is never modified.
    """
    scope_version: str
    engine_version: str
    source_space: str
    colour_space: str
    source_note: str
    image: dict[str, Any]
    region: ScopeRegionInfo
    sample_count: int
    waveform: dict[str, Any]
    parade: dict[str, Any]
    vectorscope: dict[str, Any]
    stats: dict[str, Any]


class AutoMaskRequest(BaseModel):
    layer_id: Optional[str] = None
    kind: Literal["sky", "subject", "background", "skin", "faces", "object"] = "subject"
    feather: float = Field(default=2.0, ge=0, le=40)
    box: Optional[list[float]] = None


class Stroke(BaseModel):
    mode: Literal["add", "subtract"] = "add"
    points: list[object]
    radius: float = Field(default=0.035, gt=0, le=0.5)
    hardness: float = Field(default=65, ge=0, le=100)


class BrushRequest(BaseModel):
    layer_id: Optional[str] = None
    mask_id: Optional[str] = None
    strokes: list[Stroke]
    feather: float = Field(default=0.0, ge=0, le=40)


class SkyRequest(BaseModel):
    sky_asset: str = "builtin:azure_drift.jpg"
    strength: float = Field(default=100.0, ge=0, le=100)
    feather: float = Field(default=1.5, ge=0, le=12)
    flip: bool = False
    name: Optional[str] = None
    layer_id: Optional[str] = None


class RetouchRequest(BaseModel):
    strokes: list[Stroke]
    radius: int = Field(default=5, ge=1, le=25)


class AutoRequest(BaseModel):
    mode: Literal["tone", "wb"] = "tone"
    layer_id: Optional[str] = None


class BrushTestRequest(BaseModel):
    width: int = 800
    height: int = 600
    strokes: list[Stroke]


class DemoCreate(BaseModel):
    name: str = "Demo Valley"


# --------------------------------------------------------------------------- persistent history / snapshots (v1.3)
class HistoryRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_head_revision_id: Optional[str] = Field(default=None, max_length=80)
    label: Optional[str] = Field(default=None, max_length=80)


class SnapshotCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    expected_head_revision_id: Optional[str] = Field(default=None, max_length=80)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        txt = " ".join(str(v or "").split())
        if not txt:
            raise ValueError("Snapshot name is required")
        return txt


class SnapshotRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        txt = " ".join(str(v or "").split())
        if not txt:
            raise ValueError("Snapshot name is required")
        return txt


class SnapshotRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_head_revision_id: Optional[str] = Field(default=None, max_length=80)
    label: Optional[str] = Field(default=None, max_length=80)


class HistoryRetentionInfo(BaseModel):
    max_unpinned_revisions: int
    max_named_snapshots: int
    budget_bytes: int
    usage_bytes: int
    over_budget: bool


class HistoryRecoveryInfo(BaseModel):
    degraded: bool
    issues: list[str] = Field(default_factory=list)
    pending_transactions: int = 0


class HistoryRevisionInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    revision_id: str
    sequence: int
    parent_revision_id: Optional[str] = None
    created_at: str
    label: str
    operation: str
    state_hash: str
    snapshot_file: str
    snapshot_sha256: str
    compressed_bytes: int
    asset_refs: list[str] = Field(default_factory=list)
    mask_refs: list[str] = Field(default_factory=list)
    restored_from_revision_id: Optional[str] = None
    operation_id: Optional[str] = None
    snapshot_format_version: int = 1
    finalized: bool = True
    is_head: bool = False
    pinned: bool = False
    snapshot_ids: list[str] = Field(default_factory=list)
    snapshot_names: list[str] = Field(default_factory=list)
    snapshot_available: bool = True
    truncated_before: bool = False


class HistoryListResponse(BaseModel):
    project_id: str
    schema_version: int
    head_revision_id: Optional[str] = None
    total: int
    limit: int
    offset: int
    next_offset: Optional[int] = None
    has_more: bool
    revisions: list[HistoryRevisionInfo]
    snapshot_count: int
    retention: HistoryRetentionInfo
    recovery: HistoryRecoveryInfo


class HistoryDetailResponse(BaseModel):
    revision: HistoryRevisionInfo
    available: bool
    restorable: bool
    error: Optional[str] = None
    dependency_error: Optional[str] = None
    snapshot_validation: dict[str, Any] = Field(default_factory=dict)
    state: Optional[dict[str, Any]] = None


class HistoryRestoreResponse(BaseModel):
    project: dict[str, Any]
    new_revision_id: Optional[str] = None
    previous_revision_id: Optional[str] = None
    restored_from_revision_id: str
    changed: bool
    validation: dict[str, Any] = Field(default_factory=dict)
    recovery: HistoryRecoveryInfo
    snapshot_id: Optional[str] = None


class SnapshotInfo(BaseModel):
    snapshot_id: str
    name: str
    created_at: str
    updated_at: str
    revision_id: str
    revision: Optional[dict[str, Any]] = None
    available: Optional[bool] = None


class SnapshotListResponse(BaseModel):
    project_id: str
    schema_version: int
    head_revision_id: Optional[str] = None
    total: int
    max_named_snapshots: int
    snapshots: list[SnapshotInfo]
    retention: HistoryRetentionInfo
    recovery: HistoryRecoveryInfo


class SnapshotCreateResponse(BaseModel):
    snapshot: SnapshotInfo
    total: int
    max_named_snapshots: int


class SnapshotRenameResponse(BaseModel):
    snapshot: SnapshotInfo


class SnapshotDeleteResponse(BaseModel):
    ok: bool
    deleted: bool
    snapshot_id: str


# --------------------------------------------------------------------------- v1.4 AI Studio / pixel tools / exports
class StudioAutoEnhanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str = Field(default="natural_correction", max_length=40)
    preferences: Optional[AutoEnhancePreferences] = None
    operations: Optional[list[str]] = None


class BackgroundSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["transparent", "solid", "gradient", "image"] = "transparent"
    color: str = Field(default="#ffffff", max_length=40)
    top: str = Field(default="#f5f8ff", max_length=40)
    bottom: str = Field(default="#cddaf0", max_length=40)
    asset: Optional[str] = Field(default=None, max_length=160)
    scale: float = Field(default=1.0, ge=0.1, le=5.0)
    offset_x: float = Field(default=0.0, ge=-2.0, le=2.0)
    offset_y: float = Field(default=0.0, ge=-2.0, le=2.0)


class BackgroundRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str = Field(default="auto", max_length=24)
    mask_id: Optional[str] = Field(default=None, max_length=64)
    strokes: list[Stroke] = Field(default_factory=list, max_length=80)
    feather: float = Field(default=1.2, ge=0.0, le=12.0)
    background: Optional[BackgroundSpec] = None


class ObjectRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str = Field(default="auto", max_length=24)
    mask_id: Optional[str] = Field(default=None, max_length=64)
    boxes: list[list[float]] = Field(default_factory=list, max_length=60)
    strokes: list[Stroke] = Field(default_factory=list, max_length=80)
    feather: float = Field(default=0.0, ge=0.0, le=8.0)


class DenoiseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strength: float = Field(default=50.0, ge=0.0, le=100.0)
    mode: Literal["balanced", "color", "colour", "luminance"] = "balanced"
    preserve_texture: float = Field(default=55.0, ge=0.0, le=100.0)
    preview: bool = False


class UpscaleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scale: float = Field(default=2.0, ge=1.0, le=8.0)
    width: Optional[int] = Field(default=None, ge=16, le=16384)
    height: Optional[int] = Field(default=None, ge=16, le=16384)
    method: str = Field(default="auto", max_length=24)
    sharpen: bool = True
    preview: bool = False


class FaceRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strength: float = Field(default=35.0, ge=0.0, le=100.0)
    preview: bool = False


class HealCloneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["heal", "clone"] = "heal"
    strokes: list[Stroke] = Field(default_factory=list, max_length=80)
    radius: float = Field(default=0.02, gt=0.0, le=0.5)
    feather: float = Field(default=1.0, ge=0.0, le=20.0)
    source: Optional[dict[str, float]] = None


class DepthBlurRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    focus: float = Field(default=0.5, ge=0.0, le=1.0)
    strength: float = Field(default=40.0, ge=0.0, le=100.0)
    falloff: float = Field(default=0.25, ge=0.05, le=1.0)


class ExportOptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["jpeg", "jpg", "png", "webp"] = "jpeg"
    quality: int = Field(default=92, ge=30, le=100)
    preset: Optional[str] = Field(default=None, max_length=40)
    width: Optional[int] = Field(default=None, ge=16, le=20000)
    height: Optional[int] = Field(default=None, ge=16, le=20000)
    percent: Optional[float] = Field(default=None, ge=5.0, le=800.0)
    resample: str = Field(default="lanczos", max_length=20)
    sharpen: Optional[bool] = None
    preserve_exif: bool = True
    preserve_iptc: bool = True
    preserve_xmp: bool = True
    preserve_icc: bool = True
    preserve_alpha: Optional[bool] = None
    background_color: str = Field(default="#ffffff", max_length=40)
    dpi: Optional[int] = Field(default=None, ge=72, le=1200)


class BatchExportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=8, max_length=32)
    options: ExportOptionsRequest = Field(default_factory=ExportOptionsRequest)
    output_name: Optional[str] = Field(default=None, max_length=120)


class BatchExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[BatchExportItem] = Field(min_length=1, max_length=100)
