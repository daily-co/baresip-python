# Connecting: accounts, trunks, NAT, TLS and SRTP

## The `Account` fields that matter

| Field | Default | What it is for |
|---|---|---|
| `user`, `domain`, `password` | required | The SIP identity `user@domain` and its password. `domain` may carry a port: `"sip.example.com:5080"`. |
| `transport` | `"udp"` | `"tcp"` or `"tls"` when the provider asks for it. |
| `reg_interval` | `600` | Seconds between registrations; `0` means never register (a trunk). |
| `auth_user` | `None` (= `user`) | The digest login when it differs from the address user. |
| `registrar` | `None` | An outbound proxy to register through when it is not `domain` itself: a host, `host:port` or `sip:` URI. |
| `audio_codecs` | `("pcmu", "pcma")` | G.711 by default. `"opus"`, `"g722"`, `"amr"`, `"amr-wb"` and L16 (`"L16/16000/1"`) are bundled too; order is preference. |
| `dtmf_mode` | `"rtpevent"` | `"info"` sends SIP INFO; `"auto"` lets the stack choose. |
| `media_encryption` | `"none"` | `"srtp"` requires SRTP both ways. |
| `display_name` | `None` | The name shown beside the caller's address. |
| `extra_params` | `()` | Raw baresip account parameters, such as the STUN settings below. |

AMR (`"amr"`, `"amr-wb"`) needs no other setting: the packing and the bitrates follow the far
end's SDP. A codec mode request (CMR) from the far end is ignored: the bitrate does not change
during a call. To limit the bitrate, the far end sends `mode-set` in its SDP.

`Config(expose_headers=["X-Customer-Id", ...])` lists the received headers an application
wants to read; they then appear in `call.headers` on incoming calls.

## Registering, or a trunk without registration

**Endpoint style** (a PBX extension, a hosted PBX, Twilio SIP Domains): an ordinary account,
`await ua.register()`, then dial and answer. Re-registration is automatic.

**Trunk style** (Twilio Elastic SIP Trunking and other "origination URI" products): no
registration exists. Dial-out through the trunk (the provider's *termination*) works at once;
dial-in from the phone number (*origination*) arrives because the provider sends it to an
address you configure.

```python
account = Account(
    user="+15551230000",          # what the From and Contact addresses carry
    domain="my-trunk.example.com",
    password="...",
    auth_user="acct_7f3a",        # the credential-list username, when it differs
    reg_interval=0,               # never register; dial() works at once
)
```

`register()` on such an account fails fast with `RegistrationError`. Dial-out INVITEs are still
digest-challenged and answered with the account's credentials. Dial-in calls arrive only
because the provider is configured with this machine's address, so the process must be
reachable where the provider sends them. A provider document that says "registration not
supported" or asks for an "origination URI" means this shape.

## NAT: when the call connects but no audio arrives

Behind a home or office router the far end sends audio to an address the router does not
forward. STUN finds the router's public address and fixes most such networks:

```python
Account(..., extra_params=("medianat=stun", "stunserver=stun:stun.l.google.com:19302"))
```

STUN cannot help behind a symmetric NAT (cloud NAT gateways, some corporate networks). There,
either the far end must send audio back to wherever it receives it from (Twilio calls this
Symmetric RTP, a trunk setting) or the call needs a TURN relay (`medianat=turn` with a TURN
server in `extra_params`). A firewall that drops incoming UDP looks the same.

Keepalives that hold the signalling path open through a NAT are sent automatically. Some
services close a call's TCP or TLS connection anyway (Twilio does); behind a NAT their BYE
cannot then arrive, so set `Config(rtp_timeout=30)` to end calls whose audio stops.

A target on the same machine (`127.0.0.1`, a local test switch) needs
`Config(net_interface="127.0.0.1")`, or dialing raises `NoLocalAddressError`. On a machine
with several interfaces, `net_interface` also picks which one SIP uses.

## TLS and SRTP

```python
Account(..., transport="tls", media_encryption="srtp")
```

TLS verifies the server's certificate against the system CA store (`SSL_CERT_FILE`,
`SSL_CERT_DIR`, Python's defaults, then `certifi`). For a server with a private CA, set the
environment variable `SIP_CA_FILE` to that CA's PEM file before the runtime starts. With no CA
certificates at all, a TLS account raises `NoCaCertificatesError`. There is no switch to turn
verification off.

| `media_encryption` | Calls placed | Calls received |
|---|---|---|
| `"none"` | unencrypted | follow the caller: SRTP when it offers SRTP |
| `"srtp"` | SRTP, required | SRTP only; an unencrypted offer is refused with 488 |

SRTP keys travel in the call setup (SDES), so use TLS with `"srtp"`; the runtime warns if not.
`call.media_encrypted` says what a call got.

## Custom headers

```python
call = await ua.dial(uri, headers={"P-Asserted-Identity": "<sip:+15551230000@trunk.example.com>"})
await call.reject(status=503, headers={"Retry-After": "30"})
await call.hangup(headers={"Reason": 'Q.850;cause=16;text="resolved"'})
await call.set_hangup_headers({"X-Queue": "sales"})  # for whatever ends the call later
```

The `200 OK` of `answer()` and the automatic `100 Trying` cannot carry custom headers.
Headers that define the call itself (From, To, Call-ID, Via, Contact and similar) are refused.
