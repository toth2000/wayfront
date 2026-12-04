#!/usr/bin/env bash
# Smoke-test a deployed Haulcast API with a handful of live calls:
# place search, a Denver -> Chicago plan, and the heatmap for that plan's corridor.
# Prints HTTP status, client-side timings and the server's Server-Timing breakdown.
#
#   backend/scripts/smoke_test.sh https://<api-id>.execute-api.us-east-1.amazonaws.com [origin]
#
# Pass the frontend origin as the second argument to also check the CORS headers.
set -euo pipefail

API="${1:?usage: smoke_test.sh API_URL [ORIGIN]}"
API="${API%/}"
ORIGIN="${2:-}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

CURL_FMT='status=%{http_code} connect=%{time_connect}s tls=%{time_appconnect}s ttfb=%{time_starttransfer}s total=%{time_total}s size=%{size_download}B\n'
origin_header=()
[[ -n "$ORIGIN" ]] && origin_header=(-H "Origin: $ORIGIN")

call() {
  local name="$1"
  shift
  echo "== $name"
  curl -sS --compressed -D "$WORK/$name.headers" -o "$WORK/$name.json" -w "$CURL_FMT" \
    ${origin_header[@]+"${origin_header[@]}"} "$@"
  grep -i -E '^(server-timing|access-control-allow-origin|timing-allow-origin):' \
    "$WORK/$name.headers" || true
}

call places "$API/api/places?q=Denver&limit=3"

# One hour from now, on the hour, as wall-clock time at the origin (Denver).
departure="$(TZ=America/Denver date -v+1H '+%Y-%m-%dT%H:00' 2>/dev/null ||
  TZ=America/Denver date -d '+1 hour' '+%Y-%m-%dT%H:00')"
call plan -X POST "$API/api/plan" -H 'Content-Type: application/json' -d @- <<JSON
{"origin": "Denver, CO", "destination": "Chicago, IL", "departure_local": "$departure",
 "load_lbs": 35000, "interval_miles": 25}
JSON

python3 - "$WORK/plan.json" "$WORK/heatmap_body.json" <<'PY'
import json, sys

plan = json.load(open(sys.argv[1]))
if "routes" not in plan:
    sys.exit(f"plan failed: {plan}")
for r in plan["routes"]:
    print(f"  route {r['id']}: {r['distance_mi']:.0f} mi, {r['duration_s'] / 3600:.1f} h, "
          f"avg risk {r['avg_risk']}, blocked={r['blocked']}, miles {r['miles_per_level']}")
print(f"  recommended={plan['recommended_route_id']} fastest={plan['fastest_route_id']}")
for reason in plan["reasons"]:
    print(f"  - {reason}")
# The same request the frontend sends once the plan arrives.
body = {"bbox": plan["corridor_bbox"], "start_hour_utc": plan["departure_iso"],
        "load_lbs": plan["load_lbs"]}
json.dump(body, open(sys.argv[2], "w"))
PY

call heatmap -X POST "$API/api/heatmap" -H 'Content-Type: application/json' \
  -d @"$WORK/heatmap_body.json"
python3 - "$WORK/heatmap.json" <<'PY'
import json, sys

heatmap = json.load(open(sys.argv[1]))
print(f"  {len(heatmap['grid'])} points x {len(heatmap['frames'])} frames")
PY
