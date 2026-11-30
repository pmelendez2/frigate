# SPDX-License-Identifier: MIT
import copy
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    'provenance', Path(__file__).resolve().parents[1]
    / 'verify-release-provenance.py',
)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def sha(char):
    return 'sha256:' + char * 64


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.commit = 'a' * 40
        self.version = '1.0'
        self.index = {
            'schemaVersion': 2,
            'mediaType': 'application/vnd.oci.image.index.v1+json',
            'manifests': [],
        }
        self.manifests = {}
        for arch, mid, cid, image in (
            ('amd64', sha('b'), sha('c'), sha('c')),
            ('arm64', sha('d'), sha('e'), sha('d')),
        ):
            media = 'application/vnd.oci.image.manifest.v1+json'
            self.index['manifests'].append({
                'mediaType': media, 'digest': mid,
                'platform': {'os': 'linux', 'architecture': arch},
            })
            self.manifests[mid] = {
                'schemaVersion': 2, 'mediaType': media,
                'config': {'digest': cid},
            }
            directory = self.root / arch
            directory.mkdir()
            (directory / 'build.txt').write_text(
                f'sha={self.commit}\narch={arch}\n'
                f'version={self.version}\nimage_id={image}\n'
            )
            payload = arch.encode()
            (directory / 'image.tar.zst').write_bytes(payload)
            checksum = hashlib.sha256(payload).hexdigest()
            (directory / 'image.tar.zst.sha256').write_text(
                f'{checksum}  image.tar.zst\n'
            )

    def check(self):
        return gate.verify(self.index, self.manifests.__getitem__,
                           self.root, self.commit, self.version)

    def test_both_image_store_identity_forms(self):
        result = self.check()
        self.assertEqual(result['amd64']['image_id'], sha('c'))
        self.assertEqual(result['arm64']['image_id'], sha('d'))

    def test_amd64_mismatch(self):
        self.manifests[sha('b')]['config']['digest'] = sha('f')
        with self.assertRaisesRegex(ValueError, 'identity mismatch: amd64'):
            self.check()

    def test_arm64_mismatch(self):
        path = self.root / 'arm64' / 'build.txt'
        path.write_text(path.read_text().replace(sha('d'), sha('f')))
        with self.assertRaisesRegex(ValueError, 'identity mismatch: arm64'):
            self.check()

    def test_missing_platform(self):
        self.index['manifests'].pop()
        with self.assertRaisesRegex(ValueError, 'two distinct'):
            self.check()

    def test_duplicate_platform(self):
        self.index['manifests'].append(
            copy.deepcopy(self.index['manifests'][0])
        )
        with self.assertRaisesRegex(ValueError, 'Duplicate RC platform'):
            self.check()

    def test_unexpected_platform(self):
        self.index['manifests'][0]['platform']['architecture'] = '386'
        with self.assertRaisesRegex(ValueError, 'Unexpected platform'):
            self.check()

    def test_same_manifest_for_both(self):
        self.index['manifests'][1]['digest'] = sha('b')
        with self.assertRaisesRegex(ValueError, 'two distinct'):
            self.check()

    def test_wrong_build_commit(self):
        path = self.root / 'amd64' / 'build.txt'
        path.write_text(path.read_text().replace(self.commit, 'f' * 40))
        with self.assertRaisesRegex(ValueError, 'amd64/sha'):
            self.check()

    def test_wrong_architecture(self):
        path = self.root / 'amd64' / 'build.txt'
        path.write_text(path.read_text().replace('arch=amd64', 'arch=arm64'))
        with self.assertRaisesRegex(ValueError, 'amd64/arch'):
            self.check()

    def test_wrong_version(self):
        path = self.root / 'arm64' / 'build.txt'
        path.write_text(path.read_text().replace('version=1.0', 'version=2'))
        with self.assertRaisesRegex(ValueError, 'arm64/version'):
            self.check()

    def test_duplicate_metadata(self):
        path = self.root / 'amd64' / 'build.txt'
        path.write_text(path.read_text() + 'image_id=' + sha('c') + '\n')
        with self.assertRaisesRegex(ValueError, 'duplicate build metadata'):
            self.check()

    def test_corrupt_archive(self):
        (self.root / 'amd64' / 'image.tar.zst').write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch: amd64'):
            self.check()

    def test_missing_archive(self):
        (self.root / 'arm64' / 'image.tar.zst').unlink()
        with self.assertRaises(FileNotFoundError):
            self.check()

    def test_bad_config_digest(self):
        self.manifests[sha('b')]['config']['digest'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'Invalid SHA-256'):
            self.check()

    def test_invalid_index_media_type(self):
        self.index['mediaType'] = 'unexpected'
        with self.assertRaisesRegex(ValueError, 'image index'):
            self.check()


if __name__ == '__main__':
    unittest.main()
