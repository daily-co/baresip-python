#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Config and Account: the exact text they render, and what they refuse.

The golden strings here are byte-for-byte on purpose: the native parsers
consume this text, so any drift in it is a behavior change and must show up
as a failing test, not as a mystery at registration time.

Pure-Python tests — no built extension required.
"""

import pytest

from baresip import Account, Config
from baresip.config import LOG_LEVEL_NAMES

# -- Account.aor() -------------------------------------------------------------


def test_aor_defaults_golden():
    account = Account(user="alice", domain="example.com", password="s3cret")
    assert account.aor() == (
        '<sip:alice@example.com;transport=udp>;auth_pass="s3cret";regint=600;'
        "answermode=manual;audio_codecs=pcmu,pcma;dtmfmode=rtpevent"
    )


def test_aor_every_field_golden():
    account = Account(
        user="alice",
        domain="example.com:5061",
        password="pass word",  # spaces survive: the parameter is quoted
        registrar="sbc.example.com;transport=tcp",
        reg_interval=300,
        transport="tls",
        audio_codecs=("opus/48000/2", "pcmu"),
        dtmf_mode="info",
        auth_user="alice@corp",  # '@' is fine: parameters end at ';'
    )
    assert account.aor() == (
        '<sip:alice@example.com:5061;transport=tls>;auth_pass="pass word";'
        "auth_user=alice@corp;regint=300;answermode=manual;"
        "audio_codecs=opus/48000/2,pcmu;"
        'dtmfmode=info;outbound="sip:sbc.example.com;transport=tcp"'
    )


def test_aor_empty_password_omits_the_parameter():
    aor = Account(user="alice", domain="example.com", password="").aor()
    assert "auth_pass" not in aor


def test_aor_unset_auth_user_omits_the_parameter():
    # Absent, the stack authenticates as the AOR's user part.
    aor = Account(user="alice", domain="example.com", password="x").aor()
    assert "auth_user" not in aor


def test_aor_empty_codecs_offer_a_fixed_list():
    # Spelled out, so a codec added to the build is never offered unasked.
    aor = Account(user="alice", domain="example.com", password="x", audio_codecs=()).aor()
    assert "audio_codecs=pcmu,pcma,g722/16000/1,opus/48000/2;" in aor


@pytest.mark.parametrize("name", ["l16", "L16"])
def test_a_bare_l16_is_refused(name):
    with pytest.raises(ValueError, match="rate and channels"):
        Account(user="alice", domain="example.com", password="x", audio_codecs=(name,))


def test_aor_registrar_uri_is_not_double_prefixed():
    aor = Account(user="a", domain="d", password="x", registrar="sips:sbc.example.com").aor()
    assert 'outbound="sips:sbc.example.com"' in aor


def test_aor_extra_params_appended_golden():
    account = Account(
        user="alice",
        domain="example.com",
        password="s3cret",
        extra_params=("medianat=ice", "stunserver=stun:stun.example.com:3478"),
    )
    assert account.aor() == (
        '<sip:alice@example.com;transport=udp>;auth_pass="s3cret";regint=600;'
        "answermode=manual;audio_codecs=pcmu,pcma;dtmfmode=rtpevent;"
        "medianat=ice;stunserver=stun:stun.example.com:3478"
    )


def test_aor_extra_params_absent_by_default():
    aor = Account(user="alice", domain="example.com", password="x").aor()
    assert "medianat" not in aor


def test_repr_redacts_the_password():
    account = Account(user="alice", domain="example.com", password="s3cret")
    assert "s3cret" not in repr(account)
    assert "***" in repr(account)
    # An unset password is shown as such, not as a fake redaction.
    assert "'***'" not in repr(Account(user="alice", domain="example.com", password=""))


def test_repr_omits_extra_params():
    # extra_params may carry a credential (a TURN password), so it stays out
    # of repr() the way the password does.
    account = Account(
        user="alice",
        domain="example.com",
        password="x",
        extra_params=("turn=turn:relay.example.com", "turn_password=topsecret"),
    )
    assert "topsecret" not in repr(account)
    assert "extra_params" not in repr(account)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"user": ""},
        {"user": "a;b"},  # ends the URI early
        {"user": "a b"},
        {"user": "a@b"},
        {"domain": ""},
        {"domain": "ex ample.com"},
        {"domain": "d;transport=tcp"},  # transport is a field, not a suffix
        {"password": 'p"w'},  # no unescape exists: cannot round-trip
        {"password": "p\\w"},
        {"password": "p\nw"},
        {"registrar": ""},
        {"registrar": 'sbc"'},
        {"registrar": "sbc example.com"},
        {"reg_interval": -1},
        {"transport": "sctp"},
        {"audio_codecs": ("",)},
        {"audio_codecs": ("pcmu,pcma",)},  # one name, not a pre-joined list
        {"dtmf_mode": "inband"},
        {"auth_user": ""},  # None means "authenticate as user"
        {"auth_user": "a b"},  # bare parameter: no quoting to hide a space
        {"auth_user": "a;b"},  # ends the parameter early
        {"auth_user": 'a"b'},
        {"extra_params": ("",)},  # renders a stray ';;'
        {"extra_params": ("medianat=ice\n",)},  # control char breaks the line
    ],
)
def test_account_rejects_what_the_parser_would_misread(kwargs):
    fields = {"user": "alice", "domain": "example.com", "password": "x", **kwargs}
    with pytest.raises(ValueError):
        Account(**fields)


@pytest.mark.parametrize("value", [True, "600", 600.0])
def test_account_rejects_non_int_reg_interval(value):
    with pytest.raises(TypeError):
        Account(user="a", domain="d", password="x", reg_interval=value)


# -- Config.render() -----------------------------------------------------------


# Every render ends with the video block; the drivers are fixed (vidmem
# carries frames to and from Python) and the knobs are Config fields.
DEFAULT_VIDEO_TAIL = (
    "video_source vidmem,default\n"
    "video_display vidmem,default\n"
    'video_size "640x480"\n'
    "video_fps 30\n"
    "video_bitrate 1000000\n"
)


def test_render_defaults_golden():
    # The parser's audio values are strictly "module,device": a bare
    # module must render with a device or the line is silently ignored.
    assert Config().render() == (
        "audio_source aumem,default\naudio_player aumem,default\ncall_max_calls 2\n"
        + DEFAULT_VIDEO_TAIL
    )


def test_render_driver_with_device_golden():
    config = Config(audio_driver="aufile,/tmp/greeting.wav")
    assert config.render() == (
        "audio_source aufile,/tmp/greeting.wav\naudio_player aufile,/tmp/greeting.wav\n"
        "call_max_calls 2\n" + DEFAULT_VIDEO_TAIL
    )


def test_render_per_direction_overrides_golden():
    config = Config(
        audio_source="aufile,/tmp/greeting.wav",
        audio_player="aufile,/tmp/rec.wav",
    )
    assert config.render() == (
        "audio_source aufile,/tmp/greeting.wav\naudio_player aufile,/tmp/rec.wav\n"
        "call_max_calls 2\n" + DEFAULT_VIDEO_TAIL
    )


def test_render_one_override_keeps_the_driver_for_the_other():
    config = Config(audio_player="aufile,/tmp/rec.wav")
    assert config.render() == (
        "audio_source aumem,default\naudio_player aufile,/tmp/rec.wav\ncall_max_calls 2\n"
        + DEFAULT_VIDEO_TAIL
    )


def test_render_bare_override_gets_a_device_too():
    config = Config(audio_source="ausine")
    assert config.render() == (
        "audio_source ausine,default\naudio_player aumem,default\ncall_max_calls 2\n"
        + DEFAULT_VIDEO_TAIL
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"audio_driver": ""},
        {"audio_driver": "aumem\nsip_listen 0.0.0.0:5060"},  # line injection
        {"audio_driver": "aufile,/a path/x.wav"},  # value parsing stops at a space
        {"audio_source": ""},  # None selects the driver; empty is a mistake
        {"audio_source": "aufile,/a path/x.wav"},
        {"audio_player": ""},
        {"audio_player": "aufile\nrtp_tos 184"},  # line injection
        # The stack's fixed buffers silently truncate long values.
        {"audio_source": "a" * 16},
        {"audio_player": "aufile," + "x" * 128},
        {"audio_driver": "aufile," + "x" * 128},
        {"expose_headers": ("X-Custom", "not a header")},
        {"expose_headers": ("",)},
        {"native_log_level": "verbose"},
        {"max_concurrent_calls": 0},
        {"net_interface": ""},
        {"net_interface": "eth0\nsip_listen 0.0.0.0:5060"},  # line injection
        {"net_interface": "eth 0"},
        {"rtp_timeout": -1},
        {"rtp_timeout": 4_294_968},  # wraps the stack's millisecond timer
        {"video_source": ""},
        {"video_source": "a" * 16},
        {"video_source": "v4l2," + "x" * 128},
        {"video_size": (0, 480)},
        {"video_size": (640,)},
        {"video_size": (True, True)},
        {"video_fps": 0},
        {"video_fps": -1.0},
        {"video_bitrate": 0},
    ],
)
def test_config_rejects_bad_values(kwargs):
    with pytest.raises(ValueError):
        Config(**kwargs)


@pytest.mark.parametrize("value", [True, "4", 4.0])
def test_config_rejects_non_int_call_limit(value):
    with pytest.raises(TypeError):
        Config(max_concurrent_calls=value)


@pytest.mark.parametrize("value", [True, "60", 60.0])
def test_config_rejects_non_int_rtp_timeout(value):
    with pytest.raises(TypeError):
        Config(rtp_timeout=value)


def test_render_net_interface_golden():
    assert Config(net_interface="127.0.0.1").render().startswith("net_interface 127.0.0.1\n")


def test_render_no_net_interface_omits_the_key():
    assert "net_interface" not in Config().render()


def test_render_extra_config_text_appended_with_newline():
    rendered = Config(extra_config_text="sip_listen 127.0.0.1:5080").render()
    assert rendered.endswith("sip_listen 127.0.0.1:5080\n")


def test_render_extra_config_text_absent_by_default():
    assert Config().render() == Config(extra_config_text="").render()


def test_config_rejects_non_str_extra_config_text():
    with pytest.raises(TypeError):
        Config(extra_config_text=42)


def test_instance_id_accepts_canonical_uuid():
    Config(instance_id="0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")


@pytest.mark.parametrize(
    "value",
    [
        "not-a-uuid",
        "0F1E2D3C-4B5A-6978-8796-A5B4C3D2E1F0",  # uppercase: not canonical
        "urn:uuid:0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",  # the stack adds the wrapper
        "",
    ],
)
def test_instance_id_rejects_non_canonical(value):
    with pytest.raises(ValueError):
        Config(instance_id=value)


def test_instance_id_rejects_non_str():
    with pytest.raises(TypeError):
        Config(instance_id=1234)


def test_rtp_timeout_is_not_handed_to_the_stack():
    # The stack's own setting times every stream of a call, video included.
    # The shim arms the timeout itself, on each call's audio stream.
    assert "rtp_timeout" not in Config(rtp_timeout=60).render()
    assert "rtp_timeout" not in Config().render()


def test_render_call_limit_golden():
    config = Config(max_concurrent_calls=3)
    assert "\ncall_max_calls 3\n" in config.render()


def test_render_none_means_unlimited():
    config = Config(max_concurrent_calls=None)
    assert "\ncall_max_calls 0\n" in config.render()


def test_full_config_surface_is_accepted():
    Config(expose_headers=("X-Customer-Id", "P-Asserted-Identity"), max_concurrent_calls=4)


def test_render_camera_source_golden():
    config = Config(video_source="avcapture")
    assert "video_source avcapture,default\n" in config.render()
    assert "video_display vidmem,default\n" in config.render()


def test_render_video_knobs_golden():
    config = Config(video_size=(320, 240), video_fps=14.5, video_bitrate=512_000)
    assert config.render().endswith(
        "video_source vidmem,default\n"
        "video_display vidmem,default\n"
        'video_size "320x240"\n'
        "video_fps 14.5\n"
        "video_bitrate 512000\n"
    )


def test_config_rejects_non_int_video_bitrate():
    with pytest.raises(TypeError):
        Config(video_bitrate=512.0)


def test_level_names_match_the_runtime():
    pytest.importorskip("baresip._native")
    from baresip.runtime import LOG_LEVELS

    assert set(LOG_LEVELS) == set(LOG_LEVEL_NAMES)


def test_a_bare_opus_or_g722_stands_for_the_bundled_codec():
    aor = Account(
        user="alice", domain="example.com", password="x", audio_codecs=("Opus", "g722", "pcmu")
    ).aor()

    assert "audio_codecs=opus/48000/2,g722/16000/1,pcmu;" in aor


def test_a_bare_amr_wb_stands_for_the_wideband_codec():
    aor = Account(
        user="alice", domain="example.com", password="x", audio_codecs=("amr-wb", "AMR-WB", "amr")
    ).aor()

    assert "audio_codecs=amr-wb/16000/1,amr-wb/16000/1,amr;" in aor


def test_a_full_codec_spec_is_passed_as_written():
    aor = Account(
        user="alice", domain="example.com", password="x", audio_codecs=("opus/48000/1",)
    ).aor()

    assert "audio_codecs=opus/48000/1;" in aor
