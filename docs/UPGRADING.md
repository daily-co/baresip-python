# Vendored dependencies and the upgrade policy

baresip-python statically bundles the [baresip](https://github.com/baresip/baresip) SIP stack
and its [libre](https://github.com/baresip/re) library as git submodules under `third_party/`.
They are never forked, and the submodule checkouts are never edited: a fix we need goes
upstream as a pull request, and we pick it up by bumping the pin. The one exception is a fix
upstream has declined or not yet released, which is carried as a patch file (see
[Carried patches](#carried-patches)).

## Currently pinned versions

| Submodule | Version | Commit |
|---|---|---|
| `third_party/re` | v4.14.0 | `7e18b65d09696a1b0418888d82be2e44e2917af6` |
| `third_party/baresip` | v4.14.0 | `96a5de241db5f6a57fab30e8b73f9f54bdf9be53` |

baresip and libre are released in lockstep; always bump both to the same version.

## Bump policy

1. **Release tags only.** Submodules are pinned to upstream release tags, never to `main` or
   arbitrary commits.
2. **Bump both together**, to matching versions, in a dedicated pull request that contains
   nothing else, apart from refreshing or dropping the carried patches the bump affects.
3. **The full test suite must pass before merging a bump** — unit and integration. The
   integration suite is not part of the per-push CI: run the `bench` workflow on the bump's
   branch, or `make bench-up` and `pytest -m bench tests/integration` locally. Pay
   particular attention to any test that guards against upstream enum or API changes: those
   exist precisely to catch silent breakage a version bump can introduce.
4. Read the upstream changelogs for both projects before bumping, with special attention to
   changes in the public API (`baresip.h`), the event enum, module behavior, and build-system
   requirements.

## Carried patches

The bundled libre and baresip are not identical to upstream's releases: the build applies the
patches under `third_party/patches/<library>/`, in name order, to a copy of the library staged
under the build prefix (`scripts/build_native.py`). The submodule checkout stays as upstream
released it. A patch that no longer applies fails the build, and
`tests/unit/test_carried_patches.py` applies every patch to the pinned commit.

| Patch | What it does | Why it is carried | Goes when |
|---|---|---|---|
| `re/0001-sip-sips-next-hop-over-tls.patch` | Sends a request whose next hop is a `sips:` URI over TLS; upstream refuses it with `ENOSYS`. | Flexisip (sip.linphone.org) Record-Routes with `sips:` and OpenAI's SIP endpoint answers with a `sips:` Contact, so without it no ACK, BYE or re-INVITE goes out on those paths. Upstream declined the change ([re#1647](https://github.com/baresip/re/pull/1647), [re#1659](https://github.com/baresip/re/issues/1659)). | Upstream accepts `sips:` next hops. |
| `re/0002-sipsess-warn-on-unsent-bye.patch` | Logs a warning when a session's BYE cannot be sent or is not delivered. | The error was dropped in three places, so a hang-up that never reached the far end left no trace. Offered upstream. | A release includes it. |
| `re/0003-sip-tls-prove-dialog-host-on-ip-next-hop.patch` | A request inside a call whose next hop is given by IP address, sent over a new TLS connection, accepts a server certificate valid for that address or for the host name the call was configured with. Upstream checks the address only. | Proxies Record-Route with a bare address and certificates name hosts, so once a call's connection had closed its BYE, re-INVITE or REFER was never sent. Not yet offered upstream. | A release verifies such a connection against the dialog's host. |
| `re/0004-sip-udp-keepalive.patch` | Sends a double CRLF every 15 seconds to each address a SIP request went to over UDP, for 65 minutes after the last one; a response starts none. Adds `sip_keepalive_udp_refresh()` to start or extend that for a live call. Keeps at most 32 addresses per socket; a new one replaces the one that ends first. | A NAT drops a UDP mapping after 30 to 120 seconds of silence, so a server's BYE on a quiet call, or a call to a registered account between refreshes, never arrived. Upstream keeps a UDP path alive only for a registration whose registrar asks for it (RFC 5626). | Upstream keeps the UDP path of a dialog and of a plain registration alive itself. |
| `re/0005-sip-tcp-tls-ping.patch` | Sends a double CRLF on every established TCP and TLS connection every 20 seconds, asking for no answer; sending it restarts the connection's idle timer, so this side closes no connection for being quiet. | A connection that receives nothing for 900 seconds is closed, and a NAT or far end may drop a quiet one sooner; a call's connection is quiet between the ACK and the BYE, so the far end's BYE was lost. Upstream's keepalive (RFC 5626) runs only for a registration whose registrar asks for it, and closes a connection whose peer does not reply. | Upstream keeps a dialog's connection alive itself, without requiring a reply. |
| `baresip/0001-amr-negotiate-per-call.patch` | Keeps AMR's packing per call, repeats the far end's `octet-align` and `mode-set` in what we send, follows a change of them in a re-INVITE, and leaves AMR out of an answer to an offer with `crc`, `robust-sorting` or `interleaving`. The decoder is given the far end's parameters. AMR always sends 20 ms packets, whatever `ptime` the far end asks for. The decoder plays every frame of a packet and drops one that is cut short. In `src/audio.c`, which every codec uses: an answer, and a later offer in the same call, gives the packet time of a codec that has its own, which L16 does too. | Upstream keeps the packing in the codec, which every call shares: one call's octet-aligned packing reached another call's offer, and an answer lacked the `octet-align=1` it has to repeat (RFC 4867, 8.3.1). With any other `ptime` nothing was sent, the decoder read past the end of a short packet, and bandwidth-efficient AMR-NB at 4.75, 5.15 and 7.95 kbit/s was sent one byte short. Not yet offered upstream. | A release negotiates AMR per call, sends at any offered `ptime`, and checks the length of what it decodes. |

The wheels also patch vo-amrwbenc, the AMR-WB encoder, which is not a submodule:
`scripts/build_vo_amrwbenc.sh` downloads the pinned release, applies the patches and builds it
for the Linux and macOS wheels, with `-fwrapv`, which the second patch needs. A build from
source links the machine's own copy, without them, unless that script was run first.

| Patch | What it does | Why it is carried | Goes when |
|---|---|---|---|
| `vo-amrwbenc/0001-keep-pulse-index-inside-its-array.patch` | Stops the encoder from writing past the end of an array at 23.05 and 23.85 kbit/s, which could change the encoded audio. | Speech with silent gaps is enough to cause it, and the wheels use 23.85 kbit/s unless the far end asks for less. Not yet offered upstream. | A release includes it. |
| `vo-amrwbenc/0002-saturate-in-the-high-pass-filter.patch` | Stops loud low-frequency audio from overflowing in the input filter. | Upstream's own fix ([b2226f5](https://github.com/mstorsjo/vo-amrwbenc/commit/b2226f5)), in no release yet. | A release follows 0.1.3. |

A patch is a standing cost: every bump has to check that it still applies and is still
needed. Add one only for a fix upstream has declined or not yet released, name its origin in
the patch's own header, and add a row here. When bumping, run the unit suite first: a patch
upstream has since made unnecessary or that no longer applies shows up there.

## Security updates for bundled libraries

Released wheels bundle OpenSSL, libopus, libvpx, opencore-amr, vo-amrwbenc and libg722 (built
into the binary, or repaired in by the wheel tooling), and Linux wheels also bundle ALSA's libasound for the
hardware audio driver. A security release in any bundled library is our responsibility to
ship:

- Watch the security advisories for OpenSSL, libopus, libvpx, opencore-amr, vo-amrwbenc,
  libg722, alsa-lib, libre, and baresip. The Linux wheels build opencore-amr from the
  release that `scripts/cibw_before_all_linux.sh` pins, and all wheels build vo-amrwbenc from the
  one that `scripts/build_vo_amrwbenc.sh` pins.
- A relevant advisory triggers a patch release of baresip-python with the updated dependency,
  independent of the normal release cadence.

Each bundled library's license texts are in `third_party/licenses/`, copied from the release the
wheels are built from. Bundling another library, or a release under another license, means
updating that folder; `scripts/wheel_smoke.py` fails a wheel with a library it does not cover.
