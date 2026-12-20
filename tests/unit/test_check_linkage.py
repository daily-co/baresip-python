#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The linkage audit, on the lines the platform tools print."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import check_linkage

CLEAN = "\tlibssl.so.1.1 => /lib64/libssl.so.1.1 (0x0000)"


def audit(monkeypatch, linked: list[str], needed: list[str]) -> int:
    monkeypatch.setattr(check_linkage, "linked_libraries", lambda _binary: linked)
    monkeypatch.setattr(check_linkage, "needed_libraries", lambda _binary: needed)
    return check_linkage.audit([Path("_native.so")], allow_gpl=False)


def test_a_clean_extension_passes(monkeypatch):
    assert audit(monkeypatch, [CLEAN], [CLEAN]) == 0


@pytest.mark.parametrize(
    "line",
    [
        " 0x0001 (NEEDED)  Shared library: [libstdc++.so.6]",
        "\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0)",
    ],
)
def test_a_cxx_runtime_the_extension_needs_fails(monkeypatch, line):
    assert audit(monkeypatch, [CLEAN], [line]) == 1


def test_a_cxx_runtime_another_library_needs_is_not_ours(monkeypatch):
    linked = [CLEAN, "\tlibstdc++.so.6 => /lib64/libstdc++.so.6 (0x0000)"]
    assert audit(monkeypatch, linked, [CLEAN]) == 0


def test_an_ffmpeg_library_fails(monkeypatch):
    assert audit(monkeypatch, ["\tlibavcodec.so.60 => /lib/libavcodec.so.60"], [CLEAN]) == 1
