/* NoteForge Tutor — Mind Stone HUD Frontend (Strict CSP, Zero Inline JS) */

(() => {
  "use strict";

  const STORAGE_KEY = "noteforge_tutor_state_v2";

  const state = {
    concepts: [],
    mastery: {},
    problems: [],
    activeProblem: null,
    quizQuestions: [],
    quizIndex: 0,
    adaptiveLevel: "easy",
    consecutiveCorrect: 0,
    consecutiveMisses: 0,
    drawerTopic: "Hybrid Search & Reciprocal Rank Fusion (RRF)",
    drawerContext: "",
    pyodide: null,
    isListening: false,
  };

  const $ = (id) => document.getElementById(id);

  function saveLocalState() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          mastery: state.mastery,
          adaptiveLevel: state.adaptiveLevel,
          consecutiveCorrect: state.consecutiveCorrect,
          noteTitle: $("note-title-input")?.value || "",
          noteContent: $("note-content-input")?.value || "",
        })
      );
    } catch (_) {}
  }

  function loadLocalState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (parsed.mastery) state.mastery = parsed.mastery;
      if (parsed.adaptiveLevel) state.adaptiveLevel = parsed.adaptiveLevel;
      if (typeof parsed.consecutiveCorrect === "number") state.consecutiveCorrect = parsed.consecutiveCorrect;
      if (parsed.noteTitle) $("note-title-input").value = parsed.noteTitle;
      if (parsed.noteContent) $("note-content-input").value = parsed.noteContent;
    } catch (_) {}
  }

  function speakText(text) {
    if (!$("read-aloud-toggle").checked || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 1.02;
    window.speechSynthesis.speak(utter);
  }

  function cleanFillerWords(text) {
    return text
      .replace(/\b(um+|uh+|er+|ah+|like,?\s+|you know,?\s+)\b/gi, "")
      .replace(/\s{2,}/g, " ")
      .trim();
  }

  async function apiJson(url, options = {}) {
    const resp = await window.nfFetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  function updateTelemetry() {
    $("stat-concepts").textContent = String(state.concepts.length);
    let attempts = 0;
    let correct = 0;
    Object.values(state.mastery).forEach((m) => {
      attempts += m.attempts || 0;
      correct += m.correct || 0;
    });
    const pct = attempts > 0 ? Math.round((correct / attempts) * 100) : 0;
    $("stat-mastery-pct").textContent = `${pct}%`;
    $("stat-mastery-bar").style.width = `${pct}%`;
    $("stat-tier").textContent = state.adaptiveLevel.toUpperCase();
    $("stat-streak").textContent = String(state.consecutiveCorrect);
    if ($("adaptive-badge")) {
      $("adaptive-badge").textContent = `Tier: ${state.adaptiveLevel.toUpperCase()} · Streak: ${state.consecutiveCorrect}`;
    }
  }

  function switchTab(target) {
    document.querySelectorAll(".tab").forEach((t) => {
      const isMatch = t.dataset.tab === target;
      t.classList.toggle("active", isMatch);
      t.setAttribute("aria-selected", String(isMatch));
    });
    document.querySelectorAll(".panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${target}`);
    });
  }

  function initTabs() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.addEventListener("keydown", (e) => {
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "1") switchTab("notes");
      else if (e.key === "2") switchTab("quiz");
      else if (e.key === "3") switchTab("code");
      else if (e.key === "4") switchTab("brain");
    });
  }

  async function loadHealth() {
    try {
      const h = await apiJson("/health");
      const pill = $("health-pill");
      pill.textContent = `${h.deployment_target.toUpperCase()} · ${h.llm_mode} · ${h.problem_count} problems`;
      pill.className = "pill pill-gold";
      if (h.code_exec_mode === "pyodide-recommended") {
        $("exec-mode-select").value = "pyodide";
      }
    } catch (_) {
      $("health-pill").textContent = "Backend offline";
    }
  }

  async function loadConceptsAndMastery() {
    const [concepts, masteryList] = await Promise.all([
      apiJson("/notes/concepts"),
      apiJson("/notes/mastery"),
    ]);
    state.concepts = concepts;
    masteryList.forEach((m) => {
      if (!state.mastery[m.concept_id] || m.attempts >= state.mastery[m.concept_id].attempts) {
        state.mastery[m.concept_id] = m;
      }
    });
    renderConcepts();
    renderMastery();
    updateTelemetry();
    saveLocalState();
  }

  function renderConcepts() {
    const grid = $("concepts-grid");
    grid.innerHTML = "";
    state.concepts.forEach((c) => {
      const scene = document.createElement("div");
      scene.className = "flashcard-scene";

      const inner = document.createElement("div");
      inner.className = "flashcard-inner";

      const front = document.createElement("article");
      front.className = "flashcard-face flashcard-front";
      const frontTop = document.createElement("div");
      const fh3 = document.createElement("h3");
      fh3.textContent = c.title;
      const fp = document.createElement("p");
      fp.textContent = c.flashcard_front;
      const tags = document.createElement("div");
      tags.className = "term-tags";
      (c.key_terms || []).slice(0, 4).forEach((t) => {
        const span = document.createElement("span");
        span.className = "term-tag";
        span.textContent = t;
        tags.appendChild(span);
      });
      frontTop.append(fh3, fp, tags);

      const frontFoot = document.createElement("div");
      const fHint = document.createElement("span");
      fHint.className = "flip-hint";
      fHint.textContent = "Click card to flip answer →";
      frontFoot.appendChild(fHint);
      front.append(frontTop, frontFoot);

      const back = document.createElement("article");
      back.className = "flashcard-face flashcard-back";
      const backTop = document.createElement("div");
      const bh3 = document.createElement("h3");
      bh3.textContent = `${c.title} — Answer`;
      const bp = document.createElement("p");
      bp.textContent = c.flashcard_back;
      backTop.append(bh3, bp);

      const actions = document.createElement("div");
      actions.className = "row-actions";

      const explainBtn = document.createElement("button");
      explainBtn.className = "btn btn-ghost";
      explainBtn.type = "button";
      explainBtn.textContent = "Explain Simply";
      explainBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        triggerBrainExplain(c.title, c.summary, `Explain ${c.title} in simple English.`);
      });

      actions.append(explainBtn);
      back.append(backTop, actions);

      inner.append(front, back);
      scene.appendChild(inner);
      scene.addEventListener("click", () => scene.classList.toggle("flipped"));
      grid.appendChild(scene);
    });
  }

  function renderMastery() {
    const list = $("mastery-list");
    list.innerHTML = "";
    const entries = state.concepts.map(
      (c) =>
        state.mastery[c.concept_id] || {
          concept_id: c.concept_id,
          title: c.title,
          attempts: 0,
          correct: 0,
          streak: 0,
          last_missed: false,
          current_difficulty: "easy",
        }
    );

    $("mastery-summary").textContent = `${entries.length} concepts`;
    entries.forEach((m) => {
      const row = document.createElement("div");
      row.className = "mastery-row";
      const left = document.createElement("span");
      left.textContent = m.title;
      const right = document.createElement("span");
      const pct = m.attempts ? Math.round((m.correct / m.attempts) * 100) : 0;
      right.className = `pill ${m.last_missed ? "pill-fail" : m.streak >= 2 ? "pill-pass" : "pill-muted"}`;
      right.textContent = `${pct}% · streak ${m.streak}`;
      row.append(left, right);
      list.appendChild(row);
    });
  }

  function exportAnkiCsv() {
    if (!state.concepts.length) return;
    const esc = (s) => `"${String(s).replace(/"/g, '""')}"`;
    const rows = [["Front", "Back", "Tags"].join(",")];
    state.concepts.forEach((c) => {
      rows.push([esc(c.flashcard_front), esc(c.flashcard_back), esc(c.section)].join(","));
    });
    const blob = new Blob([rows.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "noteforge-anki-flashcards.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  function initNotesForge() {
    $("note-file-input").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      $("note-title-input").value = file.name.replace(/\.(md|txt|markdown)$/i, "");
      $("note-content-input").value = await file.text();
    });

    $("export-csv-btn").addEventListener("click", exportAnkiCsv);

    $("forge-notes-btn").addEventListener("click", async () => {
      const title = $("note-title-input").value.trim() || "Study Notes";
      const content = $("note-content-input").value.trim();
      const statusEl = $("forge-status");
      if (content.length < 10) {
        statusEl.textContent = "Paste at least one paragraph first.";
        return;
      }
      statusEl.textContent = "Forging concepts...";
      try {
        const res = await apiJson("/notes/forge", {
          method: "POST",
          body: JSON.stringify({ title, content }),
        });
        statusEl.textContent = `Forged ${res.chunk_count} concepts & 3D flashcards.`;
        await loadConceptsAndMastery();
      } catch (err) {
        statusEl.textContent = err.message;
      }
    });
  }

  async function generateQuiz() {
    const mode = $("quiz-mode-select").value;
    const retryMissed = $("retry-missed-toggle").checked;
    $("quiz-banner").classList.add("hidden");
    try {
      const res = await apiJson("/quiz/generate", {
        method: "POST",
        body: JSON.stringify({
          difficulty: mode,
          count: 5,
          retry_missed: retryMissed,
          current_adaptive_level: state.adaptiveLevel,
        }),
      });
      state.quizQuestions = res.questions;
      state.quizIndex = 0;
      renderQuizQuestion();
    } catch (err) {
      $("quiz-stage").textContent = err.message;
    }
  }

  function renderQuizQuestion() {
    const stage = $("quiz-stage");
    stage.innerHTML = "";
    const total = state.quizQuestions.length || 1;
    const pct = Math.min(100, Math.round((state.quizIndex / total) * 100));
    $("quiz-progress-fill").style.width = `${pct}%`;

    const q = state.quizQuestions[state.quizIndex];
    if (!q) {
      $("quiz-progress-fill").style.width = "100%";
      stage.innerHTML = `<div class="empty-state"><h3>Round Complete!</h3><p class="muted">Your mastery scores and 3-day spaced-repetition queue are updated. Click <strong>Generate Quiz Round</strong> to keep going.</p></div>`;
      return;
    }

    const wrap = document.createElement("div");
    wrap.className = "quiz-q";

    const meta = document.createElement("div");
    meta.className = "card-header";
    meta.innerHTML = `<span class="muted">Question ${state.quizIndex + 1} of ${state.quizQuestions.length}</span>`;
    const diffPill = document.createElement("span");
    diffPill.className = "pill pill-gold";
    diffPill.textContent = `${q.difficulty.toUpperCase()} · ${q.concept_title}`;
    meta.appendChild(diffPill);

    const promptEl = document.createElement("h3");
    promptEl.textContent = q.prompt;

    const optsBox = document.createElement("div");
    optsBox.className = "quiz-options";

    const feedback = document.createElement("div");
    feedback.className = "muted";

    const letters = ["A", "B", "C", "D"];
    let answered = false;

    q.options.forEach((optText, idx) => {
      const btn = document.createElement("button");
      btn.className = "quiz-opt";
      btn.type = "button";
      const badge = document.createElement("span");
      badge.className = "opt-letter";
      badge.textContent = letters[idx] || String(idx + 1);
      const label = document.createElement("span");
      label.textContent = optText;
      btn.append(badge, label);

      btn.addEventListener("click", async () => {
        if (answered) return;
        answered = true;
        const mode = $("quiz-mode-select").value;
        const res = await apiJson("/quiz/answer", {
          method: "POST",
          body: JSON.stringify({
            question_id: q.question_id,
            concept_id: q.concept_id,
            difficulty: q.difficulty,
            selected_index: idx,
            correct_index: q.correct_index,
            mode,
            consecutive_correct: state.consecutiveCorrect,
            consecutive_misses: state.consecutiveMisses,
          }),
        });

        btn.classList.add(res.is_correct ? "correct" : "wrong");
        if (!res.is_correct) {
          optsBox.children[q.correct_index]?.classList.add("correct");
        }

        state.adaptiveLevel = res.next_difficulty;
        state.consecutiveCorrect = res.consecutive_correct;
        state.consecutiveMisses = res.consecutive_misses;
        state.mastery[res.mastery.concept_id] = res.mastery;
        updateTelemetry();
        renderMastery();
        saveLocalState();

        const banner = $("quiz-banner");
        if (res.promotion_event === "promoted") {
          banner.textContent = "Promoted to MEDIUM difficulty after 2 consecutive correct answers!";
          banner.classList.remove("hidden");
        } else if (res.promotion_event === "demoted") {
          banner.textContent = "Stepped back to EASY difficulty after 2 misses to rebuild momentum.";
          banner.classList.remove("hidden");
        }

        feedback.textContent = (res.is_correct ? "Correct! " : "Not quite. ") + q.explanation;

        const nextRow = document.createElement("div");
        nextRow.className = "row-actions";
        nextRow.style.marginTop = "14px";

        const nextBtn = document.createElement("button");
        nextBtn.className = "btn btn-gold";
        nextBtn.type = "button";
        nextBtn.textContent = state.quizIndex + 1 < state.quizQuestions.length ? "Next Question →" : "Finish Round";
        nextBtn.addEventListener("click", () => {
          state.quizIndex += 1;
          renderQuizQuestion();
        });

        const explainBtn = document.createElement("button");
        explainBtn.className = "btn btn-ghost";
        explainBtn.type = "button";
        explainBtn.textContent = "Explain Simply";
        explainBtn.addEventListener("click", () => triggerBrainExplain(q.concept_title, q.explanation, q.prompt));

        nextRow.append(nextBtn, explainBtn);
        wrap.appendChild(nextRow);
      });
      optsBox.appendChild(btn);
    });

    wrap.append(meta, promptEl, optsBox, feedback);
    stage.appendChild(wrap);
  }

  function syncLineNumbers() {
    const editor = $("code-editor");
    const lines = editor.value.split("\n").length;
    $("line-numbers").textContent = Array.from({ length: lines }, (_, i) => i + 1).join("\n");
  }

  function initEditorTabSupport() {
    const editor = $("code-editor");
    editor.addEventListener("keydown", (e) => {
      if (e.key === "Tab") {
        e.preventDefault();
        const start = editor.selectionStart;
        const end = editor.selectionEnd;
        editor.value = editor.value.substring(0, start) + "    " + editor.value.substring(end);
        editor.selectionStart = editor.selectionEnd = start + 4;
        syncLineNumbers();
      }
    });
  }

  const SOLVED_KEY = "noteforge_solved_v1";
  let solvedIds = new Set();
  let lastTestDiffText = "";

  function loadSolvedLocal() {
    try {
      const raw = localStorage.getItem(SOLVED_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      if (Array.isArray(arr)) solvedIds = new Set(arr);
    } catch (_) {
      /* ignore */
    }
  }

  function updateSolvedUI() {
    const badge = $("problem-solved-badge");
    if (badge) {
      badge.textContent = `Solved: ${solvedIds.size} / 44`;
    }
    const select = $("problem-select");
    if (select && Array.isArray(state.problems)) {
      Array.from(select.options).forEach((opt) => {
        const p = state.problems.find((item) => item.id === opt.value);
        if (!p) return;
        const prefix = solvedIds.has(p.id) ? "✓ " : "";
        opt.textContent = `${prefix}[${p.difficulty.toUpperCase()}] ${p.title}`;
      });
    }
  }

  async function syncSolvedFromServer() {
    loadSolvedLocal();
    try {
      const res = await apiJson("/problems/solved");
      (res.solved_ids || []).forEach((id) => solvedIds.add(id));
      localStorage.setItem(SOLVED_KEY, JSON.stringify(Array.from(solvedIds)));
    } catch (_) {
      /* ignore */
    }
    updateSolvedUI();
  }

  async function loadProblems(difficulty = "", query = "", category = "") {
    const params = new URLSearchParams();
    params.set("limit", "50");
    if (query) params.set("q", query);
    if (difficulty) params.set("difficulty", difficulty);
    if (category) params.set("category", category);

    const res = await apiJson(`/problems/search?${params.toString()}`);
    state.problems = res.problems || [];

    const meta = $("problem-search-meta");
    if (meta) {
      const engine = res.backend === "chromadb-local" ? "ChromaDB" : "Keyword";
      meta.textContent = `${state.problems.length} match${state.problems.length === 1 ? "" : "es"} · ${engine}`;
      meta.className = res.backend === "chromadb-local" ? "pill pill-gold" : "pill pill-muted";
    }

    const select = $("problem-select");
    select.innerHTML = "";
    if (!state.problems.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No matching problems — try a broader query";
      select.appendChild(opt);
      return;
    }

    state.problems.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      const prefix = solvedIds.has(p.id) ? "✓ " : "";
      opt.textContent = `${prefix}[${p.difficulty.toUpperCase()}] ${p.title}`;
      select.appendChild(opt);
    });
    updateSolvedUI();
    selectProblem(state.problems[0].id);
  }

  function refreshProblemSearch() {
    const diff = $("problem-filter") ? $("problem-filter").value : "";
    const query = $("problem-search-input") ? $("problem-search-input").value.trim() : "";
    const cat = $("problem-category") ? $("problem-category").value : "";
    loadProblems(diff, query, cat);
  }

  function selectProblem(problemId) {
    const p = state.problems.find((item) => item.id === problemId);
    if (!p) return;
    state.activeProblem = p;
    $("prob-title").textContent = p.title;
    $("prob-difficulty").textContent = p.difficulty.toUpperCase();
    $("prob-desc").textContent = p.description;

    const rulesEl = $("prob-rules");
    rulesEl.innerHTML = "";
    p.rules.forEach((r) => {
      const li = document.createElement("li");
      li.textContent = r;
      rulesEl.appendChild(li);
    });

    const consEl = $("prob-constraints");
    consEl.innerHTML = "";
    p.constraints.forEach((c) => {
      const li = document.createElement("li");
      li.textContent = c;
      consEl.appendChild(li);
    });

    $("prob-examples").textContent = p.examples
      .map(
        (ex, i) =>
          `Example ${i + 1}:\n  Input:  ${JSON.stringify(ex.input)}\n  Output: ${JSON.stringify(ex.output)}\n  Note:   ${ex.explanation}`
      )
      .join("\n\n");

    $("prob-hint-box").textContent = p.hint;
    $("prob-hint-box").classList.add("hidden");
    if ($("prob-solution-box")) {
      $("prob-solution-box").innerHTML = "";
      $("prob-solution-box").classList.add("hidden");
    }
    lastTestDiffText = "";
    $("code-editor").value = p.starter_code;
    syncLineNumbers();
    $("console-output").textContent = "Ready to run tests.";
    $("console-summary").textContent = `${p.sample_tests.length} sample + ${p.hidden_test_count} hidden`;
    $("console-summary").className = "pill pill-muted";
  }

  async function ensurePyodide() {
    if (state.pyodide) return state.pyodide;
    if (typeof window.loadPyodide !== "function") {
      throw new Error("Pyodide CDN failed to load. Switch Sandbox to Local Subprocess if running locally.");
    }
    $("pyodide-status").textContent = "Pyodide: Loading WASM...";
    state.pyodide = await window.loadPyodide();
    $("pyodide-status").textContent = "Pyodide: Ready";
    $("pyodide-status").className = "pill pill-pass";
    return state.pyodide;
  }

  async function runWithPyodide(problemId, code, mode, testsUrl) {
    const pyodide = await ensurePyodide();
    const bundle = await apiJson(testsUrl || `/problems/${encodeURIComponent(problemId)}/bundle`);
    const tests = mode === "submit" ? [...bundle.sample_tests, ...bundle.hidden_tests] : bundle.sample_tests;

    pyodide.globals.set("_USER_CODE", code);
    pyodide.globals.set("_FN_NAME", bundle.function_name);
    pyodide.globals.set("_TESTS_JSON", JSON.stringify(tests));

    const runnerPy = `
import json, time, traceback, io, sys
def _to_json_value(value):
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        return repr(value)[:500]
tests = json.loads(_TESTS_JSON)
out_buf = io.StringIO()
old_out = sys.stdout
sys.stdout = out_buf
ns = {}
diffs = []
try:
    exec(compile(_USER_CODE, "<solution>", "exec"), ns, ns)
    fn = ns.get(_FN_NAME)
    if not callable(fn):
        diffs.append({"test_name": "function_lookup", "passed": False, "expected": f"callable {_FN_NAME}", "actual": None, "runtime_ms": 0.0, "error": f"Function '{_FN_NAME}' not found.", "error_line": None})
    else:
        for idx, tc in enumerate(tests, 1):
            t0 = time.perf_counter()
            expected = tc.get("expected")
            tol = tc.get("float_tol")
            try:
                actual = _to_json_value(fn(**tc.get("input", {})))
                ms = round((time.perf_counter() - t0) * 1000.0, 3)
                if tol is not None and isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
                    passed = abs(float(actual) - float(expected)) <= float(tol)
                else:
                    passed = actual == expected
                diffs.append({"test_name": tc.get("name", f"test_{idx}"), "passed": passed, "expected": expected, "actual": actual, "runtime_ms": ms, "error": None, "error_line": None})
            except Exception as exc:
                ms = round((time.perf_counter() - t0) * 1000.0, 3)
                tb = traceback.extract_tb(exc.__traceback__)
                line = next((f.lineno for f in reversed(tb) if f.filename == "<solution>"), None)
                diffs.append({"test_name": tc.get("name", f"test_{idx}"), "passed": False, "expected": expected, "actual": None, "runtime_ms": ms, "error": f"{type(exc).__name__}: {exc}", "error_line": line})
except Exception as exc:
    diffs.append({"test_name": "compile_error", "passed": False, "expected": "valid Python", "actual": None, "runtime_ms": 0.0, "error": f"{type(exc).__name__}: {exc}", "error_line": getattr(exc, "lineno", None)})
finally:
    sys.stdout = old_out
passed_count = sum(1 for d in diffs if d["passed"])
json.dumps({"problem_id": "${problemId}", "mode": "${mode}", "all_passed": len(tests) > 0 and passed_count == len(tests), "passed_count": passed_count, "total_count": len(tests), "stdout": out_buf.getvalue()[:8192], "stderr": "", "diffs": diffs})
`;
    const resultJson = await pyodide.runPythonAsync(runnerPy);
    return JSON.parse(resultJson);
  }

  // Quiz and mock interview use this: run on the server if allowed, otherwise in the browser.
  window.nfRunCode = async ({ serverUrl, body, code, mode, id, testsUrl }) => {
    const resp = await window.nfFetch(serverUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (resp.status === 403) return runWithPyodide(id, code, mode, testsUrl);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
    return data;
  };

  function renderCodeResult(res) {
    const out = $("console-output");
    out.innerHTML = "";
    const sum = $("console-summary");
    sum.textContent = `${res.passed_count}/${res.total_count} passed (${res.mode})`;
    sum.className = `pill ${res.all_passed ? "pill-pass" : "pill-fail"}`;

    res.diffs.forEach((d) => {
      const row = document.createElement("div");
      row.className = `diff-row ${d.passed ? "pass" : "fail"}`;
      const header = `${d.passed ? "PASS" : "FAIL"} · ${d.test_name} (${d.runtime_ms} ms)`;
      const details = d.error
        ? `Error${d.error_line ? ` (line ${d.error_line})` : ""}: ${d.error}`
        : `Expected: ${JSON.stringify(d.expected)}\nActual:   ${JSON.stringify(d.actual)}`;
      row.textContent = `${header}\n${details}`;
      out.appendChild(row);
    });

    if (res.stdout) {
      const pre = document.createElement("pre");
      pre.textContent = `stdout:\n${res.stdout}`;
      out.appendChild(pre);
    }
  }

  async function executeCode(mode) {
    if (!state.activeProblem) return;
    const code = $("code-editor").value;
    const runner = $("exec-mode-select").value;
    $("console-output").textContent = `Running ${mode} via ${runner}...`;
    try {
      const res =
        runner === "pyodide"
          ? await runWithPyodide(state.activeProblem.id, code, mode)
          : await apiJson("/code/run", {
              method: "POST",
              body: JSON.stringify({ problem_id: state.activeProblem.id, code, mode }),
            });
      renderCodeResult(res);
      lastTestDiffText = (res.diffs || [])
        .map(
          (d) =>
            `${d.passed ? "PASS" : "FAIL"} ${d.test_name}: expected=${JSON.stringify(d.expected)} actual=${JSON.stringify(d.actual)}${d.error ? ` err=${d.error}` : ""}`
        )
        .join("\n");
      if (res.all_passed && mode === "submit") {
        solvedIds.add(state.activeProblem.id);
        try {
          localStorage.setItem(SOLVED_KEY, JSON.stringify(Array.from(solvedIds)));
        } catch (_) {
          /* ignore */
        }
        updateSolvedUI();
        if (runner === "pyodide") {
          apiJson("/problems/solved", {
            method: "POST",
            body: JSON.stringify({
              problem_id: state.activeProblem.id,
              mode,
              passed_count: res.passed_count,
              total_count: res.total_count,
            }),
          }).catch(() => {});
        }
      }
    } catch (err) {
      $("console-output").textContent = `Error: ${err.message}`;
    }
  }

  async function revealReferenceSolution() {
    if (!state.activeProblem) return;
    const box = $("prob-solution-box");
    if (!box) return;
    if (!box.classList.contains("hidden") && box.textContent.trim()) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    box.textContent = "Loading reference solution...";
    try {
      const bundle = await apiJson(`/problems/${encodeURIComponent(state.activeProblem.id)}/bundle`);
      box.innerHTML = "";
      const header = document.createElement("div");
      header.className = "card-header";
      const label = document.createElement("strong");
      label.textContent = "Reference Solution";
      const pill = document.createElement("span");
      pill.className = "pill pill-gold";
      pill.textContent = bundle.complexity || "See complexity in Review My Code";
      header.append(label, pill);

      const pre = document.createElement("pre");
      pre.textContent =
        bundle.solution_code ||
        "No bundled reference code for this starter problem — click 'Review My Code' for a guided solution walkthrough.";
      box.append(header, pre);
    } catch (err) {
      box.textContent = err.message;
    }
  }

  async function reviewCurrentCodeWithAI() {
    if (!state.activeProblem) return;
    const code = $("code-editor")?.value || "";
    const panel = $("gemini-chat-panel");
    const box = $("chat-messages");
    panel?.classList.remove("hidden");

    const appendMsg = (role, text) => {
      if (!box) return null;
      const div = document.createElement("div");
      div.className = `chat-msg ${role}`;
      div.textContent = text;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
      return div;
    };

    appendMsg("user", `Review my solution for "${state.activeProblem.title}".`);
    const pending = appendMsg("bot", "Reviewing your Python code and test diffs...");
    try {
      const res = await apiJson("/code/review", {
        method: "POST",
        body: JSON.stringify({
          problem_id: state.activeProblem.id,
          code,
          test_diff: lastTestDiffText,
        }),
      });
      if (pending) pending.textContent = res.review;
    } catch (err) {
      if (pending) pending.textContent = `Review failed: ${err.message}`;
    }
  }

  async function triggerBrainExplain(topic, context = "", question = "") {
    switchTab("brain");
    $("brain-topic-input").value = topic;
    if (question) $("brain-question-input").value = question;
    $("brain-output").innerHTML = `<p class="muted">Synthesizing simple-English explanation...</p>`;
    try {
      const res = await apiJson("/brain/explain", {
        method: "POST",
        body: JSON.stringify({ topic, context, question }),
      });
      $("brain-source-pill").textContent = res.source;
      $("brain-source-pill").className = "pill pill-gold";

      const out = $("brain-output");
      out.innerHTML = "";
      [
        ["Plain English", res.plain_explanation],
        ["Real-World Analogy", res.analogy],
        ["Tiny Worked Example", res.example],
        ["Check Understanding", res.check_question],
      ].forEach(([title, text]) => {
        const div = document.createElement("div");
        div.className = "brain-block";
        const h4 = document.createElement("h4");
        h4.textContent = title;
        const p = document.createElement("p");
        p.textContent = text;
        div.append(h4, p);
        out.appendChild(div);
      });
      speakText(`${res.plain_explanation} ${res.analogy}`);
    } catch (err) {
      $("brain-output").textContent = err.message;
    }
  }

  function initVoiceAgent() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const micBtn = $("voice-mic-btn");
    const wave = $("voice-wave");
    const status = $("voice-status");

    if (!SpeechRecognition) {
      status.textContent = "Web Speech unavailable (use Chrome/Edge)";
      micBtn.disabled = true;
      return;
    }

    const rec = new SpeechRecognition();
    rec.lang = "en-US";
    rec.interimResults = true;
    rec.continuous = false;

    rec.onstart = () => {
      state.isListening = true;
      wave.classList.add("listening");
      micBtn.textContent = "Listening... (Stop)";
      status.textContent = "Dictating · filler words auto-stripped";
    };

    rec.onresult = (event) => {
      let transcript = "";
      for (let i = 0; i < event.results.length; i += 1) {
        transcript += event.results[i][0].transcript;
      }
      $("brain-question-input").value = cleanFillerWords(transcript);
    };

    rec.onerror = (event) => {
      status.textContent = `Mic error: ${event.error}`;
    };

    rec.onend = () => {
      state.isListening = false;
      wave.classList.remove("listening");
      micBtn.textContent = "Start Dictation";
      status.textContent = "Web Speech API ($0)";
    };

    function toggleMic() {
      if (state.isListening) rec.stop();
      else rec.start();
    }

    micBtn.addEventListener("click", toggleMic);
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.code === "Space") {
        e.preventDefault();
        switchTab("brain");
        toggleMic();
      }
    });
  }

  function setDrawerOpen(open) {
    const drawer = $("visual-drawer");
    const backdrop = $("drawer-backdrop");
    drawer.classList.toggle("open", open);
    drawer.setAttribute("aria-hidden", String(!open));
    backdrop.classList.toggle("hidden", !open);
  }

  function renderSafeFallbackDiagram(steps) {
    const box = $("drawer-diagram-box");
    box.innerHTML = "";
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = "Safe Card Flow Renderer (Mermaid fallback)";
    box.appendChild(note);

    steps.forEach((s) => {
      const card = document.createElement("div");
      card.className = "step-card";
      card.style.marginBottom = "7px";
      const strong = document.createElement("strong");
      strong.textContent = `${s.step_number}. ${s.title}`;
      const span = document.createElement("span");
      span.textContent = s.note;
      card.append(strong, span);
      box.appendChild(card);
    });
  }

  async function openVisualGuide(topic, context = "") {
    state.drawerTopic = topic;
    state.drawerContext = context;
    setDrawerOpen(true);
    $("drawer-topic").textContent = topic;
    $("drawer-diagram-box").innerHTML = `<p class="muted">Drawing visual diagram...</p>`;
    $("drawer-steps").innerHTML = "";

    const diagramType = $("drawer-diagram-type").value;
    try {
      const res = await apiJson("/visual/guide", {
        method: "POST",
        body: JSON.stringify({ topic, context, diagram_type: diagramType }),
      });

      const stepsBox = $("drawer-steps");
      stepsBox.innerHTML = "";
      res.steps.forEach((s, idx) => {
        const card = document.createElement("div");
        card.className = `step-card ${idx === 0 ? "active" : ""}`;
        const strong = document.createElement("strong");
        strong.textContent = `Step ${s.step_number}: ${s.title}`;
        const span = document.createElement("span");
        span.textContent = s.note;
        card.append(strong, span);
        card.addEventListener("click", () => {
          stepsBox.querySelectorAll(".step-card").forEach((el) => el.classList.remove("active"));
          card.classList.add("active");
          speakText(`${s.title}. ${s.note}`);
        });
        stepsBox.appendChild(card);
      });

      const diagramBox = $("drawer-diagram-box");
      if (window.mermaid && typeof window.mermaid.render === "function") {
        try {
          window.mermaid.initialize({
            startOnLoad: false,
            theme: "base",
            securityLevel: "strict",
            themeVariables: {
              darkMode: true,
              background: "#121621",
              primaryColor: "#1f2738",
              primaryTextColor: "#f1f5f9",
              primaryBorderColor: "#f5c542",
              lineColor: "#f5c542",
              secondaryColor: "#191f2f",
            },
          });
          const renderId = `mmd_${Date.now()}`;
          const { svg } = await window.mermaid.render(renderId, res.mermaid_diagram);
          diagramBox.innerHTML = svg;
        } catch (_) {
          renderSafeFallbackDiagram(res.steps);
        }
      } else {
        renderSafeFallbackDiagram(res.steps);
      }
    } catch (err) {
      $("drawer-diagram-box").textContent = err.message;
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    loadLocalState();
    initTabs();
    initNotesForge();
    initEditorTabSupport();
    initVoiceAgent();
    updateTelemetry();

    $("start-quiz-btn")?.addEventListener("click", generateQuiz);
    $("problem-filter").addEventListener("change", refreshProblemSearch);
    if ($("problem-category")) {
      $("problem-category").addEventListener("change", refreshProblemSearch);
    }
    if ($("problem-search-btn")) {
      $("problem-search-btn").addEventListener("click", refreshProblemSearch);
    }
    if ($("problem-search-input")) {
      $("problem-search-input").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          refreshProblemSearch();
        }
      });
    }
    if ($("problem-search-clear-btn")) {
      $("problem-search-clear-btn").addEventListener("click", () => {
        $("problem-search-input").value = "";
        $("problem-filter").value = "";
        if ($("problem-category")) $("problem-category").value = "";
        refreshProblemSearch();
      });
    }
    $("problem-select").addEventListener("change", (e) => selectProblem(e.target.value));
    $("code-editor").addEventListener("input", syncLineNumbers);
    $("reset-code-btn").addEventListener("click", () => {
      if (state.activeProblem) {
        $("code-editor").value = state.activeProblem.starter_code;
        syncLineNumbers();
      }
    });
    $("prob-hint-btn").addEventListener("click", () => $("prob-hint-box").classList.toggle("hidden"));
    $("prob-solution-btn")?.addEventListener("click", revealReferenceSolution);
    $("review-code-btn")?.addEventListener("click", reviewCurrentCodeWithAI);
    $("prob-explain-btn").addEventListener("click", () => {
      if (state.activeProblem) {
        triggerBrainExplain(state.activeProblem.topic, state.activeProblem.description, `Help me understand ${state.activeProblem.title}`);
      }
    });
    $("run-samples-btn").addEventListener("click", () => executeCode("samples"));
    $("submit-code-btn").addEventListener("click", () => executeCode("submit"));

    $("brain-presets").querySelectorAll(".chip-btn").forEach((chip) => {
      chip.addEventListener("click", () => {
        const topic = chip.dataset.topic;
        triggerBrainExplain(topic, "", `Explain ${topic} like I'm new to it.`);
      });
    });

    $("brain-explain-btn").addEventListener("click", () => {
      const topic = $("brain-topic-input").value.trim() || "AI Engineering Concept";
      const question = $("brain-question-input").value.trim();
      triggerBrainExplain(topic, "", question);
    });

    await Promise.all([loadHealth(), loadConceptsAndMastery(), syncSolvedFromServer().then(() => loadProblems())]);
  });
})();
