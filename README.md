# NoteForge Tutor — Mind Stone (Vercel Edition)

A zero-cost-friendly AI Study & Customer Enablement Platform built with **FastAPI**, **Gemini 3.5 Flash-Lite** (with deterministic offline fallback), **Pyodide (in-browser WASM)** + isolated local subprocess code runner, **Adaptive Quizzing (Easy / Medium)**, **Free Web Speech Voice Agent**, and a **Slide-out Visual Guide Drawer (Mermaid.js + Safe Card Fallback)**.

## Local Quickstart

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

## Run Tests

```bash
pip install pytest
pytest -v
```

## Gemini Tutor

The chat window (`static/tutor_chat.js`) sees what is open: the coding problem with your code and test results, the current quiz question, or your notes. Untick the context line to stop sharing. Skills such as hint, debug, and review change how it teaches (`app/tutor.py`), and "Quiz me" adds an answerable question to the chat. Replies stream from `/chat/stream`. Chats are saved in the browser only.

## Evals

```bash
python -m evals.run          # injection, redaction, retrieval, and grading checks; no network (also in CI)
python -m evals.run --live   # adds Gemini grading and tutor checks; needs GOOGLE_API_KEY and uses quota
```

Cases live in `evals/cases.json`. Add one whenever you find a wrong or unsafe answer.

## Security notes

- **Sessions:** each browser gets a random HttpOnly cookie, and notes, progress, and citations are scoped to it. Set `SINGLE_USER_MODE=true` to use one local workspace, including notes saved by older versions.
- **Spending:** every Gemini request counts towards `AI_DAILY_LIMIT` and `AI_DAILY_LIMIT_PER_CLIENT`. On Vercel, rate limits and counts are kept per instance and reset with it, so also set a quota on the API key itself.
- **Access key:** when `APP_API_KEY` is set, every route except the page and `/health` needs it. The page asks for it.
- **Code execution:** the server runner is restricted but is not a true security boundary. Keep `ALLOW_SERVER_CODE_EXEC=false` on public hosts; code then runs in the browser with Pyodide.
- **Prompt injection:** pattern checks are only a first filter. Notes and web pages are also redacted, fenced as untrusted, and kept out of the system prompt.
- **Vector search:** `pip install -e ".[vector]"` enables ChromaDB. Without it, notes use keyword search.

## Deploy Free on Vercel

1. Push to GitHub and import into Vercel (or run `npx vercel --prod`).
2. Optionally add `GOOGLE_API_KEY` under **Project Settings → Environment Variables**.
3. Update `cards.mind` in `prathamesh-ranshur.github.io/profile.json` using `profile.mind.snippet.json`.
