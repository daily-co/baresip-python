# baresip-mcp

<!-- mcp-name: io.github.daily-co/baresip-mcp -->

[![Baresip MCP server](https://mcprush.com/badge/baresip-mcp/card.svg)](https://mcprush.com/to/baresip-mcp?ref=badge)

A phone line your AI assistant can use to test your voice app. baresip-mcp is an
[MCP](https://modelcontextprotocol.io) server that places and answers real SIP calls on your own
SIP account or trunk: it plays test tones and WAV files into a call, records what comes back, and
presses keys. It runs on your machine and is built on
[baresip-python](https://github.com/daily-co/baresip-python).

Ask your assistant things like:

- "Call sip:bot@voice.example.com, wait for it to speak, and tell me how long it took to answer."
- "Call the IVR on extension 2000, press 1 then 3, and record each prompt."
- "Call our Twilio trunk's test number, play a tone, and check that audio comes back."
- "Wait for a call, answer it, and tell me which keys the caller presses."

The assistant cannot understand speech through this server: it learns *when* there was sound and
*how much*, and it can find pure tones and their frequencies. The recordings are WAV files you can
listen to.

## Add it to your assistant

You need [uv](https://docs.astral.sh/uv/) and a SIP account (a user, password and domain from your
PBX or SIP provider). The server runs on Linux and on macOS 15 or later; on Windows, run it in
WSL2.

**Claude Code:**

```
claude mcp add phone -e SIP_USER=1001 -e SIP_PASSWORD=secret -e SIP_DOMAIN=pbx.example.com -- uvx baresip-mcp
```

**Claude Desktop** (`claude_desktop_config.json`) **and Cursor** (`~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "phone": {
      "command": "uvx",
      "args": ["baresip-mcp"],
      "env": {
        "SIP_USER": "1001",
        "SIP_PASSWORD": "secret",
        "SIP_DOMAIN": "pbx.example.com"
      }
    }
  }
}
```

## Settings

Everything is set with environment variables, in the assistant's configuration as above.

| Variable | Default | Meaning |
|---|---|---|
| `SIP_USER`, `SIP_PASSWORD`, `SIP_DOMAIN` | required | The SIP account. |
| `SIP_REGISTRAR` | the domain | An outbound proxy to register and call through. |
| `SIP_TRANSPORT` | `udp` | `udp`, `tcp` or `tls`. |
| `SIP_REG_INTERVAL` | `600` | Seconds between registrations. `0` for a SIP trunk that takes no registration: calls go out at once, and incoming calls arrive where the provider sends them. |
| `SIP_AUTH_USER` | the user | The login name, when the provider gives one separate from the user. |
| `BARESIP_MCP_STUN` | Google's public STUN server | How the phone finds its public address behind NAT, so calls from a laptop carry audio. `off` for a SIP server on your own network, or `host:port` for another STUN server. |
| `BARESIP_MCP_INTERFACE` | automatic | The local address to use, such as `127.0.0.1` for a SIP server on this machine. |
| `BARESIP_MCP_ALLOW` | any destination | Comma-separated patterns every call and transfer must match, with `*` and `?` wildcards. A pattern with an `@`, such as `sip:*@pbx.example.com`, names the host exactly; its wildcards match only the user. A pattern without one, such as `+1555*` or `2???`, matches numbers and extensions on the account's own server only. |
| `BARESIP_MCP_MAX_CALL_SECS` | `3600` | Every call is hung up after this. |
| `BARESIP_MCP_MAX_CALLS` | `2` | Calls at once. Further incoming calls are answered busy. |
| `BARESIP_MCP_RECORDINGS` | a `baresip-mcp-<user id>` folder in the temp directory, private to you | Where recordings are written. |
| `BARESIP_MCP_LOG` | `WARNING` | Log level. Logs go to stderr, which most assistants keep in a log file. |

The password is read only from the environment and never appears in a tool's result.

If a setting is wrong, the server still starts, and every tool answers with what to fix. Restart
the server after changing a setting.

## Tools

| Tool | What it does |
|---|---|
| `dial` | Calls a SIP URI, `user@host`, or an extension or number on the account's server, and waits for the outcome: answered, busy, declined, no answer or failed. Extra SIP headers can go on the INVITE, except those that decide where a call goes (`Route`, `To`, `Contact` and the like). |
| `answer` | Answers an incoming call. |
| `hangup` | Ends a call; returns how long it lasted and why it ended. |
| `send_dtmf` | Presses keypad keys. |
| `play_tone` | Plays a sine wave (1004 Hz by default; 200 to 3440 Hz on an ordinary phone call) and reports the tones that came back while it played. Dialing an echo service and hearing the same frequency back proves audio flows both ways. |
| `play_wav` | Plays a WAV file of any rate and format, up to 45 seconds. |
| `record_wav` | Records what the far end sends, for a set time or until it has spoken and gone quiet. Returns the file and what it holds: seconds of sound, when sound began, and any pure tones. |
| `transfer` | Hands a call over to another destination (a blind transfer). |
| `list_calls` | Every call since the server started. |
| `call_status` | One call's state, duration, keys received, and audio quality: packets, loss, jitter and round trip, from the far end's RTCP reports. |
| `wait_for_event` | Waits for the next event: a call coming in, ringing, answered, a key pressed, a call ended. |

Calls are named `c1`, `c2`, and so on. Tools that wait return within 55 seconds, inside the minute
many assistants allow a tool call, so the assistant splits longer jobs into several calls.

## Safety

Anyone who can direct your assistant can make calls on your SIP account, and some calls cost money:
premium-rate numbers, international destinations. Before connecting an account that can reach the
phone network:

- Prefer a test account, or one your provider limits to the destinations you test.
- Set `BARESIP_MCP_ALLOW` to the destinations you mean to call.
- Leave tool approval on in your assistant, so you see each call before it is placed. `dial`,
  `answer` and `transfer` are marked as reaching outside your machine.

A transfer request from the far end (a SIP REFER) is always refused, so a call cannot steer the
phone into calling somewhere else. Every call ends at `BARESIP_MCP_MAX_CALL_SECS`.

## Try it without a SIP account

The baresip-python repository has a FreeSWITCH test switch in Docker, with accounts 1001 to 1003
(password `bench1234`), an echo service on extension `9196` and a busy number on `9486`:

```
git clone https://github.com/daily-co/baresip-python.git
cd baresip-python && make bench-up
claude mcp add phone -e SIP_USER=1001 -e SIP_PASSWORD=bench1234 -e SIP_DOMAIN=127.0.0.1:15060 \
  -e BARESIP_MCP_STUN=off -e BARESIP_MCP_INTERFACE=127.0.0.1 -- uvx baresip-mcp
```

Then ask: "Call 9196, play a test tone, and tell me what came back."

## Built on baresip-python

Python wrappers for baresip, such as `baresipy` and `python-sip-client`, start a `baresip` program
that you install separately (for example `apt-get install baresip`) and drive it through its
console. The baresip-python wheels contain the stack: libre and libbaresip are statically linked
into the package. `pip install baresip-python` is the whole install, with no separate baresip, no
system SIP stack and no compiler.

That is why `uvx baresip-mcp` is the whole install here too. To write your own SIP program in
Python, see the [baresip-python docs](https://daily-co.github.io/baresip-python/). A coding
agent can load baresip-python's
[agent skill](https://github.com/daily-co/baresip-python/blob/main/skills/baresip-python/SKILL.md)
to write that program, then test it through this server.

## Develop

```
cd mcp
uv run --group dev pytest              # unit tests and the real-process test
make -C .. bench-up && uv run --group dev pytest -m bench   # real calls on the test switch
```

## License

BSD-2-Clause. Copyright (c) 2026, Daily.
