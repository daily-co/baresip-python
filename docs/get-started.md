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
Examples 11, 12 and 13 need no server. The others call through a SIP server: your own account, as
below, or the local test switch, which runs from a clone (the
[first tutorial](tutorials/calls.md) starts it).

Example 12 needs no SIP account at all: a bot, a caller and an agent run in one process on
loopback, and the bot transfers the caller by bridging two calls:

```sh
uv run https://raw.githubusercontent.com/daily-co/baresip-python/main/examples/12_bridged_transfer.py
```

The first run downloads the wheel, and Python too if the machine has no version uv can use. It
prints each step of the transfer and a few seconds later ends with:

```text
bot: caller's call closed (remote_hangup), agent's call closed (local_hangup)
```

Example 06 is a softphone on the speakers and microphone of a desktop or laptop (use a headset:
there is no echo cancellation). With `SIP_DIAL` it calls that address; without it, it registers and answers the
first call that comes in:

```sh
SIP_USER=alice SIP_PASS=secret SIP_DOMAIN=sip.example.com SIP_DIAL=sip:bob@sip.example.com \
  uv run https://raw.githubusercontent.com/daily-co/baresip-python/main/examples/06_softphone.py
```

The examples that use a SIP server read `SIP_USER`, `SIP_PASS` and `SIP_DOMAIN`, and default to
the local test switch described below. Given any other domain, they turn on STUN, so that audio
gets through a home or office router, and they call only the addresses you name (`SIP_DIAL`,
`TRANSFER_TO`). Each one's docstring lists what it takes. When something fails, they print one
line that says what to check; [Troubleshooting](#troubleshooting) has more on each.

The rest of this page is about the repository: building it from source, the local FreeSWITCH
test switch, and the thirteen examples, which are the tutorial.

<!-- readme: Quick start -->

<!-- readme: Platform support -->

## Troubleshooting

Each heading is the message you see, or its start.

### `No solution found when resolving` ... `no wheels with a matching platform tag`

pip says `No matching distribution found for baresip-python`. The machine is one the wheels do
not cover; [Platform support](#platform-support) lists those they do. On Windows, run Python in
WSL2. On Alpine Linux, use a glibc-based image such as `python:3.13-slim`. macOS 14 and earlier
are not covered.

### `No solution found when resolving` ... `no wheels with a matching Python ABI tag`

uv chose a Python version the wheels are not built for. Name one they are, for example
`uv run --python 3.13 examples/02_dial.py`.

### `could not register with` ... `(no registration outcome within 10 s)`

Nothing answered at that address. For the local test switch: is it running? `docker ps` lists
`baresip-bench-freeswitch` while it is, and `make bench-up` starts it. For a provider: check the
host and port in `SIP_DOMAIN`, that a firewall lets SIP out (UDP port 5060 by default), and
whether the provider expects TCP or TLS rather than UDP (`Account(transport=...)`).

### `could not register with` ... `403 Forbidden`

The server refused the login: check `SIP_USER` and `SIP_PASS`. A `401` or `407` that repeats
means the same. Some providers log in with a username that differs from the address; that is
`Account(auth_user=...)`, covered in [SIP trunks](TRUNKS.md).

### `could not register with` ... `Destination address required [39]`

The host name in `SIP_DOMAIN` does not resolve: check its spelling, and that the machine can
look it up.

### `no audio arrived from the far end`

The call connected but none of the far end's audio reached this machine. Behind a router, the
far end sends audio to an address the router does not forward. The examples turn on STUN for
any domain but the local test switch, which finds the router's public address and fixes most
home and office networks. STUN cannot help behind a symmetric NAT (cloud NAT gateways, some
corporate networks). There, either the far end has to send audio back to wherever it receives
it from (Twilio calls this Symmetric RTP), or the call needs a TURN relay
(`extra_params=("medianat=turn", ...)`). A firewall that drops incoming UDP has the same effect.

### `NoLocalAddressError: no local address toward 127.0.0.1`

The SIP stack leaves loopback out of the addresses it uses unless told otherwise, and the
target is on this machine: start the runtime with `Config(net_interface="127.0.0.1")`. The
examples do that by themselves for a domain on `127.x` or `localhost`.

### `the bench's certificate is self-signed`, or `the server's certificate was not accepted`

Over TLS the server's certificate is checked. For the local test switch, set
`SIP_CA_FILE=bench/certs/cert.pem`; `make bench-up` creates it. For a server with a private
certificate authority, point `SIP_CA_FILE` at that authority's certificate.

### `make bench-up`: `Cannot connect to the Docker daemon`

Docker is installed but not running: start Docker Desktop, or the Docker service on Linux.

### `make bench-up`: `port is already allocated`

Something else on the machine already uses one of the test switch's ports, often a test switch
started from another clone: `docker ps` shows it, and `make bench-down` in that clone stops it.
The port can be moved (`BENCH_SIP_PORT`), but then hang-ups and other requests within a call
go astray, as the [bench README](https://github.com/daily-co/baresip-python/blob/main/bench/README.md)
explains; freeing the port is the better fix.

### `this machine has no sound card`

Example 06 plays the call on a sound card, and a Linux server or container usually has none.
Examples 03 and 04 handle the call's audio without one.

### Calls reach the wrong program

Two programs registered as the same user both receive that user's calls, and the switch gives
each call to whichever answers first. Give each program its own account (`SIP_USER=1002`).

