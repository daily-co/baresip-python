#!/usr/bin/env bash
#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#
# cibuildwheel before-all for manylinux (AlmaLinux 8) containers: install
# the native build dependencies, then build the static libre/libbaresip
# stack the extension links against.
#
# libopus, libvpx and the two AMR libraries are built from source — static,
# -fPIC — so the codecs are compiled into the extension itself. OpenSSL
# comes from the distro dev package as shared libraries, which auditwheel
# grafts into the wheel. All are ours to re-release when upstream ships a
# security fix (docs/UPGRADING.md).

set -euo pipefail

OPUS_VERSION=1.5.2
OPUS_SHA256=65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1
VPX_VERSION=1.15.2
VPX_SHA256=26fcd3db88045dee380e581862a6ef106f49b74b6396ee95c2993a260b4636aa
OPENCORE_AMR_VERSION=0.1.6
OPENCORE_AMR_SHA256=483eb4061088e2b34b358e47540b5d495a96cd468e361050fae615b1809dc4a1
VO_AMRWBENC_VERSION=0.1.3
VO_AMRWBENC_SHA256=5652b391e0f0e296417b841b02987d3fd33e6c0af342c69542cbb016a71d9d4e

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

dnf -y install openssl-devel cmake alsa-lib-devel libv4l-devel

# libvpx's x86 assembly needs a standalone assembler; other arches use the
# C compiler.
if [ "$(uname -m)" = "x86_64" ]; then
    dnf -y install nasm
fi

# --libdir puts the static library on el8's default linker search path;
# /usr/local/lib is not on it, and the extension links a plain -lopus.
cd "$(mktemp -d)"
curl -fsSLO "https://downloads.xiph.org/releases/opus/opus-${OPUS_VERSION}.tar.gz"
echo "${OPUS_SHA256}  opus-${OPUS_VERSION}.tar.gz" | sha256sum -c -
tar xzf "opus-${OPUS_VERSION}.tar.gz"
cd "opus-${OPUS_VERSION}"
./configure --prefix=/usr --libdir=/usr/lib64 \
    --disable-shared --enable-static --with-pic \
    --disable-doc --disable-extra-programs
make -j"$(nproc)"
make install

cd "$(mktemp -d)"
curl -fsSLo "libvpx-${VPX_VERSION}.tar.gz" \
    "https://github.com/webmproject/libvpx/archive/refs/tags/v${VPX_VERSION}.tar.gz"
echo "${VPX_SHA256}  libvpx-${VPX_VERSION}.tar.gz" | sha256sum -c -
tar xzf "libvpx-${VPX_VERSION}.tar.gz"
cd "libvpx-${VPX_VERSION}"
./configure --prefix=/usr --libdir=/usr/lib64 \
    --disable-shared --enable-static --enable-pic \
    --disable-examples --disable-tools --disable-docs --disable-unit-tests
make -j"$(nproc)"
make install

# opencore-amr encodes and decodes AMR-NB and decodes AMR-WB; vo-amrwbenc
# encodes AMR-WB. opencore-amr's sources are C++ in name only: its configure
# compiles them as C unless told otherwise, so the extension needs no C++
# runtime (check_linkage.py fails a wheel that does).
build_amr() {
    local name="$1" version="$2" sha256="$3" project="$4"
    cd "$(mktemp -d)"
    curl -fsSLO "https://downloads.sourceforge.net/project/opencore-amr/${project}/${name}-${version}.tar.gz"
    echo "${sha256}  ${name}-${version}.tar.gz" | sha256sum -c -
    tar xzf "${name}-${version}.tar.gz"
    cd "${name}-${version}"
    ./configure --prefix=/usr --libdir=/usr/lib64 --disable-shared --enable-static --with-pic
    make -j"$(nproc)"
    make install
}
build_amr opencore-amr "${OPENCORE_AMR_VERSION}" "${OPENCORE_AMR_SHA256}" opencore-amr
build_amr vo-amrwbenc "${VO_AMRWBENC_VERSION}" "${VO_AMRWBENC_SHA256}" vo-amrwbenc

# Any modern interpreter works here (the system python3 is too old); the
# manylinux image guarantees this one exists. The build script's module
# completeness guard runs as part of this — a dependency missing in the
# container fails the build instead of shrinking the wheel.
/opt/python/cp312-cp312/bin/python "${REPO_ROOT}/scripts/build_native.py"
