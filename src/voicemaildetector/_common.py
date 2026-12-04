from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal, Mapping, Optional, Union
from urllib.parse import urlencode

VERSION = "0.3.2"
DEFAULT_API_URL = "https://api.voicemaildetector.com"
MAX_FILE_BYTES = 8 << 20
MAX_FRAME_BYTES = 64 << 10
CONNECT_TIMEOUT = 10.0
END = json.dumps({"type": "end"})

Encoding = Literal["mulaw", "alaw", "pcm16"]
# The rates the API takes, in Hz. Telephone audio is 8000; browsers and voice AI often use 16000 or 48000.
SampleRate = Literal[8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000]
SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
Verdict = Literal["human", "machine", "unknown"]
Stage = Literal["decision", "after_human"]
Audio = Union[str, Path, bytes, bytearray, memoryview, IO[bytes]]

_CODES = {
    "unauthorized",
    "bad_request",
    "bad_audio",
    "too_large",
    "payment_required",
    "too_many_calls",
    "busy",
    "not_ready",
    "internal",
}
_RETRYABLE = {"busy", "not_ready", "internal", "connection", "timeout"}


@dataclass(frozen=True)
class Result:
    """One verdict on a call."""

    verdict: Verdict
    """human, machine or unknown (no voice was heard before the timeout or the end of the audio)."""
    stage: Stage
    """decision for the first verdict, after_human when a later result overturns human."""
    at_ms: int
    """Milliseconds of audio heard, from the answer, when the result was given."""


@dataclass(frozen=True)
class DetectResult:
    """The answer for a whole recording."""

    verdict: Verdict
    """The last word: the after_human result when there is one, otherwise the decision."""
    results: list[Result]
    audio_ms: int
    """Milliseconds of audio analysed."""


@dataclass(frozen=True)
class StreamEnd:
    """How a stream ended."""

    audio_ms: int
    """Milliseconds of audio heard over the whole stream."""
    reason: str
    """Why the stream ended, as the server put it, such as "verdict given" or "end of audio"."""


class VoicemailDetectorError(Exception):
    """Every failure, from the API or from the network.

    ``code`` is the API's error code, or ``connection`` and ``timeout`` for the network; ``status``
    is the HTTP status when there was one; ``retryable`` is true when the same request can succeed
    if sent again shortly.
    """

    def __init__(self, code: str, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = code in _RETRYABLE

    def __repr__(self) -> str:
        return f"VoicemailDetectorError(code={self.code!r}, status={self.status!r}, message={self.message!r})"


def api_error(status: int, body: bytes) -> VoicemailDetectorError:
    code = "internal" if status >= 500 else "bad_request"
    message = f"the API answered {status}"
    try:
        data = json.loads(body)
        if data.get("error") in _CODES:
            code = data["error"]
        if data.get("message"):
            message = data["message"]
    except (ValueError, AttributeError):
        code = {401: "unauthorized", 402: "payment_required", 429: "too_many_calls", 413: "too_large"}.get(status, code)
    return VoicemailDetectorError(code, message, status)


def result(raw: Mapping) -> Result:
    return Result(verdict=raw["verdict"], stage=raw["stage"], at_ms=raw["at_ms"])


def detect_result(raw: Mapping) -> DetectResult:
    return DetectResult(verdict=raw["verdict"], results=[result(r) for r in raw["results"]], audio_ms=raw["audio_ms"])


def read_audio(audio: Audio) -> bytes:
    if isinstance(audio, (str, Path)):
        return Path(audio).read_bytes()
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return bytes(audio)
    return audio.read()


class Settings:
    """What a client needs to make requests: the key, the URL and the User-Agent."""

    def __init__(self, api_key: Optional[str], base_url: Optional[str], timeout: float, user_agent: Optional[str]) -> None:
        key = api_key or os.environ.get("VD_API_KEY")
        if not key:
            raise VoicemailDetectorError("unauthorized", "no API key: pass api_key or set VD_API_KEY")
        self.key = key
        self.base = (base_url or os.environ.get("VD_API_URL") or DEFAULT_API_URL).rstrip("/")
        self.timeout = timeout
        parts = [f"voicemaildetector-python/{VERSION}", f"python/{platform.python_version()}", user_agent]
        self.user_agent = " ".join(p for p in parts if p)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}", "User-Agent": self.user_agent}

    def url(
        self,
        path: str,
        encoding: Optional[str],
        sample_rate: Optional[int],
        decision_timeout_ms: Optional[int],
        watch_ms: Optional[int],
        websocket: bool = False,
    ) -> str:
        query = {}
        if encoding:
            query["encoding"] = encoding
        if sample_rate is not None:
            query["sample_rate"] = str(sample_rate)
        if decision_timeout_ms is not None:
            query["decision_timeout_ms"] = str(decision_timeout_ms)
        if watch_ms is not None:
            query["watch_ms"] = str(watch_ms)
        base = self.base
        if websocket:
            base = "ws" + base[len("http") :] if base.startswith("http") else base
        return f"{base}{path}" + (f"?{urlencode(query)}" if query else "")


def split(frame: Union[bytes, bytearray, memoryview]) -> list[bytes]:
    data = bytes(frame)
    return [data[i : i + MAX_FRAME_BYTES] for i in range(0, len(data), MAX_FRAME_BYTES)]


def without_user_agent(headers: dict[str, str]) -> dict[str, str]:
    """The headers for a WebSocket handshake, whose User-Agent goes separately so it is sent once."""
    return {k: v for k, v in headers.items() if k.lower() != "user-agent"}
