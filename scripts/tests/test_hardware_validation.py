# SPDX-License-Identifier: MIT
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

spec = importlib.util.spec_from_file_location(
    'validator', Path(__file__).resolve().parents[1] /
    'test_hailort_mps_concurrent.py')
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


class HardwareTests(unittest.TestCase):
    def invoke(self, mode, present, error=None):
        out = io.StringIO()
        with patch.dict(v.os.environ, {}, clear=True), \
                patch.object(v, 'hardware', return_value=present), \
                patch.object(v, 'validate', return_value={'image_id': 'x'},
                             side_effect=error) as validate, \
                contextlib.redirect_stdout(out):
            rc = v.main(['--test-mode', mode])
        return rc, json.loads(out.getvalue()), validate.call_count

    def test_skip(self):
        self.assertEqual(self.invoke('skip', True)[0::2], (0, 0))
        self.assertEqual(self.invoke('skip', True)[1]['result'], 'SKIPPED')

    def test_auto_missing(self):
        rc, result, calls = self.invoke('auto', False)
        self.assertEqual((rc, result['result'], calls), (0, 'SKIPPED', 0))

    def test_required_missing(self):
        rc, result, calls = self.invoke('required', False)
        self.assertEqual((rc, result['result'], calls), (1, 'FAIL', 0))

    def test_pass(self):
        rc, result, calls = self.invoke('required', True)
        self.assertEqual((rc, result['result'], calls), (0, 'PASS', 1))

    def test_auto_failure_is_not_skip(self):
        rc, result, calls = self.invoke('auto', True, v.Failure('bad'))
        self.assertEqual((rc, result['result'], calls), (1, 'FAIL', 1))

    def test_identity_mismatch(self):
        a = Mock(frigate='f', expected_image_id='expected')
        with patch.object(v, 'inspect', return_value={
            'Image': 'wrong', 'State': {'Running': True,
                                       'Health': {'Status': 'healthy'}}}):
            with self.assertRaisesRegex(v.Failure, 'identity mismatch'):
                v.snapshot(a)

    def test_required_identity(self):
        a = Mock(expected_image_id='')
        with self.assertRaisesRegex(v.Failure, 'Expected CI image ID'):
            v.validate(a)

    def test_service_inactive(self):
        with patch.object(v, 'run', return_value=(
                'ActiveState=inactive\nSubState=dead\nMainPID=0\nNRestarts=0')):
            with self.assertRaisesRegex(v.Failure, 'not running'):
                v.service(Mock())


if __name__ == '__main__':
    unittest.main()
