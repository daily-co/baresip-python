# Troubleshooting

Each entry starts with what the program shows.

## Installing

**`No matching distribution found for baresip-python`, or uv's `no wheels with a matching
platform tag`.** The machine is one the wheels do not cover: Windows (use WSL2), Alpine or
another musl Linux (use a glibc image such as `python:3.13-slim`), macOS 14 or earlier.

**uv's `no wheels with a matching Python ABI tag`.** uv picked a Python the wheels are not
built for (they cover CPython 3.11 to 3.15). Name one: `uv run --python 3.13 script.py`.

## Registering

**`RegistrationError` ... `no registration outcome within 10 s`.** Nothing answered. Check the
host and port in `domain`, that a firewall lets SIP out (UDP 5060 by default), and whether the
provider wants TCP or TLS (`Account(transport=...)`).

**`RegistrationError` with status 401, 403 or 407.** The server refused the login: check user
and password. Some providers log in with a name that differs from the address user:
`Account(auth_user=...)`.

**`RegistrationError` ... `Destination address required [39]`.** The host name in `domain`
does not resolve.

**`RegistrationError` straight away on a trunk account.** `reg_interval=0` accounts never
register; do not call `register()` on them.

## Calling

**`NoLocalAddressError: no local address toward 127.0.0.1`.** The stack leaves loopback out
unless told otherwise: `Config(net_interface="127.0.0.1")`.

**`CallBusy`, `CallDeclined`, `CallFailed` with a status.** Ordinary telephony outcomes of an
outgoing call, raised by `wait_established()`. `CallTimeout` means nobody answered within its
`timeout`. Catch `CallFailed` to handle them all.

**Incoming calls are refused with 486 and the callback never runs.** The runtime is at
`Config(max_concurrent_calls=...)`, 2 by default. Raise it or pass `None`.

**`DrainingError` from `dial()`.** `runtime.drain()` was called; the runtime takes no new calls.

**Calls reach the wrong program.** Two programs registered as the same user both receive its
calls, and the switch gives each call to whichever answers first. Give each its own account.

## Audio

**The call connects but none of the far end's audio arrives** (`call.final_stats.rx_packets`
is 0). NAT. Add `extra_params=("medianat=stun", "stunserver=stun:stun.l.google.com:19302")` to
the account. Behind a symmetric NAT (cloud NAT gateways) STUN is not enough: turn on the
trunk's Symmetric RTP, or use TURN. See connecting.md.

**The far end hears silence or choppy audio from the bot.** Writes are not paced: `write()`
drops what does not fit, and the stack sends silence when the buffer runs dry. Write in a loop
that sleeps about 20 ms and advances by the count `write()` returns. Also check the PCM matches
`call.audio.info()`: 16-bit little-endian at `tx_sample_rate` and `tx_channels`.

**`AudioNotActive` right after `answer()` or `dial()`.** Both return before the call is set
up. `await call.wait_established()` first.

**`AudioNotActive` later in the call.** The call ended. Stop reading and writing.

**`AudioRestarted`.** A hold or renegotiation replaced the streams. Retry the operation; it
binds to the new ones.

**`AudioBridged`.** The call is bridged to another; its audio belongs to the bridge until
`unbridge()`.

**`this machine has no sound card`.** A hardware driver (`coreaudio`, `alsa`) was configured on
a server or container. Use `aumem` (the default) or `aufile`.

## Callbacks

**A callback runs but nothing in it happens, and Python warns `coroutine ... was never
awaited`.** The callback is `async def`. Listener callbacks are called, never awaited. Make it
a plain function that puts the object on an `asyncio.Queue`, or that calls
`asyncio.get_running_loop().create_task(...)`.

## Transfers

**`TransferFailed` with 403 from FreeSWITCH or a PBX.** The switch is not bridging the call:
it refuses to transfer a call that reached the bot directly. The caller must come through the
switch.

**The call vanished after `transfer()`.** That is success: a completed transfer closes the call.

## TLS

**`NoCaCertificatesError`.** No CA certificates were found. Install `certifi`, or set
`SSL_CERT_FILE`.

**Registration fails with `self-signed certificate` or `hostname mismatch`.** The server's
certificate was rejected. For a private CA, set `SIP_CA_FILE` to its PEM file before the
runtime starts.

## Ending calls

**`close_reason` says `Connection reset by peer`.** That is the stack's text for an ordinary
remote hang-up. `call.close_cause` (`remote_hangup`, `timeout`, ...) is the field to branch on.

**A call never ends after the far end disappears.** Set `Config(rtp_timeout=30)`, or
`call.set_rtp_timeout(30)` per call.

## Seeing the SIP messages

`Config(sip_trace=True)` logs every SIP message under the logger `baresip.native.sip` at DEBUG.
Configure Python logging to show it, for example
`logging.basicConfig(level=logging.DEBUG)`. Records carry `sip_call_id` in `extra`.
