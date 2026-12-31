/* NoteForge Tutor — chat window: page context, teaching skills, streamed answers, practice questions, saved chats. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const STORE = "noteforge_tutor_v1";
  const MAX_CHATS = 20;
  const MAX_TURNS = 60;
  const MIN_WIDTH = 340;
  const MAX_WIDTH = 760;

  const SKILLS = {
    hint: { label: "Give me a hint", ask: "Give me a hint for this without the full solution." },
    debug: { label: "Find my bug", ask: "Find the bug in my code." },
    review: { label: "Review my code", ask: "Review my code." },
    explain: { label: "Explain simply", ask: "Explain this in simple English with a real-life analogy." },
    example: { label: "Show an example", ask: "Show me a small Python example of this." },
    check: { label: "Quiz me", ask: "Quiz me on this." },
  };
  const SKILLS_BY_TAB = {
    code: ["hint", "debug", "review", "explain", "check"],
    quiz: ["hint", "explain", "example"],
    default: ["explain", "example", "check"],
  };

  let store = { chats: [], activeId: "", docked: null, width: 420 };
  let webPage = null;
  let request = null; // { controller } while a reply is on its way
  let returnFocusTo = null;

  /* ---------- Saved chats ---------- */

  function load() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORE) || "null");
      if (saved && Array.isArray(saved.chats)) store = { ...store, ...saved };
    } catch (_) {
      /* unreadable storage: start fresh */
    }
    store.chats = store.chats.filter((c) => c && Array.isArray(c.turns));
    if (!activeChat()) startChat();
  }

  function save() {
    store.chats = store.chats.filter((c) => c.turns.length || c.id === store.activeId).slice(0, MAX_CHATS);
    store.chats.forEach((c) => {
      c.turns = c.turns.slice(-MAX_TURNS);
    });
    try {
      localStorage.setItem(STORE, JSON.stringify(store));
    } catch (_) {
      /* storage full or blocked: the chat still works for this visit */
    }
  }

  const activeChat = () => store.chats.find((c) => c.id === store.activeId);

  function startChat() {
    const current = activeChat();
    if (current && !current.turns.length) return;
    const chat = { id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, title: "New chat", turns: [] };
    store.chats.unshift(chat);
    store.activeId = chat.id;
  }

  /* ---------- What the tutor can see ---------- */

  const activeTab = () => document.querySelector(".tab.active")?.dataset.tab || "notes";

  function pageContext() {
    const tab = activeTab();
    if (tab === "code") {
      const p = window.nfCodeContext?.();
      if (!p) return null;
      const edited = p.code.trim() && p.code.trim() !== p.starter.trim();
      const parts = [p.title, edited ? "your code" : "", p.tests ? "test results" : ""].filter(Boolean);
      return {
        label: parts.join(", "),
        topic: p.title,
        text:
          `Coding problem: ${p.title}\n${p.description.slice(0, 1500)}\n\n` +
          `${edited ? "Learner's code" : "Starter code (not edited yet)"}:\n${p.code.slice(0, 4000)}\n\n` +
          `Latest test results:\n${p.tests ? p.tests.slice(0, 1600) : "Not run yet."}`,
      };
    }
    if (tab === "quiz") {
      const q = document.querySelector("#qa-question-stage .qa-question-text")?.textContent.trim();
      if (!q || $("qa-question-stage").offsetParent === null) return null;
      return {
        label: "Current quiz question",
        topic: q.slice(0, 280),
        text: `The learner is answering this quiz question now. Help them think, but do not reveal the answer:\n${q.slice(0, 4000)}`,
      };
    }
    if (tab === "brain") {
      const topic = $("brain-topic-input")?.value.trim();
      if (!topic) return null;
      return { label: topic, topic, text: `Topic: ${topic}\n${($("brain-output")?.innerText || "").slice(0, 5000)}` };
    }
    if (tab === "notes") {
      if (webPage) return { label: webPage.title, topic: webPage.title, text: `${webPage.title}\n${webPage.text}`.slice(0, 7500) };
      const notes = $("note-content-input")?.value.trim() || "";
      if (notes.length < 20) return null;
      const title = $("note-title-input")?.value.trim() || "Your notes";
      return { label: title, topic: title, text: `${title}\n${notes.slice(0, 7000)}` };
    }
    return null;
  }

  function sharedContext() {
    return $("tutor-context-toggle").checked ? pageContext() : null;
  }

  function renderContext() {
    const ctx = pageContext();
    const on = $("tutor-context-toggle").checked;
    $("tutor-context-toggle").disabled = !ctx;
    $("tutor-context").classList.toggle("is-empty", !ctx);
    $("tutor-context").classList.toggle("is-off", Boolean(ctx) && !on);
    $("chat-context-pill").textContent = ctx ? `${on ? "Sees" : "Not sharing"}: ${ctx.label}` : "Nothing open to share";
    const names = SKILLS_BY_TAB[activeTab()] || SKILLS_BY_TAB.default;
    const box = $("tutor-skills");
    if (box.dataset.names === names.join()) return;
    box.dataset.names = names.join();
    box.replaceChildren(
      ...names.map((name) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = SKILLS[name].label;
        btn.addEventListener("click", () => run(name));
        return btn;
      })
    );
  }

  /* ---------- Messages ---------- */

  function button(label, onClick, className = "") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = label;
    btn.className = className;
    btn.addEventListener("click", () => onClick(btn));
    return btn;
  }

  async function copy(text, btn) {
    const label = btn.textContent;
    try {
      await navigator.clipboard.writeText(text);
      btn.textContent = "Copied";
    } catch (_) {
      btn.textContent = "Couldn't copy";
    }
    setTimeout(() => {
      btn.textContent = label;
    }, 1500);
  }

  function decorateCode(wrap, lang, code) {
    const bar = document.createElement("div");
    bar.className = "md-code-bar";
    const name = document.createElement("span");
    name.textContent = lang || "code";
    bar.append(name, button("Copy", (btn) => copy(code, btn)));
    if (activeTab() === "code" && ["python", "py", "python3"].includes(lang)) {
      bar.append(
        button("Put in editor", (btn) => {
          window.nfInsertCode?.(code);
          btn.textContent = "Added. Ctrl+Z undoes it";
        })
      );
    }
    wrap.prepend(bar);
  }

  function renderSources(turn) {
    const cited = (turn.citations || []).filter((_, i) => turn.text.includes(`[${i + 1}]`));
    if (!cited.length) return null;
    const box = document.createElement("div");
    box.className = "tutor-sources";
    turn.citations.forEach((c, i) => {
      if (!cited.includes(c)) return;
      const item = document.createElement("details");
      const title = document.createElement("summary");
      title.textContent = `[${i + 1}] ${c.title || "Your note"}`;
      const excerpt = document.createElement("p");
      excerpt.textContent = c.excerpt || "";
      item.append(title, excerpt);
      box.append(item);
    });
    return box;
  }

  function renderCheck(turn, el) {
    const { question, options, correct_index: right, explanation } = turn.check;
    const head = document.createElement("div");
    head.className = "tutor-check-q";
    window.nfMarkdown(head, question);
    const group = document.createElement("div");
    group.className = "tutor-check-options";
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Answer choices");
    const answered = Number.isInteger(turn.picked);
    options.forEach((text, i) => {
      const btn = button("", () => {
        if (Number.isInteger(turn.picked)) return;
        turn.picked = i;
        save();
        el.replaceChildren();
        renderCheck(turn, el);
        announce(i === right ? "Correct." : "Not quite.");
        el.querySelector(".tutor-check-why button")?.focus();
      });
      window.nfMarkdown(btn, text);
      btn.disabled = answered;
      if (answered && i === right) btn.classList.add("is-right");
      if (answered && i === turn.picked && i !== right) btn.classList.add("is-wrong");
      group.append(btn);
    });
    el.append(head, group);
    if (!answered) return;
    const why = document.createElement("div");
    why.className = "tutor-check-why";
    const verdict = document.createElement("strong");
    verdict.textContent = turn.picked === right ? "Correct." : "Not quite.";
    const reason = document.createElement("div");
    window.nfMarkdown(reason, explanation);
    why.append(verdict, reason, button("Another question", () => run("check"), "tutor-link"));
    el.append(why);
  }

  function renderTurn(turn, isLast) {
    const el = document.createElement("article");
    el.className = `tutor-turn is-${turn.role}`;
    if (turn.role === "user") {
      el.textContent = turn.text;
      return el;
    }
    if (turn.check) {
      el.classList.add("is-check");
      renderCheck(turn, el);
      return el;
    }
    const body = document.createElement("div");
    body.className = "md";
    window.nfMarkdown(body, turn.text, decorateCode);
    el.append(body);
    const sources = renderSources(turn);
    if (sources) el.append(sources);
    if (turn.error) el.classList.add("is-error");
    const actions = document.createElement("div");
    actions.className = "tutor-actions";
    if (turn.truncated && isLast) actions.append(button("Continue", () => send("Continue from where you stopped.", "ask")));
    if (!turn.error) {
      actions.append(button("Copy", (btn) => copy(turn.text, btn)));
      if ("speechSynthesis" in window) actions.append(button("Read aloud", (btn) => speak(turn.text, btn)));
    }
    if (isLast) actions.append(button("Try again", retry));
    el.append(actions);
    return el;
  }

  function renderEmpty() {
    const el = document.createElement("div");
    el.className = "tutor-empty";
    const line = document.createElement("p");
    line.textContent = "What are you stuck on?";
    const help = document.createElement("p");
    help.textContent = pageContext()
      ? "I can see what you have open, so you can just ask. Or pick a way to start below."
      : "Ask anything, or open a problem, note or quiz question and I'll use it as context.";
    el.append(line, help);
    return el;
  }

  const log = () => $("chat-messages");
  const nearEnd = () => log().scrollHeight - log().scrollTop - log().clientHeight < 80;

  function toEnd() {
    log().scrollTop = log().scrollHeight;
    $("tutor-jump").classList.add("hidden");
  }

  function announce(text) {
    $("tutor-status").textContent = text;
  }

  function render() {
    const { title, turns } = activeChat();
    $("tutor-title").textContent = title;
    log().replaceChildren(...(turns.length ? turns.map((t, i) => renderTurn(t, i === turns.length - 1)) : [renderEmpty()]));
    toEnd();
  }

  function renderHistory() {
    const chats = store.chats.filter((c) => c.turns.length);
    const box = $("tutor-history");
    if (!chats.length) {
      const p = document.createElement("p");
      p.textContent = "Your chats will be listed here. They are saved in this browser only.";
      box.replaceChildren(p);
      return;
    }
    box.replaceChildren(
      ...chats.map((chat) => {
        const row = document.createElement("div");
        row.className = "tutor-history-row";
        const open = button(chat.title, () => {
          stop();
          store.activeId = chat.id;
          toggleHistory(false);
          save();
          render();
          $("chat-input").focus();
        });
        if (chat.id === store.activeId) open.setAttribute("aria-current", "true");
        const remove = button("Delete", () => {
          if (chat.id === store.activeId) stop();
          store.chats = store.chats.filter((c) => c.id !== chat.id);
          if (!activeChat()) startChat();
          save();
          render();
          renderHistory();
        });
        remove.setAttribute("aria-label", `Delete chat: ${chat.title}`);
        row.append(open, remove);
        return row;
      })
    );
  }

  function toggleHistory(show) {
    $("tutor-history").classList.toggle("hidden", !show);
    $("tutor-history-btn").setAttribute("aria-expanded", String(show));
    if (show) renderHistory();
  }

  /* ---------- Sending ---------- */

  function historyFor(turns) {
    return turns
      .filter((t) => !t.error)
      .slice(-12)
      .map((t) => {
        let text = t.text;
        if (t.check) {
          const picked = Number.isInteger(t.picked) ? t.check.options[t.picked] : "not answered yet";
          text = `Practice question: ${t.check.question}\nCorrect answer: ${t.check.options[t.check.correct_index]}\nLearner chose: ${picked}`;
        }
        return { role: t.role, text: text.slice(0, 4000) };
      });
  }

  async function errorText(resp) {
    const data = await resp.json().catch(() => ({}));
    if (typeof data.detail === "string") return data.detail;
    return resp.status === 422 ? "That message is too long. Shorten it and send again." : "The tutor couldn't answer. Try again.";
  }

  function setBusy(busy) {
    $("chat-send-btn").textContent = busy ? "Stop" : "Send";
    $("chat-send-btn").classList.toggle("is-stop", busy);
    $("tutor-skills").classList.toggle("is-busy", busy);
    $("tutor-skills").querySelectorAll("button").forEach((b) => {
      b.disabled = busy;
    });
  }

  function stop() {
    request?.controller.abort();
  }

  async function readEvents(resp, onEvent) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const events = buffer.split("\n\n");
      buffer = events.pop();
      events.forEach((e) => e.startsWith("data: ") && onEvent(JSON.parse(e.slice(6))));
      if (done) return;
    }
  }

  async function answer(chat, question, skill, ctx) {
    const controller = new AbortController();
    const mine = { controller };
    request = mine;
    setBusy(true);
    const visible = () => store.activeId === chat.id;
    const turn = { role: "model", text: "", skill };
    const prior = historyFor(chat.turns.slice(0, -1));

    const live = document.createElement("article");
    live.className = "tutor-turn is-model is-live";
    const body = document.createElement("div");
    body.className = "md";
    const waiting = document.createElement("p");
    waiting.className = "tutor-waiting";
    waiting.textContent = skill === "check" ? "Writing a question" : "Thinking";
    body.append(waiting);
    live.append(body);
    log().append(live);
    toEnd();
    announce("The tutor is answering.");

    let frame = 0;
    const paint = () => {
      frame = 0;
      const follow = nearEnd();
      window.nfMarkdown(body, turn.text, null);
      if (follow) toEnd();
      else $("tutor-jump").classList.remove("hidden");
    };

    try {
      const isCheck = skill === "check";
      const resp = await window.nfFetch(isCheck ? "/chat/check" : "/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify(
          isCheck
            ? { topic: (ctx?.topic || "the topic we are discussing").slice(0, 300), history: prior, active_context: ctx?.text || "" }
            : { message: question, skill, history: prior, active_context: ctx?.text || "" }
        ),
      });
      if (!resp.ok) throw new Error(await errorText(resp));
      if (isCheck) {
        turn.check = await resp.json();
      } else {
        let finished = false;
        await readEvents(resp, (event) => {
          if (event.type === "meta") turn.citations = event.citations;
          else if (event.type === "delta") turn.text += event.text;
          else if (event.type === "replace") turn.text = event.text;
          else if (event.type === "done") {
            finished = true;
            turn.truncated = event.truncated;
          } else if (event.type === "error") throw new Error(event.message);
          if (turn.text) frame ||= requestAnimationFrame(paint);
        });
        if (!finished) throw new Error("The connection dropped before the answer finished.");
      }
    } catch (err) {
      const stopped = err.name === "AbortError";
      if (stopped) {
        turn.text = turn.text ? `${turn.text.trimEnd()}\n\n*Stopped.*` : "*Stopped.*";
      } else {
        const reason = err instanceof TypeError ? "Can't reach the tutor. Check your connection and try again." : err.message;
        turn.text = turn.text ? `${turn.text.trimEnd()}\n\n**${reason}**` : reason;
        turn.error = true;
      }
    }

    cancelAnimationFrame(frame);
    chat.turns.push(turn);
    save();
    if (visible()) {
      const follow = nearEnd();
      // "Try again" belongs to the newest answer only, so redraw the one before it too.
      const at = log().scrollTop;
      render();
      if (!follow) log().scrollTop = at;
    }
    if (request === mine) {
      request = null;
      setBusy(false);
    }
    announce(turn.error ? turn.text : turn.check ? "New practice question." : "Answer ready.");
    if (!turn.error && !turn.check && $("read-aloud-toggle")?.checked) speak(turn.text);
  }

  function send(text, skill = "ask") {
    const message = text.trim().slice(0, 2000);
    if (!message || request) return;
    const chat = activeChat();
    if (!chat.turns.length) {
      const ctx = sharedContext();
      chat.title = (skill !== "ask" && ctx ? `${SKILLS[skill].label}: ${ctx.topic}` : message).slice(0, 60);
    }
    chat.turns.push({ role: "user", text: message, skill });
    store.chats = [chat, ...store.chats.filter((c) => c !== chat)];
    save();
    render();
    document.dispatchEvent(new CustomEvent("tutor:asked", { detail: skill === "ask" ? message : sharedContext()?.topic }));
    answer(chat, message, skill, sharedContext());
  }

  /** Run a skill on whatever is typed, or on what is open. */
  function run(skill) {
    open();
    if (request) return;
    const typed = $("chat-input").value.trim();
    setInput("");
    send(typed ? `${SKILLS[skill].label}: ${typed}` : SKILLS[skill].ask, skill);
  }

  function retry() {
    if (request) return;
    const chat = activeChat();
    while (chat.turns.length && chat.turns.at(-1).role === "model") chat.turns.pop();
    const last = chat.turns.at(-1);
    if (!last) return;
    render();
    answer(chat, last.text, last.skill || "ask", sharedContext());
  }

  /* ---------- Voice ---------- */

  function speak(text, btn) {
    if (!("speechSynthesis" in window)) return;
    const wasReading = btn?.dataset.reading === "true";
    window.speechSynthesis.cancel();
    if (wasReading) return;
    const utterance = new SpeechSynthesisUtterance(window.nfMarkdownToSpeech(text));
    if (btn) {
      btn.dataset.reading = "true";
      btn.textContent = "Stop reading";
      utterance.onend = utterance.onerror = () => {
        btn.dataset.reading = "false";
        btn.textContent = "Read aloud";
      };
    }
    window.speechSynthesis.speak(utterance);
  }

  function initMic() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const btn = $("tutor-mic-btn");
    if (!Recognition) {
      btn.classList.add("hidden");
      return;
    }
    const rec = new Recognition();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    let listening = false;
    let before = "";
    rec.onstart = () => {
      listening = true;
      btn.setAttribute("aria-pressed", "true");
      announce("Listening.");
    };
    rec.onresult = (event) => {
      const heard = Array.from(event.results, (r) => r[0].transcript).join("");
      setInput(`${before}${heard}`);
    };
    rec.onerror = (event) => {
      if (event.error === "not-allowed") $("chat-input").placeholder = "Microphone is blocked. Allow it in your browser settings.";
    };
    rec.onend = () => {
      listening = false;
      btn.setAttribute("aria-pressed", "false");
      $("chat-input").focus();
    };
    btn.addEventListener("click", () => {
      if (listening) {
        rec.stop();
        return;
      }
      before = $("chat-input").value ? `${$("chat-input").value.trimEnd()} ` : "";
      rec.start();
    });
  }

  /* ---------- Window ---------- */

  const isOpen = () => !$("gemini-chat-panel").classList.contains("hidden");
  const isWide = () => window.innerWidth >= 1100;

  function applyLayout() {
    const docked = isWide() && (store.docked ?? true);
    const width = Math.min(Math.max(store.width, MIN_WIDTH), MAX_WIDTH, window.innerWidth * 0.55);
    document.documentElement.style.setProperty("--tutor-width", `${Math.round(width)}px`);
    document.body.classList.toggle("tutor-docked", docked && isOpen());
    $("gemini-chat-panel").classList.toggle("is-docked", docked);
    const btn = $("tutor-dock-btn");
    btn.setAttribute("aria-pressed", String(docked));
    btn.title = docked ? "Float over the page" : "Dock beside the page";
    btn.setAttribute("aria-label", btn.title);
    const handle = $("tutor-resize");
    handle.setAttribute("aria-valuemin", String(MIN_WIDTH));
    handle.setAttribute("aria-valuemax", String(MAX_WIDTH));
    handle.setAttribute("aria-valuenow", String(Math.round(width)));
  }

  function open() {
    if (isOpen()) return;
    returnFocusTo = document.activeElement;
    $("gemini-chat-panel").classList.remove("hidden");
    $("gemini-chat-fab").classList.add("hidden");
    $("gemini-chat-fab").setAttribute("aria-expanded", "true");
    applyLayout();
    renderContext();
    render();
    if (request) log().append(Object.assign(document.createElement("p"), { className: "tutor-waiting", textContent: "Thinking" }));
    $("chat-input").focus();
  }

  function close() {
    $("gemini-chat-panel").classList.add("hidden");
    $("gemini-chat-fab").classList.remove("hidden");
    $("gemini-chat-fab").setAttribute("aria-expanded", "false");
    window.speechSynthesis?.cancel();
    applyLayout();
    (returnFocusTo?.isConnected && returnFocusTo !== document.body ? returnFocusTo : $("gemini-chat-fab")).focus();
  }

  function initResize() {
    const handle = $("tutor-resize");
    const setWidth = (width) => {
      store.width = Math.min(Math.max(width, MIN_WIDTH), MAX_WIDTH);
      applyLayout();
    };
    handle.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      const right = $("gemini-chat-panel").getBoundingClientRect().right;
      const move = (ev) => setWidth(right - ev.clientX);
      handle.addEventListener("pointermove", move);
      handle.addEventListener(
        "lostpointercapture",
        () => {
          handle.removeEventListener("pointermove", move);
          save();
        },
        { once: true }
      );
    });
    handle.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: 24, ArrowRight: -24 }[e.key];
      if (!step) return;
      e.preventDefault();
      setWidth(store.width + step);
      save();
    });
  }

  function setInput(value) {
    const input = $("chat-input");
    input.value = value;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  }

  window.nfTutor = {
    open,
    run,
    setPage(title, text) {
      webPage = { title, text };
      renderContext();
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    load();
    renderContext();
    initMic();
    initResize();
    $("gemini-chat-fab").addEventListener("click", open);
    $("chat-close-btn").addEventListener("click", close);
    $("tutor-new-btn").addEventListener("click", () => {
      stop();
      startChat();
      toggleHistory(false);
      save();
      render();
      $("chat-input").focus();
    });
    $("tutor-history-btn").addEventListener("click", () => toggleHistory($("tutor-history").classList.contains("hidden")));
    $("tutor-dock-btn").addEventListener("click", () => {
      store.docked = !(store.docked ?? true);
      save();
      applyLayout();
    });
    $("tutor-context-toggle").addEventListener("change", renderContext);
    $("tutor-jump").addEventListener("click", toEnd);
    log().addEventListener("scroll", () => nearEnd() && $("tutor-jump").classList.add("hidden"));
    $("tutor-form").addEventListener("submit", (e) => {
      e.preventDefault();
      if (request) {
        stop();
        return;
      }
      const text = $("chat-input").value;
      if (!text.trim()) return;
      setInput("");
      send(text);
    });
    $("chat-input").addEventListener("input", () => setInput($("chat-input").value));
    $("chat-input").addEventListener("keydown", (e) => {
      // isComposing: Enter is choosing a word in an Indic or CJK keyboard, not sending.
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (!request) $("tutor-form").requestSubmit();
      }
    });
    $("gemini-chat-panel").addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (!$("tutor-history").classList.contains("hidden")) toggleHistory(false);
      else close();
    });
    window.addEventListener("resize", applyLayout);
    // Keep the context line honest as the learner moves around the app.
    let queued = false;
    const refresh = () => {
      if (queued || !isOpen()) return;
      queued = true;
      setTimeout(() => {
        queued = false;
        renderContext();
      }, 150);
    };
    ["click", "input", "change", "keyup"].forEach((type) => document.addEventListener(type, refresh));
  });
})();
