"""Software rollouts: one version brought to a set of freezers, carried out in the background.

Rollouts live in memory (docs/features/remote-software-installation.md, "Rollout state").
`Rollouts.run_once` is one step of the background worker: it sends the pending installs and
follows the sent ones through the store API's install list.
"""
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from storecloud.storeapi import StoreApi, StoreApiError

log = logging.getLogger(__name__)

ACTIVE = ("sent", "downloading", "installing")   # sent to the store, not yet finished
TERMINAL = ("installed", "failed")


class Conflict(Exception):
    """Another rollout is still running."""


@dataclass
class FreezerProgress:
    freezer_id: str
    state: str = "pending"            # pending | sent | downloading | installing | installed | failed
    install_id: str | None = None     # the install the store API gave us for this freezer
    error: str | None = None


@dataclass
class Rollout:
    id: int
    version: str
    created_at: float
    freezers: list[FreezerProgress]
    state: str = "running"            # running | completed | failed
    finished_at: float | None = None


class Rollouts:
    """The rollouts of this service, oldest first. Thread-safe: the API and the worker share it."""

    def __init__(self, api: StoreApi, clock: Callable[[], float]):
        self.api, self.clock = api, clock
        self._lock = threading.RLock()
        self._rollouts: list[Rollout] = []

    def start(self, version: str, freezer_ids: list[str]) -> Rollout:
        """Raises `Conflict` while another rollout runs. The caller checks version and freezer ids."""
        with self._lock:
            if any(r.state == "running" for r in self._rollouts):
                raise Conflict("another rollout is running")
            rollout = Rollout(id=len(self._rollouts) + 1, version=version, created_at=self.clock(),
                              freezers=[FreezerProgress(freezer_id=fid) for fid in freezer_ids])
            self._rollouts.append(rollout)
            return rollout

    def get(self, rollout_id: int) -> Rollout | None:
        with self._lock:
            return next((r for r in self._rollouts if r.id == rollout_id), None)

    def all(self) -> list[Rollout]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._rollouts))

    def run_once(self) -> None:
        with self._lock:
            for rollout in self._rollouts:
                if rollout.state == "running":
                    self._advance(rollout)

    def _advance(self, rollout: Rollout) -> None:
        if any(f.state in ACTIVE for f in rollout.freezers):
            installs = {install.id: install for install in self.api.installs()}
            for progress in rollout.freezers:
                if progress.state in ACTIVE:
                    install = installs.get(progress.install_id)
                    if install is None:
                        continue
                    if install.state == "failed":
                        progress.state, progress.error = "failed", install.error
                    else:
                        progress.state = install.state

        for progress in rollout.freezers:
            if progress.state == "pending":
                self._send(rollout.version, progress)

        if all(f.state in TERMINAL for f in rollout.freezers):
            rollout.state = "completed" if all(f.state == "installed" for f in rollout.freezers) else "failed"
            rollout.finished_at = self.clock()
            log.info("rollout %s to %s %s", rollout.id, rollout.version, rollout.state)

    def _send(self, version: str, progress: FreezerProgress) -> None:
        try:
            install = self.api.install(progress.freezer_id, version)
        except StoreApiError as error:
            if error.code == "install_in_progress":   # try again on the next pass
                return
            if error.code == "already_installed":
                progress.state = "installed"
            else:
                progress.state, progress.error = "failed", str(error)
            return
        progress.state, progress.install_id = "sent", install.id


