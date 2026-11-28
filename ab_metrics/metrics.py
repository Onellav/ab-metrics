from sqlalchemy import Engine, func, or_, select, true

from ab_metrics.database import conflict_insert
from ab_metrics.schema import events, experiments, snapshots


def refresh_metrics(engine: Engine) -> int:
    pending = (
        select(experiments.c.slug, experiments.c.revision)
        .select_from(experiments.outerjoin(snapshots))
        .where(or_(snapshots.c.revision.is_(None), snapshots.c.revision < experiments.c.revision))
        .cte("pending")
    )

    first_exposure = func.min(events.c.occurred_at).filter(events.c.kind == "exposure")
    last_conversion = func.max(events.c.occurred_at).filter(events.c.kind == "conversion")
    per_user = (
        select(
            events.c.experiment_slug,
            events.c.variant,
            first_exposure.label("first_exposure"),
            last_conversion.label("last_conversion"),
        )
        .join(pending, events.c.experiment_slug == pending.c.slug)
        .group_by(events.c.experiment_slug, events.c.variant, events.c.participant_id)
        .cte("per_user")
    )

    exposed = per_user.c.first_exposure.is_not(None)
    converted = per_user.c.last_conversion >= per_user.c.first_exposure
    variant = per_user.c.variant
    counts = (
        select(
            pending.c.slug.label("experiment_slug"),
            pending.c.revision,
            func.now().label("calculated_at"),
            func.count().filter(variant == "A", exposed).label("a_exposed"),
            func.count().filter(variant == "A", converted).label("a_converted"),
            func.count().filter(variant == "B", exposed).label("b_exposed"),
            func.count().filter(variant == "B", converted).label("b_converted"),
        )
        .select_from(pending.outerjoin(per_user, pending.c.slug == per_user.c.experiment_slug))
        .where(true())  # SQLite needs a WHERE clause before ON CONFLICT.
        .group_by(pending.c.slug, pending.c.revision)
        .order_by(pending.c.slug)
    )

    # Count and save in one statement so the events and revision match.
    columns = counts.selected_columns.keys()
    with engine.begin() as connection:
        insert = conflict_insert(connection, snapshots).from_select(columns, counts)
        save = insert.on_conflict_do_update(
            index_elements=[snapshots.c.experiment_slug],
            set_={column: insert.excluded[column] for column in columns if column != "experiment_slug"},
            where=snapshots.c.revision < insert.excluded.revision,
        ).returning(snapshots.c.experiment_slug)
        return len(connection.scalars(save).all())
