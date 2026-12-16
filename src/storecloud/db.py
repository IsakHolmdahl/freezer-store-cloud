"""Persistence (SQLAlchemy; SQLite by default). Timestamps are Unix seconds (UTC)."""
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, UniqueConstraint, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

from storecloud.storeapi import FreezerState, StoreReading


class Base(DeclarativeBase):
    pass


class Freezer(Base):
    """Latest known state of a freezer, as last read from the store API."""

    __tablename__ = "freezers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    online: Mapped[bool] = mapped_column(Boolean)      # what the store API reported
    last_seen: Mapped[float] = mapped_column(Float)    # when the store last heard from the freezer
    software_version: Mapped[str] = mapped_column(String(32))
    temperature_c: Mapped[float] = mapped_column(Float)
    setpoint_c: Mapped[float] = mapped_column(Float)
    door_open: Mapped[bool] = mapped_column(Boolean)
    defrosting: Mapped[bool] = mapped_column(Boolean)


class Reading(Base):
    __tablename__ = "readings"
    __table_args__ = (UniqueConstraint("freezer_id", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    freezer_id: Mapped[str] = mapped_column(ForeignKey("freezers.id"), index=True)
    ts: Mapped[float] = mapped_column(Float)
    temperature_c: Mapped[float] = mapped_column(Float)
    setpoint_c: Mapped[float] = mapped_column(Float)
    door_open: Mapped[bool] = mapped_column(Boolean)
    defrosting: Mapped[bool] = mapped_column(Boolean)


class MaintenanceDecision(Base):
    """A maintenance request this service approved or rejected."""

    __tablename__ = "maintenance_decisions"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    freezer_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, Any]] = mapped_column(JSON)
    technician: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str] = mapped_column(String(16))   # approve | reject
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    decided_at: Mapped[float] = mapped_column(Float)


class Database:
    def __init__(self, url: str):
        options: dict[str, Any] = {}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 30.0}
        if url in ("sqlite://", "sqlite:///:memory:"):
            options["poolclass"] = StaticPool  # one shared in-memory database
        self.engine = create_engine(url, **options)
        if self.engine.dialect.name == "sqlite" and self.engine.url.database not in (None, "", ":memory:"):
            # WAL persists in the file. Set it once at startup, not on every pool checkout.
            with self.engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL").close()
        Base.metadata.create_all(self.engine)

    def session(self) -> Session:
        return Session(self.engine, expire_on_commit=False)

    def latest_reading_times(self) -> dict[str, float | None]:
        """One indexed lookup per freezer rather than a scan of the entire history."""
        latest = select(func.max(Reading.ts)).where(Reading.freezer_id == Freezer.id).scalar_subquery()
        with self.session() as session:
            return {key: ts for key, ts in session.execute(select(Freezer.id, latest))}

    def save_snapshot(self, states: list[FreezerState], readings: dict[str, list[StoreReading]]) -> None:
        """Commit a complete poll in one transaction, after all store calls have finished."""
        with self.session() as session, session.begin():
            existing = {f.id: f for f in session.scalars(select(Freezer))}
            for state in states:
                freezer = existing.get(state.id)
                if freezer is None:
                    freezer = Freezer(id=state.id)
                    session.add(freezer)
                freezer.name = state.name
                freezer.online = state.online
                freezer.last_seen = state.last_seen.timestamp()
                freezer.software_version = state.software_version
                freezer.temperature_c = state.temperature_c
                freezer.setpoint_c = state.setpoint_c
                freezer.door_open = state.door_open
                freezer.defrosting = state.defrosting

            session.flush()  # Insert new parent rows before their readings.
            for freezer_id, batch in readings.items():
                for reading in batch:
                    session.add(Reading(
                        freezer_id=freezer_id, ts=reading.ts.timestamp(), temperature_c=reading.temperature_c,
                        setpoint_c=reading.setpoint_c, door_open=reading.door_open, defrosting=reading.defrosting,
                    ))

    def freezers(self) -> list[Freezer]:
        with self.session() as session:
            return list(session.scalars(select(Freezer).order_by(Freezer.id)))

    def freezer(self, freezer_id: str) -> Freezer | None:
        with self.session() as session:
            return session.get(Freezer, freezer_id)

    def readings(self, freezer_id: str, limit: int) -> list[Reading]:
        """Newest first."""
        with self.session() as session:
            query = (select(Reading).where(Reading.freezer_id == freezer_id)
                     .order_by(Reading.ts.desc()).limit(limit))
            return list(session.scalars(query))

    def save_decision(self, decision: MaintenanceDecision) -> None:
        with self.session() as session, session.begin():
            session.merge(decision)

    def decisions(self, limit: int) -> list[MaintenanceDecision]:
        """Newest first."""
        with self.session() as session:
            query = (select(MaintenanceDecision)
                     .order_by(MaintenanceDecision.decided_at.desc(), MaintenanceDecision.request_id.desc())
                     .limit(limit))
            return list(session.scalars(query))
