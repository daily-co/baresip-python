---
title: Get started with SIP calls in Python
description: >-
  Install baresip-python, start the local FreeSWITCH test switch, and run the examples:
  registration, outbound and inbound calls, PCM audio, DTMF, transfers, video and SRTP.
---

# Get started

`pip install baresip-python` is all a program needs: the wheel contains the SIP stack, so there
is no baresip to install and nothing to compile. This registers an account, calls a number,
keeps the call up for five seconds and hangs up:

```python
import asyncio

from baresip import Account, Runtime, UserAgent


async def main():
    runtime = Runtime()  # one per process; it owns the SIP thread
    await runtime.start()
    try:
        account = Account(user="alice", password="secret", domain="sip.example.com")
        ua = await UserAgent.create(runtime, account)
        await ua.register()
        call = await ua.dial("sip:bob@sip.example.com")
        await call.wait_established()  # raises CallBusy, CallDeclined, ... on a refusal
        await asyncio.sleep(5)
        await call.hangup()
    finally:
        await runtime.close()


asyncio.run(main())
```

## Run an example without installing anything

With [uv](https://docs.astral.sh/uv/) on the machine, an example runs straight from GitHub.
Each example names the package it needs in its first lines, so uv fetches the wheel into its
cache and runs the file; nothing is installed into your Python, and no clone is needed.

Example 12 needs no SIP account at all: a bot, a caller and an agent run in one process on
loopback, and the bot transfers the caller by bridging two calls:

```sh
uv run https://raw.githubusercontent.com/daily-co/baresip-python/main/examples/12_bridged_transfer.py
```

Example 06 is a softphone on your speakers and microphone (use a headset: there is no echo
cancellation). With `SIP_DIAL` it calls that address; without it, it registers and answers the
first call that comes in:

```sh
SIP_USER=alice SIP_PASS=secret SIP_DOMAIN=sip.example.com SIP_DIAL=sip:bob@sip.example.com \
  uv run https://raw.githubusercontent.com/daily-co/baresip-python/main/examples/06_softphone.py
```

The examples that use a SIP server read `SIP_USER`, `SIP_PASS` and `SIP_DOMAIN`, and each one's
docstring lists anything else it takes.

The rest of this page is about the repository: building it from source, the local FreeSWITCH
test switch, and the twelve examples, which are the tutorial.

<!-- readme: Quick start -->

<!-- readme: Platform support -->
