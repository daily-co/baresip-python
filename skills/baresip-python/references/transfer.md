# Hold, transfer and bridging

SIP transfer has surprises that an API cannot hide without breaking bots on real switches.
Read the whole of this before writing transfer code.

## Hold and resume

```python
await call.hold()
await call.resume()
```

Both work on established calls only, and return once the re-INVITE is sent. `call.is_on_hold`
is your own hold; `call.remote_on_hold` is the far end's, delivered as `CALL_HOLD` and
`CALL_RESUME` events. If the far end re-INVITEs at the same moment, `hold()` raises a
`BaresipError` saying so and a short retry succeeds. A hold can replace the call's audio
streams, so code reading or writing `call.audio` must expect `AudioRestarted` and simply
carry on.

## Blind transfer (cold transfer)

```python
from baresip import TransferFailed

await call.hold()                       # the caller should not hear the bot meanwhile
try:
    await call.transfer(
        "sip:support@pbx.example.com",
        headers={"User-to-User": "56a390f3d2b7310023a2;encoding=hex", "X-Case": "1234"},
    )
    # Returned normally: the transfer worked and this call is now closed.
except TransferFailed as exc:
    print("transfer refused:", exc)    # the call is still up; take it off hold
    await call.resume()
```

- **Success closes your call.** The far end reports that its new call was answered, and the
  stack leaves the old one. Do not hang up or touch the call after `transfer()` returns.
- **Success is whatever the far end reports.** A switch that carries out the transfer itself
  (FreeSWITCH, most PBXs) reports success as soon as it takes the transfer over, so
  `transfer()` returns and your call closes even when the target then turns out busy; the
  caller hears that from the switch. `TransferFailed` comes when the far end refuses the
  request or reports that its new call failed, as a phone or another baresip-python agent
  does.
- **One transfer at a time** per call; a second while one is pending raises.
- **A switch must be bridging the call.** FreeSWITCH and most PBXs answer a transfer request
  with 403 for a call they are not bridging, so a bot that answers a call and transfers it
  straight away fails. The caller has to reach the bot through the switch.
- **Context:** the `headers` ride on the transfer target. `User-to-User` is the standard one
  that contact-center platforms read, usually hex ending in `;encoding=hex`. Whether they
  reach the agent is the far end's choice: FreeSWITCH drops them unless its dialplan forwards
  them.

## Attended transfer (warm or consultative transfer)

```python
consult = await ua.dial("sip:agent@pbx.example.com")
await consult.wait_established()
# ...talk to the agent on `consult` while the caller waits on hold...
await call.attended_transfer(consult)   # joins the caller and the agent, drops you
```

It holds both calls and sends the REFER, whether or not the far end advertises
`Supported: replaces`. On success it ends both of your calls: if the target treated the
transfer as a new call, the method hangs up the consultation call itself. A far end that
refuses raises `TransferFailed`, with both calls still up, on hold. Two calls at once is the
default `max_concurrent_calls=2`; leave room if the bot also takes other calls.

## Bridging: when the far end will not transfer

```python
second = await ua.dial("sip:agent@example.com")
await second.wait_established()
await first.bridge(second)              # each far end now hears the other
first.on_dtmf(lambda d: asyncio.get_running_loop().create_task(second.send_dtmf(d.digit)))
```

The audio stays in the native layer, across codecs and encryption, and your code reads and
writes nothing on either call meanwhile (`AudioBridged` if it tries). You stay in the path:
keep the process alive, forward DTMF if needed, and hang up one call when the other closes.
`call.unbridge()` ends it.

## When the far end asks you to transfer

A far end's REFER arrives as a `TransferRequest`. `UserAgent.create(..., transfer_policy=...)`
decides what happens: `"manual"` (default), `"auto"` or `"reject"`. Manual is the default
because a REFER instructs your agent to place a call, possibly to a premium-rate number.

```python
def on_request(req):                    # a plain function
    loop.create_task(decide(call, req))

async def decide(call, req):
    if req.target.endswith("@pbx.example.com"):
        await call.accept_transfer()    # dials the target; this call closes when it answers
    else:
        await call.reject_transfer()    # the call stays up

loop = asyncio.get_running_loop()
call.on_transfer_request(on_request)
```

With `"manual"` the application must decide: an ignored request leaves the call parked and
the far end gives up after about a minute. `req.headers` holds the context attached to the
target; `accept_transfer()` carries its `User-to-User` and `X-` headers onto the new call.

The agent a call is transferred *to* reads that context with
`Config(expose_headers=["User-to-User", "X-Case"])` and then `call.headers`.

Example 11 in the repository runs a transfer with context with all three parties in one
process and no server; example 07 is a warm transfer and example 12 a bridged one.
