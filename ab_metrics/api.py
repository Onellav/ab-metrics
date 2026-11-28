from collections.abc import Iterator
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from sqlalchemy import Connection, Engine, select, update
from sqlalchemy.exc import SQLAlchemyError

from ab_metrics.database import as_utc, conflict_insert, make_engine
from ab_metrics.models import (
    Assignment,
    EventInput,
    EventReceipt,
    ExperimentInput,
    ExperimentSlug,
    MetricsResponse,
    ParticipantId,
    Variant,
    VariantMetrics,
)
from ab_metrics.schema import events, experiments, snapshots

router = APIRouter()


def get_connection(request: Request) -> Iterator[Connection]:
    with request.app.state.engine.connect() as connection:
        yield connection


DbConnection = Annotated[Connection, Depends(get_connection)]


def assign_variant(slug: str, participant_id: str) -> Variant:
    bucket = sha256(f"{slug}:{participant_id}".encode()).digest()[0]
    return "A" if bucket < 128 else "B"


def require_experiment(connection: Connection, slug: str) -> None:
    found = connection.scalar(select(experiments.c.slug).where(experiments.c.slug == slug))
    if found is None:
        raise HTTPException(status_code=404, detail="Experiment not found")


@router.get("/health")
def health(request: Request) -> dict[str, str]:
    try:
        with request.app.state.engine.connect() as connection:
            connection.execute(select(experiments.c.slug).limit(1))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}


@router.post("/experiments", status_code=201)
def create_experiment(data: ExperimentInput, connection: DbConnection) -> ExperimentInput:
    insert = (
        conflict_insert(connection, experiments)
        .values(slug=data.slug, name=data.name)
        .on_conflict_do_nothing(index_elements=[experiments.c.slug])
        .returning(experiments.c.slug)
    )
    if connection.scalar(insert) is None:
        raise HTTPException(status_code=409, detail="Experiment slug already exists")
    connection.commit()
    return data


@router.get("/experiments/{slug}/assignment")
def get_assignment(
    slug: ExperimentSlug, participant_id: ParticipantId, connection: DbConnection
) -> Assignment:
    require_experiment(connection, slug)
    variant = assign_variant(slug, participant_id)
    return Assignment(participant_id=participant_id, variant=variant)


@router.post("/experiments/{slug}/events", status_code=201, responses={200: {"model": EventReceipt}})
def add_event(
    slug: ExperimentSlug, data: EventInput, response: Response, connection: DbConnection
) -> EventReceipt:
    require_experiment(connection, slug)
    variant = assign_variant(slug, data.participant_id)
    insert = (
        conflict_insert(connection, events)
        .values(
            experiment_slug=slug,
            event_id=data.event_id,
            participant_id=data.participant_id,
            variant=variant,
            kind=data.kind,
            occurred_at=data.occurred_at,
        )
        .on_conflict_do_nothing(index_elements=[events.c.experiment_slug, events.c.event_id])
        .returning(events.c.event_id)
    )
    if connection.scalar(insert) is not None:
        # Advance the revision in the same transaction as the event.
        connection.execute(
            update(experiments)
            .where(experiments.c.slug == slug)
            .values(revision=experiments.c.revision + 1)
        )
        connection.commit()
        return EventReceipt(event_id=data.event_id, variant=variant, replayed=False)

    saved_event = connection.execute(
        select(events).where(events.c.experiment_slug == slug, events.c.event_id == data.event_id)
    ).one()
    same_event = (
        saved_event.participant_id == data.participant_id
        and saved_event.kind == data.kind
        and as_utc(saved_event.occurred_at) == data.occurred_at
    )
    if not same_event:
        raise HTTPException(status_code=409, detail="Event ID already has a different payload")

    response.status_code = 200
    return EventReceipt(event_id=data.event_id, variant=saved_event.variant, replayed=True)


@router.get("/experiments/{slug}/metrics")
def get_metrics(slug: ExperimentSlug, connection: DbConnection) -> MetricsResponse:
    result = connection.execute(
        select(experiments.c.revision.label("events_received"), snapshots)
        .select_from(experiments.outerjoin(snapshots))
        .where(experiments.c.slug == slug)
    ).one_or_none()
    if result is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    if result.revision is None:
        return MetricsResponse(
            status="pending",
            events_received=result.events_received,
            events_processed=0,
            calculated_at=None,
            variants=[],
        )

    groups = (
        ("A", result.a_exposed, result.a_converted),
        ("B", result.b_exposed, result.b_converted),
    )
    variants = [
        VariantMetrics(
            variant=variant,
            exposed=exposed,
            converted=converted,
            conversion_rate=converted / exposed if exposed else None,
        )
        for variant, exposed, converted in groups
    ]
    return MetricsResponse(
        status="ready" if result.events_received == result.revision else "stale",
        events_received=result.events_received,
        events_processed=result.revision,
        calculated_at=as_utc(result.calculated_at),
        variants=variants,
    )


def create_app(engine: Engine | None = None) -> FastAPI:
    application = FastAPI(title="A/B Metrics", version="0.1.0")
    application.state.engine = engine if engine is not None else make_engine()
    application.include_router(router)
    return application


app = create_app()
