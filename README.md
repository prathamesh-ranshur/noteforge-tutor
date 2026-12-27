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

## Deploy Free on Vercel

1. Push to GitHub and import into Vercel (or run `npx vercel --prod`).
2. Optionally add `GOOGLE_API_KEY` under **Project Settings → Environment Variables**.
3. Update `cards.mind` in `prathamesh-ranshur.github.io/profile.json` using `profile.mind.snippet.json`.
