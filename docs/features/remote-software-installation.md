# Feature: remote software installation

## Why

The freezers in the store run software 1.4.2. Version 2.0.0 is ready. Today a
technician must visit the store to install it. The store's cloud service shall
install software on the freezers remotely.

## What already exists

- The store API (`docs/store-api.md`) can list the installable software, tell **one**
  freezer to install a version, and report how that install goes. It does nothing
  more: no rollout across freezers, no order.
- This service already reads the freezers and shows them (`docs/architecture.md`).

## What to build

A **rollout**: one decision by an operator to bring a set of freezers to one software
version. The service carries it out in the background.

1. **Show what is installed.** The freezer list shows the software version of each
   freezer. The installable versions are listed.
2. **Start a rollout.** The operator chooses a version and, optionally, which
   freezers (default: all that do not run the version yet).
3. **Follow every freezer.** Each freezer in the rollout has a state:
   `pending` → `sent` → `downloading` → `installing` → `installed`.
4. **Rollout view.** A screen that shows the rollouts and, for one rollout, every
   freezer with its state. It follows the look of the existing screens.

## Rollout state

Keep active and completed rollouts, including each freezer’s progress, available
across requests and dashboard refreshes while the service runs. Prefer keeping
this state in memory. No database changes are needed for rollouts.

After a service restart, the rollout list may be empty. The service does not
need to resume interrupted rollouts or restore their history. Restarting the
service does not undo software already installed on a freezer.

## HTTP contract of this service

The acceptance tests use exactly this. Do not change names or shapes.

`GET /software` → `[{"version": "2.0.0", "released": "2026-11-10", "notes": "..."}]`
(the list of the store API).

`GET /freezers` and `GET /freezers/{id}` include `"software_version"`.

`POST /rollouts`

```json
{"version": "2.0.0", "freezer_ids": ["frys-01", "frys-02"]}
```

Only `version` is required. Default: all freezers not on the version. Answers `201`
with the rollout. `404` when the version is not installable, `422` when a freezer id
is unknown, `409` when another rollout is `running`.

`GET /rollouts` (newest first) and `GET /rollouts/{id}` → the rollout:

```json
{
  "id": 1,
  "version": "2.0.0",
  "state": "running",
  "created_at": "2026-11-20T09:16:00Z",
  "finished_at": null,
  "freezers": [
    {"freezer_id": "frys-01", "state": "installed"},
    {"freezer_id": "frys-03", "state": "pending"}
  ]
}
```

Rollout `state`: `running`, `completed` (every freezer `installed`).

## Done when

- `make test` and `make lint` pass, with tests for the new behaviour.
- `make acceptance` passes, including `acceptance/test_rollout.py`.
- In the real store: all ten freezers run 2.0.0, by one rollout started from the
  rollout view.

## Out of scope

Building or signing freezer software, changing the store API, user accounts.
