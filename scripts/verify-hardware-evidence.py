#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-assisted; maintainer review required.
"""Validate operator-supplied hardware evidence against release provenance."""
import argparse
from datetime import datetime, timezone, timedelta
import json
import math
from pathlib import Path
import re
import sys


def verify(data, run, sha, version, image_id, stage, rc_digest=None, rc_ref=None):
    expected = dict(schema=1, result='PASS', mode='required',
                    ci_run_id=run, ci_sha=sha, version=version,
                    image_id=image_id, architecture='aarch64', stage=stage)
    for key, value in expected.items():
        if type(data.get(key)) is not type(value) or data[key] != value:
            raise ValueError(f'Invalid evidence field: {key}')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
        raise ValueError('Invalid expected image ID')
    if stage == 'stable' and (not rc_digest or
                              data.get('rc_digest') != rc_digest or
                              not rc_ref or data.get('rc_ref') != rc_ref):
        raise ValueError('Published RC digest mismatch')
    for key in ('detection_fps', 'inference_ms'):
        value = data.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f'Invalid metric: {key}')
    stamp = datetime.fromisoformat(data['utc'])
    now = datetime.now(timezone.utc)
    if not now - timedelta(days=14) <= stamp <= now + timedelta(minutes=5):
        raise ValueError('Evidence timestamp outside acceptance window')
    if type(data.get('concurrent_samples')) is not int or data['concurrent_samples'] < 1:
        raise ValueError('No concurrent sample')
    if not isinstance(data.get('group_id'), str) or not data['group_id']:
        raise ValueError('Missing MPS group')
    if not re.fullmatch(r'[1-9][0-9]*', str(data.get('service_pid', ''))):
        raise ValueError('Missing service PID')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('evidence', 'run', 'sha', 'version', 'image-id', 'stage'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--rc-digest')
    p.add_argument('--rc-ref')
    a = p.parse_args()
    try:
        data = json.loads(Path(a.evidence).read_text())
        verify(data, a.run, a.sha, a.version, a.image_id, a.stage, a.rc_digest, a.rc_ref)
    except (ValueError, TypeError, KeyError, OSError, AttributeError) as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        return 1
    print('PASS: required-mode hardware evidence matches release provenance')
    return 0


if __name__ == '__main__':
    sys.exit(main())
