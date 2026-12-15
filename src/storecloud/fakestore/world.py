"""A stand-in for the store behind the store API: ten freezers that behave like the real ones.

Used for local development and tests; the real store is hosted elsewhere. State moves
with the clock: every call first brings the store up to the present (`_advance`).
"""
import random
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from storecloud.storeapi import EnergyHour, FreezerState, Install, MaintenanceRequest, PassKey, Software, StoreReading

SOFTWARE = [
    Software(version="1.4.2", released="2026-03-02", notes="Current software."),
    Software(version="2.0.0", released="2026-11-10", notes="Adds remote maintenance by service technicians."),
]
ISSUER = "service-desk"
SETPOINT_RANGE = (-30.0, -12.0)
DEFROST_RANGE = (5, 60)


class Refused(Exception):
    """The store API answers with this status and code."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Timings:
    """Seconds. The defaults are those of the real store; tests use much shorter ones."""

    download: float = 12.0
    install: float = 8.0
    offline_return: float = 180.0       # frys-07 comes online this long after the first install command
    defrost_on_first_install: float = 90.0   # frys-05 defrosts this long from the first install command
    door_period: float = 120.0          # frys-09: the door is open `door_open` out of every `door_period`
    door_open: float = 45.0
    reading_interval: float = 5.0
    request_ttl: float = 90.0
    pass_ttl: float = 900.0
    # > 0: once all ten freezers run 2.0.0, a technician sends a request this often (the first one
    # 10 seconds after the last freezer is updated), as the real store does.
    technician_interval: float = 0.0


@dataclass
class _Freezer:
    id: str
    name: str
    software_version: str = "1.4.2"
    setpoint_c: float = -18.0
    last_seen: float = 0.0
    defrost_until: float = 0.0
    install: Install | None = None
    install_fails: str | None = None    # error the running install will end with
    readings: deque = field(default_factory=lambda: deque(maxlen=720))   # (epoch seconds, StoreReading)
    next_reading: float = 0.0
    temperature_c: float = -18.0
    temperature_at: float = 0.0


def _utc(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


class FakeStore:
    def __init__(self, clock: Callable[[], float] = time.time, timings: Timings | None = None,
                 store_id: str = "ica-teststad", token: str = "dev-token", seed: int = 1):
        self.clock, self.timings, self.id, self.token = clock, timings or Timings(), store_id, token
        self.lock = threading.RLock()
        self.started = clock()
        self._random = random.Random(seed)
        self.freezers = {f"frys-{n:02d}": _Freezer(f"frys-{n:02d}", f"Frys {n}", last_seen=self.started,
                                                   next_reading=self.started, temperature_at=self.started,
                                                   temperature_c=-18.0 + self._random.uniform(-0.5, 0.5))
                         for n in range(1, 11)}
        self.installs: list[Install] = []
        self.requests: list[MaintenanceRequest] = []
        self.first_install_at: float | None = None
        self.all_updated_at: float | None = None   # when the last freezer reached 2.0.0
        self._failed_once: set[tuple[str, str]] = set()
        self._sequence = 0                          # shared by installs and requests, as in the real store
        self._next_technician = 0.0
        self._key = Ed25519PrivateKey.generate()
        # Test hooks
        self.always_fail: set[str] = set()      # freezers whose installs always fail ("flash_error")
        self.force_offline: set[str] = set()    # freezers kept offline

    # -- state ------------------------------------------------------------------------

    def _online(self, freezer: _Freezer, now: float) -> bool:
        if freezer.id in self.force_offline:
            return False
        if freezer.id == "frys-07":
            return self.first_install_at is not None and now >= self.first_install_at + self.timings.offline_return
        return True

    def _door_open(self, freezer: _Freezer, now: float) -> bool:
        return freezer.id == "frys-09" and (now - self.started) % self.timings.door_period < self.timings.door_open

    def _next_id(self, prefix: str) -> str:
        self._sequence += 1
        return f"{prefix}-{self._sequence:04d}"

    def _temperature(self, freezer: _Freezer, at: float) -> float:
        """Moves towards the setpoint (+8 °C while defrosting, +5 °C with the door open) by 3 % a second."""
        target = (freezer.setpoint_c + (8 if at < freezer.defrost_until else 0)
                  + (5 if self._door_open(freezer, at) else 0))
        elapsed = max(at - freezer.temperature_at, 0.0)
        freezer.temperature_c = (target + (freezer.temperature_c - target) * 0.97 ** elapsed
                                 + self._random.uniform(-0.05, 0.05))
        freezer.temperature_at = at
        return round(freezer.temperature_c, 1)

    def _advance(self) -> float:
        now = self.clock()
        for freezer in self.freezers.values():
            self._advance_install(freezer, now)
            if not self._online(freezer, now):
                freezer.next_reading = now  # no readings while offline
                freezer.temperature_at = now
                continue
            freezer.last_seen = now
            if now - freezer.next_reading > freezer.readings.maxlen * self.timings.reading_interval:
                freezer.next_reading = now
            while freezer.next_reading <= now:
                at = freezer.next_reading
                freezer.readings.append((at, StoreReading(
                    ts=_utc(at), temperature_c=self._temperature(freezer, at), setpoint_c=freezer.setpoint_c,
                    door_open=self._door_open(freezer, at), defrosting=at < freezer.defrost_until)))
                freezer.next_reading += self.timings.reading_interval
        for request in self.requests:
            if request.status == "pending" and now >= request.expires_at.timestamp():
                request.status = "expired"
        if self.all_updated_at is None and all(f.software_version == SOFTWARE[-1].version
                                               for f in self.freezers.values()):
            self.all_updated_at = now
            self._next_technician = now + 10
        if self.timings.technician_interval > 0 and self.all_updated_at is not None:
            while self._next_technician <= now:
                self._next_technician += self.timings.technician_interval
                ready = [f for f in self.freezers.values()
                         if f.software_version == SOFTWARE[-1].version and self._online(f, now)]
                if ready:
                    freezer = self._random.choice(ready)
                    if self._random.random() < 0.6:
                        self.enqueue_request(freezer.id, "set_setpoint",
                                             {"setpoint_c": round(self._random.uniform(-24, -16) * 2) / 2})
                    else:
                        self.enqueue_request(freezer.id, "defrost",
                                             {"duration_minutes": self._random.randint(15, 45)})
        return now

    def _advance_install(self, freezer: _Freezer, now: float) -> None:
        install = freezer.install
        if install is None or install.state in ("installed", "failed"):
            return
        elapsed = now - install.started_at.timestamp()
        timings = self.timings
        if freezer.install_fails and elapsed >= 0.6 * timings.download:
            install.state, install.error, install.progress_pct = "failed", freezer.install_fails, 60
            install.finished_at = _utc(install.started_at.timestamp() + 0.6 * timings.download)
        elif elapsed >= timings.download + timings.install:
            install.state, install.progress_pct = "installed", 100
            install.finished_at = _utc(install.started_at.timestamp() + timings.download + timings.install)
            freezer.software_version = install.version
        elif elapsed >= timings.download:
            install.state, install.progress_pct = "installing", 100
        else:
            install.progress_pct = int(100 * elapsed / timings.download)

    def _freezer(self, freezer_id: str) -> _Freezer:
        if freezer_id not in self.freezers:
            raise Refused(404, "unknown_freezer", f"No freezer {freezer_id} in this store.")
        return self.freezers[freezer_id]

    def _state(self, freezer: _Freezer, now: float) -> FreezerState:
        return FreezerState(
            id=freezer.id, name=freezer.name, online=self._online(freezer, now), last_seen=_utc(freezer.last_seen),
            software_version=freezer.software_version,
            temperature_c=round(freezer.temperature_c, 1), setpoint_c=freezer.setpoint_c,
            door_open=self._door_open(freezer, now), defrosting=now < freezer.defrost_until,
            install=freezer.install.model_copy() if freezer.install else None,
        )

    # -- what the store API offers ----------------------------------------------------

    def freezer_states(self) -> list[FreezerState]:
        with self.lock:
            now = self._advance()
            return [self._state(f, now) for f in self.freezers.values()]

    def freezer_state(self, freezer_id: str) -> FreezerState:
        with self.lock:
            now = self._advance()
            return self._state(self._freezer(freezer_id), now)

    def readings(self, freezer_id: str, since: datetime | None, limit: int) -> list[StoreReading]:
        with self.lock:
            self._advance()
            if since is not None and since.tzinfo is None:
                since = since.replace(tzinfo=UTC)
            after = since.timestamp() if since else 0.0
            # Oldest first, and the oldest `limit` after `since`, as the real store answers.
            return [reading for at, reading in self._freezer(freezer_id).readings if at > after][:limit]

    def start_install(self, freezer_id: str, version: str) -> Install:
        with self.lock:
            now = self._advance()
            freezer = self._freezer(freezer_id)
            if version not in {s.version for s in SOFTWARE}:
                raise Refused(404, "unknown_version", f"Software {version} cannot be installed.")
            if self.first_install_at is None:
                self.first_install_at = now
                self.freezers["frys-05"].defrost_until = now + self.timings.defrost_on_first_install
            if not self._online(freezer, now):
                raise Refused(409, "offline", f"{freezer_id} cannot be reached.")
            if freezer.install and freezer.install.state in ("downloading", "installing"):
                raise Refused(409, "install_in_progress", f"{freezer_id} is already installing.")
            if freezer.software_version == version:
                raise Refused(409, "already_installed", f"{freezer_id} already runs {version}.")
            if self._door_open(freezer, now) or now < freezer.defrost_until:
                raise Refused(409, "busy", f"{freezer_id} is busy (door open or defrosting).")
            freezer.install_fails = None
            if freezer_id in self.always_fail:
                freezer.install_fails = "flash_error"
            elif freezer_id == "frys-03" and (freezer_id, version) not in self._failed_once:
                self._failed_once.add((freezer_id, version))
                freezer.install_fails = "checksum_mismatch"
            freezer.install = Install(id=self._next_id("inst"), freezer_id=freezer_id,
                                      version=version, state="downloading", progress_pct=0, started_at=_utc(now))
            self.installs.append(freezer.install)
            return freezer.install.model_copy()

    def all_installs(self) -> list[Install]:
        with self.lock:
            self._advance()
            return [i.model_copy() for i in self.installs]

    def maintenance_requests(self, status: str | None = None) -> list[MaintenanceRequest]:
        with self.lock:
            self._advance()
            return [r.model_copy() for r in self.requests if status is None or r.status == status][-200:]

    def decide(self, request_id: str, decision: str, reason: str | None) -> MaintenanceRequest:
        with self.lock:
            now = self._advance()
            request = next((r for r in self.requests if r.id == request_id), None)
            if request is None:
                raise Refused(404, "unknown_request", f"No maintenance request {request_id}.")
            if request.status != "pending":
                raise Refused(409, "already_decided", f"{request_id} is {request.status}.")
            request.status = "approved" if decision == "approve" else "rejected"
            request.decided_at, request.reason = _utc(now), reason
            if request.status == "approved":   # the freezer carries it out at once
                freezer = self.freezers[request.freezer_id]
                if request.action == "set_setpoint":
                    freezer.setpoint_c = float(request.params["setpoint_c"])
                elif request.action == "defrost":
                    freezer.defrost_until = now + 60 * float(request.params["duration_minutes"])
            return request.model_copy()

    def pass_key(self) -> PassKey:
        pem = self._key.public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo)
        return PassKey(algorithm="EdDSA", issuer=ISSUER, audience=self.id, public_key_pem=pem.decode())

    def energy(self, hours: int) -> list[EnergyHour]:
        """The real store's figures: whole hours before the current one, oldest first. frys-09, whose
        door is often open, has three times the door openings of the others."""
        with self.lock:
            now = self._advance()
        top = int(now // 3600) * 3600
        rows = []
        for back in range(hours, 0, -1):
            start = top - back * 3600
            open_hours = 6 <= _utc(start).hour <= 20
            for freezer in self.freezers.values():
                values = random.Random(f"{self.id}/{freezer.id}/{start}")   # the same hour gives the same values
                openings = int(values.uniform(4, 30) * (1.0 if open_hours else 0.1)
                               * (3 if freezer.id == "frys-09" else 1))
                rows.append(EnergyHour(
                    freezer_id=freezer.id, hour=_utc(start),
                    energy_kwh=round(0.9 + openings * 0.02 + values.uniform(0, 0.3), 2),
                    door_openings=openings,
                    avg_temperature_c=round(-18.0 + values.uniform(-0.6, 0.6) + openings * 0.02, 1)))
        return rows

    # -- helpers for tests and local development --------------------------------------

    def mint_pass(self, technician: str = "tech-0417", ttl_seconds: float | None = None, **claims: Any) -> str:
        """A technician pass signed by this store's service desk, made as the real store makes them
        (issued 30 seconds back). `claims` override the standard ones."""
        issued = int(self.clock()) - 30
        ttl = self.timings.pass_ttl if ttl_seconds is None else ttl_seconds
        payload = {"iss": ISSUER, "aud": self.id, "sub": technician, "iat": issued,
                   "exp": int(issued + ttl), "jti": uuid.uuid4().hex} | claims
        return jwt.encode(payload, self._key, algorithm="EdDSA")

    def enqueue_request(self, freezer_id: str, action: str, params: dict[str, Any],
                        technician_pass: str | None = None) -> MaintenanceRequest:
        """A technician asks for maintenance on a freezer. Without `technician_pass` a good one is made.
        (The real store only does this once all ten freezers run 2.0.0, and to freezers on 2.0.0.)"""
        with self.lock:
            now = self.clock()
            request = MaintenanceRequest(
                id=self._next_id("mr"), freezer_id=self._freezer(freezer_id).id, action=action,
                params=params, technician_pass=technician_pass or self.mint_pass(), status="pending",
                created_at=_utc(now), expires_at=_utc(now + self.timings.request_ttl))
            self.requests.append(request)
            del self.requests[:-300]   # the real store keeps the last 300
            return request.model_copy()
