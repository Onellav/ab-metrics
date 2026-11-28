from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, field_validator

from ab_metrics.database import as_utc

ExperimentSlug = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
]
ParticipantId = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
]
Variant = Literal["A", "B"]


class ExperimentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: ExperimentSlug
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class Assignment(BaseModel):
    participant_id: str
    variant: Variant


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    participant_id: ParticipantId
    kind: Literal["exposure", "conversion"]
    occurred_at: AwareDatetime

    @field_validator("occurred_at")
    @classmethod
    def normalize_timestamp(cls, timestamp: datetime) -> datetime:
        try:
            return as_utc(timestamp)
        except OverflowError as exc:
            raise ValueError("Timestamp is out of range in UTC") from exc


class EventReceipt(BaseModel):
    event_id: UUID
    variant: Variant
    replayed: bool


class VariantMetrics(BaseModel):
    variant: Variant
    exposed: int
    converted: int
    conversion_rate: float | None


class MetricsResponse(BaseModel):
    status: Literal["pending", "stale", "ready"]
    events_received: int
    events_processed: int
    calculated_at: AwareDatetime | None
    variants: list[VariantMetrics]
