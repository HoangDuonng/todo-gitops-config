"""Local contract checks. Never loads kubeconfig or contacts the cluster."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import urlopen

import yaml

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parents[1]
NODES = [{'name': role + str(i), 'role': role, 'minAvailableMiB': floor}
         for i, (role, floor) in enumerate([('master', 2048), ('infra', 1024),
                                            ('worker', 768), ('worker', 768), ('worker', 768)])]


def render(chart, *arguments):
    return subprocess.run(['helm', 'template', 'test', str(chart), '-n',
                           'todo-app' if chart.name != 'loadtest' else 'loadtest', *arguments],
                          text=True, capture_output=True)


class ManifestContracts(unittest.TestCase):
    def test_default_is_disarmed_and_apps_are_manual(self):
        result = render(APP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([d['kind'] for d in yaml.safe_load_all(result.stdout) if d],
                         ['ConfigMap', 'ConfigMap', 'ConfigMap'])
        for name in ('loadtest', 'mysql-lab-monitoring'):
            app = yaml.safe_load((ROOT / 'argocd/applications' / f'{name}.yaml').read_text())
            self.assertNotIn('automated', app['spec']['syncPolicy'])

    def test_db_lab_is_disarmed_read_only_and_exclusive(self):
        default = render(APP)
        self.assertEqual(default.returncode, 0, default.stderr)
        docs = [d for d in yaml.safe_load_all(default.stdout) if d]
        self.assertNotIn('Job', [d['kind'] for d in docs])
        configmap = next(d for d in docs
                         if d['kind'] == 'ConfigMap' and d['metadata']['name'] == 'loadtest-db-lab')
        self.assertEqual(configmap['metadata']['namespace'], 'todo-app')
        for name in ('main.sql', 'small-user.sql'):
            self.assertIn(name, configmap['data'])
        self.assertIn('EXPLAIN ANALYZE', configmap['data']['main.sql'])
        self.assertIn('SHOW INDEX FROM `todo-task`.`tasks`', configmap['data']['main.sql'])
        self.assertIn('__LOADTEST_UID__', configmap['data']['main.sql'])
        self.assertIn('__SMALL_UID__', configmap['data']['small-user.sql'])
        # The SQL mounted into the Job must never contain a write/DDL statement.
        for name in ('main.sql', 'small-user.sql'):
            sql = '\n'.join(line.split('--', 1)[0] for line in configmap['data'][name].splitlines()).upper()
            for forbidden in ('INSERT ', 'UPDATE ', 'DELETE ', 'ALTER ', 'DROP ', 'CREATE ', 'GRANT '):
                self.assertNotIn(forbidden, sql)

        rendered = render(APP, '--set', 'dbLab.enabled=true,dbLab.jobName=db-lab-step04-01')
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        jobs = [d for d in yaml.safe_load_all(rendered.stdout) if d and d['kind'] == 'Job']
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job['metadata']['name'], 'db-lab-step04-01')
        self.assertEqual(job['metadata']['namespace'], 'todo-app')
        self.assertEqual(job['spec']['backoffLimit'], 0)
        self.assertEqual(job['spec']['template']['spec']['nodeSelector'], {'workload': 'infrastructure'})
        self.assertNotIn('argocd.argoproj.io/hook', job['metadata'].get('annotations', {}))
        pod = job['spec']['template']['spec']
        self.assertFalse(pod['automountServiceAccountToken'])
        self.assertEqual(pod['restartPolicy'], 'Never')
        container = pod['containers'][0]
        self.assertEqual(container['command'], ['sh', '-ec'])
        self.assertNotIn('env', container)
        volumes = {v['name']: v for v in pod['volumes']}
        self.assertEqual(volumes['credentials']['secret']['secretName'], 'loadtest-seed-db')
        self.assertEqual(volumes['ca']['secret']['secretName'], 'mysql-lab-tls')
        self.assertEqual(volumes['sql']['configMap']['name'], 'loadtest-db-lab')
        job_json = json.dumps(job)
        for forbidden in ('app-secrets', 'MYSQL_ROOT_PASSWORD', 'MYSQL_PWD', '-p"'):
            self.assertNotIn(forbidden, job_json)
        self.assertIn('--defaults-extra-file', job_json)
        self.assertIn('__LOADTEST_UID__', configmap['data']['main.sql'])
        for flags in ('dbLab.enabled=true,seed.enabled=true',
                      'dbLab.enabled=true,run.enabled=true,results.enabled=true,run.configRevision=review'):
            self.assertNotEqual(render(APP, '--set', flags,
                                       '--set-json', 'safety.nodes=' + json.dumps(NODES)).returncode, 0)
        values = yaml.safe_load((APP / 'values.yaml').read_text())
        self.assertFalse(values['dbLab']['enabled'])
        self.assertFalse(values['seed']['enabled'])
        # The db-lab pod speaks to MySQL as the same one-shot lab observer
        # identity as the seed Job; keep the mysql-lab-observers policy aligned.
        monitoring = render(ROOT / 'apps/mysql-lab-monitoring')
        self.assertEqual(monitoring.returncode, 0, monitoring.stderr)
        policy = next(d for d in yaml.safe_load_all(monitoring.stdout)
                      if d and d['kind'] == 'NetworkPolicy'
                      and d['metadata']['name'] == 'mysql-lab-observers')
        allowed = {selector['podSelector']['matchLabels'].get('app')
                   for rule in policy['spec']['ingress'] for selector in rule['from']}
        self.assertTrue({'mysql-lab-exporter', 'loadtest-seed', 'db-lab'} <= allowed)

    def test_seed_run_export_exclusion_and_required_provenance(self):
        for flags in (
            ['--set', 'seed.enabled=true,run.enabled=true,results.enabled=true,run.configRevision=review'],
            ['--set', 'run.enabled=true'],
            ['--set', 'run.enabled=true,results.enabled=true'],
            ['--set', 'results.exportEnabled=true'],
            ['--set', 'results.enabled=true,results.exportEnabled=true,run.enabled=true,run.configRevision=review'],
        ):
            with self.subTest(flags=flags):
                self.assertNotEqual(render(APP, *flags).returncode, 0)
        for flags in ('seed.enabled=true', 'run.enabled=true,results.enabled=true,run.configRevision=review,run.uiConfirmed=true'):
            result = render(APP, '--set', flags, '--set-json', 'safety.nodes=' + json.dumps(NODES))
            self.assertEqual(result.returncode, 0, result.stderr)
            jobs = [d for d in yaml.safe_load_all(result.stdout) if d and d['kind'] == 'Job']
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]['spec']['backoffLimit'], 0)
            self.assertNotIn('argocd.argoproj.io/hook', jobs[0]['metadata'].get('annotations', {}))
        flags = 'run.enabled=true,results.enabled=true,run.configRevision=review,run.uiConfirmed=true,run.profile=baseline'
        self.assertNotEqual(render(APP, '--set', flags, '--set-json', 'safety.nodes=' + json.dumps(NODES)).returncode, 0)
        approved = render(APP, '--set', flags + ',run.uiDataVerified=true', '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertEqual(approved.returncode, 0, approved.stderr)

    def test_startup_profile_has_no_k6_run_or_todo_credentials(self):
        common = ('run.enabled=true,results.enabled=true,run.configRevision=review,'
                  'run.profile=startup,run.jobName=k6-startup-01,run.runId=startup-01')
        rendered = render(APP, '--set', common + ',run.uiConfirmed=true',
                          '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        jobs = [d for d in yaml.safe_load_all(rendered.stdout) if d and d['kind'] == 'Job']
        self.assertEqual(len(jobs), 1)
        containers = {c['name']: c for c in jobs[0]['spec']['template']['spec']['containers']}
        self.assertEqual(set(containers), {'k6', 'watchdog'})
        env = {e['name']: e.get('value') for e in containers['k6']['env']}
        self.assertEqual(env['PROFILE'], 'startup')
        self.assertEqual(env['RESULTS_DIR'], '/results/startup-01')
        for name in ('BASE_URL', 'TEST_EMAIL', 'TEST_PASSWORD', 'K6_PROMETHEUS_RW_SERVER_URL'):
            self.assertNotIn(name, env)
        self.assertNotIn('valueFrom', json.dumps(containers['k6']['env']))
        self.assertNotIn('loadtest-credentials', rendered.stdout)
        # Explicit UI approval and the five-node inventory are still required;
        # no uiDataVerified flag is needed because no Todo data/heartbeat runs.
        missing_ui = render(APP, '--set', common, '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertNotEqual(missing_ui.returncode, 0)
        unknown = render(APP, '--set', common.replace('profile=startup', 'profile=unknown') + ',run.uiConfirmed=true',
                         '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertNotEqual(unknown.returncode, 0)

    def test_mixed_profile_renders_read_and_write_job(self):
        common = ('run.enabled=true,results.enabled=true,run.configRevision=review,'
                  'run.profile=mixed,run.jobName=k6-mixed-01,run.runId=mixed-01')
        rendered = render(APP, '--set', common + ',run.uiConfirmed=true',
                          '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        jobs = [d for d in yaml.safe_load_all(rendered.stdout) if d and d['kind'] == 'Job']
        self.assertEqual(len(jobs), 1)
        containers = {c['name']: c for c in jobs[0]['spec']['template']['spec']['containers']}
        env = {e['name']: e.get('value') for e in containers['k6']['env']}
        self.assertEqual(env['PROFILE'], 'mixed')
        self.assertEqual(env['RESULTS_DIR'], '/results/mixed-01')
        self.assertIn('BASE_URL', env)

    def test_fault_injection_endpoint_is_opt_in(self):
        chart = ROOT / 'apps/todo-app'
        common = ['-f', str(chart / 'values-mysql-lab.yaml')]

        def task_env(result):
            docs = [d for d in yaml.safe_load_all(result.stdout) if d]
            task = next(d for d in docs if d['kind'] == 'Deployment' and d['metadata']['name'] == 'task-service')
            return {e['name']: e.get('value') for e in task['spec']['template']['spec']['containers'][0]['env']}

        base = render(chart, *common)
        self.assertEqual(base.returncode, 0, base.stderr)
        self.assertNotIn('FAULT_INJECTION_ENABLED', task_env(base))
        drill = render(chart, *common, '-f', str(chart / 'values-step06-fault.yaml'))
        self.assertEqual(drill.returncode, 0, drill.stderr)
        self.assertEqual(task_env(drill)['FAULT_INJECTION_ENABLED'], 'true')

    def test_failure_profile_renders_constant_rate_job(self):
        common = ('run.enabled=true,results.enabled=true,run.configRevision=review,'
                  'run.profile=failure,run.jobName=k6-failure-01,run.runId=failure-01')
        rendered = render(APP, '--set', common + ',run.uiConfirmed=true',
                          '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        jobs = [d for d in yaml.safe_load_all(rendered.stdout) if d and d['kind'] == 'Job']
        self.assertEqual(len(jobs), 1)
        containers = {c['name']: c for c in jobs[0]['spec']['template']['spec']['containers']}
        env = {e['name']: e.get('value') for e in containers['k6']['env']}
        self.assertEqual(env['PROFILE'], 'failure')
        self.assertEqual(env['RESULTS_DIR'], '/results/failure-01')
        self.assertIn('BASE_URL', env)
        missing_ui = render(APP, '--set', common, '--set-json', 'safety.nodes=' + json.dumps(NODES))
        self.assertNotEqual(missing_ui.returncode, 0)

    def test_pool_opt_in_preserves_replica_contract_and_rejects_trace(self):
        chart = ROOT / 'apps/todo-app'
        common = ['-f', str(chart / 'values-mysql-lab.yaml')]
        base = render(chart, *common)
        self.assertEqual(base.returncode, 0, base.stderr)
        candidate = render(chart, *common, '-f', str(chart / 'values-step03.yaml'))
        self.assertEqual(candidate.returncode, 0, candidate.stderr)
        for result, enabled in ((base, False), (candidate, True)):
            docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
            deployments = {doc['metadata']['name']: doc for doc in docs if doc['kind'] == 'Deployment'}
            for name in ('auth-service', 'user-service'):
                self.assertEqual(deployments[name]['spec']['replicas'], 3)
            # HPA owns task-service replicas; the Deployment must omit the field
            # so Helm/Argo reconciliation cannot fight the autoscaler.
            self.assertNotIn('replicas', deployments['task-service']['spec'])
            hpa = next(doc for doc in docs if doc['kind'] == 'HorizontalPodAutoscaler')
            self.assertEqual((hpa['metadata']['name'], hpa['spec']['minReplicas'], hpa['spec']['maxReplicas']),
                             ('task-service', 3, 6))
            metric = hpa['spec']['metrics'][0]['resource']
            self.assertEqual((metric['name'], metric['target']['type'], metric['target']['averageUtilization']),
                             ('cpu', 'Utilization', 60))
            for name in ('auth-service', 'user-service', 'task-service'):
                env = {v['name']: v.get('value') for v in deployments[name]['spec']['template']['spec']['containers'][0]['env']}
                self.assertEqual('DB_MAX_CONN' in env, enabled)
                if enabled:
                    self.assertEqual((env['LOG_LEVEL'], env['DB_MAX_CONN'], env['DB_MAX_IDE_CONN']), ('info', '6', '3'))
        static = render(chart, *common, '--set', 'taskService.autoscaling.enabled=false')
        self.assertEqual(static.returncode, 0, static.stderr)
        static_docs = [doc for doc in yaml.safe_load_all(static.stdout) if doc]
        self.assertNotIn('HorizontalPodAutoscaler', [doc['kind'] for doc in static_docs])
        static_task = next(doc for doc in static_docs
                           if doc['kind'] == 'Deployment' and doc['metadata']['name'] == 'task-service')
        self.assertEqual(static_task['spec']['replicas'], 3)
        self.assertNotEqual(render(chart, '--set', 'databasePool.enabled=true,databasePool.logLevel=trace').returncode, 0)


class PlateauReport(unittest.TestCase):
    def test_boundary_samples_drops_partial_and_exit_code(self):
        spec = importlib.util.spec_from_file_location('report', APP / 'summarize-run.py')
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            metadata = {'run_id': 'fixture', 'revision': 'fixture-only', 'profile': 'baseline', 'phases': [
                {'name': '50', 'to': 50, 'seconds': 2}, {'name': '100', 'to': 100, 'seconds': 2},
                {'name': '200', 'to': 200, 'seconds': 2}]}
            (path / 'summary.json').write_text(json.dumps(metadata))
            (path / 'exit-code.txt').write_text('99')
            records = []

            def point(metric, time, value, **tags):
                records.append({'type': 'Point', 'metric': metric, 'data': {
                    'time': datetime.fromtimestamp(1700000000 + time, timezone.utc).isoformat(),
                    'value': value, 'tags': tags}})

            point('scenario_start_ms', 0, 1700000000000)
            for duration in (10, 30, 90):
                point('list_latency', 2.01, duration, phase='50')  # Dispatch cohort, despite finishing after boundary.
                point('list_failed', 2.01, 0, phase='50')
            point('list_started', 1, 3, phase='50')
            point('list_completed', 1, 1, phase='50')
            point('list_completed', 2, 2, phase='50')  # Exact boundary belongs to second throughput window.
            point('dropped_iterations', 2, 7, scenario='list_tasks')
            point('list_latency', 3, 1000, phase='100')
            point('list_failed', 3, 1, phase='100')
            point('list_completed', 4.1, 1, phase='100')
            (path / 'samples.json').write_text('\n'.join(json.dumps(r) for r in records))
            result = report.summarize(path)
            first, second, partial = result['plateaus']
            self.assertEqual(result['k6_exit_code'], 99)
            self.assertEqual(first['achieved_rps'], .5)
            self.assertEqual(first['p95_ms_dispatch_cohort'], 84)
            self.assertEqual(first['p99_ms_dispatch_cohort'], 88.8)
            self.assertEqual(second['dropped_iterations'], 7)
            self.assertEqual(second['slo'], 'FAIL-SLO')
            self.assertEqual(partial['slo'], 'NOT_ASSESSED')
            self.assertIsNone(partial['achieved_rps'])
            self.assertIn('UNASSESSED', result['quality'])
            (path / 'supervisor-stop.json').write_text('{"reason":"guard lost"}')
            (path / 'exit-code.txt').write_text('0')  # Even clean k6 exit cannot erase a safety stop.
            self.assertIn('INVALID', report.summarize(path)['quality'])


class SafetyContract(unittest.TestCase):
    @unittest.skipUnless(Path('C:/Program Files/Git/bin/bash.exe').exists() or shutil.which('sh'), 'Requires POSIX shell')
    def test_supervisor_no_start_guard_loss_and_original_exit(self):
        shell = 'C:/Program Files/Git/bin/bash.exe' if os.name == 'nt' else shutil.which('sh')
        for mode in ('blocked', 'guard-lost', 'stop-during', 'exit99'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                control = root / 'control'
                control.mkdir()
                binary = root / 'bin'
                binary.mkdir()
                fake = binary / 'k6'
                fake.write_text('#!/bin/sh\ntouch "$CONTROL_DIR/fake-started"\n'
                                + ('echo 0 > "$CONTROL_DIR/heartbeat"\n' if mode == 'guard-lost' else '')
                                + ('echo \'{"reason":"low RAM"}\' > "$CONTROL_DIR/stop"\n' if mode == 'stop-during' else '')
                                + ('exit 99\n' if mode == 'exit99' else 'exec sleep 60\n'))
                fake.chmod(0o755)
                if mode == 'blocked':
                    (control / 'stop').write_text('{"reason":"low RAM"}')
                else:
                    (control / 'ready').touch()
                    (control / 'heartbeat').write_text(str(int(time.time())))
                env = dict(os.environ, CONTROL_DIR=control.as_posix(), RESULTS_DIR=(root / 'results').as_posix())
                result = subprocess.run([shell, '-c', 'export PATH="$(cd "$1" && pwd):$PATH"; exec sh "$2"', '--',
                                         binary.as_posix(), (APP / 'scripts/run.sh').as_posix()],
                                        env=env, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 99 if mode == 'exit99' else 97, result.stdout + result.stderr)
                self.assertEqual((control / 'fake-started').exists(), mode != 'blocked')
                self.assertTrue((control / 'done').exists())
                if mode == 'exit99':
                    self.assertEqual((root / 'results/exit-code.txt').read_text().strip(), '99')
                else:
                    self.assertTrue((root / 'results/supervisor-stop.json').exists())

    @unittest.skipUnless(Path('C:/Program Files/Git/bin/bash.exe').exists() or shutil.which('sh'), 'Requires POSIX shell')
    def test_startup_check_profile_never_launches_k6(self):
        shell = 'C:/Program Files/Git/bin/bash.exe' if os.name == 'nt' else shutil.which('sh')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = root / 'control'
            control.mkdir()
            binary = root / 'bin'
            binary.mkdir()
            fake = binary / 'k6'
            fake.write_text('#!/bin/sh\ntouch "$CONTROL_DIR/fake-started"\nexit 99\n')
            fake.chmod(0o755)
            (control / 'ready').touch()
            env = dict(os.environ, CONTROL_DIR=control.as_posix(),
                       RESULTS_DIR=(root / 'results').as_posix(), PROFILE='startup')
            result = subprocess.run([shell, '-c', 'export PATH="$(cd "$1" && pwd):$PATH"; exec sh "$2"', '--',
                                     binary.as_posix(), (APP / 'scripts/run.sh').as_posix()],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse((control / 'fake-started').exists())
            self.assertFalse((control / 'started').exists())
            self.assertTrue((control / 'done').exists())
            self.assertIn('"event":"startup_verified"', result.stderr)
            for name in ('exit-code.txt', 'samples.json', 'summary.json',
                         'supervisor-stop.json', 'safety-stop.json'):
                self.assertFalse((root / 'results' / name).exists(), name)

    @unittest.skipUnless(shutil.which('sh'), 'Requires POSIX shell')
    def test_supervisor_waits_for_delayed_safe_gate_but_stays_fail_closed(self):
        # Advance only the supervisor's startup sleeps, without API traffic.
        # A real startup includes a 30s KSM delay and two distinct CPU scrapes;
        # the safe gate can legitimately arrive after the old 60s cutoff.
        for mode in ('delayed-ready', 'never-ready', 'stop-while-waiting'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                control = root / 'control'
                control.mkdir()
                binary = root / 'bin'
                binary.mkdir()
                fake = binary / 'k6'
                fake.write_text('#!/bin/sh\ntouch "$CONTROL_DIR/fake-started"\nexit 99\n')
                fake.chmod(0o755)
                sleep = binary / 'sleep'
                sleep.write_text('''#!/bin/sh
if [ -f "$CONTROL_DIR/started" ]; then exec /bin/sleep "$@"; fi
ticks=$(cat "$CONTROL_DIR/ticks" 2>/dev/null || echo 0)
ticks=$((ticks + 1))
printf '%s' "$ticks" > "$CONTROL_DIR/ticks"
if [ "$ticks" -eq 70 ]; then
  if [ "$FIXTURE_MODE" = delayed-ready ]; then
    date +%s > "$CONTROL_DIR/heartbeat"
    touch "$CONTROL_DIR/ready"
  elif [ "$FIXTURE_MODE" = stop-while-waiting ]; then
    printf '%s' '{"reason":"low RAM"}' > "$CONTROL_DIR/stop"
  fi
fi
''')
                sleep.chmod(0o755)
                env = dict(os.environ, PATH=str(binary) + os.pathsep + os.environ['PATH'],
                           CONTROL_DIR=str(control), RESULTS_DIR=str(root / 'results'), FIXTURE_MODE=mode)
                result = subprocess.run(['sh', str(APP / 'scripts/run.sh')], env=env,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 99 if mode == 'delayed-ready' else 97,
                                 result.stdout + result.stderr)
                self.assertEqual((control / 'fake-started').exists(), mode == 'delayed-ready')
                self.assertTrue((control / 'done').exists())
                if mode == 'stop-while-waiting':
                    self.assertEqual(json.loads((root / 'results/safety-stop.json').read_text())['reason'], 'low RAM')
                elif mode == 'never-ready':
                    self.assertIn('startup gate timeout',
                                  json.loads((root / 'results/supervisor-stop.json').read_text())['reason'])

    def test_heartbeat_grace_tracks_last_seen_not_run_start(self):
        spec = importlib.util.spec_from_file_location('watchdog', APP / 'scripts/watchdog.py')
        watchdog = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(watchdog)
        expired = watchdog.heartbeat_grace_expired
        # Never seen: grace runs from the first started-check (startup case).
        self.assertFalse(expired(144, 100, None, 45))
        self.assertTrue(expired(146, 100, None, 45))
        self.assertFalse(expired(10**9, None, None, 45))
        # Seen mid-run: disappearance right after the last fresh heartbeat
        # is the end-of-run stale-marker case, not a lost guard.
        self.assertFalse(expired(210, 100, 200, 45))
        self.assertFalse(expired(245, 100, 200, 45))
        self.assertTrue(expired(246, 100, 200, 45))

    def test_inventory_grace_is_bounded_and_clears(self):
        spec = importlib.util.spec_from_file_location('watchdog', APP / 'scripts/watchdog.py')
        watchdog = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(watchdog)
        check = watchdog.inventory_grace_exceeded
        key = ('todo-app', 'new-pod', 'task-service')
        state = {}
        self.assertIsNone(check(state, {key}, 100, 60))
        self.assertIsNone(check(state, {key}, 159, 60))
        self.assertEqual(check(state, {key}, 161, 60), key)
        self.assertIsNone(check(state, set(), 162, 60))
        self.assertEqual(state, {})

    def test_gate_stop_and_stale_data_over_http(self):
        # Test the watchdog process's external contract, not its helper calls.
        state = {'fault': None, 'ready': False}

        def point(metric, value, **labels):
            timestamp = time.time() - (46 if state['fault'] == 'stale' else 1)
            if state['fault'] in ('stale-resources-ok', 'stale-resources-old') and (
                    metric.startswith('container_') or metric.startswith('kube_pod_container')):
                # cAdvisor samples carry housekeeping timestamps: 60s is normal
                # lag, 91s must still stop. Node/DB series stay fresh.
                timestamp = time.time() - (60 if state['fault'] == 'stale-resources-ok' else 91)
            if state.get('transit_expiry'):
                timestamp = time.time() - 44.9
            if state['fault'] == 'stale':
                labels['untrusted_label'] = 'credential-canary'
            if metric == 'container_cpu_usage_seconds_total' and state['fault'] in ('cpu-scrapes', 'cpu-high', 'cpu-reset'):
                # Two polls see exactly the same scrape. Only the third poll
                # supplies a new scrape, ten seconds later, not five.
                newer = state['cpu_polls'] >= 3
                timestamp = state['cpu_start'] + (10 if newer else 0)
                value = 100 + (9 if state['fault'] == 'cpu-high' else -1 if state['fault'] == 'cpu-reset' else 3.4) if newer else 100
            return [{'metric': dict(labels, __name__=metric), 'values': [[timestamp, str(value)]]}]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                rows = []
                if 'status/flags' in self.path:
                    data = {'web.enable-remote-write-receiver': 'true'}
                elif 'node_memory' in self.path:
                    state['node_queries'] += 1
                    state['transit_expiry'] = state['fault'] == 'transit-expiry-persistent' or (
                        state['fault'] == 'transit-expiry' and state['node_queries'] == 1)
                    for node in NODES:
                        free = node['minAvailableMiB'] * 2**20
                        if node['role'] == 'worker' and state['fault'] == 'low-ram':
                            free -= 1  # One byte below boundary, all other nodes healthy.
                        rows += point('kube_node_info', 1, node=node['name'])
                        rows += point('node_memory_MemAvailable_bytes', free, instance=node['name'])
                        rows += point('node_filesystem_avail_bytes', 11 * 2**30, instance=node['name'], mountpoint='/', fstype='ext4')
                        for condition in ('Ready', 'MemoryPressure', 'DiskPressure', 'PIDPressure'):
                            rows += point('kube_node_status_condition', int(condition == 'Ready'), node=node['name'], condition=condition, status='true')
                    data = {'resultType': 'matrix', 'result': rows}
                    if state['transit_expiry']:
                        time.sleep(.2)  # Fresh at evaluation, expired on arrival.
                    state['transit_expiry'] = False
                elif 'container_memory' in self.path:
                    state['cpu_polls'] += 1
                    labels = {'namespace': 'todo-app', 'pod': 'mysql-0', 'container': 'mysql'}
                    for metric, value in [('container_memory_working_set_bytes', 85 if state['fault'] == 'limit' else 84),
                                          ('kube_pod_container_info', 1),
                                          ('container_oom_events_total', int(state['fault'] == 'oom')),
                                          ('container_cpu_usage_seconds_total', 1)]:
                        rows += point(metric, value, **labels)
                    rows += point('kube_pod_container_resource_limits', 100, resource='memory', unit='byte', **labels)
                    rows += point('kube_pod_container_resource_limits', 1, resource='cpu', unit='core', **labels)
                    data = {'resultType': 'matrix', 'result': rows}
                elif 'mysql_up' in self.path:
                    for metric, value in [('mysql_up', 1), ('mysql_global_status_threads_connected', 81 if state['fault'] == 'connections' else 80),
                                          ('mysql_global_variables_max_connections', 100)]:
                        rows += point(metric, value, db_system='todo-mysql-lab')
                    data = {'resultType': 'matrix', 'result': [] if state['fault'] == 'missing' else rows}
                elif state.get('heartbeat'):
                    state['heartbeat_queries'] = state.get('heartbeat_queries', 0) + 1
                    if state.get('heartbeat_gone'):
                        # k6 exit stale marker: series vanishes at end of run.
                        data = {'resultType': 'matrix', 'result': []}
                    else:
                        # Two legitimate series for one testid: setup-style (no
                        # scenario) plus VU-style. The guard must accept either.
                        rows += point('k6_lab_heartbeat', time.time(), testid='fixture')
                        rows += point('k6_lab_heartbeat', time.time(), testid='fixture', scenario='list_tasks')
                        data = {'resultType': 'matrix', 'result': rows}
                else:
                    data = {'resultType': 'matrix', 'result': []}  # UI heartbeat absent.
                self.wfile.write(json.dumps({'status': 'success', 'data': data}).encode())

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            for fault in ('low-ram', 'limit', 'oom', 'connections', 'missing', 'stale', 'stale-resources-ok', 'stale-resources-old', 'transit-expiry', 'transit-expiry-persistent', 'cpu-high', 'cpu-reset', 'cpu-scrapes', 'heartbeat-end', None):
                with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / 'initialized').touch()
                    state['fault'] = fault
                    state['node_queries'] = 0
                    state['transit_expiry'] = False
                    state['cpu_start'] = time.time() - 20
                    state['cpu_polls'] = 0
                    state['heartbeat'] = fault in (None, 'heartbeat-end')
                    state['heartbeat_gone'] = False
                    state['heartbeat_queries'] = 0
                    if fault in (None, 'heartbeat-end'):
                        (root / 'started').touch()
                    env = dict(os.environ, PROMETHEUS_URL=f'http://127.0.0.1:{server.server_port}',
                               CONTROL_DIR=directory, RESULTS_DIR=directory, RUN_ID='fixture',
                               WATCHDOG_STARTUP_DELAY='0',
                               SAFETY_CONFIG=json.dumps({'nodes': NODES}))
                    process = subprocess.Popen([os.sys.executable, '-B', str(APP / 'scripts/watchdog.py')],
                                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    try:
                        deadline = time.monotonic() + 18
                        wait_for = 'stop' if fault not in (None, 'heartbeat-end', 'cpu-scrapes', 'transit-expiry', 'stale-resources-ok') else 'ready'
                        while not (root / wait_for).exists() and time.monotonic() < deadline:
                            if fault in ('cpu-scrapes', 'cpu-high', 'cpu-reset') and state['cpu_polls'] < 3:
                                self.assertFalse((root / 'ready').exists(), 'Repeated scrape must not unlock traffic')
                            time.sleep(.05)
                        if fault in ('cpu-scrapes', 'transit-expiry', 'stale-resources-ok'):
                            self.assertTrue((root / 'ready').exists(), 'Safe snapshot expected without stop')
                            self.assertFalse((root / 'stop').exists())
                            (root / 'done').touch()
                            stdout, stderr = process.communicate(timeout=10)
                            self.assertEqual(process.returncode, 0, stdout + stderr)
                        elif fault == 'heartbeat-end':
                            # Heartbeat seen during the run, then the series
                            # disappears (k6-exit stale marker) just before
                            # the supervisor signals done: must not stop.
                            self.assertTrue((root / 'ready').exists())
                            baseline = state.get('heartbeat_queries', 0)
                            state['heartbeat_gone'] = True
                            deadline = time.monotonic() + 15
                            while state.get('heartbeat_queries', 0) <= baseline and time.monotonic() < deadline:
                                time.sleep(.05)
                            self.assertGreater(state.get('heartbeat_queries', 0), baseline)
                            time.sleep(2)
                            self.assertIsNone(process.poll())
                            self.assertFalse((root / 'stop').exists())
                            (root / 'done').touch()
                            stdout, stderr = process.communicate(timeout=15)
                            self.assertEqual(process.returncode, 0, stdout + stderr)
                        elif fault:
                            stdout, stderr = process.communicate(timeout=5)
                            self.assertEqual(process.returncode, 97, stdout + stderr)
                            self.assertFalse((root / 'ready').exists())
                            self.assertEqual(json.loads((root / 'safety-stop.json').read_text())['event'], 'safety_stop')
                            if fault in ('stale', 'transit-expiry-persistent'):
                                record = (root / 'safety-stop.json').read_text()
                                reason = json.loads(record)['reason']
                                diagnostic = json.loads(reason.split(': ', 1)[1])
                                self.assertEqual(diagnostic['metric'], 'kube_node_info')
                                self.assertEqual(diagnostic['labels'], {'node': NODES[0]['name']})
                                self.assertEqual(diagnostic['max_age_seconds'], 45)
                                self.assertGreater(diagnostic['age_seconds'], 45)
                                self.assertLessEqual(diagnostic['query_started'], diagnostic['received'])
                                self.assertLessEqual(diagnostic['received'], diagnostic['checked'])
                                self.assertLess(diagnostic['sample_timestamp'], diagnostic['query_started'])
                                self.assertNotIn('credential-canary', record + stdout + stderr)
                            elif fault == 'stale-resources-old':
                                record = (root / 'safety-stop.json').read_text()
                                reason = json.loads(record)['reason']
                                diagnostic = json.loads(reason.split(': ', 1)[1])
                                self.assertTrue(diagnostic['metric'].startswith(
                                    ('container_', 'kube_pod_container')), diagnostic['metric'])
                                self.assertEqual(diagnostic['max_age_seconds'], 90)
                                self.assertGreater(diagnostic['age_seconds'], 90)
                        else:
                            self.assertTrue((root / 'ready').exists())
                            # A safe initial snapshot must NOT mask a later memory drop.
                            state['fault'] = 'low-ram'
                            stdout, stderr = process.communicate(timeout=10)
                            self.assertEqual(process.returncode, 97, stdout + stderr)
                            self.assertIn('low RAM', json.loads((root / 'stop').read_text())['reason'])
                    finally:
                        if process.poll() is None:
                            process.kill()
                            process.communicate()
            server.shutdown()


@unittest.skipUnless(os.environ.get('K6_BIN'), 'Set K6_BIN to a verified local k6 v0.54.0 binary')
class K6Contract(unittest.TestCase):
    def run_fixture(self, mode, remote_write=False):
        state = {'lists': 0, 'paths': []}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                state['paths'].append(self.path)
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(401 if mode == 'login-fail' else 200)
                self.end_headers()
                self.wfile.write(json.dumps({'data': {'access_token': {
                    'token': '' if mode == 'missing-token' else 'fixture-token-not-real',
                    'expire_in': 1 if mode == 'short-token' else 3600}}}).encode())

            def do_GET(self):
                state['paths'].append(self.path)
                state['lists'] += 1
                self.send_response(200)
                self.end_headers()
                if mode == 'bad-json':
                    self.wfile.write(b'not-json')
                else:
                    # Fail only after setup for the threshold-exit regression.
                    data = [] if mode == 'invalid-during-run' and state['lists'] > 1 else [{}] * 20
                    self.wfile.write(json.dumps({'data': data, 'paging': {
                        'total': 44999 if mode == 'small-dataset' else 45000}}).encode())

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as directory:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            env = dict(os.environ, BASE_URL=f'http://127.0.0.1:{server.server_port}',
                       TEST_EMAIL='fixture@example.invalid', TEST_PASSWORD='fixture-not-a-secret',
                       PROFILE='smoke', RUN_ID='local-fixture', CONFIG_REVISION='local-fixture', RESULTS_DIR=directory)
            outputs = []
            if remote_write:
                base = os.environ['PROMETHEUS_TEST_URL']
                self.assertEqual(urlparse(base).hostname, '127.0.0.1', 'Local validation only')
                env.update(K6_PROMETHEUS_RW_SERVER_URL=base + '/api/v1/write', K6_PROMETHEUS_RW_PUSH_INTERVAL='1s',
                           K6_PROMETHEUS_RW_TREND_STATS='p(95),p(99),avg,min,max', K6_PROMETHEUS_RW_STALE_MARKERS='true')
                outputs = ['--out', 'experimental-prometheus-rw']
            result = subprocess.run([env['K6_BIN'], 'run', *outputs, '--out', f'json={directory}/samples.json',
                                     str(APP / 'scripts/loadtest.js')], env=env, text=True, capture_output=True, timeout=30)
            server.shutdown()
            if mode == 'ok':
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertGreater(state['lists'], 1)
                summary_text = (Path(directory) / 'summary.json').read_text()
                summary = json.loads(summary_text)
                self.assertEqual(summary['profile'], 'smoke')
                self.assertNotIn('setup_data', summary['k6'])
                self.assertNotIn('fixture-token-not-real', summary_text)
                samples = (Path(directory) / 'samples.json').read_text()
                self.assertIn('scenario_start_ms', samples)
                self.assertNotIn('fixture-token-not-real', samples)
                self.assertNotIn('fixture-not-a-secret', samples)
            elif mode == 'invalid-during-run':
                self.assertEqual(result.returncode, 99, result.stdout + result.stderr)
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertLessEqual(state['lists'], 1)
            self.assertNotIn('fixture-token-not-real', result.stdout + result.stderr)
            self.assertTrue(all(p.startswith(('/auth/v1/authenticate', '/tasks/v1/tasks?')) for p in state['paths']))

    def test_public_contract_and_failure_semantics(self):
        for mode in ('ok', 'login-fail', 'missing-token', 'short-token', 'small-dataset', 'bad-json', 'invalid-during-run'):
            with self.subTest(mode=mode):
                self.run_fixture(mode)

    @unittest.skipUnless(os.environ.get('PROMETHEUS_TEST_URL'), 'Requires disposable localhost Prometheus receiver')
    def test_remote_write_ui_contract(self):
        self.run_fixture('ok', remote_write=True)
        for metric in ('k6_http_reqs_total', 'k6_http_req_duration_p95', 'k6_http_req_duration_p99', 'k6_lab_heartbeat'):
            query = metric + '{testid="local-fixture"}[1m]'
            with urlopen(os.environ['PROMETHEUS_TEST_URL'] + '/api/v1/query?' + urlencode({'query': query}), timeout=2) as response:
                data = json.load(response)
            self.assertEqual(data['status'], 'success')
            self.assertTrue(data['data']['result'], metric + ' absent: UI would have no data')


if __name__ == '__main__':
    unittest.main()
