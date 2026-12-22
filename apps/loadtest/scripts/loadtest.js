import http from 'k6/http';
import exec from 'k6/execution';
import { check, fail } from 'k6';
import { Counter, Gauge, Rate, Trend } from 'k6/metrics';

// Smoke is local-only. Probe is a separately approved UI/safety check, not a baseline.
// Failure is the Step06 fault-injection profile: a constant safe rate so a pod
// deletion lands inside a steady window instead of a baseline ramp.
const profile = __ENV.PROFILE || 'baseline';
const smoke = profile === 'smoke';
const failure = profile === 'failure';
const small = profile === 'probe' || smoke;
if (!['baseline', 'probe', 'smoke', 'failure'].includes(profile)) throw new Error('Unknown profile');
if (!__ENV.BASE_URL || !__ENV.TEST_EMAIL || !__ENV.TEST_PASSWORD) throw new Error('Missing test configuration');
if (!__ENV.RUN_ID || !__ENV.CONFIG_REVISION) throw new Error('Missing run provenance');
const FAILURE_RATE = 200; // iterations/s, proven under SLO at 3 replicas in Step05
const phases = failure
  ? [{ name: 'warmup', from: FAILURE_RATE, to: FAILURE_RATE, seconds: 120 },
     { name: 'steady', from: FAILURE_RATE, to: FAILURE_RATE, seconds: 480 }]
  : smoke
  ? [{ name: '10', from: 2, to: 2, seconds: 3 }]
  : profile === 'probe' ? [{ name: 'probe', from: 2, to: 2, seconds: 60 }]
  : [
      { name: 'warmup', from: 10, to: 10, seconds: 60 },
      { name: 'ramp50', from: 10, to: 50, seconds: 60 },
      { name: '50', from: 50, to: 50, seconds: 120 },
      { name: 'ramp100', from: 50, to: 100, seconds: 60 },
      { name: '100', from: 100, to: 100, seconds: 120 },
      { name: 'ramp200', from: 100, to: 200, seconds: 60 },
      { name: '200', from: 200, to: 200, seconds: 120 },
      { name: 'ramp400', from: 200, to: 400, seconds: 60 },
      { name: '400', from: 400, to: 400, seconds: 120 },
      { name: 'cooldown', from: 400, to: 0, seconds: 60 },
    ];
const plateaus = failure ? ['steady'] : small ? [phases[0].name] : ['50', '100', '200', '400'];
const latency = new Trend('list_latency', true);
const failed = new Rate('list_failed');
const started = new Counter('list_started');
const completed = new Counter('list_completed');
const scenarioStart = new Gauge('scenario_start_ms');
const uiHeartbeat = new Gauge('lab_heartbeat');
const thresholds = { dropped_iterations: ['count==0'] };
for (const phase of plateaus) {
  thresholds[`list_latency{phase:${phase}}`] = ['p(95)<300'];
  thresholds[`list_failed{phase:${phase}}`] = ['rate<0.01'];
}
const scenario = failure
  ? {
      executor: 'constant-arrival-rate', rate: FAILURE_RATE, timeUnit: '1s',
      duration: `${phases.reduce((s, p) => s + p.seconds, 0)}s`,
      preAllocatedVUs: 50, maxVUs: 200, gracefulStop: '10s',
    }
  : {
      executor: 'ramping-arrival-rate', startRate: small ? 2 : 10,
      timeUnit: '1s', preAllocatedVUs: small ? 2 : 100, maxVUs: small ? 4 : 300,
      stages: phases.map(p => ({ target: p.to, duration: `${p.seconds}s` })),
      gracefulStop: '10s',
    };
export const options = {
  scenarios: { list_tasks: scenario },
  thresholds,
  summaryTrendStats: ['avg', 'min', 'max', 'p(95)', 'p(99)'],
  // No response bodies, tokens, passwords or per-task IDs in exported metrics.
  systemTags: ['status', 'method', 'name', 'scenario', 'error_code'],
  tags: { run_id: __ENV.RUN_ID, testid: __ENV.RUN_ID, profile },
};

function list(token, page, withTotal = false) {
  // with_total is only for the one-off dataset check in setup(); measured
  // iterations never count (the count scans 45k rows and is the DB bottleneck).
  const extra = withTotal ? '&with_total=true' : '';
  return http.get(`${__ENV.BASE_URL}/tasks/v1/tasks?page=${page}&limit=20&status=doing${extra}`, {
    headers: { Authorization: `Bearer ${token}` }, timeout: '10s',
    tags: { name: 'list_tasks' },
  });
}

function validList(res, requireTotal = false) {
  if (res.status !== 200) return false;
  try {
    const body = res.json();
    const ok = Array.isArray(body.data) && body.data.length === 20;
    return ok && (!requireTotal || body.paging.total >= 45000);
  } catch (_) { return false; }
}

export function setup() {
  // Do not emit a setup heartbeat: it creates a second series without the
  // scenario tag, which the watchdog previously rejected. VUs heartbeat.
  const login = http.post(`${__ENV.BASE_URL}/auth/v1/authenticate`,
    JSON.stringify({ email: __ENV.TEST_EMAIL, password: __ENV.TEST_PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, timeout: '10s', tags: { name: 'setup_login' } });
  if (login.status !== 200) fail('Setup login failed (response withheld)');
  let token, expires;
  try {
    token = login.json('data.access_token.token');
    expires = login.json('data.access_token.expire_in');
  } catch (_) { fail('Invalid login response (response withheld)'); }
  if (typeof token !== 'string' || !token) fail('Missing access token');
  const seconds = phases.reduce((s, p) => s + p.seconds, 0);
  if (!(expires > seconds + 60)) fail('Token lifetime is too short for this run');
  if (!validList(list(token, 1, true), true)) fail('Dataset/list preflight failed (response withheld)');
  const start = new Date().toISOString();
  console.log(JSON.stringify({ event: 'setup_verified', run_id: __ENV.RUN_ID,
    revision: __ENV.CONFIG_REVISION, profile, at: start, phases }));
  return { token };
}

export default function (data) {
  uiHeartbeat.add(Date.now() / 1000);
  // Tag by iteration dispatch time, not response completion. Boundary-crossing
  // requests retain their original phase. Ramps are never plateau samples.
  if (__ITER === 0) scenarioStart.add(exec.scenario.startTime);
  let elapsed = (Date.now() - exec.scenario.startTime) / 1000;
  let phase = 'drain';
  for (const p of phases) {
    if (elapsed < p.seconds) { phase = p.name; break; }
    elapsed -= p.seconds;
  }
  const tags = { phase };
  started.add(1, tags);
  const res = list(data.token, 1 + exec.scenario.iterationInTest % 3);
  const ok = validList(res);
  latency.add(res.timings.duration, tags);
  failed.add(!ok, tags);
  completed.add(1, tags);
  check(res, { 'list contract': () => ok }, tags);
}

export function handleSummary(data) {
  // setup_data carries the bearer token; it must never be persisted or
  // printed. Clone and remove it before writing the evidence summary.
  const safe = JSON.parse(JSON.stringify(data));
  delete safe.setup_data;
  return { [`${__ENV.RESULTS_DIR || '.'}/summary.json`]: JSON.stringify({
    run_id: __ENV.RUN_ID, revision: __ENV.CONFIG_REVISION,
    profile, phases, k6: safe,
  }, null, 2) };
}
