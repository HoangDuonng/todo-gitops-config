"""Read exported k6 files only; no cluster/network access, no invented VALID gate."""
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path


def percentile(values, quantile):
    if not values:
        return None
    values = sorted(values)
    rank = (len(values) - 1) * quantile
    low = math.floor(rank)
    return values[low] + (values[math.ceil(rank)] - values[low]) * (rank - low)


def summarize(directory):
    directory = Path(directory)
    safety = {name: json.loads((directory / name).read_text(encoding='utf-8'))
              for name in ('safety-stop.json', 'supervisor-stop.json') if (directory / name).exists()}
    metadata = json.loads((directory / 'summary.json').read_text(encoding='utf-8'))
    exit_code = int((directory / 'exit-code.txt').read_text(encoding='utf-8').strip())
    points = []
    anchors = set()
    last_time = 0
    with (directory / 'samples.json').open(encoding='utf-8') as source:
        for line in source:
            record = json.loads(line)  # Truncated/corrupt output must fail, not be skipped.
            if record.get('type') == 'Point':
                data = record['data']
                timestamp = datetime.fromisoformat(data['time'].replace('Z', '+00:00')).timestamp()
                last_time = max(last_time, timestamp)
                if record['metric'] == 'scenario_start_ms':
                    anchors.add(data['value'])
                elif record['metric'] in ('list_latency', 'list_failed', 'list_started', 'list_completed',
                                           'write_latency', 'write_failed', 'write_completed', 'dropped_iterations'):
                    points.append((record['metric'], timestamp, data['value'], data.get('tags', {})))
    if len(anchors) != 1:
        raise ValueError('Missing/inconsistent scenario start; cannot align plateaus')
    anchor = anchors.pop() / 1000
    rows = []
    offset = 0
    for phase in metadata['phases']:
        start, end = anchor + offset, anchor + offset + phase['seconds']
        offset += phase['seconds']
        if phase['name'] in ('warmup', 'cooldown') or phase['name'].startswith('ramp'):
            continue
        latency = []
        write_latency = []
        failures, write_failures, started, completed, dropped = 0, 0, 0, 0, 0
        for metric, timestamp, value, tags in points:
            # Distribution/cohort: iteration dispatched in this plateau.
            if tags.get('phase') == phase['name']:
                if metric == 'list_latency':
                    latency.append(value)
                elif metric == 'list_failed':
                    failures += value
                elif metric == 'list_started':
                    started += value
                elif metric == 'write_latency':
                    write_latency.append(value)
                elif metric == 'write_failed':
                    write_failures += value
            # Actual throughput/drop counts: event occurred in this time window.
            if start <= timestamp < end:
                if metric in ('list_completed', 'write_completed'):
                    completed += value
                elif metric == 'dropped_iterations' and tags.get('scenario') == 'list_tasks':
                    dropped += value
        covered = max(0, min(end, last_time) - start)
        full_window = last_time >= end
        error_rate = failures / len(latency) if latency else None
        write_error_rate = write_failures / len(write_latency) if write_latency else None
        p95 = percentile(latency, .95)
        write_p95 = percentile(write_latency, .95)
        rows.append({
            'phase': phase['name'],
            'start_utc': datetime.fromtimestamp(start, timezone.utc).isoformat(),
            'end_utc': datetime.fromtimestamp(end, timezone.utc).isoformat(),
            'window_complete': full_window, 'covered_seconds': covered,
            'offered_iterations_per_second': phase['to'],
            'scheduled_iterations_full_window': phase['to'] * phase['seconds'],
            'started_iterations': started, 'completed_requests_in_window': completed,
            'achieved_rps': completed / phase['seconds'] if full_window else None,
            'partial_achieved_rps': completed / covered if covered and not full_window else None,
            'dropped_iterations': dropped, 'response_samples': len(latency),
            'p95_ms_dispatch_cohort': p95,
            'p99_ms_dispatch_cohort': percentile(latency, .99),
            'contract_error_rate_dispatch_cohort': error_rate,
            'write_response_samples': len(write_latency),
            'write_p95_ms_dispatch_cohort': write_p95,
            'write_error_rate_dispatch_cohort': write_error_rate,
            'slo': ('NOT_ASSESSED' if not full_window or not latency else
                    'PASS' if p95 < 300 and error_rate < .01 else 'FAIL-SLO'),
            'write_slo': ('NOT_ASSESSED' if not full_window or not write_latency else
                          'PASS' if write_p95 < 1000 and write_error_rate < .01 else 'FAIL-SLO'),
        })
    return {
        'run_id': metadata['run_id'], 'config_revision': metadata['revision'],
        'profile': metadata['profile'], 'k6_exit_code': exit_code,
        'safety_stop': safety,
        'quality': ('INVALID: safety-stopped run; partial evidence only' if safety else
                    'UNASSESSED: requires cluster telemetry, safety, dataset and replica evidence'),
        'percentile_method': 'linear interpolation of per-request samples tagged at dispatch; not run-wide percentile',
        'plateaus': rows,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', help='Exported run directory with samples.json, summary.json, exit-code.txt')
    args = parser.parse_args()
    print(json.dumps(summarize(args.directory), indent=2))
