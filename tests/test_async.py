import asyncio

import pytest

from conftest import KEY, loud, quiet
from voicemaildetector import AsyncVoicemailDetector, Result, StreamEnd, VoicemailDetectorError


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def test_async_detect(rest):
    async def main():
        vd = AsyncVoicemailDetector(KEY, base_url=rest.url)
        return await vd.detect(loud(400), encoding="alaw")

    assert run(main()).verdict == "machine"


def test_async_stream_queues_frames_and_iterates(stream_api):
    async def main():
        seen = []

        async def note(r):
            seen.append(r)

        vd = AsyncVoicemailDetector(KEY, base_url=stream_api.url)
        call = vd.stream(encoding="mulaw", on_result=note)
        assert call.state == "connecting"
        for _ in range(4):
            call.send(quiet(160))
        call.send(loud(160))
        results = [r async for r in call]
        await asyncio.sleep(0)
        return results, await call.verdict(), await call.wait(), seen

    results, verdict, end, seen = run(main())
    expected = Result(verdict="machine", stage="decision", at_ms=100)
    assert results == [expected] and verdict == expected and seen == [expected]
    assert end == StreamEnd(audio_ms=100, reason="verdict given")
    assert len(stream_api.seen.frames) == 5


def test_async_context_manager_ends_the_stream(stream_api):
    async def main():
        async with AsyncVoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="pcm16") as call:
            call.send(quiet(320))
        return await call.verdict(), await call.wait()

    verdict, end = run(main())
    assert verdict.verdict == "unknown" and end.reason == "end of audio"


def test_async_refusal(stream_api):
    stream_api.refuse.update(status=402, error="payment_required", message="no calls left")

    async def main():
        call = AsyncVoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw")
        with pytest.raises(VoicemailDetectorError) as err:
            await call.verdict()
        with pytest.raises(VoicemailDetectorError):
            [r async for r in call]
        return err.value

    err = run(main())
    assert (err.code, err.status, err.message) == ("payment_required", 402, "no calls left")


def test_async_close(stream_api):
    async def main():
        call = AsyncVoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw")
        call.send(quiet(160))
        call.close()
        return await call.verdict(), await call.wait()

    assert run(main()) == (None, StreamEnd(audio_ms=0, reason="closed by the client"))


def test_async_on_error(stream_api):
    stream_api.refuse.update(status=503, error="busy", message="busy")

    async def main():
        errors = []

        async def note(err):
            errors.append(err.code)

        call = AsyncVoicemailDetector(KEY, base_url=stream_api.url).stream(encoding="mulaw", on_error=note)
        with pytest.raises(VoicemailDetectorError):
            await call.wait()
        await asyncio.sleep(0)
        return errors

    assert run(main()) == ["busy"]
