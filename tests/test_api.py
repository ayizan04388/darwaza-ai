import json
import re
from types import SimpleNamespace as NS

import httpx2
import pytest
from fastapi.testclient import TestClient
from google.genai import errors, types

from app import config, db, gemini, main

HELLO = {"messages": [{"role": "user", "content": "Salam"}]}


def piece(text="", finish=None, used=(0, 0)):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=text)]), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=used[0], total_token_count=sum(used)),
    )


REPLY = [piece("Walaikum "), piece("assalam", "STOP", (4, 6))]


def fail(code):
    return errors.APIError(code, {"error": {"message": "secret detail", "status": "X"}})


class FakeGemini:
    """Har call par agla jawab. Jawab ke andar Exception ho to wahin phat-ta hai."""

    def __init__(self, *answers):
        self.models, self.answers, self.calls = self, list(answers), []

    def generate_content_stream(self, **call):
        self.calls.append(call)
        answer = self.answers.pop(0)
        for item in answer if isinstance(answer, list) else [answer]:
            if isinstance(item, Exception):
                raise item
            yield item


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(gemini.time, "sleep", lambda _: None)
    db.init_db()
    with db.get_db() as conn:
        for table in ("api_keys", "counts", "requests", "wrong_keys"):
            conn.execute(f"DELETE FROM {table}")
    yield
    assert main.slots._value == config.AT_ONCE  # har test ke baad sab slot khaali
    db.close()


@pytest.fixture
def web():
    with TestClient(main.app) as client:
        yield client


@pytest.fixture
def key():
    return {"Authorization": f"Bearer {db.create_key()[0]}"}


@pytest.fixture
def fake(monkeypatch):
    def use(*answers):
        client = FakeGemini(*answers)
        monkeypatch.setattr(gemini, "client", client)
        return client

    return use


def chat(web, key, **extra):
    return web.post("/v1/chat/completions", headers=key, json=HELLO | extra)


def events(response):
    return [line.removeprefix("data: ") for line in response.text.split("\n\n") if line]


# ---------- chat ----------
def test_chat(web, key, fake):
    used = fake(REPLY)
    response = chat(web, key, temperature=0.2, max_tokens=50)
    body = response.json()
    assert body["choices"][0] == {
        "index": 0, "message": {"role": "assistant", "content": "Walaikum assalam"}, "finish_reason": "stop",
    }
    assert body["usage"] == {"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10}
    assert body["model"] == gemini.MODELS[0]
    assert response.headers["X-RateLimit-Remaining-Requests"] == str(config.PER_MINUTE - 1)
    assert used.calls[0]["config"].max_output_tokens == 50


def test_roles_reach_gemini(web, key, fake):
    used = fake(REPLY)
    web.post("/v1/chat/completions", headers=key, json={"messages": [
        {"role": "system", "content": "Chhota jawab"},
        {"role": "user", "content": "Salam"},
        {"role": "assistant", "content": "Ji"},
        {"role": "user", "content": [{"type": "text", "text": "Kaise ho"}]},
    ]})
    call = used.calls[0]
    assert call["config"].system_instruction == "Chhota jawab"
    assert [(c.role, c.parts[0].text) for c in call["contents"]] == [("user", "Salam"), ("model", "Ji"), ("user", "Kaise ho")]


def test_stream(web, key, fake):
    fake(REPLY)
    response = chat(web, key, stream=True, stream_options={"include_usage": True})
    assert response.headers["content-type"].startswith("text/event-stream")
    *chunks, done = events(response)
    chunks = [json.loads(c) for c in chunks]
    assert done == "[DONE]"
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks[:-1]) == "Walaikum assalam"
    assert chunks[-2]["choices"][0]["finish_reason"] == "stop"
    assert chunks[-1]["usage"]["total_tokens"] == 10


def test_busy_model_is_replaced(web, key, fake):
    used = fake(fail(503), httpx2.ReadTimeout("slow"), REPLY)
    assert chat(web, key).json()["model"] == gemini.MODELS[2]
    assert [c["model"] for c in used.calls] == list(gemini.MODELS)


def test_chosen_model_is_never_replaced(web, key, fake):
    used = fake(fail(503), REPLY)
    assert chat(web, key, model=gemini.MODELS[1]).json()["model"] == gemini.MODELS[1]
    assert {c["model"] for c in used.calls} == {gemini.MODELS[1]}


@pytest.mark.parametrize("stream", [False, True])
def test_all_busy_gives_503_without_details(web, key, fake, stream):
    fake(*[fail(503)] * gemini.TRIES)
    response = chat(web, key, stream=stream)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert "secret" not in response.text


def test_stream_that_breaks_midway_says_so(web, key, fake):
    fake([piece("Walaikum "), fail(503)])
    *_, last = events(chat(web, key, stream=True))
    assert json.loads(last)["error"]["code"] == "model_busy"


def test_reply_that_breaks_midway_is_asked_again(web, key, fake):
    fake([piece("Walaikum "), fail(503)], REPLY)
    body = chat(web, key).json()
    assert body["choices"][0]["message"]["content"] == "Walaikum assalam"
    assert body["model"] == gemini.MODELS[1]


def test_gemini_refusing_is_not_retried(web, key, fake):
    used = fake(fail(400))
    assert chat(web, key).status_code == 400
    assert len(used.calls) == 1


def test_blocked_prompt(web, key, fake):
    blocked = types.GenerateContentResponse(
        prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY")
    )
    fake(blocked)
    assert chat(web, key).json()["choices"][0]["finish_reason"] == "content_filter"


@pytest.mark.parametrize("extra", [
    {"messages": []},
    {"messages": [{"role": "assistant", "content": "Ji"}]},
    {"messages": [{"role": "user", "content": "  "}]},
    {"messages": [{"role": "user", "content": "x" * (main.MAX_CHARS + 1)}]},
    {"temperature": 3}, {"max_tokens": 99999}, {"n": 2},
    {"tools": [{"type": "function"}]},
])
def test_bad_input(web, key, fake, extra):
    used = fake()
    response = chat(web, key, **extra)
    assert response.status_code == 400
    assert response.json()["error"]["type"] == "invalid_request_error"
    assert used.calls == [] and db.count_today("everyone") == 0


def test_unknown_model(web, key):
    assert chat(web, key, model="gpt-99").json()["error"]["code"] == "model_not_found"


def test_slot_is_freed_when_app_leaves_midway(key, fake):
    fake(REPLY)
    key_id = db.find_key(key["Authorization"].split()[1])["id"]
    main.slots.acquire()
    pieces = main.produce(main.Chat(**HELLO), key_id)
    next(pieces)
    next(pieces)
    pieces.close()
    assert db.recent_requests(key_id)[0]["status"] == 499


def test_too_many_at_once(web, key):
    for _ in range(config.AT_ONCE):
        main.slots.acquire()
    response = chat(web, key)
    for _ in range(config.AT_ONCE):
        main.slots.release()
    assert response.json()["error"]["code"] == "server_busy"


# ---------- keys ----------
def test_new_key_works_and_is_stored_only_as_hash(web, fake):
    fake(REPLY)
    key = web.post("/keys").json()["key"]
    assert key.startswith("dz_") and len(key) > 30
    assert chat(web, {"Authorization": f"Bearer {key}"}).status_code == 200
    with db.get_db() as conn:
        assert key not in str([dict(r) for r in conn.execute("SELECT * FROM api_keys").fetchall()])


def test_keys_per_visitor(web):
    codes = [web.post("/keys").status_code for _ in range(config.KEYS_PER_VISITOR + 1)]
    assert codes == [201] * config.KEYS_PER_VISITOR + [429]


@pytest.mark.parametrize("path", ["/v1/models", "/v1/usage"])
def test_key_is_needed(web, path):
    response = web.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "missing_key"
    assert web.get(path, headers={"Authorization": "Bearer dz_galat"}).json()["error"]["code"] == "invalid_key"


def test_wrong_keys_lock_the_visitor_for_hours(web, key, monkeypatch):
    for _ in range(config.WRONG_KEYS):
        assert web.get("/v1/usage", headers={"Authorization": "Bearer dz_galat"}).status_code == 401
    locked = web.get("/v1/usage", headers=key)
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > (config.LOCK_HOURS - 1) * 3600
    later = db.now() + config.LOCK_HOURS * 3600 + 1
    monkeypatch.setattr(db, "now", lambda: later)
    assert web.get("/v1/usage", headers=key).status_code == 200


def test_expired_key(web, key, monkeypatch):
    later = db.now() + config.KEY_DAYS * 86400 + 1
    monkeypatch.setattr(db, "now", lambda: later)
    assert web.get("/v1/usage", headers=key).json()["error"]["code"] == "expired_key"


def test_deleted_key_stops_working(web, key):
    assert web.delete("/v1/key", headers=key).status_code == 204
    assert web.get("/v1/usage", headers=key).status_code == 401


# ---------- limits aur hisaab ----------
def test_per_minute_limit_resets(web, key, fake, monkeypatch):
    clock = (db.now() // 60 + 1) * 60
    monkeypatch.setattr(db, "now", lambda: clock)
    monkeypatch.setattr(config, "PER_MINUTE", 1)
    fake(REPLY, REPLY)
    assert chat(web, key).status_code == 200
    blocked = chat(web, key)
    assert blocked.json()["error"]["code"] == "per_minute"
    assert blocked.headers["Retry-After"] == "60"
    monkeypatch.setattr(db, "now", lambda: clock + 60)
    assert chat(web, key).status_code == 200


@pytest.mark.parametrize("name, code", [
    ("REQUESTS_PER_DAY", "daily_requests"), ("TOKENS_PER_DAY", "daily_tokens"), ("REQUESTS_EVERYONE", "quota_over"),
])
def test_daily_limits(web, key, fake, monkeypatch, name, code):
    used = fake(REPLY, REPLY)
    monkeypatch.setattr(config, name, 1)
    assert chat(web, key).status_code == 200
    assert chat(web, key).json()["error"]["code"] == code
    assert len(used.calls) == 1


def test_usage_counts_only_own_requests(web, key, fake):
    fake(REPLY, *[fail(503)] * gemini.TRIES)
    other = {"Authorization": f"Bearer {db.create_key()[0]}"}
    chat(web, key)
    chat(web, key)
    mine = web.get("/v1/usage", headers=key).json()
    assert mine["today"] == {"requests": 2, "tokens": 10}
    assert sorted(r["status"] for r in mine["recent"]) == [200, 503]
    assert web.get("/v1/usage", headers=other).json()["recent"] == []


def test_messages_and_ip_are_never_saved(web, key, fake):
    fake(REPLY)
    chat(web, key)
    with db.get_db() as conn:
        saved = str([[dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()] for t in ("counts", "requests")])
    assert "Salam" not in saved and "assalam" not in saved and "testclient" not in saved


def test_big_body_and_headers(web):
    assert web.post("/keys", content=b"x" * (main.MAX_BODY + 1)).status_code == 413
    assert web.post("/keys", content=iter([b"x"])).status_code == 413
    assert web.get("/health").headers["X-Content-Type-Options"] == "nosniff"


def test_visitor_identity(monkeypatch):
    def who(ip, header=None):
        headers = {"cf-connecting-ip": header} if header else {}
        return main.visitor(NS(client=NS(host=ip), headers=headers))

    assert who("1.2.3.4") != who("1.2.3.5")
    assert who("2001:db8:1:1::5") == who("2001:db8:1:1:ffff::9") != who("2001:db8:1:2::5")
    assert who("1.2.3.4", "9.9.9.9") == who("1.2.3.4")  # laptop par header par bharosa nahi
    monkeypatch.setattr(config, "ON_RENDER", True)
    assert who("10.0.0.1", "9.9.9.9") == who("10.0.0.2", "9.9.9.9")


def test_page_and_its_files_load(web):
    page = web.get("/")
    assert "script-src 'self'" in page.headers["Content-Security-Policy"]
    files = re.findall(r'(?:href|src)="(/static/[^"]+)"', page.text)
    assert len(files) >= 4
    for path in files:
        assert web.get(path).status_code == 200


def test_files_outside_static_are_not_served(web):
    for path in ("/static/%2e%2e/config.py", "/.env", "/static/..%2f..%2f.env"):
        assert web.get(path).status_code == 404
