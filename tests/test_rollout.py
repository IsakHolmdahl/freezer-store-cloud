"""Rollouts: the engine that carries a version to freezers, on the fake store and a controlled clock."""
import pytest

from storecloud.fakestore.app import in_process_api
from storecloud.fakestore.world import FakeStore, Timings
from storecloud.rollout import Conflict, Rollouts


@pytest.fixture
def fast_store(clock) -> FakeStore:
    # Installs take one second of the controlled clock each: download 1s, install 1s.
    return FakeStore(clock=clock, timings=Timings(download=1.0, install=1.0, reading_interval=5.0))


@pytest.fixture
def rollouts(fast_store, clock) -> Rollouts:
    return Rollouts(in_process_api(fast_store), clock)


def states(rollout) -> dict[str, str]:
    return {f.freezer_id: f.state for f in rollout.freezers}


def test_start_creates_running_rollout_with_pending_freezers(rollouts):
    rollout = rollouts.start("2.0.0", ["frys-01", "frys-02"])
    assert (rollout.id, rollout.version, rollout.state) == (1, "2.0.0", "running")
    assert states(rollout) == {"frys-01": "pending", "frys-02": "pending"}


def test_only_one_rollout_runs_at_a_time(rollouts):
    rollouts.start("2.0.0", ["frys-01"])
    with pytest.raises(Conflict):
        rollouts.start("2.0.0", ["frys-02"])


def test_list_is_newest_first_and_get_finds_by_id(rollouts, clock, fast_store):
    first = rollouts.start("2.0.0", ["frys-01"])
    rollouts.run_once()
    clock.advance(5)
    rollouts.run_once()
    clock.advance(5)
    rollouts.run_once()
    second = rollouts.start("2.0.0", ["frys-02"])
    assert [r.id for r in rollouts.all()] == [second.id, first.id]
    assert rollouts.get(first.id) is first
    assert rollouts.get(99) is None


def test_pass_sends_installs_and_follows_them_to_completion(rollouts, clock, fast_store):
    rollout = rollouts.start("2.0.0", ["frys-01", "frys-02"])
    rollouts.run_once()
    assert states(rollout) == {"frys-01": "sent", "frys-02": "sent"}
    assert all(f.install_id for f in rollout.freezers)
    assert fast_store.freezers["frys-01"].install is not None

    clock.advance(1)
    rollouts.run_once()
    assert states(rollout) == {"frys-01": "installing", "frys-02": "installing"}

    clock.advance(1)
    rollouts.run_once()
    assert rollout.state == "completed"
    assert states(rollout) == {"frys-01": "installed", "frys-02": "installed"}
    assert rollout.finished_at == clock.now
    assert fast_store.freezers["frys-01"].software_version == "2.0.0"


def test_freezer_busy_with_another_install_stays_pending_and_is_retried(rollouts, clock, fast_store):
    other = fast_store.start_install("frys-01", "2.0.0")   # not ours, already running
    rollout = rollouts.start("2.0.0", ["frys-01"])
    rollouts.run_once()
    assert states(rollout) == {"frys-01": "pending"}

    clock.advance(2)                                       # the other install finishes
    assert fast_store.freezer_state("frys-01").install.id == other.id
    rollouts.run_once()                                    # now it already runs 2.0.0
    assert states(rollout) == {"frys-01": "installed"}
    assert rollout.state == "completed"


def test_freezer_already_on_version_counts_as_installed(rollouts, fast_store):
    fast_store.freezers["frys-03"].software_version = "2.0.0"
    rollout = rollouts.start("2.0.0", ["frys-03"])
    rollouts.run_once()
    assert states(rollout) == {"frys-03": "installed"}
    assert rollout.state == "completed"


def test_failed_install_fails_the_freezer_and_the_rollout(rollouts, clock, fast_store, monkeypatch):
    rollout = rollouts.start("2.0.0", ["frys-01", "frys-02"])
    rollouts.run_once()
    install = fast_store.freezers["frys-01"].install
    install.state, install.error = "failed", "disk full"   # the store reports a failure
    rollouts.run_once()
    frys_01 = next(f for f in rollout.freezers if f.freezer_id == "frys-01")
    assert (frys_01.state, frys_01.error) == ("failed", "disk full")
    assert rollout.state == "running"                      # frys-02 still goes on

    clock.advance(2)
    rollouts.run_once()
    assert states(rollout) == {"frys-01": "failed", "frys-02": "installed"}
    assert rollout.state == "failed"
    assert rollout.finished_at is not None


def test_rollout_does_not_resend_to_freezers_already_sent(rollouts, clock, monkeypatch):
    calls = []
    real_install = rollouts.api.install

    def counting(freezer_id, version):
        calls.append(freezer_id)
        return real_install(freezer_id, version)

    monkeypatch.setattr(rollouts.api, "install", counting)
    rollouts.start("2.0.0", ["frys-01"])
    rollouts.run_once()
    rollouts.run_once()
    clock.advance(1)
    rollouts.run_once()
    assert calls == ["frys-01"]
