import os
import time

import pytest

from conftest import KEY, loud, quiet
from voicemaildetector import MAX_FRAME_BYTES, SAMPLE_RATES, VERSION, Result, StreamEnd, VoicemailDetector, VoicemailDetectorError
from voicemaildetector._sync import Stream


def test_a_key_is_required(monkeypatch):
    monkeypatch.delenv("VD_API_KEY", raising=False)
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector()
    assert err.value.code == "unauthorized"


def test_detect_sends_a_file_and_maps_the_answer(rest, tmp_path):
    vd = VoicemailDetector(KEY, base_url=rest.url + "/", user_agent="my-dialer/2.3")
    r = vd.detect(loud(800), encoding="mulaw", decision_timeout_ms=5000)
    assert r.verdict == "machine"
    assert r.results == [Result(verdict="machine", stage="decision", at_ms=3250)]
    assert r.audio_ms == 3250
    assert rest.seen.queries[0] == "encoding=mulaw&decision_timeout_ms=5000"
    assert rest.seen.user_agents[0].startswith(f"voicemaildetector-python/{VERSION} python/")
    assert rest.seen.user_agents[0].endswith(" my-dialer/2.3")

    path = tmp_path / "call.ulaw"
    path.write_bytes(quiet(800))
    assert vd.detect(path, encoding="mulaw").verdict == "human"
    assert vd.detect(str(path), encoding="mulaw").verdict == "human"
    with path.open("rb") as f:
        assert vd.detect(f, encoding="mulaw").verdict == "human"


def test_detect_turns_api_errors_into_errors(rest):
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector("vd_wrong", base_url=rest.url).detect(quiet(10))
    assert (err.value.code, err.value.status, err.value.retryable) == ("unauthorized", 401, False)
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector(KEY, base_url=rest.url).detect(b"")
    assert (err.value.code, err.value.status) == ("bad_audio", 400)
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector(KEY, base_url=rest.url).detect(bytes((8 << 20) + 1))
    assert err.value.code == "too_large"


@pytest.mark.parametrize("status,error", [(402, "payment_required"), (429, "too_many_calls"), (503, "busy")])
def test_a_refusal_reaches_both_transports(rest, stream_api, status, error):
    for api in (rest, stream_api):
        api.refuse.update(status=status, error=error, message="refused")
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector(KEY, base_url=rest.url).detect(quiet(10))
    assert (err.value.code, err.value.status, err.value.retryable) == (error, status, error == "busy")
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw")
    with pytest.raises(VoicemailDetectorError) as err:
        call.verdict(timeout=5)
    assert (err.value.code, err.value.status, err.value.message) == (error, status, "refused")
    assert call.state == "closed"


def test_an_unreachable_api_is_a_retryable_connection_error():
    with pytest.raises(VoicemailDetectorError) as err:
        VoicemailDetector(KEY, base_url="http://127.0.0.1:9").detect(quiet(10))
    assert (err.value.code, err.value.retryable) == ("connection", True)
    call = VoicemailDetector(KEY, base_url="http://127.0.0.1:9").stream(encoding="mulaw")
    with pytest.raises(VoicemailDetectorError) as err:
        call.wait(timeout=5)
    assert err.value.code == "connection"


def test_the_sample_rate_goes_along_only_when_it_is_set(rest, stream_api):
    vd = VoicemailDetector(KEY, base_url=rest.url)
    vd.detect(loud(1600), encoding="pcm16", sample_rate=16000)
    assert rest.seen.queries[-1] == "encoding=pcm16&sample_rate=16000"
    vd.detect(loud(800), encoding="mulaw")
    assert rest.seen.queries[-1] == "encoding=mulaw"
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="pcm16", sample_rate=48000, watch_ms=0)
    call.end()
    call.wait(timeout=5)
    assert stream_api.seen.queries[-1] == "encoding=pcm16&sample_rate=48000&watch_ms=0"
    assert SAMPLE_RATES == (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def test_a_stream_holds_frames_until_it_opens_then_gives_the_verdict(stream_api):
    seen = []
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw", watch_ms=0, on_result=seen.append)
    for _ in range(10):
        call.send(quiet(160))
    call.send(loud(160))
    verdict = call.verdict(timeout=5)
    assert verdict == Result(verdict="machine", stage="decision", at_ms=220)
    assert call.wait(timeout=5) == StreamEnd(audio_ms=220, reason="verdict given")
    assert seen == [verdict] and call.results == [verdict]
    assert stream_api.seen.queries[-1] == "encoding=mulaw&watch_ms=0"
    [agent] = stream_api.seen.user_agents[-1]  # exactly one User-Agent
    assert agent.startswith("voicemaildetector-python/")
    assert len(stream_api.seen.frames) == 11
    call.send(quiet(160))
    assert len(stream_api.seen.frames) == 11


def test_the_context_manager_ends_the_stream_and_iteration_gets_the_last_result(stream_api):
    with VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="pcm16") as call:
        call.send(quiet(320))
    assert [r.verdict for r in call] == ["unknown"]
    assert call.wait(timeout=5).reason == "end of audio"
    assert stream_api.seen.ends == 1


def test_large_frames_are_split(stream_api):
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw", decision_timeout_ms=30000)
    call.send(quiet(MAX_FRAME_BYTES * 2 + 10))
    call.end()
    call.wait(timeout=5)
    assert stream_api.seen.frames == [MAX_FRAME_BYTES, MAX_FRAME_BYTES, 10]


def test_close_drops_a_stream_at_once(stream_api):
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw")
    call.close()
    assert call.verdict(timeout=5) is None
    assert call.wait(timeout=5) == StreamEnd(audio_ms=0, reason="closed by the client")


def test_a_dropped_stream_fails_with_a_connection_error(stream_api):
    url = stream_api.url.replace("http", "ws") + "/v1/stream?encoding=mulaw&drop=1"
    call = Stream(url, {"Authorization": f"Bearer {KEY}"})
    call.send(quiet(160))
    with pytest.raises(VoicemailDetectorError) as err:
        list(call)
    assert err.value.code == "connection"


def test_the_env_supplies_key_and_url(stream_api, monkeypatch):
    monkeypatch.setenv("VD_API_KEY", KEY)
    monkeypatch.setenv("VD_API_URL", stream_api.url)
    with VoicemailDetector().stream(encoding="mulaw") as call:
        call.send(loud(160))
    assert call.verdict(timeout=5).verdict == "machine"


def test_on_error_hears_a_failure_once(stream_api):
    stream_api.refuse.update(status=429, error="too_many_calls", message="limit")
    errors = []
    call = VoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw", on_error=errors.append)
    with pytest.raises(VoicemailDetectorError):
        call.wait(timeout=5)
    for _ in range(100):  # on_error runs on the stream's thread, right after the stream closes
        if errors:
            break
        time.sleep(0.01)
    assert [e.code for e in errors] == ["too_many_calls"]
