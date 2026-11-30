<!-- SPDX-License-Identifier: MIT -->
# Hailo-8 concurrent MPS validation

Use the retained CI-built image, not a locally rebuilt substitute. The
validator does not deploy images, restart containers, or promote releases.
It runs a bounded inference batch using an already running second client.
Use a non-sensitive test fixture; do not use a private camera snapshot.

Run `scripts/test-hailort-mps-concurrent.sh --help` for arguments. All
arguments have corresponding `FRIGATE_HW_` environment variables (uppercase,
underscores instead of hyphens). Set the host-specific values outside Git.

| Variable | Meaning |
| --- | --- |
| `FRIGATE_HW_HOST` | Optional SSH target; empty means local |
| `FRIGATE_HW_TEST_MODE` | auto (default), required, or skip |
| `FRIGATE_HW_EXPECTED_IMAGE_ID` | Exact CI build record image ID |
| `FRIGATE_HW_FRIGATE_CONTAINER` | Running Frigate container |
| `FRIGATE_HW_INFERENCE_CONTAINER` | Separate running inference container |
| `FRIGATE_HW_GROUP_ID` | Shared VDevice group (default SHARED) |
| `FRIGATE_HW_BINARY` | Absolute second-client executable path in container |
| `FRIGATE_HW_HEF` | Readable HEF path in second container |
| `FRIGATE_HW_INPUT` | Readable test image path in second container |
| `FRIGATE_HW_SERVICE` | Systemd unit (default hailort.service) |
| `FRIGATE_HW_SOCKET` | MPS socket (default /run/hailort/hailort_uds.sock) |
| `FRIGATE_HW_DETECTOR` | Frigate detector name (default hailo) |
| `FRIGATE_HW_TIMEOUT` | Inference batch timeout in seconds (default 120) |
| `FRIGATE_HW_SAMPLES` | Images per batch (default 16) |

Prerequisites: Python 3, Docker access, systemctl, ss, Hailo device,
healthy Frigate with internal API access, an existing inference container
with the compatible hailort_hef executable, timeout, shell and Python 3.
Remote execution uses SSH BatchMode and transmits the validator source;
no remote checkout is required. Configure SSH host verification beforehand.

The validator emits JSON with result, mode, timestamp and available evidence.
PASS exits 0; FAIL exits 1; SKIPPED exits 0. Missing hardware skips only in
auto mode; a failed validation on available hardware is not a skip.
Required mode must be used for release evidence. Check the JSON result
explicitly, not just the exit code. For example, after setting the variables:

```bash
scripts/test-hailort-mps-concurrent.sh --test-mode required > evidence.json &&
python3 -c 'import json; assert json.load(open("evidence.json"))["result"] == "PASS"'
```

The validator checks the exact Docker-reported image ID, MPS configuration,
service and socket, detector statistics and process identity before, during
and after inference. It requires positive aggregate detection FPS. These
are sampled statistics; they do not prove simultaneous accelerator activity
at the individual inference-operation level. All second-client JPEG outputs
are decoded with Frigate's FFmpeg, using a synthetic input fixture. A batch
without a concurrent sample fails. Increase samples within the configured
limit if needed. Temporary output files are removed inside the second-client
container. The in-container timeout escalates to KILL after five seconds;
a failed host-side check may still leave the client running until timeout.

## Release evidence

For release acceptance, set the following additional values from the approved
main CI run and its ARM64 `build.txt` (not from an unrelated local build):

| Variable | Meaning |
| --- | --- |
| `FRIGATE_HW_CI_RUN_ID` | Successful main CI run ID |
| `FRIGATE_HW_CI_SHA` | Original CI build commit |
| `FRIGATE_HW_VERSION` | Release version from build record |
| `FRIGATE_HW_STAGE` | `rc` or `stable` |
| `FRIGATE_HW_RC_DIGEST` | Published multiarchitecture RC digest for stable |
| `FRIGATE_HW_RC_REF` | Exact public RC tag deployed for stable |

Generate evidence on physical hardware in required mode. For example, after
setting these and all hardware configuration variables:

```bash
scripts/test-hailort-mps-concurrent.sh --test-mode required > evidence.json
python3 -m json.tool evidence.json
```

Do not proceed unless the command exits zero and the result is PASS. Keep
JSON outside the tracked source tree. The release dispatcher must submit the
actual JSON alongside the existing maintainer confirmation:

```bash
gh workflow run docker-publish.yml --ref main \
    -f ci_run_id="$FRIGATE_HW_CI_RUN_ID" \
    -f stage="$FRIGATE_HW_STAGE" -f rc_number="$RC_NUMBER" \
    -f hardware_verified=true \
    -f hardware_evidence="$(cat evidence.json)"
```

The RC job verifies evidence against the loaded CI ARM64 image before either
architecture is pushed. For stable, generate a new report against the actual
published RC deployment. Stable checks both retained CI artifacts from
the approved run.
For each architecture, verify the archive checksum, CI commit and version.
Its recorded image ID must equal the published manifest or configuration
digest. The RC index
must contain exactly one Linux AMD64 and one Linux ARM64 manifest.
The ARM64 image must also match required-mode hardware evidence and the
acceptance table in release notes. Stable promotes the verified
multiarchitecture digest, not a mutable tag. Both original CI artifacts
must remain available; evidence and CI artifact retention
are limited to 14 days. This deliberately does not relax the existing
release-only change allowlist: changes to validation/test scripts require a
new successful main CI run and matching hardware validation.

Evidence is an operator-provided attestation, not a cryptographic proof of
hardware execution. The release workflow also retains the existing explicit
maintainer confirmation, signed-tag and documentation requirements. Never
submit mocked, edited, skipped or failed results. Final rollback verification
and long-duration stability remain separate acceptance checks.
