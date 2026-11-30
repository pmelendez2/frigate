# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
from datetime import datetime, timezone
import unittest

spec = importlib.util.spec_from_file_location('gate', Path(__file__).resolve().parents[1] / 'verify-hardware-evidence.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.image = 'sha256:' + 'a' * 64
        self.sha = 'b' * 40
        self.data = dict(schema=1, result='PASS', mode='required',
                         ci_run_id='123', ci_sha=self.sha, version='1',
                         image_id=self.image, architecture='aarch64', stage='rc',
                         detection_fps=5, inference_ms=20, concurrent_samples=1,
                         group_id='SHARED', service_pid='123',
                         utc=datetime.now(timezone.utc).isoformat())

    def check(self, stage='rc', digest=None, ref=None):
        gate.verify(self.data, '123', self.sha, '1', self.image, stage, digest, ref)

    def test_valid(self):
        self.check()

    def test_rejections(self):
        for field, value in [('result', 'SKIPPED'), ('result', 'FAIL'),
                             ('mode', 'auto'), ('ci_run_id', '456'),
                             ('ci_sha', 'wrong'), ('version', '2'),
                             ('image_id', 'wrong'), ('architecture', 'x86_64'),
                             ('utc', '2020-01-01T00:00:00+00:00'),
                             ('concurrent_samples', 0), ('detection_fps', 0),
                             ('inference_ms', float('nan')), ('schema', True)]:
            with self.subTest(field=field, value=value):
                old = self.data[field]
                self.data[field] = value
                with self.assertRaises(ValueError):
                    self.check()
                self.data[field] = old

    def test_stable(self):
        self.data.update(stage='stable', rc_digest=self.image, rc_ref='repo:rc')
        self.check('stable', self.image, 'repo:rc')
        with self.assertRaises(ValueError):
            self.check('stable', 'wrong', 'repo:rc')
        with self.assertRaises(ValueError):
            self.check('stable', self.image, 'repo:other')


if __name__ == '__main__':
    unittest.main()
