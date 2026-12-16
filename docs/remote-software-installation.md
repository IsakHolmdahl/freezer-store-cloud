# Remote software installation

The service installs software on the freezers remotely. An operator picks a version
and starts a **rollout**: the service sends the install to each freezer in it and
follows every freezer until it is done.

The product request is in `docs/features/remote-software-installation.md`. This page
describes how to use the feature and the HTTP calls behind it.

> **Status: not built yet.** The HTTP contract below is the target. The rollout
> screen and the calls are checked by `acceptance/test_rollout.py`, which fails until
> the feature is built. Update this page when the behaviour changes.

## Operator guide

### See what is installed

- The freezer list shows the software version each freezer runs.
- `GET /software` lists the versions the store can install, with their release date
  and notes. A version listed there is installable.

### Start a rollout

1. Open the rollout view on the dashboard.
2. Choose the version to install.
3. Optionally, choose the freezers. By default the rollout includes every freezer that
   does not run the version yet.
4. Start the rollout.

The service refuses to start a rollout when:

| Reason | Answer |
|---|---|
| The version is not installable | `404` |
| A freezer id is unknown | `422` |
| Another rollout is still `running` | `409` |

Only one rollout runs at a time. Wait for the running rollout to finish, then start the
next one.

### Follow a rollout

The rollout view lists the rollouts, newest first. Open one to see every freezer in it
with its state:

| State | Meaning |
|---|---|
| `pending` | Waiting to be sent |
| `sent` | The install was sent to the freezer |
| `downloading` | The freezer is downloading the software |
| `installing` | The freezer is installing the software |
| `installed` | Done: the freezer runs the version |

A rollout is `running` while any freezer is not yet `installed`. It is `completed` when
every freezer is `installed`. The view refreshes with the dashboard.

### After a service restart

Rollouts are kept in memory (see [State](#state-and-restarts)). After a restart:

- The rollout list may be empty.
- An interrupted rollout is not resumed. Its freezers keep the state they reached.
- Software already installed on a freezer stays installed.

To finish an interrupted rollout, start a new one for the same version. Freezers that
already run the version are not included by default.

## HTTP contract

The acceptance tests use exactly these names and shapes. Do not change them.

### Software

`GET /software` returns the list of the store API:

```json
[{"version": "2.0.0", "released": "2026-11-10", "notes": "..."}]
```

### Freezers

`GET /freezers` and `GET /freezers/{id}` include `software_version`.

### Start a rollout

`POST /rollouts`

```json
{"version": "2.0.0", "freezer_ids": ["frys-01", "frys-02"]}
```

Only `version` is required. Without `freezer_ids`, the rollout includes every freezer
not on the version. Answers `201` with the rollout. Errors: `404`, `422` and `409` as
in the table above.

### Read rollouts

`GET /rollouts` returns all rollouts, newest first. `GET /rollouts/{id}` returns one:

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

- `state` is `running` or `completed`.
- `finished_at` is `null` while the rollout runs.
- `freezers[].state` is one of the freezer states above.

## State and restarts

- Rollouts and their freezer progress are held in memory, shared by the API and the
  background worker of one app instance. No database tables are used for them.
- A restart clears them. This is by design: the service does not resume interrupted
  rollouts or restore their history.
- A restart never undoes software installed on a freezer.
- Running more than one service process gives each its own rollouts. Keep to one
  process (see `docs/architecture.md`).

## Related

- `docs/features/remote-software-installation.md`: the feature request.
- `docs/architecture.md`: the rollout design rule and the HTTP API.
- `docs/store-api.md`: the install calls of the store API.
