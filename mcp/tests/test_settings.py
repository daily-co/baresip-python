#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Settings from the environment, destinations and the allowlist."""

import pytest

from baresip_mcp.settings import DEFAULT_STUN_SERVER, Settings, SettingsError

BASE = {"SIP_USER": "1001", "SIP_PASSWORD": "pw-123", "SIP_DOMAIN": "pbx.example.com"}


def test_defaults():
    s = Settings.from_env(BASE)
    assert (s.transport, s.reg_interval, s.max_call_s, s.max_calls) == ("udp", 600, 3600, 2)
    assert s.stun_server == DEFAULT_STUN_SERVER
    assert s.allow == ()
    assert "pw-123" not in repr(s)


def test_missing_account_names_every_missing_variable():
    with pytest.raises(SettingsError, match="SIP_PASSWORD, SIP_DOMAIN"):
        Settings.from_env({"SIP_USER": "1001"})


@pytest.mark.parametrize(
    "name,value,message",
    [
        ("SIP_TRANSPORT", "sctp", "udp, tcp or tls"),
        ("SIP_REG_INTERVAL", "often", "whole number"),
        ("BARESIP_MCP_MAX_CALLS", "0", "at least 1"),
    ],
)
def test_bad_values(name, value, message):
    with pytest.raises(SettingsError, match=message):
        Settings.from_env({**BASE, name: value})


def test_every_variable():
    s = Settings.from_env(
        {
            **BASE,
            "SIP_TRANSPORT": "TLS",
            "SIP_REG_INTERVAL": "0",
            "SIP_REGISTRAR": "proxy.example.com",
            "SIP_AUTH_USER": "acct-9",
            "BARESIP_MCP_STUN": "stun.example.com:3478",
            "BARESIP_MCP_INTERFACE": "127.0.0.1",
            "BARESIP_MCP_ALLOW": " +1555* , sip:*@pbx.example.com ",
            "BARESIP_MCP_MAX_CALL_SECS": "60",
            "BARESIP_MCP_MAX_CALLS": "4",
            "BARESIP_MCP_RECORDINGS": "~/rec",
        }
    )
    assert (s.transport, s.reg_interval, s.registrar, s.auth_user) == (
        "tls",
        0,
        "proxy.example.com",
        "acct-9",
    )
    assert s.stun_server == "stun:stun.example.com:3478"
    assert s.allow == ("+1555*", "sip:*@pbx.example.com")
    assert (s.max_call_s, s.max_calls, s.net_interface) == (60, 4, "127.0.0.1")
    assert not str(s.recordings).startswith("~")


def test_stun_off():
    assert Settings.from_env({**BASE, "BARESIP_MCP_STUN": "off"}).stun_server is None


@pytest.mark.parametrize(
    "to,uri",
    [
        ("1002", "sip:1002@pbx.example.com"),
        ("+15550001", "sip:+15550001@pbx.example.com"),
        ("bot@voice.example.org", "sip:bot@voice.example.org"),
        ("sips:desk@pbx.example.com", "sips:desk@pbx.example.com"),
    ],
)
def test_target_uri(to, uri):
    assert Settings.from_env(BASE).target_uri(to) == uri


def test_allowlist_matches_the_uri_or_its_user():
    s = Settings.from_env({**BASE, "BARESIP_MCP_ALLOW": "+1555*,sip:*@lab.example.com"})
    assert s.allows("sip:+15550001@pbx.example.com")
    assert s.allows("sip:anyone@lab.example.com")
    assert not s.allows("sip:+19005550001@pbx.example.com")
    assert not s.allows("sip:anyone@lab.example.com.evil.org")


@pytest.mark.parametrize(
    "uri",
    [
        "sip:+15550000@attacker.example",  # a number pattern stays on the account's server
        "sip:x@attacker.example;a=@lab.example.com",  # * never reaches past the @
        "sip:x@attacker.example?h=@lab.example.com",
        "sips:x@lab.example.com",  # the scheme is part of the pattern
    ],
)
def test_allowlist_cannot_be_bypassed(uri):
    s = Settings.from_env({**BASE, "BARESIP_MCP_ALLOW": "+1555*,sip:*@lab.example.com"})
    assert not s.allows(uri)


def test_allowlist_ignores_parameters_and_case_of_the_host():
    s = Settings.from_env({**BASE, "BARESIP_MCP_ALLOW": "sip:*@Lab.Example.com"})
    assert s.allows("sip:x@lab.example.com;transport=tcp")


@pytest.mark.parametrize("to", ["sip:a@b?Route=%3Csip:evil%3E", "sip:a@b@c", "sip:@host", "a b"])
def test_destinations_that_are_not_one_plain_address(to):
    with pytest.raises(SettingsError, match="not a SIP address"):
        Settings.from_env(BASE).target_uri(to)


def test_number_patterns_match_the_registrar_written_as_a_uri():
    s = Settings.from_env(
        {
            **BASE,
            "SIP_REGISTRAR": "sip:Proxy.example.com;transport=tls",
            "BARESIP_MCP_ALLOW": "2???",
        }
    )
    assert s.allows("sip:2001@proxy.example.com")
