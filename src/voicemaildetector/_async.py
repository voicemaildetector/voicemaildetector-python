from __future__ import annotations

import asyncio
import inspect
import json
from typing import AsyncIterator, Awaitable, Callable, Optional, Union

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from ._common import (
    CONNECT_TIMEOUT,
    END,
    Audio,
    DetectResult,
    Encoding,
    SampleRate,
    Result,
    Settings,
    StreamEnd,
    VoicemailDetectorError,
    api_error,
    read_audio,
    result,
    split,
    without_user_agent,
)
from ._sync import detect

OnResult = Callable[[Result], Union[None, Awaitable[None]]]
OnError = Callable[[VoicemailDetectorError], Union[None, Awaitable[None]]]


class AsyncVoicemailDetector:
    """The asyncio client for the Voicemail Detector API. Takes the same options as VoicemailDetector."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        user_agent: Optional[str] = None,
    ) -> None:
        self._settings = Settings(api_key, base_url, timeout, user_agent)

    async def detect(
        self,
        audio: Audio,
        *,
        encoding: Optional[Encoding] = None,
        sample_rate: Optional[SampleRate] = None,
        decision_timeout_ms: Optional[int] = None,
        watch_ms: Optional[int] = None,
    ) -> DetectResult:
        """Sends a whole recording, up to 8 MiB, and returns its verdict."""
        body = await asyncio.to_thread(read_audio, audio)
        return await asyncio.to_thread(detect, self._settings, body, encoding, sample_rate, decision_timeout_ms, watch_ms)

    def stream(
        self,
        *,
        encoding: Encoding,
        sample_rate: Optional[SampleRate] = None,
        decision_timeout_ms: Optional[int] = None,
        watch_ms: Optional[int] = None,
        on_result: Optional[OnResult] = None,
        on_error: Optional[OnError] = None,
    ) -> AsyncStream:
        """Opens a live stream for one call, from a running event loop.

        ``send`` and ``end`` never block: frames are queued and sent in order as soon as the
        connection is open, so the call never waits for it. ``on_result`` is called for every
        result and ``on_error`` once if the stream fails; either may be a coroutine function.
        """
        url = self._settings.url("/v1/stream", encoding, sample_rate, decision_timeout_ms, watch_ms, websocket=True)
        return AsyncStream(url, self._settings.headers(), on_result, on_error)


def _quiet(future: asyncio.Future) -> None:
    if not future.cancelled():
        future.exception()


_END = object()


def _call(callback: Callable, value: object) -> None:
    out = callback(value)
    if inspect.isawaitable(out):
        asyncio.ensure_future(out)


class AsyncStream:
    """One live call, on asyncio.

    Iterate with ``async for`` for results as they come, await ``verdict()`` for the first decision
    and ``wait()`` for the end of the stream. As an async context manager it ends the stream on exit
    and waits for the last results. A failure is raised by ``verdict()``, ``wait()`` and the iteration.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str],
        on_result: Optional[OnResult] = None,
        on_error: Optional[OnError] = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        self.results: list[Result] = []
        self._on_result = on_result
        self._on_error = on_error
        self._queue: asyncio.Queue = asyncio.Queue()
        self._verdict: asyncio.Future = loop.create_future()
        self._ended: asyncio.Future = loop.create_future()
        self._verdict.add_done_callback(_quiet)
        self._ended.add_done_callback(_quiet)
        self._wake = asyncio.Event()
        self._conn: Optional[ClientConnection] = None
        self._end_asked = False
        self._audio_ms = 0
        self._task = asyncio.create_task(self._run(url, headers))

    @property
    def state(self) -> str:
        """connecting, open or closed."""
        return "closed" if self._ended.done() else "open" if self._conn else "connecting"

    def send(self, frame: bytes | bytearray | memoryview) -> None:
        """Queues a frame of the callee's audio, of any size; 20 ms is usual.

        Frames larger than 64 KiB are split. Once the stream has ended or closed, frames are dropped.
        """
        if self._ended.done() or self._end_asked:
            return
        for part in split(frame):
            self._queue.put_nowait(part)

    def end(self) -> None:
        """Says the call is over. Results that are still due arrive before the stream ends."""
        if self._ended.done() or self._end_asked:
            return
        self._end_asked = True
        self._queue.put_nowait(_END)

    def close(self) -> None:
        """Drops the stream at once, without waiting for results."""
        if self._ended.done():
            return
        self._finish(StreamEnd(audio_ms=self._audio_ms, reason="closed by the client"))
        if self._conn is not None:
            self._conn.transport.abort()
        self._task.cancel()

    async def verdict(self) -> Optional[Result]:
        """The first decision, or None when the stream ended without one."""
        return await asyncio.shield(self._verdict)

    async def wait(self) -> StreamEnd:
        """Waits until the server is done with the call."""
        return await asyncio.shield(self._ended)

    async def __aiter__(self) -> AsyncIterator[Result]:
        seen = 0
        while True:
            if seen < len(self.results):
                seen += 1
                yield self.results[seen - 1]
                continue
            if self._ended.done():
                self._ended.result()
                return
            self._wake.clear()
            await self._wake.wait()

    async def __aenter__(self) -> AsyncStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.end()
        try:
            await asyncio.wait_for(self.wait(), 30)
        except (VoicemailDetectorError, asyncio.TimeoutError):
            pass
        finally:
            self.close()

    async def _run(self, url: str, headers: dict[str, str]) -> None:
        try:
            conn = await connect(
                url,
                additional_headers=without_user_agent(headers),
                user_agent_header=headers.get("User-Agent"),
                compression=None,
                open_timeout=CONNECT_TIMEOUT,
            )
        except InvalidStatus as err:
            return self._fail(api_error(err.response.status_code, err.response.body or b""))
        except asyncio.TimeoutError:
            return self._fail(VoicemailDetectorError("timeout", "the stream did not open in time"))
        except (OSError, WebSocketException) as err:
            return self._fail(VoicemailDetectorError("connection", f"could not reach the API: {err}"))

        self._conn = conn
        writer = asyncio.create_task(self._write(conn))
        try:
            async for message in conn:
                if isinstance(message, str):
                    self._message(message)
        except ConnectionClosed:
            pass
        except OSError as err:
            return self._fail(VoicemailDetectorError("connection", f"stream failed: {err}"))
        finally:
            writer.cancel()
        if conn.close_code == 1000:
            self._finish(StreamEnd(audio_ms=self._audio_ms, reason=conn.close_reason or ""))
        else:
            reason = f": {conn.close_reason}" if conn.close_reason else ""
            self._fail(VoicemailDetectorError("connection", f"the stream closed early ({conn.close_code}{reason})"))

    async def _write(self, conn: ClientConnection) -> None:
        try:
            while True:
                item = await self._queue.get()
                await conn.send(END if item is _END else item)
        except ConnectionClosed:
            pass

    def _message(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        kind = msg.get("type")
        if kind == "result":
            r = result(msg)
            self.results.append(r)
            self._audio_ms = max(self._audio_ms, r.at_ms)
            if r.stage == "decision" and not self._verdict.done():
                self._verdict.set_result(r)
            self._wake.set()
            if self._on_result:
                _call(self._on_result, r)
        elif kind == "done":
            self._audio_ms = msg.get("audio_ms", self._audio_ms)

    def _finish(self, end: StreamEnd) -> None:
        if self._ended.done():
            return
        if not self._verdict.done():
            self._verdict.set_result(None)
        self._ended.set_result(end)
        self._wake.set()

    def _fail(self, error: VoicemailDetectorError) -> None:
        if self._ended.done():
            return
        if not self._verdict.done():
            self._verdict.set_exception(error)
        self._ended.set_exception(error)
        self._wake.set()
        if self._conn is not None:
            self._conn.transport.abort()
        if self._on_error:
            _call(self._on_error, error)
