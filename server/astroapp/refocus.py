"""Refocus policies evaluated between science exposures."""
from dataclasses import dataclass
from pydantic import BaseModel, Field


class RefocusPolicy(BaseModel):
    focuser: int = Field(ge=1)
    camera: int = Field(ge=1)
    exposure: float = Field(default=2, ge=.05, le=30)
    step: int = Field(default=50, ge=1, le=10000)
    initial_steps: int = Field(default=4, ge=1, le=8)
    backlash: int = Field(default=0, ge=0, le=10000)
    limit: int | None = Field(default=None, ge=1)
    reverse: bool = False
    at_start: bool = False
    after_filter: bool = False
    after_flip: bool = False
    every_hours: float | None = Field(default=None, gt=0, le=48)
    temperature_change: float | None = Field(default=None, gt=0, le=50)
    preview_session: str | None = Field(default=None, min_length=1, max_length=64)


@dataclass
class RefocusProgress:
    timestamp: float
    temperature: float | None = None
    target: int | None = None
    filter_slot: int | None = None
    flip_pending: bool = False

    def reasons(self, policy, now, target, filter_slot, temperature):
        reasons = []
        if policy.at_start and self.target != target:
            reasons.append("target start")
        if policy.after_filter and self.filter_slot is not None and filter_slot != self.filter_slot:
            reasons.append("filter change")
        if policy.after_flip and self.flip_pending:
            reasons.append("meridian flip")
        if policy.every_hours and now-self.timestamp >= policy.every_hours*3600:
            reasons.append("elapsed time")
        if (policy.temperature_change and temperature is not None and self.temperature is not None
            and abs(temperature-self.temperature) >= policy.temperature_change):
            reasons.append("focuser temperature change")
        return reasons

    def note(self, now, target, filter_slot, temperature, focused):
        self.target = target
        self.filter_slot = filter_slot
        if self.temperature is None:
            self.temperature = temperature
        if focused:
            self.timestamp = now
            self.temperature = temperature
            self.flip_pending = False
