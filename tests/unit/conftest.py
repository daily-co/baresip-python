#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Shared fixtures."""

import itertools
import logging

import pytest


@pytest.fixture(autouse=True)
def reset_runtime_class():
    """Tests exercise death and poisoning; reset the process-level guards
    so each test starts from a clean slate."""
    yield
    try:
        from baresip.runtime import Runtime
    except ImportError:
        return  # no built extension; nothing to reset
    Runtime._active = None
    Runtime._process_poisoned = False


_LOCAL_PORTS = itertools.count(15320)


class SentInvites(logging.Handler):
    """The INVITEs the stack sent, as its SIP trace logged them."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.sent: list[str] = []

    def emit(self, record):
        message = record.getMessage()
        if message.startswith("TX ") and "\nINVITE sip:" in "\n" + message.split("\n", 1)[-1]:
            self.sent.append(message.split("\n", 1)[-1])


@pytest.fixture
async def local_stack():
    """One runtime on a known local port, for calls between its own agents.

    Yields ``(agent, own, invites)``: ``await agent(user, **account)``
    creates an unregistered user agent, ``own`` is the ``host:port`` its
    calls are dialled to, and ``invites.sent`` holds the INVITEs sent.
    """
    from baresip import Account, Config
    from baresip.runtime import Runtime
    from baresip.ua import UserAgent

    own = f"127.0.0.1:{next(_LOCAL_PORTS)}"
    invites = SentInvites()
    logger = logging.getLogger("baresip")
    level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(invites)
    runtime = Runtime()
    await runtime.start(
        Config(
            net_interface="127.0.0.1",
            max_concurrent_calls=None,
            sip_trace=True,
            extra_config_text=f"sip_listen {own}\n",
        )
    )

    async def agent(user: str, **account):
        return await UserAgent.create(
            runtime, Account(user=user, password="", domain=own, reg_interval=0, **account)
        )

    try:
        yield agent, own, invites
    finally:
        await runtime.close()
        logger.removeHandler(invites)
        logger.setLevel(level)
