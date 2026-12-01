"""A relay for Telnyx media streaming: Telnyx sends the callee's audio here, this sends it on to
Voicemail Detector, and a machine is hung up through Telnyx Call Control. Start the stream when
the call is answered with stream_url "wss://your-host/telnyx", stream_track "inbound_track" and
stream_codec "PCMU"; the call goes on at once.

VD_API_KEY and TELNYX_API_KEY come from the environment.
"""

import asyncio
import base64
import json
import os
import urllib.request

from websockets.asyncio.server import serve

from voicemaildetector import AsyncVoicemailDetector

vd = AsyncVoicemailDetector()


def hang_up(call_control_id: str) -> None:
    request = urllib.request.Request(
        f"https://api.telnyx.com/v2/calls/{call_control_id}/actions/hangup",
        data=b"{}",
        headers={"Authorization": f"Bearer {os.environ.get('TELNYX_API_KEY', '')}", "Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=10).close()


async def relay(socket):
    call = None
    try:
        async for raw in socket:
            msg = json.loads(raw)
            if msg["event"] == "start":
                call_id = msg["start"]["call_control_id"]

                async def on_result(r, call_id=call_id):
                    print(call_id, r.verdict, r.at_ms, flush=True)
                    if r.verdict == "machine":
                        try:
                            await asyncio.to_thread(hang_up, call_id)
                        except OSError as err:
                            print(call_id, "hang-up failed:", err, flush=True)

                call = vd.stream(encoding="mulaw", on_result=on_result)
            elif msg["event"] == "media" and call:
                call.send(base64.b64decode(msg["media"]["payload"]))
            elif msg["event"] == "stop" and call:
                call.end()
    finally:
        if call:
            call.end()


async def main():
    async with serve(relay, "0.0.0.0", int(os.environ.get("PORT", "8080"))) as server:
        await server.serve_forever()


asyncio.run(main())
