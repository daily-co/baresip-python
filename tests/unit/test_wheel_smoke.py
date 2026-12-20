#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The wheel check's rules on the names the wheel tools give libraries."""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from wheel_smoke import LICENSE_FOLDERS, check_amr_wb_encoder, unlicensed

LICENSES = REPO_ROOT / "third_party" / "licenses"
SHIPPED = [
    f"baresip_python-1.0.dist-info/licenses/{path.relative_to(REPO_ROOT)}"
    for path in LICENSES.glob("*/*")
]


@pytest.mark.parametrize(
    "library",
    [
        "libcrypto-10df3c67.so.1.1.1k",
        "libssl-b92a8281.so.1.1.1k",
        "libasound-0ceed182.so.2.0.0",
        "libcrypto.3.dylib",
        "libssl.3.dylib",
        "libopus.0.dylib",
        "libvpx.12.dylib",
        "libopencore-amrnb.0.dylib",
        "libopencore-amrwb.0.dylib",
    ],
)
def test_a_library_the_wheels_bundle_has_its_license(library):
    assert unlicensed([library], SHIPPED) == []


def test_an_unknown_library_is_reported():
    assert unlicensed(["libopus.0.dylib", "libnew-1234abcd.so.1"], SHIPPED) == [
        "libnew-1234abcd.so.1"
    ]


def test_another_openssl_release_is_not_covered_by_the_wrong_license():
    assert unlicensed(["libcrypto-10df3c67.so.3.2.2"], SHIPPED) == ["libcrypto-10df3c67.so.3.2.2"]


@pytest.mark.parametrize("folder", ["opus", "libvpx", "opencore-amr", "vo-amrwbenc"])
def test_the_license_of_a_codec_linked_into_the_extension_is_required(folder):
    shipped = [name for name in SHIPPED if f"/{folder}/" not in name]
    assert unlicensed([], shipped) == [folder]


def test_every_license_folder_named_exists():
    for _pattern, folder in LICENSE_FOLDERS:
        assert any((LICENSES / folder).iterdir())


def test_an_amr_wb_encoder_beside_the_extension_is_refused():
    check_amr_wb_encoder(["libopencore-amrwb.0.dylib"])
    with pytest.raises(SystemExit, match="unpatched vo-amrwbenc"):
        check_amr_wb_encoder(["libopencore-amrwb.0.dylib", "libvo-amrwbenc.0.dylib"])
