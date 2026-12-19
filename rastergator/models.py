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
