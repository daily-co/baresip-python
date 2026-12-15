#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The server's settings, read from environment variables.

The MCP client that starts the server passes these in its configuration,
so nothing secret travels through a tool call.
"""

import fnmatch
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_STUN_SERVER = "stun:stun.l.google.com:19302"


def _default_recordings() -> Path:
    # Per user: the temp directory is shared on Linux.
    return Path(tempfile.gettempdir()) / f"baresip-mcp-{os.getuid()}"


class SettingsError(ValueError):
    """A setting is missing or does not make sense."""


@dataclass(frozen=True)
class Settings:
    """Everything the server is configured with.

    Parameters:
        user: The SIP account's user name (``SIP_USER``).
        password: Its password (``SIP_PASSWORD``). Never shown in output.
        domain: Its SIP domain (``SIP_DOMAIN``).
        registrar: An outbound proxy to register and call through, when it is
            not the domain itself (``SIP_REGISTRAR``).
        transport: ``udp``, ``tcp`` or ``tls`` (``SIP_TRANSPORT``).
        reg_interval: Seconds between registrations; 0 for a SIP trunk that
            takes no registration (``SIP_REG_INTERVAL``).
        auth_user: The login name when it differs from ``user``
            (``SIP_AUTH_USER``).
        stun_server: The STUN server used to find this machine's public
            address, or None for none (``BARESIP_MCP_STUN``: ``off``, or a
            ``stun:host:port`` URI).
        net_interface: The local address to use (``BARESIP_MCP_INTERFACE``),
            such as ``127.0.0.1`` for a SIP server on this machine.
        allow: Patterns a destination must match (``BARESIP_MCP_ALLOW``,
            comma-separated); empty allows any destination.
        max_call_s: Seconds after which any call is hung up
            (``BARESIP_MCP_MAX_CALL_SECS``).
        max_calls: Calls at once (``BARESIP_MCP_MAX_CALLS``); more incoming
            calls are answered busy.
        recordings: The folder recordings are written to
            (``BARESIP_MCP_RECORDINGS``).
    """

    user: str
    password: str = field(repr=False)
    domain: str
    registrar: str | None = None
    transport: str = "udp"
    reg_interval: int = 600
    auth_user: str | None = None
    stun_server: str | None = DEFAULT_STUN_SERVER
    net_interface: str | None = None
    allow: tuple[str, ...] = ()
    max_call_s: int = 3600
    max_calls: int = 2
    recordings: Path = field(default_factory=_default_recordings)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        """Read the settings from the environment.

        Args:
            env: The variables to read; ``os.environ`` when omitted.

        Raises:
            SettingsError: a required variable is missing or a value is invalid.
        """
        env = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = env.get(name, "").strip()
            return value or None

        def number(name: str, default: int, minimum: int) -> int:
            raw = get(name)
            if raw is None:
                return default
            try:
                value = int(raw)
            except ValueError:
                raise SettingsError(f"{name} must be a whole number, not {raw!r}") from None
            if value < minimum:
                raise SettingsError(f"{name} must be at least {minimum}")
            return value

        missing = [n for n in ("SIP_USER", "SIP_PASSWORD", "SIP_DOMAIN") if not get(n)]
        if missing:
            raise SettingsError(
                f"Missing {', '.join(missing)}: set them in the MCP client's configuration "
                "for this server, then restart it."
            )

        transport = (get("SIP_TRANSPORT") or "udp").lower()
        if transport not in ("udp", "tcp", "tls"):
            raise SettingsError(f"SIP_TRANSPORT must be udp, tcp or tls, not {transport!r}")

        stun = get("BARESIP_MCP_STUN")
        if stun is None:
            stun_server = DEFAULT_STUN_SERVER
        elif stun.lower() in ("off", "no", "none", "0", "false"):
            stun_server = None
        else:
            stun_server = stun if stun.startswith(("stun:", "stuns:")) else f"stun:{stun}"

        allow = tuple(p.strip() for p in (get("BARESIP_MCP_ALLOW") or "").split(",") if p.strip())
        recordings = get("BARESIP_MCP_RECORDINGS")

        return cls(
            user=get("SIP_USER"),
            password=get("SIP_PASSWORD"),
            domain=get("SIP_DOMAIN"),
            registrar=get("SIP_REGISTRAR"),
            transport=transport,
            reg_interval=number("SIP_REG_INTERVAL", 600, 0),
            auth_user=get("SIP_AUTH_USER"),
            stun_server=stun_server,
            net_interface=get("BARESIP_MCP_INTERFACE"),
            allow=allow,
            max_call_s=number("BARESIP_MCP_MAX_CALL_SECS", 3600, 1),
            max_calls=number("BARESIP_MCP_MAX_CALLS", 2, 1),
            recordings=Path(recordings).expanduser() if recordings else _default_recordings(),
        )

    @property
    def recordings_shared(self) -> bool:
        """Whether recordings go to the default folder in the shared temp directory."""
        return self.recordings == _default_recordings()

    def target_uri(self, to: str) -> str:
        """Turn a destination as a person writes it into a SIP URI.

        ``sip:`` and ``sips:`` URIs are kept; ``name@host`` gains ``sip:``;
        anything else (an extension or a phone number) is a user at this
        account's domain.

        Raises:
            SettingsError: the destination is not one plain SIP address: it
                carries URI headers (``?``), names a second ``@``, or has no user.
        """
        to = to.strip()
        if to.lower().startswith(("sip:", "sips:")):
            uri = to
        elif "@" in to:
            uri = f"sip:{to}"
        else:
            uri = f"sip:{to}@{self.domain}"
        if split_uri(uri) is None:
            raise SettingsError(
                f"{to!r} is not a SIP address this phone can call: write a number, an extension, "
                "user@host or a sip: URI, with no '?' headers."
            )
        return uri

    def allows(self, uri: str) -> bool:
        """Whether the allowlist lets this server call or transfer to ``uri``.

        A pattern with an ``@`` is matched against the address without its
        parameters (``sip:*@pbx.example.com``); ``*`` never reaches past the
        ``@``, so it matches users, and the host must match as written. A
        pattern without one (``+1555*``, ``2???``) is matched against the user,
        and only on this account's own server. An empty allowlist allows all.
        """
        if not self.allow:
            return True
        parts = split_uri(uri)
        if parts is None:
            return False
        scheme, user, host = parts
        own_hosts = {_host(self.domain), _host(self.registrar or "")}
        for pattern in self.allow:
            if "@" in pattern:
                p_addr, p_host = pattern.rsplit("@", 1)
                p_scheme, _, p_user = p_addr.rpartition(":")
                if (
                    (p_scheme or "sip") == scheme
                    and p_host.lower() == host
                    and fnmatch.fnmatchcase(user, p_user)
                ):
                    return True
            elif host in own_hosts and fnmatch.fnmatchcase(user, pattern):
                return True
        return False


_URI = re.compile(r"^(sips?):([^@;?:<>\s]+)@([^@;?<>\s]+)(;[^@?<>\s]*)?$", re.IGNORECASE)


def split_uri(uri: str) -> tuple[str, str, str] | None:
    """A SIP URI's scheme, user and host (with any port), or None.

    None for anything but one plain address: no ``?`` headers, one ``@``,
    parameters only after the host.
    """
    m = _URI.match(uri.strip())
    if m is None:
        return None
    return m[1].lower(), m[2], m[3].lower()


def _host(value: str) -> str:
    """The host (with any port) of a domain or proxy setting, lower-cased.

    ``SIP_REGISTRAR`` may be written as a URI, such as
    ``sip:proxy.example.com;transport=tls``.
    """
    value = value.strip().lower()
    for prefix in ("sips:", "sip:"):
        value = value.removeprefix(prefix)
    return value.split(";", 1)[0].strip("<>")
