# Agent instructions

Read `README.md`, `docs/architecture.md` and `docs/store-api.md` first. A feature you
are asked to build is described in `docs/features/`.

## Commands

- `make install` sets up. `make test`, `make lint` and `make acceptance` must pass
  before you report work as done. None needs Docker or a network.
- `acceptance/test_rollout.py` fails until the remote software installation feature
  is built. Any other failing acceptance test is a regression.
- A whole `make acceptance` run takes well under a minute. A rollout test that reports
  "nothing changed for 3.0s" means the rollout stopped moving: no freezer, attempt or
  install command changed. Look for work that does not run, not for a test that is too
  impatient.
- `make dev` runs the service against the fake store for a look at the dashboard.

## Rules

- Do not change `acceptance/`, `docs/features/` or `docs/store-api.md`: they define
  what is asked for. The store API is hosted elsewhere and cannot be changed.
- Keep the fake store (`src/storecloud/fakestore/`) true to `docs/store-api.md`. Do
  not bend it to make a test pass.
- Follow the design rules in `docs/architecture.md`. Keep
  `create_app(settings, store_api=...)`: the acceptance tests start the service with it.
- New behaviour gets unit tests in `tests/`, on the fake store and a controlled clock.
- Use the libraries already in `pyproject.toml` before adding new ones. Prefer a
  popular, maintained library over code of your own for anything non-trivial; say
  which one and why.
- New screens follow the look of the existing dashboard.
- Update `README.md` and `docs/architecture.md` when behaviour changes.

## Delivering work

- Finished work goes to `main` as a pull request on this repository (the `origin`
  remote, never its upstream). Do not merge it: the team reviews and merges it.
- After a merge the team pulls `main` and builds the Docker image locally
  (`Dockerfile`, `make docker`). Keep the image working: the service starts with
  `create_app` and reads its settings from the environment.
