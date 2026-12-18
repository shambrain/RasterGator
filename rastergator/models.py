"""Pydantic models for RasterGator API."""
from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator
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
