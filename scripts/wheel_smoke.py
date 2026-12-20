#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Install-side checks for a built wheel.

Runs in the clean per-wheel test environment cibuildwheel creates: imports
the installed package (never the source tree), audits the installed
extension's linkage — the GPL release gate: a wheel that links ffmpeg/x264
must never be published — drives one full Runtime start/close cycle, and
checks that the bundled libre was built with the carried patches, that both
AMR codecs are offered, that the AMR-WB encoder is the patched one, and that
the wheel has the license of every library in it.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent


def main() -> None:
    import baresip

    pkg_dir = Path(baresip.__file__).resolve().parent
    if SCRIPTS_DIR.parent in pkg_dir.parents:
        raise SystemExit("wheel_smoke: imported baresip from the source tree, not the wheel")

    extensions = sorted(pkg_dir.glob("_native*.so"))
    if not extensions:
        raise SystemExit(f"wheel_smoke: no compiled extension found in {pkg_dir}")
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "check_linkage.py"), *map(str, extensions)],
        check=True,
    )

    async def cycle() -> None:
        runtime = baresip.Runtime()
        await runtime.start()
        try:
            await carries_patches(runtime)
        finally:
            await runtime.close()
        await offers_amr()

    async def carries_patches(runtime) -> None:
        """Fail if the wheel's libre lacks the carried sips: patch.

        Unpatched, the stack refuses a sips: target outright ("Function
        not implemented"). Patched, the dial is accepted and fails later
        on its own, nothing listening at the address.
        """
        account = baresip.Account(user="smoke", password="", domain="smoke.invalid", reg_interval=0)
        ua = await baresip.UserAgent.create(runtime, account)
        try:
            # TEST-NET-1: routable in form, answered by nobody.
            call = await ua.dial("sips:smoke@192.0.2.1:9")
        except (baresip.NoCaCertificatesError, baresip.NoLocalAddressError) as error:
            print(f"wheel_smoke: the sips: check was skipped ({type(error).__name__})")
            return
        except baresip.BaresipError as error:
            if "not implemented" in str(error).lower():
                raise SystemExit(
                    "wheel_smoke: the bundled libre refuses a sips: target; "
                    "it was built without third_party/patches"
                ) from None
            return
        await call.hangup()

    asyncio.run(cycle())
    carries_the_patch_texts()
    bundled = [
        library.name
        for library in (
            *pkg_dir.glob(".dylibs/*"),
            *pkg_dir.parent.glob("baresip_python.libs/*"),
        )
    ]
    check_amr_wb_encoder(bundled)
    carries_the_licenses(bundled)
    print("wheel_smoke: OK")


# Text only carried patches put into the stack. In libre, the second one's
# warnings for a hang-up that could not be sent or was not delivered, and
# the third one's notice for a TLS next hop that may prove its call's host
# name; in baresip, the warning for an AMR offer that cannot be answered.
PATCH_TEXTS = (
    b"BYE could not be sent",
    b"BYE was not delivered",
    b"may prove its address or",
    b"crc, robust-sorting and interleaving are not supported",
)


def carries_the_patch_texts() -> None:
    """Fail if the wheel's stack lacks a carried patch that logs.

    Nothing short of a call in the state each one handles would log
    these, so the built extension is searched for their text instead.
    """
    import baresip._native as native

    with open(native.__file__, "rb") as extension:
        built = extension.read()
    missing = [text.decode() for text in PATCH_TEXTS if text not in built]
    if missing:
        raise SystemExit(
            f"wheel_smoke: the bundled stack lacks {missing}; "
            "it was built without third_party/patches"
        )


async def offers_amr() -> None:
    """Fail if a call cannot offer both AMR codecs.

    They are an extra module, so a wheel built without it, or with the
    libraries of only one of them, would work in every other respect.
    """
    import baresip

    offers: asyncio.Queue = asyncio.Queue()

    class Phone(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            offers.put_nowait(data.decode(errors="replace"))

    loop = asyncio.get_running_loop()
    phone, _ = await loop.create_datagram_endpoint(Phone, local_addr=("127.0.0.1", 0))
    runtime = baresip.Runtime()
    await runtime.start(baresip.Config(net_interface="127.0.0.1"))
    try:
        account = baresip.Account(
            user="smoke",
            password="",
            domain="smoke.invalid",
            reg_interval=0,
            audio_codecs=("amr-wb", "amr"),
        )
        ua = await baresip.UserAgent.create(runtime, account)
        await ua.dial(f"sip:phone@127.0.0.1:{phone.get_extra_info('sockname')[1]}")
        offer = await asyncio.wait_for(offers.get(), 10)
    finally:
        await runtime.close()
        phone.close()
    missing = [codec for codec in (" AMR-WB/16000", " AMR/8000") if codec not in offer]
    if missing:
        raise SystemExit(f"wheel_smoke: the wheel does not offer{','.join(missing)}")


# The folder of third_party/licenses for each library in the wheels: put
# beside the extension by the wheel tools or, as the codecs are on Linux,
# linked into it (vo-amrwbenc on macOS too). auditwheel and delocate keep
# the start of the name and the version: libcrypto-10df3c67.so.1.1.1k,
# libcrypto.3.dylib.
LICENSE_FOLDERS = (
    (re.compile(r"lib(crypto|ssl)\b.*\.so\.1\.1"), "openssl-1.1.1k-el8"),
    (re.compile(r"lib(crypto|ssl)\.3\.dylib"), "openssl-3"),
    (re.compile(r"libopus\b"), "opus"),
    (re.compile(r"libvpx\b"), "libvpx"),
    (re.compile(r"libasound\b"), "alsa-lib"),
    (re.compile(r"libopencore-amr[nw]b\b"), "opencore-amr"),
    (re.compile(r"libvo-amrwbenc\b"), "vo-amrwbenc"),
)


def unlicensed(libraries: Iterable[str], license_files: Iterable[str]) -> list[str]:
    """The bundled libraries without a license folder, then the folders missing.

    Nothing in a wheel shows which libraries were linked into the
    extension, so every wheel has to have every folder.
    """
    unknown = [
        library
        for library in libraries
        if not any(pattern.match(library) for pattern, _ in LICENSE_FOLDERS)
    ]
    folders = {Path(name).parent.name for name in license_files if "/licenses/" in name}
    return unknown + sorted({folder for _, folder in LICENSE_FOLDERS} - folders)


def check_amr_wb_encoder(libraries: Iterable[str]) -> None:
    """Fail if the wheel has the machine's vo-amrwbenc.

    The wheels link a patched, static build of it into the extension
    (scripts/build_vo_amrwbenc.sh); one beside the extension is unpatched.
    """
    if any(library.startswith("libvo-amrwbenc") for library in libraries):
        raise SystemExit("wheel_smoke: the wheel bundles an unpatched vo-amrwbenc")


def carries_the_licenses(bundled: list[str]) -> None:
    """Fail if the wheel lacks the license of a library in it."""
    files = [str(f) for f in importlib.metadata.files("baresip-python") or ()]
    missing = unlicensed(bundled, files)
    if missing:
        raise SystemExit(
            f"wheel_smoke: no license for {missing}; add it to third_party/licenses "
            "and to LICENSE_FOLDERS"
        )


if __name__ == "__main__":
    main()
