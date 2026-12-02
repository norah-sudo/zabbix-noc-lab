#!/usr/bin/env python3
"""Verify the published evidence offline; no Docker, API or fault injection."""

from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys

from configure_zabbix_ssh import parse_interface, parse_ospf, EXPECTED_NEIGHBOR

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return json.loads((ROOT / 'evidence' / name).read_text(encoding='utf-8'))


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def epoch(value):
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())


def verify():
    manifest = read('public-manifest.json')
    for record in manifest['files']:
        relative = Path(record['path'])
        require(not relative.is_absolute() and '..' not in relative.parts, 'Unexpected manifest path')
        path = ROOT / relative
        require(path.is_file() and not path.is_symlink(), f'Missing regular file: {relative}')
        require(hashlib.sha256(path.read_bytes()).hexdigest() == record['sha256'], f'Hash mismatch: {relative}')
    metadata, observations, events = read('source-metadata.json'), read('observations.json'), read('problem-events.json')
    cases, measurements = read('drill-records.json'), read('measurements.json')
    require(metadata['history_rows'] == len(observations) == 1635, 'Observation count mismatch')
    require(Counter(row['value_type'] for row in observations) == {0: 288, 3: 768, 4: 579}, 'Observation type count mismatch')
    require(len(events) == len({row['eventid'] for row in events}) == 9, 'Problem event count mismatch')
    require(len({row['recovery_eventid'] for row in events}) == 9, 'Recovery count mismatch')
    require(len(cases) == 4 and len(measurements) == 7, 'Drill/measurement count mismatch')
    require(all(row['recovery_clock'] >= row['clock'] for row in events), 'Recovery precedes problem')

    index = {}
    for row in observations:
        identity = (row['host'], row['key'], row['clock'], row['ns'])
        require(identity not in index, 'Duplicate observation identity')
        index[identity] = row
    raw_keys = {'ssh.run[noc_eth1]': 'lab.if.eth1.up', 'ssh.run[noc_ospf]': 'lab.ospf.eth1.full'}
    paired = 0
    for row in observations:
        if row['key'] not in raw_keys:
            continue
        parsed = parse_interface(row['value']) if row['key'] == 'ssh.run[noc_eth1]' else parse_ospf(row['value'], EXPECTED_NEIGHBOR[row['host']])
        peer = index.get((row['host'], raw_keys[row['key']], row['clock'], row['ns']))
        require(peer is not None and str(parsed) == peer['value'], 'Raw/dependent-state mismatch')
        paired += 1
    require(paired == 579, 'Raw/dependent pairing count mismatch')

    cases_by_name = {row['directory']: row for row in cases}
    events_by_id = {row['eventid']: row for row in events}
    for case in cases:
        files = {row['name']: row['text'] for row in case['files']}
        require(files['fault_exit_code.txt'].strip() == files['restore_exit_code.txt'].strip() == '0', 'A recorded command failed')
        for action in ('fault', 'restore'):
            for position in ('before', 'after'):
                require(epoch(files[f'{action}_{position}_utc.txt'].strip()) == case[f'{action}_{position}_epoch'], 'Command timestamp mismatch')
        require(case['fault_before_epoch'] <= case['fault_after_epoch'] < case['restore_before_epoch'] <= case['restore_after_epoch'], 'Unexpected command ordering')

    for row in measurements:
        event, case = events_by_id[row['eventid']], cases_by_name[row['case_directory']]
        require(row['host'] == event['host'], 'Measurement host mismatch')
        require(row['command_to_problem_s_low'] == event['clock'] - case['fault_after_epoch'], 'Command-to-problem mismatch')
        require(row['command_to_problem_s_high'] == event['clock'] - case['fault_before_epoch'], 'Command window mismatch')
        require(row['repair_to_alert_recovery_s_low'] == event['recovery_clock'] - case['restore_after_epoch'], 'Repair-to-recovery mismatch')
        require(row['repair_to_alert_recovery_s_high'] == event['recovery_clock'] - case['restore_before_epoch'], 'Repair window mismatch')
        require(row['alert_open_seconds'] == event['recovery_clock'] - event['clock'], 'Alert duration mismatch')
        acks = sorted(update['clock'] for update in event['updates'] if update['action'] & 2)
        require(bool(row['first_ack_utc']) == bool(acks), 'Acknowledgement presence mismatch')
        if acks:
            require(epoch(row['first_ack_utc']) == acks[0], 'Acknowledgement time mismatch')

    def samples(host, key, start, end):
        return [row for row in observations if row['host'] == host and row['key'] == key and start <= row['clock'] <= end]

    def last_two(host, key, clock, value):
        rows = samples(host, key, 0, clock)
        return len(rows) >= 2 and all(row['value'] == str(value) for row in rows[-2:])

    for event in events:
        if 'eth1 data-plane interface down' in event['name']:
            key = 'lab.if.eth1.up'
        elif 'OSPF not FULL' in event['name']:
            key = 'lab.ospf.eth1.full'
        else:
            key = 'net.tcp.service[http,,18080]'
        require(last_two(event['host'], key, event['clock'], 0), 'Problem lacks two bad state observations')
        require(last_two(event['host'], key, event['recovery_clock'], 1), 'Recovery lacks two healthy state observations')

    for host in ('LAB-R1', 'LAB-R2', 'LAB-SERVICE'):
        ping = samples(host, 'icmpping', 0, 2**40)
        require(ping and all(row['value'] == '1' for row in ping), 'Unexpected management reachability loss')
    s02 = next(row for row in cases if row['directory'].startswith('S02-'))
    for host in ('LAB-R1', 'LAB-R2'):
        links = samples(host, 'lab.if.eth1.up', s02['fault_before_epoch'], s02['restore_after_epoch'])
        require(links and all(row['value'] == '1' for row in links), 'S02 does not preserve an observed UP interface')
    retest = next(row for row in cases if row['directory'].startswith('S01-retest-'))
    require(not any('OSPF not FULL' in row['name'] and retest['fault_before_epoch'] <= row['clock'] < s02['fault_before_epoch'] for row in events), 'Unexpected OSPF problem in retest window')
    require(not events_by_id['38']['acknowledged'] and not events_by_id['39']['acknowledged'], 'Retest acknowledgement should remain absent')
    require(all(events_by_id[key]['acknowledged'] for key in ('30', '31', '42', '43', '46')), 'Expected acknowledgement missing')

    for eventid in ('42', '43'):
        event = events_by_id[eventid]
        values = samples(event['host'], 'lab.if.eth1.up', event['clock'] - 119, event['clock'])
        require(len(values) >= 4 and all(row['value'] == '1' for row in values), 'S02 does not satisfy the final OSPF stability gate')
    for eventid in ('33', '35'):
        event = events_by_id[eventid]
        values = samples(event['host'], 'lab.if.eth1.up', event['clock'] - 119, event['clock'])
        require(any(row['value'] == '0' for row in values), 'Expected a recent DOWN sample in original recovery window')

    print(f'PASS: {len(manifest["files"])} published evidence/configuration/screenshot file hashes.')
    print('PASS: 1,635 observations; 9 problem/recovery pairs; 4 controlled runs across 3 scenario types.')
    print('PASS: all 579 raw SSH observations match their recorded dependent states.')
    print('PASS: command/event timing calculations, acknowledgement presence and two-sample recovery evidence.')
    print('PASS: retained ICMP reachability, S02 UP interfaces and no OSPF problem during the tuned S01 retest window.')
    print('Scope: offline evidence verification; no live lab fault was executed.')


if __name__ == '__main__':
    try:
        verify()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        raise SystemExit(1)
