#!/bin/sh
# Two-container handshake: no load before a safe snapshot, stop on lost guard.
set -u
control=${CONTROL_DIR:-/control}
startup_only=0
if [ "${PROFILE:-}" = "startup" ]; then
  startup_only=1
fi
mkdir "$RESULTS_DIR" || { touch "$control/done"; exit 1; }
touch "$control/initialized"
pid=''
stopped=0
interrupt() {
  stopped=1
  # Reasons come only from the fixed strings below, never API/credential data.
  printf '{"event":"safety_stop","reason":"%s"}\n' "${1:-supervisor interrupted or guard lost}" > "$RESULTS_DIR/supervisor-stop.json"
  cat "$RESULTS_DIR/supervisor-stop.json" >&2
  if [ -n "$pid" ]; then
    kill -INT "$pid" 2>/dev/null || true
  fi
}
trap interrupt INT TERM
attempt=0
# Allow the watchdog's 30s inventory delay, a distinct fresh CPU scrape
# (up to 45s), query/poll time and margin. No traffic runs during this wait;
# freshness, the two-scrape CPU gate and post-start heartbeat remain unchanged.
while [ ! -f "$control/ready" ]; do
  if [ -f "$control/stop" ] || [ "$attempt" -ge 120 ] || [ "$stopped" -ne 0 ]; then
    if [ "$attempt" -ge 120 ] && [ ! -f "$control/stop" ] && [ "$stopped" -eq 0 ]; then
      interrupt 'startup gate timeout after 120s'
    else
      interrupt
    fi
    [ ! -f "$control/stop" ] || cp "$control/stop" "$RESULTS_DIR/safety-stop.json"
    touch "$control/done"
    exit 97
  fi
  sleep 1
  attempt=$((attempt + 1))
done
if [ "$startup_only" -eq 1 ]; then
  # Startup verification only: never touch started or launch k6, so the
  # watchdog does not require a k6 heartbeat and no Todo API/credentials are used.
  printf '{"event":"startup_verified","attempts":%s}\n' "$attempt" >&2
  touch "$control/done"
  exit 0
fi
touch "$control/started"
k6 run --out "json=$RESULTS_DIR/samples.json" --out experimental-prometheus-rw /scripts/loadtest.js &
pid=$!
while kill -0 "$pid" 2>/dev/null; do
  now=$(date +%s)
  heartbeat=$(cat "$control/heartbeat" 2>/dev/null || echo 0)
  case "$heartbeat" in ''|*[!0-9]*) heartbeat=0;; esac
  if [ -f "$control/stop" ] || [ $((now - heartbeat)) -gt 15 ] || [ "$stopped" -ne 0 ]; then
    interrupt
    # Bound graceful shutdown: do not leave requests running after a stop.
    count=0
    while kill -0 "$pid" 2>/dev/null && [ "$count" -lt 10 ]; do
      sleep 1
      count=$((count + 1))
    done
    kill -KILL "$pid" 2>/dev/null || true
    break
  fi
  sleep 1
done
wait "$pid"
status=$?
# Signal completion immediately: k6 is no longer generating load, so the
# watchdog's heartbeat check (whose series the exporter marks stale at
# exit) must not race the evidence writes below.
touch "$control/done"
printf '%s\n' "$status" > "$RESULTS_DIR/exit-code.txt"
[ ! -f "$control/stop" ] || cp "$control/stop" "$RESULTS_DIR/safety-stop.json"
# Never print summary.json: it is evidence on the PVC and is not needed in
# container logs, where a historical setup_data field could leak a token.
if [ "$stopped" -ne 0 ]; then exit 97; fi
exit "$status"
