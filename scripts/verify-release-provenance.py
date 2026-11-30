#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-assisted; maintainer review required.
"""Verify both published RC architectures against retained CI artifacts."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ARCHES = ('amd64', 'arm64')
INDEX_TYPES = {
    'application/vnd.oci.image.index.v1+json',
    'application/vnd.docker.distribution.manifest.list.v2+json',
}
MANIFEST_TYPES = {
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.v2+json',
}


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'sha256:[0-9a-f]{64}', value
    ):
        raise ValueError('Invalid SHA-256 digest')
    return value


def platforms(index):
    if index.get('schemaVersion') != 2 or (
        index.get('mediaType') not in INDEX_TYPES
    ):
        raise ValueError('Expected a version 2 image index')
    found = {}
    for descriptor in index['manifests']:
        platform = descriptor.get('platform', {})
        arch = platform.get('architecture')
        if platform.get('os') != 'linux' or arch not in ARCHES:
            raise ValueError('Unexpected platform in RC index')
        if arch in found:
            raise ValueError(f'Duplicate RC platform: {arch}')
        if descriptor.get('mediaType') not in MANIFEST_TYPES:
            raise ValueError(f'Unexpected descriptor type: {arch}')
        found[arch] = digest(descriptor['digest'])
    if set(found) != set(ARCHES) or len(set(found.values())) != 2:
        raise ValueError('Expected two distinct Linux architecture manifests')
    return found


def build_record(directory, arch, sha, version):
    record = {}
    for line in (directory / 'build.txt').read_text().splitlines():
        key, sep, value = line.partition('=')
        if not sep or not key or key in record:
            raise ValueError(f'Malformed or duplicate build metadata: {arch}')
        record[key] = value
    for key, value in {'sha': sha, 'arch': arch, 'version': version}.items():
        if record.get(key) != value:
            raise ValueError(f'CI build metadata mismatch: {arch}/{key}')
    image_id = digest(record.get('image_id'))
    checksum = (directory / 'image.tar.zst.sha256').read_text().strip()
    match = re.fullmatch(r'([0-9a-f]{64}) [ *]image\.tar\.zst', checksum)
    if not match:
        raise ValueError(f'Invalid archive checksum record: {arch}')
    with (directory / 'image.tar.zst').open('rb') as archive:
        actual = hashlib.file_digest(archive, 'sha256').hexdigest()
    if actual != match[1]:
        raise ValueError(f'CI artifact checksum mismatch: {arch}')
    return image_id


def verify(index, get_manifest, artifact_dir, sha, version):
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Invalid CI source commit')
    manifests = platforms(index)
    result = {}
    for arch in ARCHES:
        manifest_id = manifests[arch]
        manifest = get_manifest(manifest_id)
        if manifest.get('schemaVersion') != 2 or (
            manifest.get('mediaType') not in MANIFEST_TYPES
        ):
            raise ValueError(f'Unexpected manifest type: {arch}')
        config_id = digest(manifest['config']['digest'])
        image_id = build_record(artifact_dir / arch, arch, sha, version)
        # Classic stores report a config ID; containerd stores can report
        # a manifest ID. The trusted CI build record determines which.
        if image_id not in (manifest_id, config_id):
            raise ValueError(f'Published image identity mismatch: {arch}')
        result[arch] = {
            'manifest': manifest_id,
            'config': config_id,
            'image_id': image_id,
        }
    return result


def registry_json(repository, identifier):
    ref = repository + '@' + digest(identifier)
    return json.loads(subprocess.check_output(
        ['docker', 'buildx', 'imagetools', 'inspect', '--raw', ref],
        text=True, timeout=120,
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repository', 'index-digest', 'artifact-dir', 'sha',
                 'version'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    try:
        def get_manifest(identifier):
            return registry_json(args.repository, identifier)

        result = verify(
            get_manifest(args.index_digest), get_manifest,
            Path(args.artifact_dir), args.sha, args.version,
        )
    except (ValueError, KeyError, TypeError, AttributeError, OSError,
            subprocess.SubprocessError) as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        return 1
    for arch in ARCHES:
        print(f'PASS: CI artifact and published identity: {arch}',
              file=sys.stderr)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
