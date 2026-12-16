"""Tests for the HTTP API: validation, origin, rate limits, and the routes."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from rayu_rag.api import create_app
from rayu_rag.api import ratelimit
from rayu_rag.api.origin import is_allowed_origin
from rayu_rag.api.ratelimit import consume_global, consume_ip
from rayu_rag.api.validation import ValidationError, validate_messages
from rayu_rag.config import Config

DAY_MS = 86_400_000
T0 = 1_800_000_000_000  # a fixed instant, well inside one UTC day


@pytest.fixture(autouse=True)
def _fresh_limits(monkeypatch: pytest.MonkeyPatch):
    for name in (
        "RAYU_BOT_IP_WINDOW_LIMIT",
        "RAYU_BOT_IP_WINDOW_MINUTES",
        "RAYU_BOT_IP_DAILY_LIMIT",
        "RAYU_BOT_GLOBAL_DAILY_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    ratelimit.reset()
    yield
    ratelimit.reset()


def _config(tmp_path: Path, **overrides) -> Config:
    base = Config(corpus_dir=tmp_path / "no-corpus", index_dir=tmp_path / "no-index", llm_mode="mock")
    return replace(base, **overrides)


@pytest.fixture
def client(tmp_path: Path, tiny_loaded_index) -> TestClient:
    return TestClient(create_app(_config(tmp_path), index=tiny_loaded_index, web_dir=tmp_path / "web"))


def _chat(client: TestClient, text: str = "How do I install?", **kwargs) -> httpx.Response:
    return client.post("/api/support-chat", json={"messages": [{"role": "user", "content": text}]}, **kwargs)


def _events(response: httpx.Response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line]


# --- validation -------------------------------------------------------------

def test_validate_trims_and_drops_extra_keys() -> None:
    out = validate_messages([
        {"role": "user", "content": " hi ", "extra": "x"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "install?"},
    ])
    assert out == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "install?"},
    ]


@pytest.mark.parametrize(
    "messages",
    [
        "not a list",
        [],
        [{"role": "user", "content": "x"}] * 13,
        [{"role": "system", "content": "x"}],
        [{"role": "user", "content": "   "}],
        [{"role": "user", "content": 5}],
        [{"role": "user", "content": "x" * 2001}],
        [{"role": "user", "content": "x" * 2000}] * 5,
        [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}],
        ["not a dict"],
    ],
)
def test_validate_rejects(messages) -> None:
    with pytest.raises(ValidationError) as excinfo:
        validate_messages(messages)
    assert excinfo.value.code == "invalid_request"


def test_validate_accepts_limits_exactly() -> None:
    msgs = [{"role": "user", "content": "x" * 2000}] * 4
    assert len(validate_messages(msgs)) == 4


# --- origin -----------------------------------------------------------------

@pytest.mark.parametrize(
    ("origin", "host", "fwd", "allow", "expected"),
    [
        (None, "rayucode.com", None, None, True),
        ("", "rayucode.com", None, None, True),
        ("https://rayucode.com", "rayucode.com", None, None, True),
        ("https://rayucode.com", "rayucode.com:443", None, None, True),
        ("https://rayucode.com:443", "rayucode.com", None, None, True),
        ("http://127.0.0.1:8000", "127.0.0.1:8000", None, None, True),
        ("http://127.0.0.1:8000", "127.0.0.1:9000", None, None, False),
        ("https://evil.example", "rayucode.com", None, None, False),
        ("https://rayucode.com", "internal:8000", "rayucode.com, proxy", None, True),
        ("https://app.example", "rayucode.com", None, "https://a.test, https://app.example", True),
        ("http://app.example", "rayucode.com", None, "https://app.example", False),
        ("null", "rayucode.com", None, None, False),
        ("not a url", "rayucode.com", None, None, False),
        ("ftp://rayucode.com", "rayucode.com", None, None, False),
    ],
)
def test_is_allowed_origin(origin, host, fwd, allow, expected) -> None:
    assert is_allowed_origin(origin, host, fwd, allow) is expected


# --- rate limits ------------------------------------------------------------

def test_ip_window_blocks_then_slides() -> None:
    for i in range(6):
        result = consume_ip("1.2.3.4", now=T0 + i)
        assert result.ok and result.remaining == 5 - i
    blocked = consume_ip("1.2.3.4", now=T0 + 10)
    assert not blocked.ok and blocked.remaining == 0
    assert blocked.reset_at == T0 + 10 * 60_000
    assert blocked.retry_after_sec == 600
    assert consume_ip("5.6.7.8", now=T0 + 10).ok  # other IPs are independent
    assert consume_ip("1.2.3.4", now=T0 + 10 * 60_000).ok  # first hit has slid out


def test_ip_daily_cap_and_blocked_requests_are_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAYU_BOT_IP_DAILY_LIMIT", "3")
    start = (T0 // DAY_MS) * DAY_MS
    for i in range(3):
        assert consume_ip("ip", now=start + i * 3_600_000).ok
    blocked = consume_ip("ip", now=start + 4 * 3_600_000)
    assert not blocked.ok and blocked.reset_at == start + DAY_MS
    # Blocked attempts consumed nothing; the next UTC day starts fresh.
    assert consume_ip("ip", now=start + DAY_MS).ok


def test_global_daily_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAYU_BOT_GLOBAL_DAILY_LIMIT", "2")
    assert consume_global(now=T0).ok
    assert consume_global(now=T0).remaining == 0
    assert not consume_global(now=T0).ok
    assert consume_global(now=T0 + DAY_MS).ok


# --- routes -----------------------------------------------------------------

def test_health(client: TestClient, tiny_loaded_index) -> None:
    body = client.get("/api/health").json()
    assert body == {
        "status": "ok",
        "index_version": "fixture-corpus",
        "chunk_count": tiny_loaded_index.artifact.chunk_count,
        "ranker": "keyword",
        "llm_mode": "mock",
    }


def test_docs_derived_from_chunks(client: TestClient, tiny_loaded_index) -> None:
    docs = client.get("/api/docs").json()["documents"]
    assert {d["slug"] for d in docs} == {c.slug for c in tiny_loaded_index.chunks}
    assert sum(d["chunk_count"] for d in docs) == len(tiny_loaded_index.chunks)
    assert all("#" not in d["source_url"] for d in docs)


def test_docs_prefers_documents_jsonl(tmp_path: Path, tiny_loaded_index) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    row = {
        "slug": "x", "title": "X", "source_path": "docs/x.md", "source_url": "/docs/x",
        "sha256": "0", "char_count": 1, "word_count": 1, "heading_count": 1, "chunk_count": 7,
    }
    (corpus / "documents.jsonl").write_text(json.dumps(row) + "\n")
    app = create_app(_config(tmp_path, corpus_dir=corpus), index=tiny_loaded_index)
    docs = TestClient(app).get("/api/docs").json()["documents"]
    assert docs == [{"slug": "x", "title": "X", "source_url": "/docs/x", "chunk_count": 7}]


def test_retrieve_route_only_in_debug(tmp_path: Path, tiny_loaded_index) -> None:
    off = TestClient(create_app(_config(tmp_path), index=tiny_loaded_index))
    assert off.get("/api/retrieve", params={"q": "install"}).status_code == 404

    on = TestClient(create_app(_config(tmp_path, debug=True), index=tiny_loaded_index))
    query = tiny_loaded_index.chunks[0].text.split()[0]
    body = on.get("/api/retrieve", params={"q": query, "k": 2}).json()
    assert body["query"] == query and len(body["hits"]) <= 2
    assert on.get("/api/retrieve", params={"q": "x", "ranker": "nope"}).json()["error"] == "invalid_request"
    assert on.get("/api/retrieve").status_code == 400


def test_chat_streams_sources_deltas_done(client: TestClient, tiny_loaded_index) -> None:
    query = " ".join(tiny_loaded_index.chunks[0].text.split()[:6])
    response = _chat(client, query)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = _events(response)
    assert events[0]["type"] == "sources"
    assert events[-1] == {"type": "done"}
    assert all(e["type"] == "delta" for e in events[1:-1]) and len(events) > 2
    sources = events[0]["sources"]
    assert 1 <= len(sources) <= 4
    assert len({s["url"] for s in sources}) == len(sources)
    assert all(set(s) == {"title", "url"} for s in sources)


def test_chat_refuses_with_no_sources_when_nothing_matches(client: TestClient) -> None:
    events = _events(_chat(client, "zzqqxx"))
    assert events[0] == {"type": "sources", "sources": []}
    answer = "".join(e["text"] for e in events if e["type"] == "delta")
    assert "could not find" in answer
    assert events[-1] == {"type": "done"}


def test_chat_refuses_below_threshold(tmp_path: Path, tiny_loaded_index) -> None:
    app = create_app(_config(tmp_path, refusal_threshold=1e9), index=tiny_loaded_index)
    query = " ".join(tiny_loaded_index.chunks[0].text.split()[:6])
    events = _events(_chat(TestClient(app), query))
    assert events[0] == {"type": "sources", "sources": []}


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"msgs": []}', b'{"messages": [{"role": "assistant", "content": "x"}]}'],
)
def test_chat_invalid_request(client: TestClient, body: bytes) -> None:
    response = client.post("/api/support-chat", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert "message" in response.json()


def test_chat_forbidden_origin(client: TestClient) -> None:
    response = _chat(client, headers={"origin": "https://evil.example"})
    assert response.status_code == 403
    assert response.json()["error"] == "forbidden_origin"
    assert _chat(client, headers={"origin": "http://testserver"}).status_code == 200


def test_chat_rate_limited_per_ip(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAYU_BOT_IP_WINDOW_LIMIT", "2")
    headers = {"x-forwarded-for": "9.9.9.9, 10.0.0.1"}
    assert _chat(client, headers=headers).status_code == 200
    assert _chat(client, headers=headers).status_code == 200
    response = _chat(client, headers=headers)
    assert response.status_code == 429
    assert response.json()["error"] == "rate_limited"
    assert int(response.headers["retry-after"]) >= 1
    assert _chat(client, headers={"x-forwarded-for": "8.8.8.8"}).status_code == 200


def test_chat_rate_limited_globally(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAYU_BOT_GLOBAL_DAILY_LIMIT", "1")
    assert _chat(client, headers={"x-forwarded-for": "1.1.1.1"}).status_code == 200
    response = _chat(client, headers={"x-forwarded-for": "2.2.2.2"})
    assert response.status_code == 429 and response.json()["error"] == "rate_limited"


def test_chat_gateway_without_key_is_not_configured(tmp_path: Path, tiny_loaded_index) -> None:
    app = create_app(_config(tmp_path, llm_mode="gateway", bot_api_key=None), index=tiny_loaded_index)
    response = _chat(TestClient(app))
    assert response.status_code == 503
    assert response.json()["error"] == "not_configured"


def _gateway_app(tmp_path: Path, index, handler) -> TestClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    config = _config(tmp_path, llm_mode="gateway", bot_api_key="rayu_sk_live_test")
    return TestClient(create_app(config, index=index, http_client=http))


def test_chat_upstream_auth_is_envelope_with_no_partial_answer(tmp_path: Path, tiny_loaded_index) -> None:
    client = _gateway_app(tmp_path, tiny_loaded_index, lambda request: httpx.Response(401, text="bad key"))
    response = _chat(client)
    assert response.status_code == 502
    assert response.json()["error"] == "upstream_auth"


def test_chat_relays_gateway_sse(tmp_path: Path, tiny_loaded_index) -> None:
    sse = (
        'data: {"choices":[{"delta":{"content":"Run "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"the installer."}}]}\n\n'
        "data: [DONE]\n\n"
    )
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    events = _events(_chat(_gateway_app(tmp_path, tiny_loaded_index, handler)))
    assert seen["auth"] == "Bearer rayu_sk_live_test"
    assert [e["type"] for e in events] == ["sources", "delta", "delta", "done"]
    assert "".join(e["text"] for e in events[1:3]) == "Run the installer."


def test_chat_mid_stream_failure_is_error_event(tmp_path: Path, tiny_loaded_index) -> None:
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
            raise httpx.ReadError("connection dropped")

    client = _gateway_app(tmp_path, tiny_loaded_index, lambda request: httpx.Response(200, stream=Broken()))
    events = _events(_chat(client))
    assert [e["type"] for e in events] == ["sources", "delta", "error"]
    assert events[-1]["code"] == "upstream"


# --- app wiring -------------------------------------------------------------

def test_missing_index_and_chunks_fails_with_hint(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="build-index"):
        create_app(_config(tmp_path))


def test_missing_index_falls_back_to_chunks(tmp_path: Path, repo_root: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "chunks.jsonl").write_text((repo_root / "tests/fixtures/tiny_chunks.jsonl").read_text())
    app = create_app(_config(tmp_path, corpus_dir=corpus, ranker="bm25", debug=True))
    client = TestClient(app)
    health = client.get("/api/health").json()
    assert health["index_version"] == "unindexed" and health["chunk_count"] > 0
    word = app.state.index.chunks[0].text.split()[-1]
    body = client.get("/api/retrieve", params={"q": word}).json()
    assert body["used_fallback"] is True and body["hits"]
    assert _chat(client, word).status_code == 200


def test_frontend_served_when_present(tmp_path: Path, tiny_loaded_index) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>chat</title>")
    (web / "app.js").write_text("console.log(1)")
    client = TestClient(create_app(_config(tmp_path), index=tiny_loaded_index, web_dir=web))
    assert "<title>chat</title>" in client.get("/").text
    assert client.get("/static/app.js").text == "console.log(1)"


def test_frontend_gets_docs_site_base(tmp_path: Path, tiny_loaded_index) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text('<meta name="docs-site-base" content="__DOCS_SITE_BASE__">')
    config = _config(tmp_path, docs_site_base='https://docs.example/"x')
    page = TestClient(create_app(config, index=tiny_loaded_index, web_dir=web)).get("/").text
    assert page == '<meta name="docs-site-base" content="https://docs.example/&quot;x">'


def test_real_frontend_is_served(tmp_path: Path, tiny_loaded_index, repo_root: Path) -> None:
    client = TestClient(create_app(_config(tmp_path), index=tiny_loaded_index, web_dir=repo_root / "web"))
    page = client.get("/").text
    assert 'content="https://rayucode.com"' in page and "/static/app.js" in page
    for asset in ("app.js", "style.css"):
        assert client.get(f"/static/{asset}").status_code == 200


def test_root_without_frontend_is_404(client: TestClient) -> None:
    assert client.get("/").status_code == 404
