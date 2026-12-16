"""Acceptance tests of docs/features/remote-software-installation.md.

They fail until the feature exists. Do not change them.
"""
from conftest import ALL, rollout_progress, wait_until

NEW = "2.0.0"


def start(service, **body) -> dict:
    response = service.post("/rollouts", json={"version": NEW} | body)
    assert response.status_code == 201, response.text
    return response.json()


def wait_for_state(service, rollout_id: int, state: str, timeout: float = 40.0) -> dict:
    wait_until(lambda: service.rollout(rollout_id)["state"] == state, timeout,
               f"rollout {rollout_id} to be {state} (it is {service.rollout(rollout_id)['state']})",
               progress=rollout_progress(service, rollout_id))
    return service.rollout(rollout_id)


def by_freezer(rollout: dict) -> dict[str, dict]:
    return {f["freezer_id"]: f for f in rollout["freezers"]}


def versions(store) -> dict[str, str]:
    return {f.id: f.software_version for f in store.freezer_states()}


# -- starting and the shape of a rollout -------------------------------------------------


def test_new_rollout_covers_all_freezers(service):
    rollout = start(service)
    assert rollout["version"] == NEW
    assert rollout["state"] == "running"
    assert rollout["finished_at"] is None
    assert [f["freezer_id"] for f in rollout["freezers"]] == ALL
    assert service.rollout(rollout["id"])["id"] == rollout["id"]


def test_rollout_brings_every_freezer_to_the_new_version(service, store):
    rollout = wait_for_state(service, start(service)["id"], "completed")
    assert set(versions(store).values()) == {NEW}
    assert {f["state"] for f in rollout["freezers"]} == {"installed"}
    assert rollout["finished_at"] is not None
    wait_until(lambda: {f["software_version"] for f in service.get("/freezers").json()} == {NEW},
               message="the freezer list to show the new version")


def test_only_the_chosen_freezers_in_the_order_given(service, store):
    rollout = start(service, freezer_ids=["frys-04", "frys-02"])
    assert [f["freezer_id"] for f in rollout["freezers"]] == ["frys-04", "frys-02"]
    wait_for_state(service, rollout["id"], "completed")
    assert {fid for fid, version in versions(store).items() if version == NEW} == {"frys-02", "frys-04"}


def test_freezers_already_on_the_version_are_left_out_by_default(service, store):
    wait_for_state(service, start(service, freezer_ids=["frys-01"])["id"], "completed")
    rollout = start(service)
    assert "frys-01" not in by_freezer(rollout)
    assert len(rollout["freezers"]) == 9


# -- refusals ----------------------------------------------------------------------------


def test_refused_requests(service):
    assert service.post("/rollouts", json={"version": "9.9.9"}).status_code == 404
    assert service.post("/rollouts", json={"version": NEW, "freezer_ids": ["frys-99"]}).status_code == 422
    assert service.post("/rollouts", json={}).status_code == 422
    assert service.get("/rollouts/999").status_code == 404
    assert service.get("/rollouts").json() == []


def test_one_rollout_at_a_time_and_newest_first(service):
    first = start(service, freezer_ids=["frys-01"])
    assert service.post("/rollouts", json={"version": NEW}).status_code == 409
    wait_for_state(service, first["id"], "completed")
    second = start(service, freezer_ids=["frys-02"])
    assert [r["id"] for r in service.get("/rollouts").json()] == [second["id"], first["id"]]
