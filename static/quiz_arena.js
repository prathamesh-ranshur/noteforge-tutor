/* NoteForge Tutor — Built-In Quiz, Coding Practice & Technical Interview Arena (Zero External AI APIs) */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const arena = {
    questions: [],
    currentIndex: 0,
    answers: {},
    hintsUsed: {},
    marked: new Set(),
    codingPassed: new Set(),
    startedAt: 0,
    timerId: null,
    interviewMode: false,
  };

  function formatTime(sec) {
    const m = String(Math.floor(sec / 60)).padStart(2, "0");
    const s = String(sec % 60).padStart(2, "0");
    return `${m}:${s}`;
  }

  function appendFormattedText(parent, rawText) {
    const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`)/g;
    String(rawText || "").split(tokenRe).forEach((part) => {
      if (!part) return;
      if (part.startsWith("**") && part.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else if (part.startsWith("`") && part.endsWith("`")) {
        const code = document.createElement("code");
        code.className = "qa-inline-code";
        code.textContent = part.slice(1, -1);
        parent.appendChild(code);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    });
  }

  const RECENT_KEY = "noteforge_quiz_recent_v1";

  function recentIds() {
    try {
      const ids = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(ids) ? ids.filter((id) => typeof id === "string").slice(-500) : [];
    } catch (_) {
      return [];
    }
  }

  // Remember what was shown, newest last, so the next quiz can prefer new questions.
  function rememberShown(questions) {
    const shown = questions.map((q) => q.id);
    try {
      const ids = [...recentIds().filter((id) => !shown.includes(id)), ...shown].slice(-500);
      localStorage.setItem(RECENT_KEY, JSON.stringify(ids));
    } catch (_) {
      /* storage unavailable: quizzes still work, with less memory of earlier ones */
    }
  }

  function stopTimer() {
    if (arena.timerId) {
      clearInterval(arena.timerId);
      arena.timerId = null;
    }
  }

  function startTimer() {
    stopTimer();
    arena.startedAt = Date.now();
    arena.timerId = setInterval(() => {
      const elapsed = Math.floor((Date.now() - arena.startedAt) / 1000);
      if ($("qa-timer")) $("qa-timer").textContent = formatTime(elapsed);
    }, 1000);
  }

  async function loadBankMeta() {
    try {
      const resp = await window.nfFetch("/quiz/bank/meta");
      const data = await resp.json();
      const sel = $("qa-topic-select");
      if (sel) {
        const prev = sel.value || "all";
        sel.innerHTML = '<option value="all">All Topics (11)</option>';
        (data.topics || []).forEach((t) => {
          const opt = document.createElement("option");
          opt.value = t.id;
          opt.textContent = `${t.name} (${t.count})`;
          sel.appendChild(opt);
        });
        sel.value = prev;
      }
      if ($("qa-bank-pill")) {
        const webCnt = data.web_synced_questions || 0;
        $("qa-bank-pill").textContent = `${data.total_questions} Questions (${webCnt} Web-Synced) · 11 Topics`;
      }
    } catch (_) {
      /* ignore */
    }
  }

  let loaderTimerId = null;

  function showBifrostLoader(topicLabel, diffLabel, typeLabel, count) {
    const el = $("qa-bifrost-loader");
    if (!el) return;
    const startBtn = $("qa-start-btn");
    const intBtn = $("qa-interview-btn");
    if (startBtn) { startBtn.disabled = true; startBtn.textContent = "Forging Quiz..."; }
    if (intBtn) intBtn.disabled = true;

    $("qa-active-workspace")?.classList.add("hidden");
    $("qa-results")?.classList.add("hidden");
    el.classList.remove("hidden");

    const titleEl = $("qa-loader-title");
    const subEl = $("qa-loader-sub");
    const elapsedEl = $("qa-loader-elapsed");
    if (titleEl) titleEl.textContent = `Bifrost Engine Active · Preparing ${count} ${typeLabel} Questions`;
    if (subEl) subEl.textContent = `Checking ${topicLabel} (${diffLabel}) and fetching fresh questions from live docs if needed...`;

    const stages = Array.from(document.querySelectorAll("#qa-loader-stages .bifrost-stage"));
    const started = Date.now();
    const updateStages = () => {
      const sec = Math.floor((Date.now() - started) / 1000);
      if (elapsedEl) elapsedEl.textContent = `${sec}s`;
      const activeIdx = sec < 2 ? 0 : sec < 5 ? 1 : sec < 9 ? 2 : 3;
      stages.forEach((st, idx) => {
        st.classList.toggle("done", idx < activeIdx);
        st.classList.toggle("active", idx === activeIdx);
      });
    };
    updateStages();
    clearInterval(loaderTimerId);
    loaderTimerId = setInterval(updateStages, 500);
  }

  function hideBifrostLoader() {
    clearInterval(loaderTimerId);
    loaderTimerId = null;
    $("qa-bifrost-loader")?.classList.add("hidden");
    const startBtn = $("qa-start-btn");
    const intBtn = $("qa-interview-btn");
    if (startBtn) { startBtn.disabled = false; startBtn.textContent = "Start Custom Quiz"; }
    if (intBtn) intBtn.disabled = false;
  }

  async function startBankQuiz(interviewMode = false) {
    arena.interviewMode = interviewMode;
    const topic = $("qa-topic-select")?.value || "all";
    const difficulty = $("qa-difficulty-select")?.value || "mixed";
    const question_type = $("qa-type-select")?.value || "mixed";
    const count = Math.max(1, Math.min(40, Number($("qa-count-input")?.value || 8)));
    const query = ($("qa-query-input")?.value || "").trim();

    const banner = $("qa-notice-banner");
    if (banner) banner.classList.add("hidden");
    if ($("qa-results")) $("qa-results").classList.add("hidden");

    const topicSelect = $("qa-topic-select");
    const topicLabel = topicSelect?.options[topicSelect.selectedIndex]?.textContent?.replace(/\s*\(\d+\)$/, "") || topic;
    const typeLabel = interviewMode ? "Interview" : (question_type === "mixed" ? "Mixed" : question_type.toUpperCase());
    showBifrostLoader(topicLabel, difficulty.toUpperCase(), typeLabel, count);

    let data;
    try {
      const resp = await window.nfFetch("/quiz/bank/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic,
          difficulty,
          question_type,
          count,
          query,
          interview_mode: interviewMode,
          allow_repeats: Boolean($("qa-allow-repeats")?.checked),
          recent_ids: recentIds(),
        }),
      });
      data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        data = { notice: typeof data.detail === "string" ? data.detail : "Could not build the quiz. Please try again." };
      }
    } catch (_) {
      data = { notice: "Can't reach the server. Check your connection and try again." };
    } finally {
      hideBifrostLoader();
      loadBankMeta();
    }

    if (data.notice && banner) {
      banner.textContent = data.notice;
      banner.classList.remove("hidden");
    }

    arena.questions = data.questions || [];
    rememberShown(arena.questions);
    arena.currentIndex = 0;
    arena.answers = {};
    arena.hintsUsed = {};
    arena.marked = new Set();
    arena.codingPassed = new Set();

    if (!arena.questions.length) {
      $("qa-active-workspace")?.classList.add("hidden");
      return;
    }

    $("qa-active-workspace")?.classList.remove("hidden");
    startTimer();
    renderNavigator();
    renderCurrentQuestion();
    setTimeout(loadBankMeta, 4500);
  }

  function renderNavigator() {
    const nav = $("qa-nav-pills");
    if (!nav) return;
    nav.innerHTML = "";
    arena.questions.forEach((q, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nav-pill";
      const ans = arena.answers[q.id];
      const answered = ans !== undefined && ans !== "" && (!Array.isArray(ans) || ans.length > 0);
      if (idx === arena.currentIndex) btn.classList.add("current");
      if (answered) btn.classList.add("answered");
      if (arena.marked.has(q.id)) btn.classList.add("marked");
      btn.textContent = String(idx + 1);
      btn.addEventListener("click", () => {
        arena.currentIndex = idx;
        renderNavigator();
        renderCurrentQuestion();
      });
      nav.appendChild(btn);
    });

    const answeredCount = arena.questions.filter((q) => {
      const a = arena.answers[q.id];
      return a !== undefined && a !== "" && (!Array.isArray(a) || a.length > 0);
    }).length;
    if ($("qa-progress-label")) {
      $("qa-progress-label").textContent = `${answeredCount} / ${arena.questions.length} answered`;
    }
    const pct = Math.round(((arena.currentIndex + 1) / arena.questions.length) * 100);
    if ($("qa-progress-fill")) $("qa-progress-fill").style.width = `${pct}%`;
  }

  function renderCurrentQuestion() {
    const stage = $("qa-question-stage");
    if (!stage || !arena.questions.length) return;
    const q = arena.questions[arena.currentIndex];
    const hintsRevealed = arena.hintsUsed[q.id] || 0;
    const modeTag = arena.interviewMode ? "INTERVIEW MODE · " : "";

    stage.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "quiz-q";

    const meta = document.createElement("div");
    meta.className = "card-header";
    const leftMeta = document.createElement("span");
    leftMeta.className = "muted";
    leftMeta.textContent = `${modeTag}Question ${arena.currentIndex + 1} of ${arena.questions.length} · ${q.topic_name} (${q.subtopic})`;
    const badgeGroup = document.createElement("span");
    badgeGroup.className = "qa-meta-badges";
    const rightMeta = document.createElement("span");
    rightMeta.className = "pill pill-gold";
    rightMeta.textContent = `${q.difficulty.toUpperCase()} · ${q.type.toUpperCase()}`;
    badgeGroup.appendChild(rightMeta);
    if (q.web_synced && q.source_url && /^https?:\/\//i.test(q.source_url)) {
      const srcLink = document.createElement("a");
      srcLink.className = "pill pill-muted";
      srcLink.href = q.source_url;
      srcLink.target = "_blank";
      srcLink.rel = "noopener noreferrer";
      srcLink.textContent = "Live Web ↗";
      badgeGroup.appendChild(srcLink);
    }
    meta.append(leftMeta, badgeGroup);

    const qText = document.createElement("div");
    qText.className = "qa-question-text";
    appendFormattedText(qText, q.question);

    wrap.append(meta, qText);

    // Input area by question type
    if (q.type === "mcq" && Array.isArray(q.options)) {
      const opts = document.createElement("div");
      opts.className = "quiz-options";
      q.options.forEach((optText, i) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "quiz-opt" + (arena.answers[q.id] === i ? " selected-opt" : "");
        const letter = document.createElement("span");
        letter.className = "opt-letter";
        letter.textContent = String.fromCharCode(65 + i);
        const label = document.createElement("span");
        appendFormattedText(label, optText);
        btn.append(letter, label);
        btn.addEventListener("click", () => {
          arena.answers[q.id] = i;
          renderNavigator();
          renderCurrentQuestion();
        });
        opts.appendChild(btn);
      });
      wrap.appendChild(opts);
    } else if (q.type === "multiselect" && Array.isArray(q.options)) {
      const selected = new Set(Array.isArray(arena.answers[q.id]) ? arena.answers[q.id] : []);
      const opts = document.createElement("div");
      opts.className = "quiz-options";
      q.options.forEach((optText, i) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "quiz-opt" + (selected.has(i) ? " selected-opt" : "");
        const letter = document.createElement("span");
        letter.className = "opt-letter";
        letter.textContent = selected.has(i) ? "✓" : String.fromCharCode(65 + i);
        const label = document.createElement("span");
        appendFormattedText(label, optText);
        btn.append(letter, label);
        btn.addEventListener("click", () => {
          if (selected.has(i)) selected.delete(i);
          else selected.add(i);
          arena.answers[q.id] = Array.from(selected).sort((a, b) => a - b);
          renderNavigator();
          renderCurrentQuestion();
        });
        opts.appendChild(btn);
      });
      wrap.appendChild(opts);
    } else if (q.type === "coding") {
      const spec = document.createElement("div");
      spec.className = "examples-box";
      spec.textContent = `Sample Input: ${q.sample_input || ""}\nExpected Output: ${q.sample_output || ""}\nConstraints: ${q.constraints || ""}`;

      const ed = document.createElement("textarea");
      ed.className = "code-editor qa-code-box";
      ed.rows = 10;
      ed.spellcheck = false;
      ed.value = arena.answers[q.id] || q.starter_code || "";
      ed.addEventListener("input", () => {
        arena.answers[q.id] = ed.value;
        renderNavigator();
      });

      const runRow = document.createElement("div");
      runRow.className = "row-actions mt-10";
      const runBtn = document.createElement("button");
      runBtn.type = "button";
      runBtn.className = "btn btn-gold-outline";
      runBtn.textContent = "Run Code Tests";
      const statusBadge = document.createElement("span");
      statusBadge.className = arena.codingPassed.has(q.id) ? "pill pill-pass" : "pill pill-muted";
      statusBadge.textContent = arena.codingPassed.has(q.id) ? "All Tests Passed" : "Not Tested Yet";

      const outBox = document.createElement("pre");
      outBox.className = "console-output mt-10 pre-wrap";
      outBox.textContent = "Click 'Run Code Tests' to validate your Python solution against built-in test cases.";

      runBtn.addEventListener("click", async () => {
        arena.answers[q.id] = ed.value;
        outBox.textContent = "Running sandboxed tests...";
        try {
          const res = await window.nfRunCode({
            serverUrl: "/quiz/bank/code-check",
            body: { question_id: q.id, code: ed.value },
            code: ed.value,
            mode: "submit",
            id: q.id,
            testsUrl: `/quiz/bank/coding-tests/${encodeURIComponent(q.id)}`,
          });
          if (res.blocked_reason) {
            outBox.textContent = `Blocked: ${res.blocked_reason}`;
            statusBadge.className = "pill pill-fail";
            statusBadge.textContent = "Blocked";
            return;
          }
          const lines = (res.diffs || []).map(
            (r) => `${r.passed ? "PASS" : "FAIL"} [${r.test_name}] expected=${JSON.stringify(r.expected)} actual=${JSON.stringify(r.actual)}${r.error ? ` err=${r.error}` : ""}`
          );
          outBox.textContent = lines.join("\n") || "No test output.";
          if (res.all_passed) {
            arena.codingPassed.add(q.id);
            statusBadge.className = "pill pill-pass";
            statusBadge.textContent = `Passed (${res.passed_count}/${res.total_count})`;
          } else {
            arena.codingPassed.delete(q.id);
            statusBadge.className = "pill pill-fail";
            statusBadge.textContent = `Failed (${res.passed_count}/${res.total_count})`;
          }
          renderNavigator();
        } catch (err) {
          outBox.textContent = err.message;
        }
      });

      runRow.append(runBtn, statusBadge);
      wrap.append(spec, ed, runRow, outBox);
    } else {
      const ta = document.createElement("textarea");
      ta.className = "textarea";
      ta.rows = q.type === "output" ? 2 : 5;
      ta.placeholder =
        q.type === "output"
          ? "Type the exact predicted output..."
          : "Write your technical answer, debugging fix, or architecture explanation...";
      ta.value = arena.answers[q.id] || "";
      ta.addEventListener("input", () => {
        arena.answers[q.id] = ta.value;
        renderNavigator();
      });
      wrap.appendChild(ta);
    }

    // 3-Level Progressive Hint System
    const hintSection = document.createElement("div");
    hintSection.className = "hint-controls mt-12";
    const hintBtn = document.createElement("button");
    hintBtn.type = "button";
    hintBtn.className = "btn btn-ghost";
    const labels = ["Conceptual Hint", "Logical Hint", "Implementation Hint"];
    hintBtn.textContent =
      hintsRevealed < 3
        ? `Show Hint ${hintsRevealed + 1}/3 (${labels[hintsRevealed]})`
        : "All 3 Hints Shown";
    hintBtn.disabled = hintsRevealed >= 3;
    hintBtn.addEventListener("click", () => {
      arena.hintsUsed[q.id] = Math.min(3, (arena.hintsUsed[q.id] || 0) + 1);
      renderCurrentQuestion();
    });

    const markBtn = document.createElement("button");
    markBtn.type = "button";
    markBtn.className = arena.marked.has(q.id) ? "btn btn-gold-outline" : "btn btn-ghost";
    markBtn.textContent = arena.marked.has(q.id) ? "★ Marked for Review" : "☆ Mark for Review";
    markBtn.addEventListener("click", () => {
      if (arena.marked.has(q.id)) arena.marked.delete(q.id);
      else arena.marked.add(q.id);
      renderNavigator();
      renderCurrentQuestion();
    });

    hintSection.append(hintBtn, markBtn);
    wrap.appendChild(hintSection);

    if (hintsRevealed > 0) {
      const hBox = document.createElement("div");
      hBox.className = "hint-box";
      for (let i = 0; i < hintsRevealed; i += 1) {
        const p = document.createElement("p");
        const strong = document.createElement("strong");
        strong.textContent = `Hint ${i + 1} (${labels[i]}): `;
        const s = document.createElement("span");
        s.textContent = q.hints[i] || "";
        p.append(strong, s);
        hBox.appendChild(p);
      }
      wrap.appendChild(hBox);
    }

    stage.appendChild(wrap);
  }

  function showSubmitError(panelId, detail) {
    const panel = $(panelId);
    if (!panel) return;
    panel.classList.remove("hidden");
    panel.textContent = typeof detail === "string" ? detail : "Could not submit. Your answers are still here; please try again.";
  }

  async function submitBankQuiz() {
    if (!arena.questions.length) return;
    stopTimer();
    const elapsed_sec = Math.floor((Date.now() - arena.startedAt) / 1000);
    const resp = await window.nfFetch("/quiz/bank/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question_ids: arena.questions.map((q) => q.id),
        answers: arena.answers,
        hints_used_by_q: arena.hintsUsed,
        elapsed_sec,
        coding_passed_ids: Array.from(arena.codingPassed),
      }),
    });
    const r = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showSubmitError("qa-results", r.detail);
      return;
    }
    renderResultsDashboard(r);
  }

  function renderResultsDashboard(r) {
    const panel = $("qa-results");
    if (!panel) return;
    panel.classList.remove("hidden");
    panel.innerHTML = "";

    const summary = document.createElement("div");
    summary.className = "results-grid";
    const stats = [
      ["Overall Score", `${r.percentage}% (${r.assessment})`],
      ["Correct / Incorrect", `${r.correct} ✓ / ${r.incorrect} ✕`],
      ["Unattempted", String(r.unattempted)],
      ["Time Taken", formatTime(r.elapsed_sec)],
      ["Hints Used", String(r.hints_used)],
      ["Coding Passed", String(r.coding_passed)],
    ];
    stats.forEach(([label, val]) => {
      const tile = document.createElement("div");
      tile.className = "metric-tile";
      const lbl = document.createElement("span");
      lbl.className = "metric-label";
      lbl.textContent = label;
      const strong = document.createElement("strong");
      strong.className = "metric-value gold-text";
      strong.textContent = val;
      tile.append(lbl, strong);
      summary.appendChild(tile);
    });

    const recBox = document.createElement("div");
    recBox.className = "banner mt-12";
    recBox.textContent = `Recommendation: ${(r.recommendations || []).join(" ")}`;

    const breakdown = document.createElement("div");
    breakdown.className = "split-grid mt-12";
    const makeTable = (title, map) => {
      const c = document.createElement("div");
      c.className = "card";
      const h = document.createElement("h3");
      h.textContent = title;
      c.appendChild(h);
      Object.entries(map || {}).forEach(([k, v]) => {
        const row = document.createElement("div");
        row.className = "mastery-row mt-10";
        const pct = v.total ? Math.round((v.correct / v.total) * 100) : 0;
        const nameSpan = document.createElement("span");
        nameSpan.textContent = k;
        const pillSpan = document.createElement("span");
        pillSpan.className = `pill ${pct >= 70 ? "pill-pass" : "pill-fail"}`;
        pillSpan.textContent = `${v.correct}/${v.total} (${pct}%)`;
        row.append(nameSpan, pillSpan);
        c.appendChild(row);
      });
      return c;
    };
    breakdown.append(
      makeTable("Topic-wise Performance", r.topic_performance),
      makeTable("Difficulty-wise Performance", r.difficulty_performance),
      makeTable("Question-type Performance", r.type_performance)
    );

    const revHeader = document.createElement("h3");
    revHeader.className = "mt-12";
    revHeader.textContent = "Detailed Answer Review & Explanations";

    const revList = document.createElement("div");
    revList.className = "review-list";
    (r.review || []).forEach((item, idx) => {
      const card = document.createElement("div");
      card.className = `review-card ${item.status}`;
      const badgeCls = item.status === "correct" ? "pill-pass" : item.status === "incorrect" ? "pill-fail" : "pill-muted";

      const header = document.createElement("div");
      header.className = "card-header";
      const titleStrong = document.createElement("strong");
      titleStrong.textContent = `Q${idx + 1}. ${item.topic_name} · ${item.subtopic} (${item.difficulty.toUpperCase()} · ${item.type})`;
      const statusBadge = document.createElement("span");
      statusBadge.className = `pill ${badgeCls}`;
      statusBadge.textContent = item.status.toUpperCase();
      header.append(titleStrong, statusBadge);

      const qP = document.createElement("div");
      qP.className = "qa-question-text qa-review-q";
      appendFormattedText(qP, item.question);

      const compareGrid = document.createElement("div");
      compareGrid.className = "qa-review-compare";

      const isCodeType = item.type === "coding";
      const userAnsText =
        item.user_answer_display ??
        (item.user_answer === null || item.user_answer === undefined || item.user_answer === ""
          ? "Not attempted"
          : String(item.user_answer));

      const userBox = document.createElement("div");
      userBox.className = `qa-ans-box qa-ans-user qa-ans-${item.status}`;
      const userLabel = document.createElement("div");
      userLabel.className = "qa-ans-label";
      userLabel.textContent = "Your Submitted Answer";
      userBox.appendChild(userLabel);
      if (isCodeType && item.status !== "unattempted") {
        const pre = document.createElement("pre");
        pre.className = "qa-review-code";
        pre.textContent = userAnsText;
        userBox.appendChild(pre);
      } else {
        const val = document.createElement("div");
        val.className = "qa-ans-body";
        appendFormattedText(val, userAnsText);
        userBox.appendChild(val);
      }

      const correctBox = document.createElement("div");
      correctBox.className = "qa-ans-box qa-ans-correct-ref";
      const correctLabel = document.createElement("div");
      correctLabel.className = "qa-ans-label";
      correctLabel.textContent = "Correct / Model Answer";
      correctBox.appendChild(correctLabel);
      if (isCodeType) {
        const pre = document.createElement("pre");
        pre.className = "qa-review-code";
        pre.textContent = item.correct_answer || "";
        correctBox.appendChild(pre);
      } else {
        const val = document.createElement("div");
        val.className = "qa-ans-body";
        appendFormattedText(val, item.correct_answer || "");
        correctBox.appendChild(val);
      }

      compareGrid.append(userBox, correctBox);

      const expP = document.createElement("p");
      expP.className = "qa-review-why";
      const whyLabel = document.createElement("strong");
      whyLabel.textContent = "Explanation: ";
      expP.appendChild(whyLabel);
      appendFormattedText(expP, item.explanation || "");

      card.append(header, qP, compareGrid, expP);
      const gradingNotes = {
        "keyword-estimate": "Estimated from key terms only. Compare your answer with the model answer.",
        "ai-rubric": "Graded by AI against the model answer.",
        "self-reported": "Tests ran in your browser.",
      };
      const gradingNote = [item.feedback, gradingNotes[item.grading_method]].filter(Boolean).join(" ");
      if (gradingNote && item.status !== "unattempted") {
        const gP = document.createElement("p");
        gP.className = "muted";
        gP.textContent = gradingNote;
        card.appendChild(gP);
      }
      if (item.distractor_notes) {
        const dP = document.createElement("p");
        dP.className = "muted";
        const dLabel = document.createElement("strong");
        dLabel.textContent = "Why other options are wrong: ";
        dP.appendChild(dLabel);
        appendFormattedText(dP, item.distractor_notes);
        card.appendChild(dP);
      }
      if (item.complexity) {
        const cP = document.createElement("p");
        cP.className = "pill pill-gold";
        cP.textContent = item.complexity;
        card.appendChild(cP);
      }
      revList.appendChild(card);
    });

    panel.append(summary, recBox, breakdown, revHeader, revList);
    panel.scrollIntoView({ behavior: "smooth" });
    setTimeout(loadBankMeta, 4500);
  }

  const mockState = {
    codingProblems: [],
    questions: [],
    answers: {},
    hintsUsed: {},
    codingPassed: new Set(),
    codingSolutions: {},
    remainingSec: 45 * 60,
    startedAt: 0,
    timerId: null,
  };

  function stopMockTimer() {
    if (mockState.timerId) {
      clearInterval(mockState.timerId);
      mockState.timerId = null;
    }
  }

  function updateMockCountdown() {
    const el = $("mock-countdown");
    if (el) el.textContent = formatTime(Math.max(0, mockState.remainingSec));
  }

  async function startMockInterview() {
    stopTimer();
    stopMockTimer();
    $("qa-active-workspace")?.classList.add("hidden");
    $("qa-results")?.classList.add("hidden");
    $("mock-results")?.classList.add("hidden");
    $("qa-notice-banner")?.classList.add("hidden");

    const resp = await window.nfFetch("/mock-interview/start", { method: "POST" });
    const data = await resp.json();
    mockState.codingProblems = data.coding_problems || [];
    mockState.questions = data.questions || [];
    mockState.answers = {};
    mockState.hintsUsed = {};
    mockState.codingPassed = new Set();
    mockState.codingSolutions = {};
    mockState.remainingSec = data.duration_sec || 45 * 60;
    mockState.startedAt = Date.now();

    $("mock-workspace")?.classList.remove("hidden");
    renderMockCoding();
    renderMockQuestions();
    updateMockCountdown();

    mockState.timerId = setInterval(() => {
      mockState.remainingSec -= 1;
      updateMockCountdown();
      if (mockState.remainingSec <= 0) {
        submitMockInterview();
      }
    }, 1000);
  }

  function renderMockCoding() {
    const host = $("mock-coding-section");
    if (!host) return;
    host.innerHTML = "";
    const heading = document.createElement("h4");
    heading.textContent = "Part A — Coding Challenges (55% weight)";
    host.appendChild(heading);

    mockState.codingProblems.forEach((p, idx) => {
      const card = document.createElement("div");
      card.className = "mock-card";

      const hdr = document.createElement("div");
      hdr.className = "card-header";
      const title = document.createElement("strong");
      title.textContent = `C${idx + 1}. ${p.title} · ${p.category}`;
      const badge = document.createElement("span");
      badge.className = mockState.codingPassed.has(p.id) ? "pill pill-pass" : "pill pill-gold";
      badge.textContent = mockState.codingPassed.has(p.id)
        ? "PASSED"
        : p.difficulty.toUpperCase();
      hdr.append(title, badge);

      const desc = document.createElement("p");
      desc.className = "muted";
      desc.textContent = p.description;

      const ed = document.createElement("textarea");
      ed.className = "code-editor qa-code-box";
      ed.rows = 8;
      ed.spellcheck = false;
      ed.value = p.starter_code || "";

      const row = document.createElement("div");
      row.className = "row-actions mt-10";
      const runBtn = document.createElement("button");
      runBtn.type = "button";
      runBtn.className = "btn btn-gold-outline";
      runBtn.textContent = "Run & Grade Coding Tests";

      const out = document.createElement("pre");
      out.className = "console-output mt-10 pre-wrap";
      out.textContent = "Write your solution and click 'Run & Grade Coding Tests'.";

      runBtn.addEventListener("click", async () => {
        out.textContent = "Running tests...";
        try {
          mockState.codingSolutions[p.id] = ed.value;
          const res = await window.nfRunCode({
            serverUrl: "/code/run",
            body: { problem_id: p.id, code: ed.value, mode: "submit" },
            code: ed.value,
            mode: "submit",
            id: p.id,
          });
          if (res.all_passed) {
            mockState.codingPassed.add(p.id);
            badge.className = "pill pill-pass";
            badge.textContent = `PASSED (${res.passed_count}/${res.total_count})`;
          } else {
            mockState.codingPassed.delete(p.id);
            badge.className = "pill pill-fail";
            badge.textContent = `FAILED (${res.passed_count}/${res.total_count})`;
          }
          out.textContent = (res.diffs || [])
            .map((d) => `${d.passed ? "PASS" : "FAIL"} [${d.test_name}] expected=${JSON.stringify(d.expected)} actual=${JSON.stringify(d.actual)}${d.error ? ` err=${d.error}` : ""}`)
            .join("\n") || "No test output.";
        } catch (err) {
          out.textContent = err.message;
        }
      });

      row.append(runBtn);
      card.append(hdr, desc, ed, row, out);
      host.appendChild(card);
    });
  }

  function renderMockQuestions() {
    const host = $("mock-questions-section");
    if (!host) return;
    host.innerHTML = "";
    const heading = document.createElement("h4");
    heading.textContent = "Part B — Conceptual & Scenario Questions (45% weight)";
    host.appendChild(heading);

    mockState.questions.forEach((q, idx) => {
      const card = document.createElement("div");
      card.className = "mock-card";

      const hdr = document.createElement("div");
      hdr.className = "card-header";
      const title = document.createElement("strong");
      title.textContent = `Q${idx + 1}. ${q.topic_name} · ${q.subtopic}`;
      const badge = document.createElement("span");
      badge.className = "pill pill-muted";
      badge.textContent = `${q.difficulty.toUpperCase()} · ${q.type.toUpperCase()}`;
      hdr.append(title, badge);

      const qPre = document.createElement("pre");
      qPre.className = "qa-question-text";
      qPre.textContent = q.question;

      const ta = document.createElement("textarea");
      ta.className = "textarea";
      ta.rows = 4;
      ta.placeholder = "Explain your reasoning, trade-offs, and concrete steps...";
      ta.addEventListener("input", () => {
        mockState.answers[q.id] = ta.value;
      });

      const hintBtn = document.createElement("button");
      hintBtn.type = "button";
      hintBtn.className = "btn btn-ghost";
      hintBtn.textContent = "Reveal Hint (0/3)";
      const hintBox = document.createElement("div");
      hintBox.className = "hint-box hidden";
      hintBtn.addEventListener("click", () => {
        const next = Math.min(3, (mockState.hintsUsed[q.id] || 0) + 1);
        mockState.hintsUsed[q.id] = next;
        hintBtn.textContent = next < 3 ? `Reveal Hint (${next}/3)` : "All 3 Hints Shown";
        hintBtn.disabled = next >= 3;
        hintBox.classList.remove("hidden");
        hintBox.innerHTML = "";
        for (let i = 0; i < next; i += 1) {
          const p = document.createElement("p");
          p.textContent = `Hint ${i + 1}: ${q.hints[i] || ""}`;
          hintBox.appendChild(p);
        }
      });

      card.append(hdr, qPre, ta, hintBtn, hintBox);
      host.appendChild(card);
    });
  }

  async function submitMockInterview() {
    stopMockTimer();
    const elapsed_sec = Math.floor((Date.now() - mockState.startedAt) / 1000);
    const resp = await window.nfFetch("/mock-interview/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        coding_problem_ids: mockState.codingProblems.map((p) => p.id),
        coding_passed_ids: Array.from(mockState.codingPassed),
        coding_solutions: mockState.codingSolutions,
        question_ids: mockState.questions.map((q) => q.id),
        answers: mockState.answers,
        hints_used_by_q: mockState.hintsUsed,
        elapsed_sec,
      }),
    });
    const r = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showSubmitError("mock-results", r.detail);
      return;
    }
    const panel = $("mock-results");
    if (!panel) return;
    panel.classList.remove("hidden");
    panel.innerHTML = "";

    const grid = document.createElement("div");
    grid.className = "results-grid";
    [
      ["Hiring Rubric Verdict", r.verdict],
      ["Overall Score", `${r.overall_score}%`],
      ["DSA Coding (55%)", `${r.coding_passed}/${r.coding_total} (${r.dsa_score}%)`],
      ["Conceptual Depth (45%)", `${r.conceptual_score}%`],
      ["Hints Used", String(r.hints_used)],
      ["Time Elapsed", formatTime(r.elapsed_sec)],
    ].forEach(([lblText, valText]) => {
      const tile = document.createElement("div");
      tile.className = "metric-tile";
      const lbl = document.createElement("span");
      lbl.className = "metric-label";
      lbl.textContent = lblText;
      const val = document.createElement("strong");
      val.className = "metric-value gold-text";
      val.textContent = valText;
      tile.append(lbl, val);
      grid.appendChild(tile);
    });

    const plan = document.createElement("div");
    plan.className = "banner mt-12";
    plan.textContent = `Study Plan: ${(r.recommendations || []).join(" ")}`;

    panel.append(grid, plan);
    panel.scrollIntoView({ behavior: "smooth" });
  }

  document.addEventListener("DOMContentLoaded", () => {
    loadBankMeta();
    $("qa-start-btn")?.addEventListener("click", () => startBankQuiz(false));
    $("qa-interview-btn")?.addEventListener("click", () => startBankQuiz(true));
    $("qa-mock-btn")?.addEventListener("click", startMockInterview);
    $("mock-submit-btn")?.addEventListener("click", submitMockInterview);
    $("mock-cancel-btn")?.addEventListener("click", () => {
      stopMockTimer();
      $("mock-workspace")?.classList.add("hidden");
    });
    $("qa-prev-btn")?.addEventListener("click", () => {
      if (arena.currentIndex > 0) {
        arena.currentIndex -= 1;
        renderNavigator();
        renderCurrentQuestion();
      }
    });
    $("qa-next-btn")?.addEventListener("click", () => {
      if (arena.currentIndex < arena.questions.length - 1) {
        arena.currentIndex += 1;
        renderNavigator();
        renderCurrentQuestion();
      }
    });
    $("qa-submit-btn")?.addEventListener("click", submitBankQuiz);
    $("clear-notes-btn")?.addEventListener("click", async () => {
      await window.nfFetch("/notes/clear", { method: "POST" });
      localStorage.removeItem("noteforge_mastery_v1");
      window.location.reload();
    });
  });
})();
