# Darwaza AI

An API gateway for LLMs. Apps send OpenAI-style requests with a Darwaza key. Darwaza checks the key, enforces limits, picks a Gemini model that is free, and keeps the count. Built with Python, FastAPI and PostgreSQL.

**Live demo: https://darwaza-ai.onrender.com** (press **Get a trial key**, no sign-up). See also the [API reference](https://darwaza-ai.onrender.com/docs).

The site runs on a free server that sleeps when nobody uses it, so the first load can take a minute.

![The 3D haveli door open, with a reply from the model on the left](docs/open.jpg)

## Use it from an app that already speaks OpenAI

Change the address and the key. Nothing else:

```python
from openai import OpenAI

client = OpenAI(base_url="https://darwaza-ai.onrender.com/v1", api_key="dz_...")
reply = client.chat.completions.create(
    model="darwaza-auto",
    messages=[{"role": "user", "content": "Salam!"}],
)
print(reply.choices[0].message.content)
```

Streaming works too. Chat, streaming, the model list and error handling were checked with the official `openai` Python library. Tools, images and `n > 1` are refused with a clear message.

## What happens to a request

```mermaid
flowchart LR
    A[App] -->|dz_ key| K{Key valid?}
    K -->|no| X[401]
    K -->|yes| L{Under limits?}
    L -->|no| Y[429 + Retry-After]
    L -->|yes| G[Gemini model 1]
    G -->|busy| H[model 2, then 3]
    G --> R[Reply]
    H --> R
    R --> U[(Usage in Postgres)]
```

- **Counting is atomic.** Each limit is one `INSERT ... ON CONFLICT ... RETURNING` query, so two requests at the same moment cannot both take the last slot.
- **The right status code, even for streams.** The server waits for the first piece of the reply before it answers, so a busy model is a real `503` and not a broken stream.
- **Models are swapped only before the first word.** After that a switch would garble the reply, so the stream ends with an error event. Without streaming, the whole reply is asked for again.
- **Leaving early frees the slot.** If an app disconnects midway, the request is closed, logged as `499` and its tokens are still counted.

![Usage of one key, and ready code for Python, JavaScript and curl](docs/usage.jpg)

| Endpoint | Job |
|---|---|
| `POST /keys` | Make a trial key |
| `POST /v1/chat/completions` | Chat, with or without `stream` |
| `GET /v1/models` | Models you can ask for |
| `GET /v1/usage` | Limits and recent requests of your key |
| `DELETE /v1/key` | Delete your key and its history |

## Limits and security

- Per key: 10 requests a minute, 50 requests and 30,000 tokens a day, valid for 7 days. For everyone together: 300 requests a day.
- Keys have 192 random bits and only their SHA-256 hash is stored.
- Five wrong keys lock that visitor out for 3 hours. Visitors are counted by a keyed hash, and IP addresses are never stored in the database.
- Messages and replies are never saved, only model, status, tokens and time.
- Strict Content-Security-Policy on the page and the docs.

This is a portfolio project on free tiers, not a service to depend on. Messages go to Google Gemini, so leave out private details.

## Run it on your computer

Needs Python 3.13 or newer and a free [Gemini API key](https://aistudio.google.com/apikey). On Windows:

```
git clone https://github.com/ayizan04388/darwaza-ai.git
cd darwaza-ai
python -m venv venv
venv\Scripts\pip install -r requirements-dev.txt
copy .env.example .env
```

Put your key in `.env` as `GEMINI_API_KEY`, then:

```
venv\Scripts\python -m uvicorn app.main:app
```

Open http://127.0.0.1:8000. Run the 39 tests with `venv\Scripts\python -m pytest -q`. They never touch the real database or Gemini.

| File | Job |
|---|---|
| `app/main.py` | Endpoints, key check, limits, streaming |
| `app/gemini.py` | OpenAI format to Gemini, retries, model fallback |
| `app/db.py` | Keys, counters and usage. Postgres on the server, SQLite on a laptop |
| `app/config.py` | All limits, each can be changed with an environment variable |
| `app/static/` | The page and the three.js door |
