from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from typing import Callable, Iterator, Optional

from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.sync.client import ClientConnection, connect

from ._common import (
    CONNECT_TIMEOUT,
    END,
    MAX_FILE_BYTES,
    Audio,
    DetectResult,
    Encoding,
    SampleRate,
    Result,
    Settings,
    StreamEnd,
    VoicemailDetectorError,
    api_error,
    detect_result,
    read_audio,
    result,
    split,
    without_user_agent,
)


class VoicemailDetector:
    """A client for the Voicemail Detector API.

    The key defaults to the VD_API_KEY environment variable and the URL to VD_API_URL, then
    https://api.voicemaildetector.com. ``timeout`` is how long a whole-file request may take, in
    seconds. ``user_agent`` is appended to the User-Agent, for example "my-dialer/2.3".
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        user_agent: Optional[str] = None,
    ) -> None:
        self._settings = Settings(api_key, base_url, timeout, user_agent)

    def detect(
        self,
        audio: Audio,
        *,
        encoding: Optional[Encoding] = None,
        sample_rate: Optional[SampleRate] = None,
        decision_timeout_ms: Optional[int] = None,
        watch_ms: Optional[int] = None,
    ) -> DetectResult:
        """Sends a whole recording, up to 8 MiB, and returns its verdict.

        ``audio`` is a file path, bytes or a binary file object. A WAV file carries its own format
        and rate; raw audio needs ``encoding``, and ``sample_rate`` when it is not 8000.
        """
        return detect(self._settings, read_audio(audio), encoding, sample_rate, decision_timeout_ms, watch_ms)

    def stream(
        self,
        *,
        encoding: Encoding,
        sample_rate: Optional[SampleRate] = None,
        decision_timeout_ms: Optional[int] = None,
        watch_ms: Optional[int] = None,
        on_result: Optional[Callable[[Result], None]] = None,
        on_error: Optional[Callable[[VoicemailDetectorError], None]] = None,
    ) -> Stream:
        """Opens a live stream for one call.

        Send the callee's audio with ``send`` as it arrives, from the answer on, and call ``end``
        when the call is over. The connection opens in the background; frames sent before it does
        are held and sent once it opens, so the call never waits for it. ``on_result`` is called
        for every result and ``on_error`` once if the stream fails, both from the stream's thread.
        """
        url = self._settings.url("/v1/stream", encoding, sample_rate, decision_timeout_ms, watch_ms, websocket=True)
        return Stream(url, self._settings.headers(), on_result, on_error)


def detect(
    settings: Settings,
    body: bytes,
    encoding: Optional[str],
    sample_rate: Optional[int],
    decision_timeout_ms: Optional[int],
    watch_ms: Optional[int],
) -> DetectResult:
    if len(body) > MAX_FILE_BYTES:
        raise VoicemailDetectorError("too_large", f"send at most {MAX_FILE_BYTES} bytes of audio per request")
    request = urllib.request.Request(
        settings.url("/v1/detect", encoding, sample_rate, decision_timeout_ms, watch_ms),
        data=body,
        method="POST",
        headers={**settings.headers(), "Content-Type": "application/octet-stream"},
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.timeout) as response:
            return detect_result(json.loads(response.read()))
    except urllib.error.HTTPError as err:
        raise api_error(err.code, err.read()) from None
    except (TimeoutError, socket.timeout):
        raise VoicemailDetectorError("timeout", "the API did not answer in time") from None
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise VoicemailDetectorError("timeout", "the API did not answer in time") from None
        raise VoicemailDetectorError("connection", f"could not reach the API: {reason}") from None


class Stream:
    """One live call.

    Iterate over it for results as they come, call ``verdict()`` for the first decision and
    ``wait()`` for the end of the stream. Used as a context manager, it ends the stream on exit and
    waits for the last results. A failure is raised by ``verdict()``, ``wait()`` and the iteration.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str],
        on_result: Optional[Callable[[Result], None]] = None,
        on_error: Optional[Callable[[VoicemailDetectorError], None]] = None,
    ) -> None:
        self.results: list[Result] = []
        self._url = url
        self._headers = headers
        self._on_result = on_result
        self._on_error = on_error
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._conn: Optional[ClientConnection] = None
        self._pending: list[bytes] = []
        self._end_asked = False
        self._closed = False
        self._decided: Optional[Result] = None
        self._end: Optional[StreamEnd] = None
        self._error: Optional[VoicemailDetectorError] = None
        self._audio_ms = 0
        self._thread = threading.Thread(target=self._run, name="voicemaildetector-stream", daemon=True)
        self._thread.start()

    @property
    def state(self) -> str:
        """connecting, open or closed."""
        with self._lock:
            return "closed" if self._closed else "open" if self._conn else "connecting"

    def send(self, frame: bytes | bytearray | memoryview) -> None:
        """Sends a frame of the callee's audio, of any size; 20 ms is usual.

        Frames larger than 64 KiB are split. Once the stream has ended or closed, frames are dropped.
        """
        with self._lock:
            if self._closed or self._end_asked:
                return
            conn = self._conn
            if conn is None:
                self._pending.extend(split(frame))
                return
        for part in split(frame):
            try:
                conn.send(part)
            except (ConnectionClosed, OSError):
                return

    def end(self) -> None:
        """Says the call is over. Results that are still due arrive before the stream ends."""
        with self._lock:
            if self._end_asked or self._closed:
                return
            self._end_asked = True
            conn = self._conn
        if conn is not None:
            try:
                conn.send(END)
            except (ConnectionClosed, OSError):
                pass

    def close(self) -> None:
        """Drops the stream at once, without waiting for results."""
        with self._lock:
            if self._closed:
                return
            self._finish(StreamEnd(audio_ms=self._audio_ms, reason="closed by the client"))
            conn = self._conn
        if conn is not None:
            conn.close_socket()

    def verdict(self, timeout: Optional[float] = None) -> Optional[Result]:
        """The first decision, or None when the stream ended without one."""
        with self._lock:
            if not self._changed.wait_for(lambda: self._decided or self._closed, timeout):
                raise VoicemailDetectorError("timeout", "no verdict in time")
            if self._decided:
                return self._decided
            if self._error:
                raise self._error
            return None

    def wait(self, timeout: Optional[float] = None) -> StreamEnd:
        """Waits until the server is done with the call."""
        with self._lock:
            if not self._changed.wait_for(lambda: self._closed, timeout):
                raise VoicemailDetectorError("timeout", "the stream did not end in time")
            if self._error:
                raise self._error
            assert self._end is not None
            return self._end

    def __iter__(self) -> Iterator[Result]:
        seen = 0
        while True:
            with self._lock:
                self._changed.wait_for(lambda: seen < len(self.results) or self._closed)
                if seen < len(self.results):
                    item = self.results[seen]
                elif self._error:
                    raise self._error
                else:
                    return
            seen += 1
            yield item

    def __enter__(self) -> Stream:
        return self

    def __exit__(self, *exc: object) -> None:
        self.end()
        try:
            self.wait(timeout=30)
        except VoicemailDetectorError:
            pass
        finally:
            self.close()

    def _run(self) -> None:
        opened = False
        try:
            with connect(
                self._url,
                additional_headers=without_user_agent(self._headers),
                user_agent_header=self._headers.get("User-Agent"),
                compression=None,
                open_timeout=CONNECT_TIMEOUT,
            ) as conn:
                opened = True
                self._serve(conn)
        except InvalidStatus as err:
            self._fail(api_error(err.response.status_code, err.response.body or b""))
        except TimeoutError:
            self._fail(VoicemailDetectorError("timeout", "the stream did not open in time"))
        except (OSError, WebSocketException) as err:
            what = "stream failed" if opened else "could not reach the API"
            self._fail(VoicemailDetectorError("connection", f"{what}: {err}"))

    def _serve(self, conn: ClientConnection) -> None:
        try:
            # Held frames go first, under the lock, so a frame sent meanwhile cannot overtake them.
            with self._lock:
                if self._closed:
                    conn.close_socket()
                    return
                for part in self._pending:
                    conn.send(part)
                self._pending = []
                if self._end_asked:
                    conn.send(END)
                self._conn = conn
                self._changed.notify_all()
            for message in conn:
                if isinstance(message, str):
                    self._message(message)
        except ConnectionClosed:
            pass
        if conn.close_code == 1000:
            with self._lock:
                self._finish(StreamEnd(audio_ms=self._audio_ms, reason=conn.close_reason or ""))
        else:
            reason = f": {conn.close_reason}" if conn.close_reason else ""
            self._fail(VoicemailDetectorError("connection", f"the stream closed early ({conn.close_code}{reason})"))

    def _message(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        kind = msg.get("type")
        if kind == "result":
            r = result(msg)
            with self._lock:
                self.results.append(r)
                self._audio_ms = max(self._audio_ms, r.at_ms)
                if r.stage == "decision" and self._decided is None:
                    self._decided = r
                self._changed.notify_all()
            if self._on_result:
                self._on_result(r)
        elif kind == "done":
            with self._lock:
                self._audio_ms = msg.get("audio_ms", self._audio_ms)

    def _finish(self, end: StreamEnd) -> None:
        if self._closed:
            return
        self._closed = True
        self._pending = []
        self._end = end
        self._changed.notify_all()

    def _fail(self, error: VoicemailDetectorError) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._pending = []
            self._error = error
            conn = self._conn
            self._changed.notify_all()
        if conn is not None:
            conn.close_socket()
        if self._on_error:
            self._on_error(error)
