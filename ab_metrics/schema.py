from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    Uuid,
    text,
)

metadata = MetaData()

experiments = Table(
    "experiments",
    metadata,
    Column("slug", String(64), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("revision", BigInteger, nullable=False, server_default=text("0")),
)

events = Table(
    "events",
    metadata,
    Column("experiment_slug", ForeignKey("experiments.slug"), primary_key=True),
    Column("event_id", Uuid, primary_key=True),
    Column("participant_id", String(128), nullable=False),
    Column("variant", String(1), nullable=False),
    Column("kind", String(10), nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("variant IN ('A', 'B')", name="valid_variant"),
    CheckConstraint("kind IN ('exposure', 'conversion')", name="valid_event_kind"),
    Index("events_by_participant", "experiment_slug", "variant", "participant_id"),
)

snapshots = Table(
    "metric_snapshots",
    metadata,
    Column("experiment_slug", ForeignKey("experiments.slug"), primary_key=True),
    Column("revision", BigInteger, nullable=False),
    Column("calculated_at", DateTime(timezone=True), nullable=False),
    Column("a_exposed", BigInteger, nullable=False),
    Column("a_converted", BigInteger, nullable=False),
    Column("b_exposed", BigInteger, nullable=False),
    Column("b_converted", BigInteger, nullable=False),
)
