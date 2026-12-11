#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The display name in the From header of a call this side places."""

import asyncio
import contextlib
import re

import pytest

pytest.importorskip("baresip._native")

from baresip import Account, BaresipError


def from_header(invite: str) -> str:
    found = re.search(r"^From:[ \t]*(.*)$", invite.replace("\r", ""), re.MULTILINE)
    assert found, "the INVITE has no From header"
    return found.group(1)


async def dialled(ua, own, invites, **dial) -> str:
    """Place a call that nobody answers; the From header of its INVITE."""
    before = len(invites.sent)
    call = await ua.dial(f"sip:nobody@{own}", **dial)
    await asyncio.sleep(0.3)
    with contextlib.suppress(BaresipError):
        await call.hangup()
    assert len(invites.sent) > before, "no INVITE was sent"
    return from_header(invites.sent[before])


async def test_a_call_carries_no_display_name_by_default(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a")

    assert from_header_name(await dialled(ua, own, invites)) is None


async def test_the_accounts_display_name_is_on_every_call(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a", display_name="Support Bot")

    assert from_header_name(await dialled(ua, own, invites)) == "Support Bot"
    assert from_header_name(await dialled(ua, own, invites)) == "Support Bot"


async def test_a_display_name_given_to_dial_is_for_that_call_alone(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a", display_name="Support Bot")
    plain = await agent("p")

    assert from_header_name(await dialled(ua, own, invites, display_name="Jane Doe")) == "Jane Doe"
    assert from_header_name(await dialled(ua, own, invites)) == "Support Bot"
    assert (
        from_header_name(await dialled(plain, own, invites, display_name="Jane Doe")) == "Jane Doe"
    )
    assert from_header_name(await dialled(plain, own, invites)) is None


async def test_the_address_stays_the_accounts(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a")

    header = await dialled(ua, own, invites, display_name="Jane Doe")

    assert f"<sip:a@{own}" in header


async def test_a_display_name_can_hold_any_language(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a")

    name = "José Müller 山田"
    assert from_header_name(await dialled(ua, own, invites, display_name=name)) == name


async def test_a_display_name_rides_with_custom_headers(local_stack):
    agent, own, invites = local_stack
    ua = await agent("a")
    before = len(invites.sent)

    header = await dialled(ua, own, invites, display_name="Jane: Doe", headers={"X-Case": "12"})

    assert from_header_name(header) == "Jane: Doe"
    assert "\nX-Case: 12" in invites.sent[before].replace("\r", "")


def from_header_name(header: str) -> str | None:
    found = re.match(r'\s*"([^"]*)"', header)
    return found.group(1) if found else None


@pytest.mark.parametrize(
    "name",
    ["", "x" * 71, "\U0001f600" * 36, 'a"b', "a\\b", "a\nb", "a\rb", "a\x00b", "a\x7fb", "\ud800"],
)
async def test_a_display_name_that_cannot_travel_is_refused(local_stack, name):
    agent, own, _ = local_stack
    ua = await agent("a")

    with pytest.raises(ValueError):
        await ua.dial(f"sip:nobody@{own}", display_name=name)
    with pytest.raises(ValueError):
        Account(user="a", password="", domain=own, display_name=name)


@pytest.mark.parametrize("name", ["x" * 70, "\U0001f600" * 35])
def test_a_display_name_of_seventy_utf16_units_is_accepted(name):
    # One emoji is two units, as in JavaScript, so the limit matches Daily's.
    assert Account(user="a", password="", domain="example.com", display_name=name)


def test_a_display_name_must_be_a_string():
    with pytest.raises(TypeError):
        Account(user="a", password="", domain="example.com", display_name=7)
