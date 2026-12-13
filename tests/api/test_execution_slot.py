import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event

import httpx
import pytest

from northstar_rag.api import create_app
from northstar_rag.api.models import IndexResponse, ServerSettings
from northstar_rag.api.runtime import LocalRuntime
from northstar_rag.pipeline import Answer, AnswerStatus, AnswerTrace


async def disconnected_post(app, sent, receive_queue):
    body = b'{"question":"First?"}'
    receive_queue.put_nowait({"type": "http.request", "body": body})

    async def send(message):
        sent.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/questions/ask",
            "raw_path": b"/questions/ask",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 8000),
        },
        receive_queue.get,
        send,
    )


async def ask_when_ready(client):
    async with asyncio.timeout(4):
        while True:
            response = await client.post("/questions/ask", json={"question": "Next?"})
            if response.status_code != 409:
                return response
            await asyncio.sleep(0.01)


@pytest.mark.unit
@pytest.mark.parametrize("interrupt", ["cancel", "disconnect", "timeout"])
def test_slot_holds_after_request_ends_until_blocking_work_finishes(interrupt):
    started = Event()
    release = Event()
    closed = Event()
    calls = []

    def ask(question: str) -> Answer:
        calls.append(question)
        if question == "First?":
            started.set()
            assert release.wait(5)
        return Answer(AnswerStatus.ABSTAINED, AnswerTrace(), "inapplicable")

    @contextmanager
    def runtime(_settings: ServerSettings) -> Iterator[LocalRuntime]:
        try:
            yield LocalRuntime(
                ask,
                IndexResponse(document_count=1, chunk_count=1, sample=None),
            )
        finally:
            closed.set()

    async def scenario():
        app = create_app(
            ServerSettings(ask_timeout_seconds=0.15), runtime_factory=runtime
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as client,
        ):
            post = {"question": "First?"}
            receive_queue = asyncio.Queue()
            sent = []
            if interrupt == "disconnect":
                request = asyncio.create_task(
                    disconnected_post(app, sent, receive_queue)
                )
            else:
                request = asyncio.create_task(client.post("/questions/ask", json=post))
            try:
                assert await asyncio.to_thread(started.wait, 2)
                assert (await client.get("/health")).status_code == 200
                assert (await client.get("/index")).status_code == 200
                busy = await client.post(
                    "/questions/ask", json={"question": "Overlapping?"}
                )
                assert busy.status_code == 409
                assert busy.json()["error"]["code"] == "busy"
                async with asyncio.timeout(1):
                    scrape = await client.get("/metrics")
                assert scrape.status_code == 200
                assert (
                    "northstar_http_requests_total"
                    '{route="/questions/ask",status="409"} 1.0' in scrape.text
                )
                assert 'outcome="abstained"} 0.0' in scrape.text
                assert not release.is_set()
                if interrupt == "cancel":
                    request.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await request
                elif interrupt == "disconnect":
                    receive_queue.put_nowait({"type": "http.disconnect"})
                    await request
                    assert sent[0]["status"] == 499
                else:
                    response = await request
                    assert response.status_code == 504
                    assert response.json()["error"]["code"] == "answer_timeout"
                second = await client.post(
                    "/questions/ask", json={"question": "Still busy?"}
                )
                assert second.status_code == 409
                assert calls == ["First?"]
                assert not closed.is_set()
            finally:
                release.set()
            assert (await ask_when_ready(client)).status_code == 200
        assert calls == ["First?", "Next?"]
        assert closed.is_set()

    asyncio.run(scenario())
