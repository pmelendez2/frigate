#!/bin/bash

set -euxo pipefail

s6_version="3.2.1.0"

case "${TARGETARCH:-}" in
    amd64)
        s6_arch="x86_64"
        ;;
    arm64)
        s6_arch="aarch64"
        ;;
    *)
        echo "ERROR: Unsupported TARGETARCH: ${TARGETARCH:-unset}" >&2
        exit 1
        ;;
esac

base_url="https://github.com/just-containers/s6-overlay"
base_url="${base_url}/releases/download/v${s6_version}"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT

download_archive() {
    local arch="$1"
    local name="s6-overlay-${arch}.tar.xz"
    local archive="${tmp_dir}/${name}"
    local attempt

    for attempt in 1 2 3; do
        echo "Downloading ${name} (attempt ${attempt}/3)"

        rm -f "$archive"

        if wget \
            --timeout=30 \
            --tries=1 \
            --no-verbose \
            -O "$archive" \
            "${base_url}/${name}" &&
            test -s "$archive" &&
            xz -t "$archive" &&
            tar -tJf "$archive" >/dev/null
        then
            echo "PASS: Validated ${name}"
            return 0
        fi

        echo "WARNING: Download or validation failed: ${name}" >&2

        if [[ "$attempt" -lt 3 ]]; then
            sleep "$((attempt * 2))"
        fi
    done

    echo "ERROR: Unable to obtain valid archive: ${name}" >&2
    return 1
}

# Validate both archives before modifying the installation root.
download_archive noarch
download_archive "$s6_arch"

mkdir -p /rootfs/

tar -C /rootfs/ -Jxpf \
    "${tmp_dir}/s6-overlay-noarch.tar.xz"

tar -C /rootfs/ -Jxpf \
    "${tmp_dir}/s6-overlay-${s6_arch}.tar.xz"

echo "PASS: Installed s6-overlay ${s6_version} (${s6_arch})"
