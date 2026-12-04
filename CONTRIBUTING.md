# Contributing to Wayfront

Thanks for taking the time to help. This guide covers what you need to get a change merged.

## Setup

Follow [Run locally](README.md#run-locally) in the README. The backend runs offline by default, so you don't need any API keys to work on it.

## Before opening a pull request

Run the same checks CI runs:

```sh
cd backend && ruff check . && ruff format --check . && pytest
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
```

## Tests and fixtures

The test suite never touches the network. External calls (OSRM, Nominatim, Photon, Open-Meteo) are replayed from recorded fixtures in `backend/routing/tests/fixtures/`.

If you change a client and need fresh fixtures, re-record them from `backend/`:

```sh
WAYFRONT_LIVE_APIS=1 python scripts/record_fixtures.py
```

The script accepts flags (`--geocoding-only`, `--heatmap-only`, `--weather-only MILES`, `--places-only`) so you only re-record what you changed. Every service here is free and rate-limited, Open-Meteo in particular, so keep live runs to a minimum and don't put them in loops or CI.

## Code conventions

- `backend/routing/domain/` is pure Python. No Django, DRF or HTTP imports. Anything that talks to the outside world belongs in `clients/` or `services/`.
- Domain changes come with unit tests. Risk thresholds and load rules are tested at every boundary; keep it that way.
- Type hints on all Python code. TypeScript runs in strict mode; don't loosen it or reach for `any`.
- Comments explain why (a spec interpretation, an edge case, an API quirk), not what the next line does.
- If you change how risk is scored or routes are ranked, update the "Spec interpretations" section of the README in the same PR.

## Pull requests

- Keep each PR small and focused on one change. Unrelated cleanups go in a separate PR.
- Describe what changed and why, and how you checked it.
- CI must pass before merge.
- `main` deploys automatically: the backend through GitHub Actions and the frontend through Vercel. Anything merged goes live, so only merge what you'd ship.

## Code of conduct

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
