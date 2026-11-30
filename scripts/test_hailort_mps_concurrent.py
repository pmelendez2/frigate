#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-assisted; maintainer verification required.
"""Read-only Frigate/MPS checks plus a bounded second-client inference."""
import argparse
import base64
import json
import math
import os
import platform
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import time
import tempfile
from datetime import datetime, timezone


class Failure(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Failure(message)


def run(*args, timeout=20):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    require(p.returncode == 0, f"{args[0]} command failed ({p.returncode})")
    return p.stdout.strip()


def hardware():
    return any(stat.S_ISCHR(p.stat().st_mode)
               for p in Path('/dev').glob('hailo[0-9]*'))


def inspect(name):
    return json.loads(run('docker', 'inspect', '--type', 'container', name))[0]


def service(a):
    data = dict(line.split('=', 1) for line in run(
        'systemctl', 'show', a.service, '-p', 'ActiveState', '-p',
        'SubState', '-p', 'MainPID', '-p', 'NRestarts').splitlines())
    require(data['ActiveState'] == 'active' and data['SubState'] == 'running'
            and int(data['MainPID']) > 0, 'MPS service not running')
    require(stat.S_ISSOCK(Path(a.socket).stat().st_mode), 'MPS socket missing')
    listeners = run('ss', '-xln').splitlines()
    require(any('LISTEN' in line and a.socket in line.split()
                for line in listeners) or any(
                    'LISTEN' in line and any(
                        token.startswith('/') and '/' + token.lstrip('/')
                        == a.socket for token in line.split())
                    for line in listeners), 'MPS socket not listening')
    return (data['MainPID'], data['NRestarts'])


def api(a, endpoint):
    return json.loads(run('docker', 'exec', a.frigate, 'curl', '-fsS',
                          '--max-time', '10',
                          'http://127.0.0.1:5000/api/' + endpoint))


def snapshot(a):
    c = inspect(a.frigate)
    s = c['State']
    require(s['Running'] and s.get('Health', {}).get('Status') == 'healthy',
            'Frigate is not healthy')
    require(c['Image'] == a.expected_image_id, 'CI image identity mismatch')
    config = api(a, 'config')
    detectors = config.get('detectors', {})
    cfg = detectors.get(a.detector, {})
    require(cfg.get('type') == 'hailo8l' and
            cfg.get('multi_process_service') is True and
            cfg.get('group_id') == a.group_id, 'MPS detector config mismatch')
    stats = api(a, 'stats')
    d = stats.get('detectors', {}).get(a.detector, {})
    fps = float(stats.get('detection_fps', 0))
    speed = float(d.get('inference_speed', 0))
    require(math.isfinite(fps) and fps >= 0 and math.isfinite(speed)
            and speed > 0 and int(d.get('pid', 0)) > 0,
            'Invalid detector statistics')
    return ((c['Id'], c['RestartCount'], s['StartedAt'], d['pid']), fps, speed)


def client(a):
    require(inspect(a.inference)['State']['Running'], 'Second client not running')
    require(a.inference != a.frigate, 'Second client must be separate')
    prefix = ['docker', 'exec', a.inference]
    for flag, path in [('-x', a.binary), ('-r', a.hef), ('-r', a.input)]:
        run(*prefix, 'test', flag, path)
    run(*prefix, 'test', '-S', a.socket)
    run(*prefix, 'test', '-c', '/dev/hailo0')
    # Temporary output is created and removed inside the inference container.
    script = '''set -eu
out=$(mktemp -d)
trap 'rm -rf -- "$out"' EXIT
 # A bounded batch provides a wider concurrent sampling window.
limit=$1; binary=$2; hef=$3; input=$4; group=$5; count=$6
set -- --hef "$hef" --multi-process-service --group-id "$group"
i=0
while [ "$i" -lt "$count" ]; do
    i=$((i+1))
    set -- "$@" --input "$input" --output "$out/result-$i.jpg"
done
timeout -k 5 "$limit" "$binary" "$@" >/dev/null
python3 - "$out" "$count" <<'PY'
import base64
import sys
from pathlib import Path
for i in range(1, int(sys.argv[2]) + 1):
    p = (Path(sys.argv[1]) / f"result-{i}.jpg").read_bytes()
    if not (p.startswith(b"\\xff\\xd8") and p.endswith(b"\\xff\\xd9")):
        raise SystemExit(1)
    print(base64.b64encode(p).decode("ascii"))
PY
'''
    output = tempfile.TemporaryFile()
    try:
        p = subprocess.Popen(prefix + ['sh', '-c', script, 'sh',
                             str(a.timeout), a.binary, a.hef, a.input,
                             a.group_id, str(a.samples)], stdout=output,
                             stderr=subprocess.DEVNULL)
    except Exception:
        output.close()
        raise
    p.image_output = output
    return p


def decode_outputs(a, output):
    ffmpeg = run('docker', 'exec', a.frigate, 'sh', '-c',
                 'command -v ffmpeg || find /usr/lib/ffmpeg -type f '
                 '-name ffmpeg -executable | head -n 1')
    require(bool(ffmpeg), 'FFmpeg decoder not found')
    output.seek(0)
    for _ in range(a.samples):
        data = base64.b64decode(output.readline(32 * 1024 * 1024).strip(),
                                validate=True)
        require(data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'),
                'Invalid output image')
        decoded = subprocess.run(
            ['docker', 'exec', '-i', a.frigate, ffmpeg, '-v', 'error',
             '-xerror', '-f', 'mjpeg', '-i', 'pipe:0', '-frames:v', '1',
             '-f', 'rawvideo', 'pipe:1'], input=data,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
        require(decoded.returncode == 0 and bool(decoded.stdout),
                'Output image failed full decode')
    require(not output.read(1), 'Unexpected extra inference output')


def validate(a):
    require(re.fullmatch(r'sha256:[0-9a-f]{64}', a.expected_image_id or ''),
            'Expected CI image ID is required')
    require(all((a.frigate, a.inference, a.binary, a.hef, a.input,
                 a.group_id, a.detector)), 'Incomplete hardware configuration')
    before_service = service(a)
    before, fps, speed = snapshot(a)
    require(fps > 0, 'No baseline detector activity; retry during activity')
    p = client(a)
    deadline = time.monotonic() + a.timeout + 10
    try:
        # Observe Frigate during the second-client execution, not just after.
        concurrent = 0
        while p.poll() is None:
            require(time.monotonic() < deadline, 'Second client timed out')
            identity, fps, _ = snapshot(a)
            require(identity == before and service(a) == before_service,
                    'Service, detector or container changed during inference')
            if p.poll() is None and fps > 0:
                concurrent += 1
            time.sleep(0.25)
        require(p.returncode == 0, 'Second client failed or invalid output')
        require(concurrent, 'No concurrent sample; use a longer test workload')
        decode_outputs(a, p.image_output)
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        p.image_output.close()
    after, fps, speed = snapshot(a)
    require(after == before and service(a) == before_service,
            'Service, detector or container changed after inference')
    require(fps > 0, 'No detector activity after inference')
    return {'image_id': a.expected_image_id, 'detection_fps': fps,
            'inference_ms': speed, 'group_id': a.group_id,
            'service_pid': before_service[0],
            'concurrent_samples': concurrent}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    def opt(name, default=None, **kw):
        p.add_argument('--' + name.replace('_', '-'),
                       default=os.getenv('FRIGATE_HW_' + name.upper(), default),
                       **kw)
    opt('host')
    opt('ci_run_id')
    opt('ci_sha')
    opt('version')
    opt('stage', 'rc', choices=['rc', 'stable'])
    opt('rc_digest')
    opt('rc_ref')
    opt('test_mode', 'auto', choices=['auto', 'required', 'skip'])
    opt('expected_image_id')
    opt('frigate_container', 'frigate')
    opt('inference_container')
    opt('group_id', 'SHARED')
    opt('binary')
    opt('hef')
    opt('input')
    opt('service', 'hailort.service')
    opt('socket', '/run/hailort/hailort_uds.sock')
    opt('detector', 'hailo')
    opt('timeout', 120, type=int)
    opt('samples', 16, type=int)
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    result, evidence, code = 'FAIL', {}, 1
    try:
        if a.test_mode == 'skip':
            result, code = 'SKIPPED', 0
            evidence = {'reason': 'Explicitly disabled'}
        elif a.host:
            require(not a.host.startswith('-'), 'Invalid SSH host')
            args = ['--host', '']
            for key, value in vars(a).items():
                if key != 'host' and value is not None:
                    args += ['--' + key.replace('_', '-'), str(value)]
            return subprocess.run(['ssh', '-o', 'BatchMode=yes', a.host,
                                   shlex.join(['python3', '-'] + args)],
                                  input=Path(__file__).read_text(),
                                  text=True).returncode
        elif not hardware():
            require(a.test_mode != 'required', 'Physical Hailo device absent')
            result, code = 'SKIPPED', 0
            evidence = {'reason': 'Physical Hailo device absent'}
        else:
            require(1 <= a.timeout <= 600, 'Timeout must be 1–600 seconds')
            require(1 <= a.samples <= 128, 'Samples must be 1–128')
            # Normalize CLI names for the validation implementation.
            a.frigate, a.inference = a.frigate_container, a.inference_container
            if a.stage == 'stable':
                require(re.fullmatch(r'sha256:[0-9a-f]{64}', a.rc_digest or ''),
                        'Published RC manifest digest required')
                c = inspect(a.frigate)
                require(a.rc_ref and c['Config']['Image'] == a.rc_ref,
                        'Expected published RC reference not deployed')
                repo = a.rc_ref.rsplit(':', 1)[0]
                digests = json.loads(run('docker', 'image', 'inspect',
                    c['Image'], '--format', '{{json .RepoDigests}}'))
                require(repo + '@' + a.rc_digest in digests,
                        'RC digest not deployed')
            evidence = validate(a)
            evidence.update(schema=1, architecture=platform.machine(),
                            ci_run_id=a.ci_run_id, ci_sha=a.ci_sha,
                            version=a.version, stage=a.stage,
                            rc_digest=a.rc_digest, rc_ref=a.rc_ref)
            result, code = 'PASS', 0
    except (Failure, OSError, ValueError, KeyError, TypeError,
            subprocess.SubprocessError) as exc:
        evidence = {'reason': str(exc)}
    print(json.dumps({'result': result, 'mode': a.test_mode,
                      'utc': datetime.now(timezone.utc).isoformat(),
                      **evidence}, sort_keys=True))
    return code


if __name__ == '__main__':
    sys.exit(main())
