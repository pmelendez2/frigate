#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# AI-assisted; maintainer verification required.
exec python3 "$(dirname "$0")/test_hailort_mps_concurrent.py" "$@"
