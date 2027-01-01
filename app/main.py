"""Darwaza AI: LLM ke aage lagne wala API darwaza.

POST   /keys                   trial key banata hai (login nahi chahiye)
POST   /v1/chat/completions    OpenAI jaisa chat, `stream` ke saath bhi
GET    /v1/models              kaunse model mil sakte hain
GET    /v1/usage               is key ka hisaab
DELETE /v1/key                 key band karna
GET    /                       3D page, aur /docs par poora API
"""

import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal

import anyio
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.exceptions import HTTPException

from app import config, db, gemini

log = logging.getLogger("uvicorn.error")

MAX_BODY = 64_000  # bytes
MAX_CHARS = 12_000  # sab messages milakar
STATIC = Path(__file__).parent / "static"
slots = BoundedSemaphore(config.AT_ONCE)


@asynccontextmanager
async def lifespan(_):
    db.init_db()
    yield
    db.close()


app = FastAPI(title="Darwaza AI", version="1.0", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# /docs ka Swagger jsdelivr se aata hai; wo bhi sirf hamare server se baat kar sakta hai
DOCS_CSP = (
    "default-src 'none'; script-src https://cdn.jsdelivr.net 'unsafe-inline'; style-src https://cdn.jsdelivr.net 'unsafe-inline'; "
    "img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
)
# Browser sirf hamare server ki script, style aur font chalayega
PAGE_CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


# ---------- galtiyan, OpenAI ke format mein ----------
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after

    def body(self) -> dict:
        kind = {401: "authentication_error", 429: "rate_limit_error"}.get(
            self.status, "invalid_request_error" if self.status < 500 else "server_error"
        )
        return {"error": {"message": self.message, "type": kind, "param": None, "code": self.code}}


@app.exception_handler(ApiError)
def api_error(_, e: ApiError):
    headers = {"Retry-After": str(e.retry_after)} if e.retry_after else {}
    if e.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(e.body(), e.status, headers)


@app.exception_handler(RequestValidationError)
def bad_input(_, e: RequestValidationError):
    first = e.errors()[0]
    where = ".".join(str(x) for x in first["loc"] if x != "body")
    message = first["msg"].removeprefix("Value error, ")
    return JSONResponse(ApiError(400, "invalid_request", f"{where}: {message}" if where else message).body(), 400)


@app.exception_handler(HTTPException)
def http_error(_, e: HTTPException):
    return JSONResponse(ApiError(e.status_code, "http_error", str(e.detail)).body(), e.status_code, e.headers)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not size.isdigit() or int(size) > MAX_BODY:
            return JSONResponse(ApiError(413, "too_large", f"The body must be under {MAX_BODY} bytes.").body(), 413)
    response = await call_next(request)
    h = response.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    # static files har baar poochi jati hain par badli na hon to dobara download nahi hotin
    h["Cache-Control"] = "no-cache" if request.url.path.startswith("/static/") else "no-store"
    if request.url.path == "/docs":
        h["Content-Security-Policy"] = DOCS_CSP
    if config.ON_RENDER:
        h["Strict-Transport-Security"] = "max-age=31536000"
    return response


# ---------- stream ----------
class ClosingStream(StreamingResponse):
    """Visitor beech mein chala jaye to bhi generator turant band hota hai. Iske bina
    band hona Python ki safai par tika rehta hai aur slot der tak atka reh sakta hai."""

    def __init__(self, generator, **options):
        super().__init__(generator, **options)
        self.generator = generator

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self.generator.close)


# ---------- kaun aaya hai ----------
def visitor(request: Request) -> str:
    """Visitor ki pehchaan. IP address khud kabhi save nahi hota, sirf uska HMAC."""
    ip = request.client.host
    if config.ON_RENDER:  # wahan asli IP Cloudflare batata hai
        ip = request.headers.get("cf-connecting-ip") or ip
    try:  # IPv6 mein ek ghar ko karodon address milte hain, isliye poora /64 ek hi visitor hai
        address = ipaddress.ip_address(ip)
        if address.version == 6:
            ip = str(ipaddress.ip_network((address, 64), strict=False))
    except ValueError:
        pass
    return hmac.new(config.GEMINI_API_KEY.encode(), ip.encode(), hashlib.sha256).hexdigest()[:32]


bearer = HTTPBearer(auto_error=False, description="Your Darwaza key, starting with dz_")


def current_key(request: Request, sent: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> dict:
    if not sent:
        raise ApiError(401, "missing_key", "Send your key in the header: Authorization: Bearer dz_...")
    who = visitor(request)
    if wait := db.locked_for(who):
        raise ApiError(429, "locked", f"Too many wrong keys. Try again in {config.LOCK_HOURS} hours.", wait)
    key = db.find_key(sent.credentials)
    if not key:
        db.wrong_key(who)
        raise ApiError(401, "invalid_key", "This key is not valid.")
    if key["expires_at"] < db.now():
        raise ApiError(401, "expired_key", "This key has expired. Make a new one.")
    return key


Key = Annotated[dict, Depends(current_key)]


def spend(key_id: str) -> dict[str, str]:
    """Limits dekhta hai aur ginti badhata hai. Headers lautata hai taaki app ko pata rahe kitna bacha hai."""
    left_in_minute = 60 - db.now() % 60
    until_midnight = 86400 - db.now() % 86400  # ginti UTC ke hisaab se roz nayi hoti hai
    if db.count_today(f"tokens:{key_id}") >= config.TOKENS_PER_DAY:
        raise ApiError(429, "daily_tokens", f"This key used its {config.TOKENS_PER_DAY} tokens for today.", until_midnight)
    minute = db.count_up(f"minute:{key_id}:{db.now() // 60}")
    if minute > config.PER_MINUTE:
        raise ApiError(429, "per_minute", f"Only {config.PER_MINUTE} requests a minute. Slow down a little.", left_in_minute)
    today = db.count_up(f"requests:{key_id}")
    if today > config.REQUESTS_PER_DAY:
        raise ApiError(429, "daily_requests", f"This key used its {config.REQUESTS_PER_DAY} requests for today.", until_midnight)
    if db.count_up("everyone") > config.REQUESTS_EVERYONE:
        raise ApiError(503, "quota_over", "Today's free quota is used up for everyone. Come back tomorrow.", until_midnight)
    return {
        "X-RateLimit-Limit-Requests": str(config.PER_MINUTE),
        "X-RateLimit-Remaining-Requests": str(config.PER_MINUTE - minute),
        "X-RateLimit-Remaining-Today": str(config.REQUESTS_PER_DAY - today),
    }


# ---------- keys ----------
@app.post("/keys", status_code=201)
def create_key(request: Request):
    if db.count_up(f"keys:{visitor(request)}") > config.KEYS_PER_VISITOR:
        raise ApiError(429, "too_many_keys", f"Only {config.KEYS_PER_VISITOR} new keys a day.")
    key, expires_at = db.create_key()
    return {"key": key, "expires_at": expires_at, "note": "Copy it now. It is shown only once."}


@app.delete("/v1/key", status_code=204)
def delete_key(key: Key):
    db.delete_key(key["id"])


@app.get("/v1/usage")
def usage(key: Key):
    return {
        "expires_at": key["expires_at"],
        "today": {
            "requests": min(db.count_today(f"requests:{key['id']}"), config.REQUESTS_PER_DAY),
            "tokens": db.count_today(f"tokens:{key['id']}"),
        },
        "limits": {
            "requests_per_minute": config.PER_MINUTE,
            "requests_per_day": config.REQUESTS_PER_DAY,
            "tokens_per_day": config.TOKENS_PER_DAY,
        },
        "recent": db.recent_requests(key["id"]),
    }


@app.get("/v1/models")
def models(_: Key):
    return {
        "object": "list",
        "data": [{"id": m, "object": "model", "created": 0, "owned_by": "darwaza"} for m in (gemini.AUTO, *gemini.MODELS)],
    }


# ---------- chat ----------
class TextPart(BaseModel):
    type: Literal["text"]
    text: str


class Message(BaseModel):
    role: Literal["system", "developer", "user", "assistant"]
    content: str | list[TextPart]

    @property
    def text(self) -> str:
        return self.content if isinstance(self.content, str) else "".join(p.text for p in self.content)


class StreamOptions(BaseModel):
    include_usage: bool = False


class Chat(BaseModel):
    model: str = gemini.AUTO
    messages: list[Message] = Field(min_length=1, max_length=40)
    temperature: float | None = Field(None, ge=0, le=2)
    max_tokens: int | None = Field(None, ge=1, le=2048)
    max_completion_tokens: int | None = Field(None, ge=1, le=2048)
    stream: bool = False
    stream_options: StreamOptions | None = None
    n: Literal[1] | None = None
    tools: None = Field(None, description="Not supported")

    @field_validator("tools", mode="before")
    @classmethod
    def no_tools(cls, value):
        if value:
            raise ValueError("Tools are not supported yet.")
        return None

    @model_validator(mode="after")
    def check_messages(self):
        if self.messages[-1].role != "user" or not self.messages[-1].text.strip():
            raise ValueError("The last message must be from the user and not empty.")
        if sum(len(m.text) for m in self.messages) > MAX_CHARS:
            raise ValueError(f"All messages together must be under {MAX_CHARS} characters.")
        return self

    def simple(self) -> list[tuple[str, str]]:
        return [("system" if m.role == "developer" else m.role, m.text) for m in self.messages if m.text]


def produce(chat: Chat, key_id: str) -> Iterator[gemini.Piece | None]:
    """Jawab ke tukde deta hai, aur ant mein hisaab likh kar slot chhodta hai, chahe app
    beech mein hi chali jaye. Pehla `None` is generator ko shuru karne ke liye hai: jo
    generator shuru hi nahi hua uska `finally` kabhi nahi chalta."""
    started, last, status = time.monotonic(), gemini.Piece(chat.model), 499  # 499: app beech mein chali gayi
    try:
        yield None
        limit = chat.max_completion_tokens or chat.max_tokens or 800
        for last in gemini.ask(chat.model, chat.simple(), chat.temperature, limit, whole=not chat.stream):
            yield last
        status = 200
    except gemini.Refused:
        status = 400
        raise
    except Exception:
        status = 503
        raise
    finally:
        slots.release()
        total = last.prompt_tokens + last.completion_tokens
        if total:
            db.count_up(f"tokens:{key_id}", total)
        ms = int((time.monotonic() - started) * 1000)
        db.log_request(key_id, last.model, status, last.prompt_tokens, last.completion_tokens, ms)


def tokens(piece: gemini.Piece) -> dict:
    return {
        "prompt_tokens": piece.prompt_tokens,
        "completion_tokens": piece.completion_tokens,
        "total_tokens": piece.prompt_tokens + piece.completion_tokens,
    }


BUSY = ApiError(503, "model_busy", "The model is busy right now. Try again in a few seconds.", 5)


def as_events(pieces: Iterator[gemini.Piece], first: gemini.Piece, chat: Chat, head: dict) -> Iterator[str]:
    def event(data: dict) -> str:
        return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

    def chunk(delta: dict, finish: str | None = None) -> str:
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        return event({**head, "object": "chat.completion.chunk", "choices": [choice]})

    try:
        yield chunk({"role": "assistant", "content": first.text})
        last, finish = first, first.finish
        for last in pieces:
            finish = last.finish or finish
            if last.text:
                yield chunk({"content": last.text})
        yield chunk({}, finish or "stop")
        if chat.stream_options and chat.stream_options.include_usage:
            yield event({**head, "object": "chat.completion.chunk", "choices": [], "usage": tokens(last)})
        yield "data: [DONE]\n\n"
    except Exception as e:  # jawab shuru ho chuka hai, isliye galti bhi ek event ban kar jati hai
        if not isinstance(e, (gemini.Busy, gemini.Refused)):
            log.exception("Stream mein galti")
        yield event(BUSY.body())
    finally:
        pieces.close()


@app.post("/v1/chat/completions")
def chat_completions(chat: Chat, key: Key):
    if chat.model != gemini.AUTO and chat.model not in gemini.MODELS:
        raise ApiError(404, "model_not_found", f"Unknown model. Use {gemini.AUTO} or see /v1/models.")
    headers = spend(key["id"])
    if not slots.acquire(blocking=False):
        raise ApiError(503, "server_busy", "Many requests are running. Try again in a few seconds.", 3)
    pieces = produce(chat, key["id"])
    next(pieces)  # ab slot chhodne ki zimmedari generator ki hai
    try:
        # Pehla tukda aane tak rukte hain, taaki galti ho to sahi HTTP status ja sake
        first = next(pieces)
        head = {"id": "chatcmpl-" + secrets.token_hex(12), "created": db.now(), "model": first.model}
        if chat.stream:
            events = as_events(pieces, first, chat, head)
            return ClosingStream(events, media_type="text/event-stream", headers={**headers, "X-Accel-Buffering": "no"})
        everything = [first, *pieces]
    except gemini.Refused:
        raise ApiError(400, "refused", "The model could not accept this request.")
    except gemini.Busy:
        raise BUSY
    finish = next((p.finish for p in reversed(everything) if p.finish), "stop")
    answer = {"role": "assistant", "content": "".join(p.text for p in everything)}
    body = {
        **head,
        "object": "chat.completion",
        "choices": [{"index": 0, "message": answer, "finish_reason": finish}],
        "usage": tokens(everything[-1]),
    }
    return JSONResponse(body, headers=headers)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(STATIC / "index.html", headers={"Content-Security-Policy": PAGE_CSP})


@app.get("/health")
def health():
    return {"status": "ok"}
