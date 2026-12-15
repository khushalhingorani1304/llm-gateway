"""Fake OpenAI-compatible provider with a fixed response delay, used to
measure the gateway's own overhead without network or model noise."""
import asyncio
import os

from fastapi import FastAPI, Request

DELAY_S = float(os.environ.get("MOCK_DELAY_MS", "50")) / 1000
app = FastAPI()


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    await asyncio.sleep(DELAY_S)
    return {
        "id": "mock",
        "object": "chat.completion",
        "model": body.get("model"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 20, "completion_tokens": 1, "total_tokens": 21},
    }
