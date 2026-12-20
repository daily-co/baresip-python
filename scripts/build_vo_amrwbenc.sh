#!/usr/bin/env bash
#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#
# Build vo-amrwbenc, the AMR-WB encoder, for the wheels: the pinned release
# with the patches in third_party/patches/vo-amrwbenc, as a static library in
# the prefix of build_native.py (.native). The extension links that library
# when it is there, and the machine's own when it is not. Run it before
# build_native.py, which looks for the headers.

set -euo pipefail

VERSION=0.1.3
SHA256=5652b391e0f0e296417b841b02987d3fd33e6c0af342c69542cbb016a71d9d4e

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX="${REPO_ROOT}/.native"

# macOS has shasum, AlmaLinux has sha256sum.
if command -v sha256sum >/dev/null; then
    SHA256SUM="sha256sum"
else
    SHA256SUM="shasum -a 256"
fi

# Outside the repository, where git would look for the patched paths in the
# enclosing work tree and succeed having applied nothing.
cd "$(mktemp -d)"
curl -fsSLO "https://downloads.sourceforge.net/project/opencore-amr/vo-amrwbenc/vo-amrwbenc-${VERSION}.tar.gz"
echo "${SHA256}  vo-amrwbenc-${VERSION}.tar.gz" | ${SHA256SUM} -c -
tar xzf "vo-amrwbenc-${VERSION}.tar.gz"
cd "vo-amrwbenc-${VERSION}"
for patch in "${REPO_ROOT}"/third_party/patches/vo-amrwbenc/*.patch; do
    git apply --verbose "${patch}"
done
# The library finds an overflow by looking at the wrapped sum. Without
# -fwrapv the compiler may take that to be impossible and drop the check,
# and loud audio still overflows.
./configure --prefix="${PREFIX}" --libdir="${PREFIX}/lib" \
    --disable-shared --enable-static --with-pic CFLAGS="-g -O2 -fwrapv"
make -j"$(getconf _NPROCESSORS_ONLN)"
make install
