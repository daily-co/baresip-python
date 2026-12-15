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
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_STUN_SERVER = "stun:stun.l.google.com:19302"


def _default_recordings() -> Path:
    return Path(tempfile.gettempdir()) / "baresip-mcp"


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

    def target_uri(self, to: str) -> str:
        """Turn a destination as a person writes it into a SIP URI.

        ``sip:`` and ``sips:`` URIs are kept; ``name@host`` gains ``sip:``;
        anything else (an extension or a phone number) is a user at this
        account's domain.
        """
        to = to.strip()
        if to.lower().startswith(("sip:", "sips:")):
            return to
        if "@" in to:
            return f"sip:{to}"
        return f"sip:{to}@{self.domain}"

    def allows(self, uri: str) -> bool:
        """Whether the allowlist lets this server call or transfer to ``uri``.

        Each pattern (``*`` and ``?`` wildcards) is matched against the whole
        URI and against its user part, so ``+1555*`` and
        ``sip:*@pbx.example.com`` both work. An empty allowlist allows all.
        """
        if not self.allow:
            return True
        user = uri.split(":", 1)[-1].split("@", 1)[0]
        return any(fnmatch.fnmatchcase(uri, p) or fnmatch.fnmatchcase(user, p) for p in self.allow)
