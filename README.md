# Wayfront

Compares three truck routes by the weather forecast for the hour the truck will reach each point, and recommends the safest one.

[![CI](https://github.com/toth2000/wayfront/actions/workflows/ci.yml/badge.svg)](https://github.com/toth2000/wayfront/actions/workflows/ci.yml)
[![Deploy backend](https://github.com/toth2000/wayfront/actions/workflows/deploy-backend.yml/badge.svg)](https://github.com/toth2000/wayfront/actions/workflows/deploy-backend.yml)

- Live app: https://wayfront.vercel.app
- API: https://cgb85rg4bi.execute-api.us-east-1.amazonaws.com
- Demo video: _Loom link to be added_

<!-- Add a screenshot of a planned trip with the heatmap on at docs/screenshot.png. -->
![Wayfront showing three routes between Denver and Chicago with the weather heatmap](docs/screenshot.png)

## What it does

You enter an origin, a destination, a departure time and the load weight. Wayfront gets three route options and places checkpoints every 10, 25 or 50 miles along each one. For each checkpoint it looks up the forecast for the hour the truck is expected to arrive. It rates every checkpoint from Low to No Travel and recommends the route with the least severe weather. The map shows every route, checkpoint, ETA and risk level, plus a weather heatmap over the trip corridor that you can step through from 0 to 48 hours after departure.

## Architecture

![Wayfront architecture](docs/architecture.png)

- **Domain** (`backend/routing/domain`): plain Python with no Django or HTTP imports. It holds the risk thresholds, load rules, checkpoint sampling, segment scoring and ranking, and is fully unit tested.
- **Clients** (`backend/routing/clients`): one small client per external API, each with timeouts, retries, typed errors, a TTL cache and, where the service requires it, a rate limiter.
- **Services** (`backend/routing/services`): the trip planner runs the steps in order and times each one. The heatmap service builds the corridor grid and its 49 hourly frames.
- **API** (`backend/routing/api`): thin DRF views. They validate input and turn every failure into a JSON error with a meaningful status code.
- **Frontend** (`frontend/`): Vite, React and strict TypeScript, with MapLibre GL through `react-map-gl` for GPU rendering and the native heatmap layer, and TanStack Query for requests. The basemap is OpenFreeMap Positron.
- **Backend hosting**: a single arm64 Python 3.12 Lambda function with 1769 MB of memory (one full vCPU) and a 29 s timeout, behind an API Gateway HTTP API. `apig-wsgi` turns HTTP API events into WSGI requests, and AWS SAM defines and deploys it (`backend/template.yaml`).
- **Frontend hosting**: Vercel.
- **CI/CD**: `ci.yml` lints, type-checks, tests and builds both apps on every push and pull request. `deploy-backend.yml` runs the backend tests and then `sam deploy` on pushes to `main`. GitHub authenticates to AWS through OIDC with no stored AWS keys. The deploy role trusts only this repository's `main` branch. It can only upload artifacts and run change sets on the `wayfront-api` stack. CloudFormation then uses a separate execution role that can create only resources named `wayfront-api-*` (`infra/github-deploy-role.yaml`).

## How it works

1. **Places.** Text you type is geocoded with Nominatim. A place picked from the search suggestions (Photon) already has coordinates, so it is not geocoded again.
2. **Routes.** OSRM is asked for alternatives. It often returns fewer than three, so Wayfront adds synthetic alternatives by routing through a waypoint set off to the side of the main route's midpoint, at 8% and then 15% of the route's length on each side. A route that overlaps an accepted route by more than 90% is dropped.
3. **Checkpoints.** Checkpoints are placed every 10, 25 or 50 miles along each route, and the origin and destination are always checkpoints. Each checkpoint's ETA is the departure time plus the cumulative OSRM duration up to that point, multiplied by `TRUCK_DURATION_FACTOR` (default 1.10).
4. **Weather.** Every checkpoint on every route is snapped to a 0.1° cell, deduplicated, and fetched from Open-Meteo in one batched request. Each checkpoint uses the forecast hour nearest its ETA.
5. **Risk.** Wind, rain and snow are each classified against the spec's thresholds. The checkpoint takes the worst of the three, then the load rules are applied.
6. **Segments.** Each stretch between two checkpoints takes the worse level of its two ends. The miles at each level, plus a distance-weighted average risk, summarize the route.
7. **Ranking.** Routes are sorted by: blocked, No Travel miles, Severe miles, High miles, unknown miles, average risk (differences under 0.05 count as equal), travel time, route id.
8. **Reasons.** The recommendation includes plain sentences built from the same ranking keys, such as which route has fewer Severe miles and how much slower it is. They also warn when the origin or destination itself has Severe or No Travel conditions on every route.
9. **Heatmap.** Once the plan is back, the frontend requests the heatmap for the corridor: the bounding box of all routes, buffered by 25 miles. The grid has at most 250 points on the same 0.1° cells. Hours 0 to 48 from the departure hour come from one Open-Meteo request, and each point is scored with the same risk rules and load. All 49 frames are kept in memory, so moving the slider makes no network calls.

## Spec interpretations

- **Boundaries are half-open, and a shared boundary goes to the worse level.** This is the safety-first reading: wind 35 mph is High, rain 0.25 in/hr is High and snow 1.0 in/hr is High. The table's own wording overrides this at the top end: wind 55 is No Travel (`≥55`), while rain 1.00 and snow 3.0 are Severe, because No Travel is defined as strictly above those values.
- **A checkpoint's level is the worst of wind, rain and snow.** One dangerous factor is enough to make the road dangerous.
- **Rain is Open-Meteo's `rain + showers`.** `rain` alone leaves out convective rain, which includes the heaviest thunderstorm downpours. Snow is `snowfall` in inches per hour. The client checks the unit strings and fails if they change.
- **Wind is the hourly 10 m wind speed.** Gusts appear in tooltips for information only. The spec gives thresholds for wind, not gusts.
- **Load rules can only raise a level, never lower it.** Wind of 45–54 mph with a load over 30,000 lb is No Travel. Wind of 35–44 mph with a load over 40,000 lb is Severe. Exactly 30,000 or 40,000 lb does not trigger them.
- **A segment takes the worse of its two endpoints.** Without more information, the weather at either end could cover the whole stretch.
- **A segment is unknown if either end has no forecast.** This happens when an ETA is beyond the forecast horizon. Those miles are counted as unknown, never as Low. They are left out of the average and flagged in the UI.
- **No Travel ranks below Severe, and any route with a No Travel checkpoint is blocked.** Blocked routes always rank below unblocked ones. Unknown miles rank right after High miles, so a missing forecast never makes a route look safer. The route id is the final tie-break, so results are deterministic.
- **Average risk differences under 0.05 count as a tie, so a longer route can't win just by adding Low miles that dilute its average.** Travel time then decides. A tolerance is not transitive (0.00 is close to 0.04, and 0.04 to 0.08, but 0.00 is clearly safer than 0.08), so routes are ranked by how many of the others each one beats; if three routes form such a cycle, the one with the lowest average risk goes first.
- **The stretches touching the shared origin and destination don't decide between routes when their level comes from that place itself.** Every route starts and ends at the same place, but the distance from the endpoint to the nearest checkpoint depends only on checkpoint spacing. On a New York to Montauk trip where only Montauk is No Travel, the routes showed 8, 11 and 16 No Travel miles for the same reason. When the endpoint has the same level on both routes being compared, and each route's end stretch takes its level from the endpoint (not from that route's own last checkpoint), the stretch is left out of that comparison, average risk included. Route cards still show every mile. If the origin or destination itself is Severe or No Travel on every route, the reasons say so and suggest a later departure.
- **Ranking follows the spec's strict order.** A short Moderate stretch can therefore outweigh hours of extra driving. The UI marks both the Recommended and the Fastest route so the trade-off is visible.
- **Departure time is wall-clock time at the origin.** The server finds the origin's time zone offline with `tzfpy` and checks that the departure is between now (with 5 minutes of grace) and 7 days ahead. A time skipped by a spring-forward DST change is rejected. A time repeated by a fall-back change means its first occurrence. All times in the UI are shown in the origin's zone.
- **Heatmap hour 0 is the departure hour.** The slider shows the weather the trip will actually meet, not the weather at the moment you search.
- **Trips must be within the contiguous United States.** Places are limited to the bounding box of the lower 48 states. Alaska routes pass through Canada and Hawaii has no road connection, so both are out of scope.

## Performance

Measured on the deployed stack with the Denver → Chicago trip, using the `Server-Timing` header (`backend/scripts/smoke_test.sh`) and the browser's performance marks.

| What | Measured |
|---|---|
| Plan, warm, server time | ~1.6 s |
| Plan, nothing cached | ~2.7–3.1 s (geocoding is skipped when both places are picked from search) |
| Heatmap, warm | ~50 ms |
| Lambda cold start | ~2 s |
| Heatmap slider frame preparation | ~4 ms |
| Plan response, gzip | ~18 KB |
| Heatmap response, gzip | ~1.4 KB |

Most of the time goes to the external calls. OSRM is limited to one request per second, and the synthetic alternative waits for it.

External calls for one trip, as reported by the `calls_*` entries in `Server-Timing`:

- OSRM: 2 (one alternatives request plus one detour). This rises to at most 5 if the detours keep matching existing routes.
- Open-Meteo: 1 for the plan and 1 for the heatmap. Large requests are split by URL length.
- Nominatim: 0–2 (none for picked places, and cached for 24 h).
- Photon: one request per search after a 300 ms debounce, for queries of at least 3 characters, cached for 24 h on the server. Typed text is also checked with Photon before Nominatim (see Reliability); this is usually a cache hit from the suggestions.

To speed up the plan, the timezone data is loaded during Lambda's init phase. Route geometry is simplified for display before it is sent, and responses are gzipped.

## Reliability

- **Fewer than 3 routes from OSRM**: synthetic alternatives are built through offset waypoints. If no distinct third route exists, for example on short trips, the plan returns what it has with a warning.
- **Time budget**: all external calls in a request share a 24 s budget, under the 29 s gateway and Lambda limit. Each attempt's timeout is cut to the time left, and no retry starts once the budget is spent. Synthetic routing stops after 12 s. A slow upstream service therefore produces a readable 504 instead of a gateway error with no CORS headers.
- **Timeouts and retries**: each client has its own timeout (Photon 4 s, Nominatim 6 s, OSRM 10 s, Open-Meteo 12 s) and retries twice with backoff starting at 0.5 s. A 429 response is not retried.
- **Unknown places fail fast**: Nominatim can take 15 s or more on multi-word nonsense, longer than its timeout, so the retry used to be what answered. Typed text is first searched with Photon, which answers in about a second and matches more loosely. If Photon finds no US place, the plan returns 400 at once; otherwise, or if Photon is unavailable, Nominatim geocodes as before.
- **Heatmap after a long plan**: a coast-to-coast plan at 10 mi spacing uses most of Open-Meteo's per-minute budget, so the heatmap requested right after it can get a 503. The UI retries a 503 after 20 s and then 40 s, with a countdown and a Retry button, and the routes stay usable meanwhile.
- **Caches**: per-process TTL caches hold weather for 30 min, keyed by 0.1° cell and hour. Geocoding and place searches are cached for 24 h.
- **Weather snapping**: every weather lookup is snapped to a 0.1° cell (about 7 miles) and deduplicated across routes. Checkpoints keep their true coordinates for display. The heatmap grid uses the same cells, so it reuses cached data.
- **Rate limits**: there is a per-process limit of 1 request/s for Nominatim and OSRM and 2 requests/s for Photon. API Gateway caps the whole API at 5 requests/s with bursts of 10.
- **Offline mode**: with `WAYFRONT_LIVE_APIS=0` (the default), every client replays recorded responses and the clock is pinned to the recording time. The test suite never touches the network.
- **Error mapping**: no partial plans or heatmaps are ever returned. Errors map to status codes as follows:
  - 400 for bad input, an unknown place or no route.
  - 503 when a service is rate-limited, including "Weather service busy, try again shortly."
  - 504 for timeouts.
  - 502 for upstream failures.

## Trade-offs and limits

- **Free public APIs.** OSRM's demo server uses a car profile, so routes ignore truck restrictions such as low bridges, weight limits and hazmat rules. Truck travel time is estimated with a 1.10 factor on car durations. Open-Meteo's free tier is for non-commercial use only (600 calls/min, 10,000/day), and Photon is available on fair use. A production version would need paid or self-hosted routing, geocoding and weather.
- **Weather quota.** A 1,000 mi trip at 10 mi spacing has about 100 checkpoints × 3 routes = 300 lookups. Where the routes share road, these dedupe to roughly 150–250 cells. Add up to 250 heatmap points and the total is about 400–500 locations. If Open-Meteo counts each location as a call, the 600/min budget covers about one new trip a minute. Repeat trips within 30 minutes come from the cache.
- **Rate limiters are per process.** Each warm Lambda container has its own 1 request/s budget, so several concurrent containers can exceed it together. The API Gateway throttle bounds the total. A shared limiter, for example in Redis or DynamoDB, would fix this properly.
- **The Django secret is a Lambda environment variable.** It is passed to `sam deploy` as a `NoEcho` parameter from a GitHub secret. In production it would be read from Secrets Manager. The app has no sessions or database, so the key protects very little today.
- **Cold starts.** The first request after an idle period takes about 2 s longer. Provisioned concurrency would remove this at extra cost.
- **Coarse heatmap on long trips.** The grid is capped at 250 points, so a coast-to-coast corridor gets cells far apart. It shows broad weather systems, not local cells. Route checkpoints are scored separately at full resolution.
- **Line simplification is pure Python.** Douglas-Peucker and the route-overlap check run in plain Python, which is why the function has a full vCPU. A native library such as Shapely would be faster but larger to package.
- **Ranking.** The spec's strict order is followed exactly. In production, a weighted score of risk against time would be worth evaluating, so that a few Moderate miles do not outweigh hours of driving.

## Run locally

Requires Python 3.12 and Node 20.19 or later (`frontend/.nvmrc`).

**Backend** (offline mode, replaying the recorded Denver → Chicago trip):

```sh
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py runserver 8000
```

All settings have local defaults, and `backend/.env.example` lists them. With `WAYFRONT_LIVE_APIS=0`, only the recorded trip can be planned:

- Denver, CO to Chicago, IL.
- Leaving 2026-12-03 14:00 Denver time.
- At 10 or 50 mi spacing.

Place search works offline for "den" and "chi". To use the real services, set `WAYFRONT_LIVE_APIS=1` and `DJANGO_DEBUG=1`.

**Frontend:**

```sh
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173. The dev server proxies `/api` to `http://127.0.0.1:8000`, and in development the form is pre-filled with the recorded trip.

**Tests and checks:**

```sh
cd backend && ruff check . && ruff format --check . && pytest
cd frontend && npm run typecheck && npm run lint && npm test
```

To re-record the fixtures from the live APIs, which makes about 10 calls, run `WAYFRONT_LIVE_APIS=1 python scripts/record_fixtures.py` from `backend/`.

## Deploy

**One-time bootstrap.** Deploy this stack by hand with admin credentials:

```sh
aws cloudformation deploy --stack-name wayfront-deploy-bootstrap \
  --template-file infra/github-deploy-role.yaml --capabilities CAPABILITY_NAMED_IAM
```

It creates the GitHub OIDC provider (if the account does not have one), the deploy role, the CloudFormation execution role and the SAM artifacts bucket. Its outputs supply the values below.

**GitHub repository settings:**

| Kind | Name | Value |
|---|---|---|
| Secret | `AWS_DEPLOY_ROLE_ARN` | Bootstrap output `DeployRoleArn` |
| Secret | `CFN_EXEC_ROLE_ARN` | Bootstrap output `CloudFormationExecutionRoleArn` |
| Secret | `DJANGO_SECRET_KEY` | A random string of at least 32 characters |
| Variable | `SAM_ARTIFACTS_BUCKET` | Bootstrap output `ArtifactsBucketName` |
| Variable | `CORS_ORIGINS` | `https://wayfront.vercel.app` |

Each push to `main` that touches `backend/` then runs the tests and `sam build && sam deploy` for the `wayfront-api` stack in `us-east-1`. To deploy by hand, run the same commands from `backend/` with `--s3-bucket`, `--role-arn` and `--parameter-overrides "CorsOrigins=..." "DjangoSecretKey=..."`.

**Vercel:**

- Root directory: `frontend`.
- Framework preset: Vite. The build command is `npm run build` and the output directory is `dist`.
- Environment variable: `VITE_API_URL` set to the stack's `ApiUrl` output, with no trailing slash.

## Project structure

```
backend/
  config/            settings, URLs, WSGI, Lambda handler, middleware
  routing/
    domain/          risk rules, checkpoints, scoring, ranking, local time (pure)
    clients/         OSRM/Mapbox, Nominatim, Photon, Open-Meteo, fixture transport
    services/        trip planner, heatmap, geometry, time zones
    api/             views, serializers, error handling
    tests/           unit, client, service and API tests; recorded fixtures
  scripts/           fixture recorder, deployed-API smoke test
  template.yaml      SAM stack (Lambda + HTTP API)
frontend/src/
  api/               typed API client
  components/        form, map, route list, summary, popups, heatmap slider, legend
  hooks/             useTripPlan, useHeatmap
  utils/             risk colors, formatting, validation, map and heatmap data
infra/
  github-deploy-role.yaml   one-time OIDC and deploy-role bootstrap
.github/workflows/   ci.yml, deploy-backend.yml
```

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). Map tiles by OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors.

## License

Released under the [MIT License](LICENSE). See [CONTRIBUTING.md](CONTRIBUTING.md) to contribute and [SECURITY.md](SECURITY.md) to report a vulnerability.
