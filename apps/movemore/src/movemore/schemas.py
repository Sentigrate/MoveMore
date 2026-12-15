"""HTTP request contracts and shared goal definitions."""

from __future__ import annotations

import re
from importlib.metadata import version
from typing import Literal

from pydantic import BaseModel, Field


class SelectRequest(BaseModel):
    rid: str


class SensorRequest(BaseModel):
    action: Literal["status", "sync", "start"]
    restart: bool = True  # start logging again after a sync
    erase: bool = False  # free the sensor's memory, only after the download is verified


class ModeRequest(BaseModel):
    mode: str


class ImportRequest(BaseModel):
    name: str


class GoalsRequest(BaseModel):
    goals: dict[str, float]


class WorkoutRequest(BaseModel):
    date: str  # YYYY-MM-DD, local
    start: str  # HH:MM, local
    duration_min: float = Field(gt=0, le=24 * 60)
    type: str
    intensity: str | None = None  # light | moderate | vigorous; default from the type
    note: str = Field("", max_length=200)
    label: str = Field("", max_length=40)  # what an "other" activity was, in your own words


class DiaryRequest(BaseModel):
    scope: Literal["day", "week"] = "day"
    date: str
    text: str = Field("", max_length=4000)


class DiaryTagsRequest(BaseModel):
    date: str
    tags: list[str] = []
    mood: int | None = Field(None, ge=1, le=5)
    energy: int | None = Field(None, ge=1, le=5)


class CoachSettingsRequest(BaseModel):
    enabled: bool | None = None  # the personal coach
    care_enabled: bool | None = None  # AI for the care team (handover, note tags)


class CareNoteRequest(BaseModel):
    date: str  # YYYY-MM-DD, local
    time: str = ""  # HH:MM, optional
    text: str = Field(min_length=1, max_length=1000)
    author: str = Field("", max_length=40)


class CareNoteTagsRequest(BaseModel):
    tags: list[str] = []


class CarePlanRequest(BaseModel):
    steps_per_day: float | None = None
    walks_per_day: float | None = None
    max_still_min: float | None = None
    set_by: str = Field("", max_length=40)
    note: str = Field("", max_length=300)
    review_on: str = ""


COOKIE = "mm_key"

LOOPBACK = {"127.0.0.1", "::1", "localhost"}

PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-proto", "tailscale-user-login")

SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

VERSION = version("movemore")

GOALS: dict[str, dict[str, float]] = {
    "steps": {"default": 6000, "min": 1000, "max": 20000},
    "active_min_week": {"default": 150, "min": 30, "max": 600},
    "max_sitting_min": {"default": 60, "min": 20, "max": 180},
    "bedtime_window_min": {"default": 60, "min": 15, "max": 180},
    "strength_per_week": {"default": 2, "min": 0, "max": 7},  # WHO 2020: 2+ days a week
}
