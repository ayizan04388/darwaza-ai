"""Gemini se baat: OpenAI jaise messages ko Gemini ke format mein badalna, aur busy
model mile to doosra model try karna."""

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx2
from google import genai
from google.genai import errors, types

from app import config

log = logging.getLogger("uvicorn.error")

AUTO = "darwaza-auto"  # jo model khali ho wahi jawab dega
MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite")
TRIES = 5
WAIT_SECONDS = 0.6
GIVE_UP_AFTER = 40  # itne second ke baad nayi koshish nahi

client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=45_000),  # ek jawab ke liye 45 second
)


class Busy(Exception):
    """Gemini abhi jawab nahi de paya. Baad mein chal sakta hai."""


class Refused(Exception):
    """Gemini ne request hi mana kar di. Dobara bhejne se fayda nahi."""


@dataclass
class Piece:
    """Jawab ka ek tukda. Aakhri tukde mein finish aur tokens bhi hote hain."""

    model: str
    text: str = ""
    finish: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _piece(model: str, response) -> Piece:
    piece = Piece(model)
    if response.candidates:
        candidate = response.candidates[0]
        parts = (candidate.content.parts if candidate.content else None) or []
        piece.text = "".join(p.text for p in parts if p.text and not p.thought)
        reason = candidate.finish_reason
        if reason:
            name = getattr(reason, "name", str(reason))
            piece.finish = {"STOP": "stop", "MAX_TOKENS": "length"}.get(name, "content_filter")
    elif response.prompt_feedback and response.prompt_feedback.block_reason:
        piece.finish = "content_filter"
    if usage := response.usage_metadata:
        piece.prompt_tokens = usage.prompt_token_count or 0
        # soch-vichar ke tokens bhi quota khaate hain, isliye total se nikala
        piece.completion_tokens = max(0, (usage.total_token_count or 0) - piece.prompt_tokens)
    return piece


def ask(model: str, messages: list[tuple[str, str]], temperature: float | None, max_tokens: int, whole: bool) -> Iterator[Piece]:
    """Jawab ke tukde deta hai. Busy hone par doosra model sirf tab tak try hota hai
    jab tak pehla tukda nahi aaya; uske baad badalna jawab ko bigaad dega. `whole` mein poora
    jawab aane par hi kuch diya jata hai, isliye beech mein tootne par bhi dobara try hota hai."""
    settings = types.GenerateContentConfig(
        system_instruction="\n\n".join(t for role, t in messages if role == "system") or None,
        temperature=temperature,
        max_output_tokens=max_tokens,
    )
    contents = [
        types.Content(role="model" if role == "assistant" else "user", parts=[types.Part(text=text)])
        for role, text in messages
        if role != "system"
    ]
    choices = MODELS if model == AUTO else (model,)
    started = time.monotonic()
    for attempt in range(TRIES):
        name = choices[attempt % len(choices)]
        begun = False
        try:
            responses = client.models.generate_content_stream(model=name, contents=contents, config=settings)
            for response in list(responses) if whole else responses:
                begun = True
                yield _piece(name, response)
            if begun:
                return
            log.warning("%s ne khaali jawab diya", name)
        except errors.APIError as e:
            log.warning("%s ne error %s diya", name, e.code)
            if begun:
                raise Busy from e
            if e.code == 400:
                raise Refused from e
            if e.code in (401, 403):  # hamari key ki dikkat, model badalne se theek nahi hogi
                raise Busy from e
        except httpx2.TransportError as e:
            log.warning("%s tak baat nahi pahunchi (%s)", name, type(e).__name__)
            if begun:
                raise Busy from e
        if time.monotonic() - started > GIVE_UP_AFTER:
            break
        if attempt < TRIES - 1:
            time.sleep(WAIT_SECONDS * (attempt + 1))
    raise Busy
