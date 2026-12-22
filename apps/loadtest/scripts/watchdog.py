"""Read-only Prometheus safety gate. Only writes files shared with the k6 supervisor."""
import json
import math
import os
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import urlopen


class Unsafe(RuntimeError):
    pass


def request(base, path):
    with urlopen(base + path, timeout=2) as response:
        data = json.load(response)
    if data.get('status') != 'success' or data.get('warnings'):
        raise Unsafe('Prometheus query failed or returned warnings')
    return data['data']


def query(base, selector, max_age):
    # A raw range selector returns original scrape timestamps. Functions on an
    # instant vector can replace them with the expression evaluation timestamp.
    for attempt in range(2):
        query_started = time.time()
        data = request(base, '/api/v1/query?' + urlencode({
            'query': f'{selector}[{max_age}s]', 'time': query_started}))
        received = time.time()
        if data.get('resultType') != 'matrix':
            raise Unsafe('Expected a matrix')
        result = {}
        for row in data['result']:
            labels = dict(row['metric'])
            metric = labels.pop('__name__')
            timestamp, raw = row['values'][-1]
            timestamp, value = float(timestamp), float(raw)
            if not math.isfinite(value) or not math.isfinite(timestamp):
                raise Unsafe('Non-finite safety metric')
            checked = time.time()
            if not 0 <= checked - timestamp <= max_age:
                # Re-read the entire snapshot once if a sample was fresh at
                # evaluation but expired in transit. Never accept the old sample
                # or retry an already-stale/future sample returned by the server.
                if attempt == 0 and 0 <= query_started - timestamp <= max_age and checked - timestamp > max_age:
                    break
                # Only these identity labels are safe to persist, not arbitrary
                # labels, response bodies, query URLs or authentication material.
                diagnostic = {
                    'metric': metric,
                    'labels': {key: labels[key] for key in
                               ('namespace', 'pod', 'container', 'node', 'instance') if key in labels},
                    'sample_timestamp': timestamp,
                    'query_started': query_started,
                    'received': received,
                    'checked': checked,
                    'age_seconds': checked - timestamp,
                    'max_age_seconds': max_age,
                }
                raise Unsafe('Missing/stale scrape timestamp: ' + json.dumps(diagnostic))
            result.setdefault(metric, []).append((labels, value, timestamp))
        else:
            return result


def inventory_grace_exceeded(missing_since, missing, now, grace):
    """Bound KSM inventory lag for containers that just appeared (HPA scale-up).

    This only delays the inventory/OOM-presence verdict; memory-limit, OOM-event,
    node, disk and DB checks still run every iteration.
    """
    for key in list(missing_since):
        if key not in missing:
            missing_since.pop(key)
    for key in missing:
        since = missing_since.setdefault(key, now)
        if now - since > grace:
            return key
    return None


def evaluate(nodes, resources, database, config, inventory_missing_since=None, now=None, inventory_grace=0):
    def series(source, metric):
        rows = source.get(metric, [])
        if not rows:
            raise Unsafe('Missing ' + metric)
        return rows

    expected = {n['name'] for n in config['nodes']}
    if len(expected) != 5 or len(config['nodes']) != 5:
        raise Unsafe('Explicit five-node inventory required')
    if sorted(n['role'] for n in config['nodes']) != ['infra', 'master', 'worker', 'worker', 'worker']:
        raise Unsafe('Expected one master, one infra and three workers')
    if {r[0]['node'] for r in series(nodes, 'kube_node_info')} != expected:
        raise Unsafe('Node inventory changed')
    memory = series(nodes, 'node_memory_MemAvailable_bytes')
    disk = [r for r in series(nodes, 'node_filesystem_avail_bytes')
            if r[0].get('mountpoint') == '/' and r[0].get('fstype') not in ('tmpfs', 'overlay')]
    conditions = series(nodes, 'kube_node_status_condition')
    for node in config['nodes']:
        floor = {'master': 2048, 'infra': 1024, 'worker': 768}[node['role']]
        if node['minAvailableMiB'] < floor:
            raise Unsafe('Node memory floor may not be lowered')
        for rows, threshold, label in ((memory, node['minAvailableMiB'] * 2**20, 'RAM'),
                                       (disk, 10 * 2**30, 'disk')):
            matches = [r for r in rows if r[0].get('instance') == node['name']]
            if not matches or any(r[1] < threshold for r in matches):
                raise Unsafe(f'{node["name"]}: missing/low {label}')
        for condition in ('Ready', 'MemoryPressure', 'DiskPressure', 'PIDPressure'):
            matches = [r for r in conditions if r[0].get('node') == node['name']
                       and r[0].get('condition') == condition and r[0].get('status') == 'true']
            if len(matches) != 1 or matches[0][1] != (1 if condition == 'Ready' else 0):
                raise Unsafe(node['name'] + ': unhealthy/missing ' + condition)
    limits = {tuple(r[0].get(k, '') for k in ('namespace', 'pod', 'container')): r[1]
              for r in series(resources, 'kube_pod_container_resource_limits')
              if r[0].get('resource') == 'memory' and r[0].get('unit') == 'byte'}
    inventory = {tuple(r[0].get(k, '') for k in ('namespace', 'pod', 'container'))
                 for r in series(resources, 'kube_pod_container_info')}
    if not limits:
        raise Unsafe('Missing Kubernetes memory limits')
    oom = {tuple(r[0].get(k, '') for k in ('namespace', 'pod', 'container')): r[1]
           for r in series(resources, 'container_oom_events_total')}
    missing_inventory = set()
    for labels, used, _ in series(resources, 'container_memory_working_set_bytes'):
        key = tuple(labels.get(k, '') for k in ('namespace', 'pod', 'container'))
        if key not in inventory or key not in oom:
            missing_inventory.add(key)
        # Fresh KSM inventory with no memory resource limit means unbounded.
        # Such a container is protected only by node headroom, not a fake cap.
        if limits.get(key, 0) > 0 and used >= .85 * limits[key]:
            raise Unsafe('/'.join(key) + ': memory >=85% limit')
    if inventory_missing_since is not None:
        exceeded = inventory_grace_exceeded(inventory_missing_since, missing_inventory, now, inventory_grace)
        if exceeded is not None:
            raise Unsafe('Missing container inventory/OOM signal: ' + '/'.join(exceeded))
    elif missing_inventory:
        raise Unsafe('Missing container inventory/OOM signal')
    # Conservative: any visible OOM history blocks a run until explicitly investigated.
    if any(r[1] > 0 for r in series(resources, 'container_oom_events_total')):
        raise Unsafe('Container OOM event visible')
    rows = series(database, 'mysql_up')
    if len(rows) != 1 or rows[0][1] != 1:
        raise Unsafe('MySQL telemetry unhealthy')
    connected = series(database, 'mysql_global_status_threads_connected')
    maximum = series(database, 'mysql_global_variables_max_connections')
    if len(connected) != 1 or len(maximum) != 1 or maximum[0][1] <= 0:
        raise Unsafe('Ambiguous DB connection budget')
    if connected[0][1] > .8 * maximum[0][1]:
        raise Unsafe('DB connections >80%')


def heartbeat_grace_expired(now, ui_started, last_seen, grace):
    # Absence is only unsafe once no fresh heartbeat has been seen for a
    # whole grace window. At k6 exit the remote-write exporter sends stale
    # markers, so the series disappears shortly before the supervisor can
    # touch /control/done; that end-of-run disappearance is within grace
    # of the last fresh heartbeat and must not fail a completed run.
    reference = last_seen if last_seen is not None else ui_started
    return reference is not None and now - reference > grace


def atomic(path, text):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(text, encoding='utf-8')
    temporary.replace(path)


def main():
    config = json.loads(os.environ['SAFETY_CONFIG'])
    base = os.environ['PROMETHEUS_URL'].rstrip('/')
    control = Path(os.environ.get('CONTROL_DIR', '/control'))
    results = Path(os.environ['RESULTS_DIR'])
    ui_started = None
    heartbeat_last_seen = None
    heartbeat_grace = float(os.environ.get('WATCHDOG_HEARTBEAT_GRACE_SECONDS', '45'))
    cpu_verified = False
    previous_cpu = None
    inventory_missing_since = {}
    inventory_grace = float(os.environ.get('WATCHDOG_INVENTORY_GRACE_SECONDS', '60'))
    # KSM (kube-state-metrics) scrapes every 30s. Wait one scrape window so
    # this run's new pod is visible in kube_pod_container_info before the
    # inventory check; k6 still waits for /control/ready, so no load starts.
    # Configurable only for local contract tests; production default is 30s.
    startup_delay = float(os.environ.get('WATCHDOG_STARTUP_DELAY', '30'))
    if startup_delay > 0:
        time.sleep(startup_delay)
    try:
        flags = request(base, '/api/v1/status/flags')
        if str(flags.get('web.enable-remote-write-receiver')).lower() != 'true':
            raise Unsafe('Remote-write receiver not enabled')
        while not (control / 'done').exists():
            nodes = query(base, '{__name__=~"node_memory_MemAvailable_bytes|node_filesystem_avail_bytes|kube_node_status_condition|kube_node_info"}', 45)
            # Kubelet/cAdvisor is scraped every 30s with honor_timestamps, so a
            # container sample can legitimately be ~50s old. Keep 45s for the
            # node and DB queries, but bound the container query at 90s so one
            # delayed cAdvisor housekeeping timestamp is not a false stop.
            resources = query(base, '{__name__=~"container_memory_working_set_bytes|kube_pod_container_resource_limits|kube_pod_container_info|container_oom_events_total|container_cpu_usage_seconds_total",namespace=~"todo-app|loadtest|monitoring|ingress-nginx|kube-system",container!="",container!="POD"}', 90)
            database = query(base, '{__name__=~"mysql_up|mysql_global_status_threads_connected|mysql_global_variables_max_connections",db_system="todo-mysql-lab"}', 45)
            evaluate(nodes, resources, database, config,
                     inventory_missing_since, time.monotonic(), inventory_grace)
            cpu = [r for r in resources.get('container_cpu_usage_seconds_total', [])
                   if r[0].get('namespace') == 'todo-app' and r[0].get('pod') == 'mysql-0'
                   and r[0].get('container') == 'mysql']
            if len(cpu) != 1:
                raise Unsafe('Missing/ambiguous MySQL CPU')
            current_cpu = (cpu[0][2], cpu[0][1])
            if previous_cpu and current_cpu[0] - previous_cpu[0] >= 1:
                cores = (current_cpu[1] - previous_cpu[1]) / (current_cpu[0] - previous_cpu[0])
                if cores < 0 or cores > .8:
                    raise Unsafe('MySQL CPU reset or >80% one core between scrapes')
                cpu_verified = True
            if not previous_cpu or current_cpu[0] - previous_cpu[0] >= 1:
                previous_cpu = current_cpu
            if (control / 'started').exists():
                if ui_started is None:
                    ui_started = time.monotonic()
                ui = query(base, 'k6_lab_heartbeat{testid=' + json.dumps(os.environ['RUN_ID']) + '}', 30)
                heartbeat = ui.get('k6_lab_heartbeat', [])
                # setup() and each VU can legitimately expose more than one
                # series for the same testid. Any fresh series is sufficient;
                # require exactly one would false-stop a healthy run.
                visible = any(0 <= time.time() - row[1] <= 30 for row in heartbeat)
                if visible:
                    heartbeat_last_seen = time.monotonic()
                elif heartbeat_grace_expired(time.monotonic(), ui_started, heartbeat_last_seen, heartbeat_grace):
                    raise Unsafe('No fresh k6 UI heartbeat for this testid')
            atomic(control / 'heartbeat', str(int(time.time())))
            if cpu_verified:
                atomic(control / 'ready', 'safe snapshot')
            time.sleep(5)
    except Exception as error:
        # Do not include HTTP response bodies, URLs or credentials in stop evidence.
        reason = str(error) if isinstance(error, Unsafe) else type(error).__name__
        record = json.dumps({'event': 'safety_stop', 'reason': reason, 'at_epoch': time.time()})
        atomic(control / 'stop', record)
        if (control / 'initialized').exists() and results.is_dir():
            atomic(results / 'safety-stop.json', record)
        print(record, flush=True)
        return 97
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
