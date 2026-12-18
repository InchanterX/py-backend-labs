"""Unstable upstream from lab 6, run only in a dedicated test subprocess."""

import asyncio
import os
import signal
import time

from fastapi import FastAPI, Query, Response
from fastapi.responses import StreamingResponse

app = FastAPI()


async def broken_stream(delay):
    yield b"1" * 1000
    yield b"2" * 1000
    await asyncio.sleep(delay)
    raise ConnectionResetError("Injected stream failure")


@app.api_route("/{scenario}/{path:path}", methods=["GET", "POST"])
async def unstable(scenario: str, status_code: int = Query(200), delay: float = Query(0.02)):
    # Path selects the same failure modes as the query switches in the lab.
    if scenario == "delay":
        time.sleep(0.3)
    if scenario == "broken_content":
        return Response(headers={"Content-Length": "1"})
    if scenario == "broken_stream":
        return StreamingResponse(broken_stream(delay))
    if scenario == "shutdown":
        await asyncio.sleep(delay)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(10)
    return Response(
        status_code=status_code, content='{"status":"PROCESSING"}', media_type="application/json"
    )
