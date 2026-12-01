"""A relay for Twilio Media Streams: Twilio sends the callee's audio here, this sends it on to
Voicemail Detector, and a machine is hung up through Twilio's REST API. The call itself never
waits: start the stream before the call's own TwiML.

    <Response>
      <Start><Stream url="wss://your-host/twilio" track="inbound_track" /></Start>
      ...the call's TwiML, which runs right away...
    </Response>

VD_API_KEY, TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN come from the environment.
"""

import asyncio
import base64
import json
import os
import urllib.parse
import urllib.request

from websockets.asyncio.server import serve

from voicemaildetector import AsyncVoicemailDetector

vd = AsyncVoicemailDetector()
SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")


def hang_up(call_sid: str) -> None:
    url = f"https://api.twilio.com/2010-04-01/Accounts/{SID}/Calls/{call_sid}.json"
    auth = base64.b64encode(f"{SID}:{TOKEN}".encode()).decode()
    body = urllib.parse.urlencode({"Status": "completed"}).encode()
    request = urllib.request.Request(url, data=body, headers={"Authorization": f"Basic {auth}"})
    urllib.request.urlopen(request, timeout=10).close()


async def relay(socket):
    call = None
    try:
        async for raw in socket:
            msg = json.loads(raw)
            if msg["event"] == "start":
                call_sid = msg["start"]["callSid"]

                async def on_result(r, call_sid=call_sid):
                    print(call_sid, r.verdict, r.at_ms, flush=True)
                    if r.verdict == "machine":
                        try:
                            await asyncio.to_thread(hang_up, call_sid)
                        except OSError as err:
                            print(call_sid, "hang-up failed:", err, flush=True)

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
