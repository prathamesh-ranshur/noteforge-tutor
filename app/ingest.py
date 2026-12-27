"""Markdown and plain-text note parser, chunker, and concept/flashcard extractor."""

from __future__ import annotations

import hashlib
import re

from app.schemas import ConceptCard

DEFAULT_STARTER_NOTES = """# AI Engineering & FDE Core Concepts

## Hybrid Search & Reciprocal Rank Fusion (RRF)
Hybrid search combines sparse keyword retrieval (BM25) with dense vector similarity so exact IDs and semantic queries both rank highly. Reciprocal Rank Fusion (RRF) merges rankings from multiple retrievers using the formula 1 / (k + rank), avoiding fragile score normalization across different scales.

## Prompt Injection & Zero-Trust Redaction
Prompt injection happens when untrusted user or document text overrides system instructions. Zero-trust redaction strips secrets such as API keys, emails, and tokens with deterministic regex patterns before any text reaches an LLM.

## Sliding-Window Rate Limiting
A sliding-window rate limiter tracks request timestamps per client IP and rejects calls when the count inside the active time window exceeds the threshold. Unlike fixed windows, it prevents double-burst spikes at minute boundaries.

## Sandboxed Code Execution (Pyodide vs Subprocess)
Running untrusted Python directly inside an API server with exec() creates severe remote code execution risk. For public web demos, Pyodide executes Python inside browser WebAssembly with zero server risk; locally, isolated subprocesses enforce import allowlists and hard 2-second timeouts.

## Spaced Repetition & Adaptive Quizzing
Adaptive quizzing starts learners on direct recall (Easy) and promotes to troubleshooting scenarios (Medium) after two consecutive correct answers, dropping back after two misses. Spaced repetition schedules reviews over 1 to 3 days based on mastery streak.
"""

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "where",
    "which", "their", "there", "about", "after", "before", "using", "based", "over",
    "under", "between", "within", "without", "because", "while", "more", "most",
    "such", "only", "both", "each", "other", "than", "then", "also", "just",
}


def _slug_id(title: str, idx: int) -> str:
    digest = hashlib.sha1(f"{title.lower()}::{idx}".encode("utf-8")).hexdigest()[:8]
    clean = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:28] or f"concept-{idx}"
    return f"{clean}-{digest}"


def _extract_terms(text: str, limit: int = 5) -> list[str]:
    candidates = re.findall(r"\b[A-Za-z][A-Za-z0-9\-/]{2,}\b", text)
    seen: set[str] = set()
    terms: list[str] = []
    for token in candidates:
        low = token.lower()
        if low in STOPWORDS or low in seen:
            continue
        seen.add(low)
        terms.append(token)
        if len(terms) >= limit:
            break
    return terms


def _first_sentences(text: str, max_chars: int = 320) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[:max_chars].rsplit(".", 1)[0].strip()
    return (cut + ".") if cut else cleaned[:max_chars].rstrip() + "..."


def parse_notes_to_concepts(content: str, doc_title: str = "Study Notes") -> list[ConceptCard]:
    """Split Markdown/plain-text notes into structured concepts and flashcards."""
    raw = content.strip()
    if not raw:
        return []

    sections: list[tuple[str, str, str]] = []
    current_section = doc_title
    current_heading = ""
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body and len(body) >= 15:
            heading = current_heading or current_section
            sections.append((current_section, heading, body))
        buffer.clear()

    for line in raw.splitlines():
        h1 = re.match(r"^#\s+(.+)$", line)
        h2 = re.match(r"^#{2,3}\s+(.+)$", line)
        if h1:
            flush()
            current_section = h1.group(1).strip()
            current_heading = ""
        elif h2:
            flush()
            current_heading = h2.group(1).strip()
        else:
            buffer.append(line)
    flush()

    if not sections:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw) if len(p.strip()) >= 15]
        for i, para in enumerate(paragraphs, start=1):
            first_line = para.splitlines()[0].strip(" -*#:")
            title = first_line[:68] if len(first_line) <= 68 else f"{doc_title} — Concept {i}"
            sections.append((doc_title, title, para))

    cards: list[ConceptCard] = []
    for idx, (sec_name, heading, body) in enumerate(sections, start=1):
        summary = _first_sentences(body)
        terms = _extract_terms(f"{heading} {summary}")
        concept_id = _slug_id(heading, idx)
        cards.append(
            ConceptCard(
                concept_id=concept_id,
                title=heading,
                section=sec_name,
                summary=summary,
                key_terms=terms,
                flashcard_front=f"What is {heading} and why does it matter?",
                flashcard_back=summary,
            )
        )
    return cards
