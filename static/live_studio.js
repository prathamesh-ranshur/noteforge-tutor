/* NoteForge Tutor — Gemini Live WebSocket Voice + Multimodal Vision + Paid-Ready Media Studio */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  let liveWs = null;
  let audioCtx = null;
  let mediaStream = null;
  let processorNode = null;

  function floatTo16BitPcmBase64(float32Array) {
    const buffer = new ArrayBuffer(float32Array.length * 2);
    const view = new DataView(buffer);
    for (let i = 0; i < float32Array.length; i += 1) {
      const s = Math.max(-1, Math.min(1, float32Array[i]));
      view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let i = 0; i < bytes.byteLength; i += 1) binary += String.fromCharCode(bytes[i]);
    return btoa(binary);
  }

  function playPcm24kBase64(base64Audio) {
    if (!audioCtx) return;
    const raw = atob(base64Audio);
    const buf = new ArrayBuffer(raw.length);
    const view = new Uint8Array(buf);
    for (let i = 0; i < raw.length; i += 1) view[i] = raw.charCodeAt(i);
    const pcm16 = new Int16Array(buf);
    const audioBuffer = audioCtx.createBuffer(1, pcm16.length, 24000);
    const channel = audioBuffer.getChannelData(0);
    for (let i = 0; i < pcm16.length; i += 1) channel[i] = pcm16[i] / 32768;
    const src = audioCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(audioCtx.destination);
    src.start();
  }

  function stopLiveSession(reason = "Disconnected") {
    if (processorNode) {
      processorNode.disconnect();
      processorNode = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    if (liveWs) {
      liveWs.close();
      liveWs = null;
    }
    if ($("live-status-pill")) {
      $("live-status-pill").textContent = reason;
      $("live-status-pill").className = "pill pill-muted";
    }
    if ($("live-call-btn")) $("live-call-btn").textContent = "Start Gemini Live Call";
  }

  async function toggleLiveCall() {
    if (liveWs) {
      stopLiveSession("Call ended");
      return;
    }
    const statusPill = $("live-status-pill");
    const logEl = $("live-transcript-box");
    const topic = $("brain-topic-input")?.value.trim() || "AI Engineering";
    statusPill.textContent = "Minting Ephemeral Token...";

    try {
      const resp = await window.nfFetch("/live/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic }),
      });
      const data = await resp.json();
      if (data.status !== "ready" || !data.ws_url) {
        statusPill.textContent = data.status || "Offline";
        logEl.textContent = data.message || "Unable to start Gemini Live session.";
        return;
      }

      audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const source = audioCtx.createMediaStreamSource(mediaStream);
      processorNode = audioCtx.createScriptProcessor(4096, 1, 1);

      liveWs = new WebSocket(data.ws_url);
      liveWs.onopen = () => {
        statusPill.textContent = `LIVE · ${data.model}`;
        statusPill.className = "pill pill-pass";
        $("live-call-btn").textContent = "End Live Call";
        logEl.textContent = "Connected! Speak naturally — Gemini Live listens and replies in real time.";
        source.connect(processorNode);
        processorNode.connect(audioCtx.destination);
      };

      processorNode.onaudioprocess = (event) => {
        if (!liveWs || liveWs.readyState !== WebSocket.OPEN) return;
        const b64 = floatTo16BitPcmBase64(event.inputBuffer.getChannelData(0));
        liveWs.send(
          JSON.stringify({
            realtimeInput: { mediaChunks: [{ mimeType: "audio/pcm;rate=16000", data: b64 }] },
          })
        );
      };

      liveWs.onmessage = async (event) => {
        const text = typeof event.data === "string" ? event.data : await event.data.text();
        const msg = JSON.parse(text);
        const parts = msg?.serverContent?.modelTurn?.parts || [];
        parts.forEach((p) => {
          if (p.inlineData?.data && (p.inlineData.mimeType || "").includes("audio/pcm")) {
            playPcm24kBase64(p.inlineData.data);
          }
          if (p.text) {
            logEl.textContent = p.text;
          }
        });
      };

      liveWs.onerror = () => stopLiveSession("Connection error");
      liveWs.onclose = () => stopLiveSession("Disconnected");
    } catch (err) {
      stopLiveSession("Mic/Token error");
      logEl.textContent = err.message;
    }
  }

  async function runVisionUpload() {
    const fileInput = $("vision-file-input");
    const out = $("vision-output");
    const file = fileInput?.files?.[0];
    if (!file) {
      out.textContent = "Choose a screenshot, diagram, or photo of your notes first.";
      return;
    }
    out.textContent = "Analyzing visual with Gemini 3.8 Flash...";
    const form = new FormData();
    form.append("file", file);
    form.append("prompt", $("vision-prompt-input")?.value.trim() || "Explain this diagram simply.");

    try {
      const resp = await window.nfFetch("/brain/explain-image", { method: "POST", body: form });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Image analysis failed");
      const bullets = (data.key_takeaways || []).map((t) => `• ${t}`).join("\n");
      out.textContent = `[${data.model} · ${data.source}]\n\n${data.plain_explanation}\n\n${bullets}\n\nFlashcard Q: ${data.flashcard_front}\nFlashcard A: ${data.flashcard_back}`;
    } catch (err) {
      out.textContent = err.message;
    }
  }

  let hubTopicsCache = [];

  function renderLearningHub() {
    const grid = $("hub-grid");
    if (!grid) return;
    const topicVal = $("hub-topic-filter")?.value || "";
    const levelVal = $("hub-level-filter")?.value || "";
    const q = ($("hub-search-input")?.value || "").trim().toLowerCase();

    grid.innerHTML = "";
    const filteredTopics = hubTopicsCache.filter((t) => !topicVal || t.id === topicVal);
    let shownCount = 0;

    filteredTopics.forEach((topic) => {
      const links = (topic.resources || []).filter((r) => {
        const matchLevel = !levelVal || r.level.toLowerCase().includes(levelVal);
        const hay = `${topic.name} ${topic.category} ${r.title} ${r.provider} ${r.summary}`.toLowerCase();
        return matchLevel && (!q || hay.includes(q));
      });
      if (!links.length) return;
      shownCount += 1;

      const card = document.createElement("div");
      card.className = "hub-card";

      const head = document.createElement("div");
      head.className = "card-header";
      const h3 = document.createElement("h3");
      h3.textContent = topic.name;
      const badge = document.createElement("span");
      badge.className = "pill pill-gold";
      badge.textContent = topic.category;
      head.append(h3, badge);

      const list = document.createElement("div");
      list.className = "hub-links";
      links.forEach((r) => {
        const a = document.createElement("a");
        a.className = "hub-link";
        a.href = r.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";

        const top = document.createElement("div");
        top.className = "hub-link-top";
        const title = document.createElement("span");
        title.className = "hub-link-title";
        title.textContent = r.title;
        const tag = document.createElement("span");
        tag.className = "term-tag";
        tag.textContent = `${r.provider} · ${r.level}`;
        top.append(title, tag);

        const desc = document.createElement("p");
        desc.className = "hub-link-desc";
        desc.textContent = r.summary;

        a.append(top, desc);
        list.appendChild(a);
      });

      card.append(head, list);
      grid.appendChild(card);
    });

    if (!shownCount) {
      grid.innerHTML = '<div class="empty-state"><h3>No matching resources</h3><p class="muted">Try clearing your search or level filter.</p></div>';
    }
  }

  async function loadLearningHub() {
    if (!$("hub-grid")) return;
    try {
      const resp = await window.nfFetch("/resources");
      const data = await resp.json();
      hubTopicsCache = data.topics || [];
      const sel = $("hub-topic-filter");
      if (sel && sel.options.length <= 1) {
        hubTopicsCache.forEach((t) => {
          const opt = document.createElement("option");
          opt.value = t.id;
          opt.textContent = t.name;
          sel.appendChild(opt);
        });
      }
      renderLearningHub();
    } catch (err) {
      $("hub-grid").textContent = "Could not load Learning Hub resources.";
    }
  }

  /* Interactive Animated Visual Studio: Playable Stage, Node Spotlight, Pan/Zoom & Mermaid Flow */
  let diagramZoom = 1;
  let studioSteps = [];
  let activeStepIdx = -1;
  let playTimer = null;
  let studioMode = "animated";

  function applyDiagramZoom(nextZoom) {
    diagramZoom = Math.max(0.5, Math.min(2.5, Number(nextZoom.toFixed(2))));
    const animBox = $("animated-stage-box");
    const merBox = $("drawer-diagram-box");
    const label = $("drawer-zoom-label");
    if (animBox) animBox.style.transform = `scale(${diagramZoom})`;
    if (merBox) merBox.style.transform = `scale(${diagramZoom})`;
    if (label) label.textContent = `${Math.round(diagramZoom * 100)}%`;
  }

  function setStudioMode(mode) {
    studioMode = mode;
    const isAnim = mode === "animated";
    $("animated-stage-box")?.classList.toggle("hidden", !isAnim);
    $("drawer-diagram-box")?.classList.toggle("hidden", isAnim);
    if ($("studio-mode-animated")) $("studio-mode-animated").className = isAnim ? "btn btn-gold" : "btn btn-ghost";
    if ($("studio-mode-mermaid")) $("studio-mode-mermaid").className = !isAnim ? "btn btn-gold" : "btn btn-ghost";
  }

  function stopStudioPlayback() {
    if (playTimer) {
      clearInterval(playTimer);
      playTimer = null;
    }
    if ($("studio-play-btn")) $("studio-play-btn").textContent = "▶ Play Animation";
  }

  function highlightStudioStep(idx, speak = false) {
    if (!studioSteps.length) return;
    activeStepIdx = Math.max(0, Math.min(studioSteps.length - 1, idx));

    const nodes = document.querySelectorAll("#animated-stage-box .stage-node");
    const connectors = document.querySelectorAll("#animated-stage-box .stage-connector");
    const sideCards = document.querySelectorAll("#drawer-steps .step-card");

    nodes.forEach((node, i) => {
      node.classList.toggle("active", i === activeStepIdx);
      node.classList.toggle("completed", i < activeStepIdx);
      const statusEl = node.querySelector(".node-status-tag");
      if (statusEl) {
        statusEl.textContent = i === activeStepIdx ? "Active" : i < activeStepIdx ? "Done" : "Queued";
      }
      if (i === activeStepIdx) node.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });

    connectors.forEach((c, i) => c.classList.toggle("active", i < activeStepIdx));
    sideCards.forEach((c, i) => c.classList.toggle("active", i === activeStepIdx));

    const step = studioSteps[activeStepIdx];
    const pct = Math.round(((activeStepIdx + 1) / studioSteps.length) * 100);
    if ($("studio-progress-fill")) $("studio-progress-fill").style.width = `${pct}%`;
    if ($("studio-step-counter")) $("studio-step-counter").textContent = `Step ${activeStepIdx + 1} / ${studioSteps.length}`;
    if ($("studio-spotlight-text")) {
      const box = $("studio-spotlight-text");
      box.textContent = "";
      const titleEl = document.createElement("strong");
      titleEl.textContent = `${step.title}: `;
      box.append(titleEl, document.createTextNode(step.note));
    }

    if (speak && $("read-aloud-toggle")?.checked && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(new SpeechSynthesisUtterance(`${step.title}. ${step.note}`));
    }
  }

  function toggleStudioPlay() {
    if (!studioSteps.length) return;
    if (playTimer) {
      stopStudioPlayback();
      return;
    }
    if (activeStepIdx < 0 || activeStepIdx >= studioSteps.length - 1) {
      highlightStudioStep(0, true);
    }
    $("studio-play-btn").textContent = "⏸ Pause";
    const ms = Number($("studio-speed-select")?.value || 2200);
    playTimer = setInterval(() => {
      if (activeStepIdx >= studioSteps.length - 1) {
        stopStudioPlayback();
        return;
      }
      highlightStudioStep(activeStepIdx + 1, true);
    }, ms);
  }

  function renderAnimatedStageFromSideSteps() {
    const cards = Array.from(document.querySelectorAll("#drawer-steps .step-card"));
    const stage = $("animated-stage-box");
    if (!stage || !cards.length) return;

    stopStudioPlayback();
    studioSteps = cards.map((card, i) => ({
      step: i + 1,
      title: card.querySelector("strong")?.textContent || `Step ${i + 1}`,
      note: card.querySelector("span")?.textContent || "",
    }));

    const flow = document.createElement("div");
    flow.className = "stage-flow";

    studioSteps.forEach((s, idx) => {
      const node = document.createElement("div");
      node.className = "stage-node";
      node.style.animationDelay = `${idx * 90}ms`;

      const orb = document.createElement("div");
      orb.className = "node-orb";
      orb.textContent = String(s.step).padStart(2, "0");

      const content = document.createElement("div");
      content.className = "node-content";
      const h4 = document.createElement("h4");
      h4.textContent = s.title;
      const p = document.createElement("p");
      p.textContent = s.note;
      content.append(h4, p);

      const tag = document.createElement("span");
      tag.className = "node-status-tag";
      tag.textContent = "Queued";

      node.append(orb, content, tag);
      node.addEventListener("click", () => {
        stopStudioPlayback();
        highlightStudioStep(idx, true);
      });
      flow.appendChild(node);

      if (idx < studioSteps.length - 1) {
        const conn = document.createElement("div");
        conn.className = "stage-connector";
        flow.appendChild(conn);
      }
    });

    stage.innerHTML = "";
    stage.appendChild(flow);
    cards.forEach((card, idx) => {
      card.addEventListener("click", () => {
        stopStudioPlayback();
        highlightStudioStep(idx, false);
      });
    });

    setStudioMode(studioMode);
    highlightStudioStep(0, false);
  }

  function enableStageDragPan() {
    const stage = $("diagram-stage");
    if (!stage) return;
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let scrollLeft = 0;
    let scrollTop = 0;

    stage.addEventListener("mousedown", (e) => {
      if (e.target.closest(".stage-node")) return;
      dragging = true;
      stage.classList.add("grabbing");
      startX = e.pageX - stage.offsetLeft;
      startY = e.pageY - stage.offsetTop;
      scrollLeft = stage.scrollLeft;
      scrollTop = stage.scrollTop;
    });
    window.addEventListener("mouseup", () => {
      dragging = false;
      stage.classList.remove("grabbing");
    });
    stage.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      e.preventDefault();
      stage.scrollLeft = scrollLeft - (e.pageX - stage.offsetLeft - startX);
      stage.scrollTop = scrollTop - (e.pageY - stage.offsetTop - startY);
    });
  }

  function toggleStudioFullscreen() {
    const drawer = $("visual-drawer");
    const btn = $("drawer-fullscreen-btn");
    if (!drawer || !btn) return;
    const isFull = drawer.classList.toggle("fullscreen");
    btn.textContent = isFull ? "Exit Full Screen" : "Full Screen";
  }

  function downloadDiagramSvg() {
    const svg = $("drawer-diagram-box")?.querySelector("svg");
    if (!svg) return;
    const blob = new Blob([svg.outerHTML], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${($("drawer-topic")?.textContent || "diagram").toLowerCase().replace(/[^a-z0-9]+/g, "_")}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  }

  /* Live Web URL Analyzer + Always-On Gemini AI Tutor Chatbot */
  let chatHistory = [];
  let activeStudyContext = "";

  function setActiveChatContext(label, contextText) {
    activeStudyContext = contextText || "";
    const pill = $("chat-context-pill");
    if (pill) pill.textContent = `Context: ${label}`;
  }

  function appendChatBubble(role, text, citations = []) {
    const box = $("chat-messages");
    if (!box) return;
    const div = document.createElement("div");
    div.className = `chat-msg ${role === "user" ? "user" : "bot"}`;
    const body = document.createElement("div");
    body.textContent = text;
    div.appendChild(body);
    if (role !== "user" && Array.isArray(citations) && citations.length) {
      const row = document.createElement("div");
      row.className = "citation-row";
      citations.forEach((c, i) => {
        const chip = document.createElement("span");
        chip.className = "citation-chip";
        chip.title = c.excerpt || "";
        chip.textContent = `[${i + 1}] ${c.title || c.source || "Note"}`;
        row.appendChild(chip);
      });
      div.appendChild(row);
    }
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
  }

  async function sendTutorChatMessage(overrideText = "") {
    const input = $("chat-input");
    const msg = (overrideText || input?.value || "").trim();
    if (!msg) return;
    if (input && !overrideText) input.value = "";

    appendChatBubble("user", msg);
    chatHistory.push({ role: "user", text: msg });

    const typing = document.createElement("div");
    typing.className = "chat-msg bot";
    typing.textContent = "Thinking...";
    $("chat-messages")?.appendChild(typing);

    try {
      const fallbackContext =
        activeStudyContext ||
        $("prob-title")?.textContent ||
        $("brain-topic-input")?.value ||
        $("note-title-input")?.value ||
        "";
      const resp = await window.nfFetch("/chat/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: msg,
          history: chatHistory.slice(-10),
          active_context: fallbackContext,
        }),
      });
      const data = await resp.json();
      typing.remove();
      if (!resp.ok) throw new Error(data.detail || "Chat error");
      appendChatBubble("bot", data.reply, data.citations || []);
      chatHistory.push({ role: "model", text: data.reply });

      if ($("read-aloud-toggle")?.checked && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(new SpeechSynthesisUtterance(data.reply));
      }
    } catch (err) {
      typing.textContent = err.message;
    }
  }

  async function analyzeWebLink() {
    const urlInput = $("note-url-input");
    const box = $("url-analysis-box");
    const statusEl = $("forge-status");
    const rawUrl = urlInput?.value.trim() || "";
    if (!rawUrl) {
      if (statusEl) statusEl.textContent = "Paste a valid https:// link first.";
      return;
    }
    if (statusEl) statusEl.textContent = "Fetching & analyzing webpage in real time...";
    if (box) {
      box.classList.remove("hidden");
      box.textContent = "Reading webpage content and generating simple-English explanation...";
    }

    try {
      const resp = await window.nfFetch("/notes/forge-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: rawUrl }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Could not analyze link.");

      if (box) {
        box.innerHTML = "";
        const h4 = document.createElement("h4");
        h4.textContent = `${data.title} (${data.chunk_count} flashcards forged · ${data.source})`;
        const p = document.createElement("p");
        p.textContent = data.summary;
        const ul = document.createElement("ul");
        (data.key_takeaways || []).forEach((item) => {
          const li = document.createElement("li");
          li.textContent = item;
          ul.appendChild(li);
        });
        const ana = document.createElement("p");
        ana.className = "muted";
        ana.textContent = `Analogy: ${data.analogy}`;
        const askBtn = document.createElement("button");
        askBtn.type = "button";
        askBtn.className = "btn btn-gold-outline mt-10";
        askBtn.textContent = "Ask Gemini Chatbot about this link";
        askBtn.addEventListener("click", () => {
          $("gemini-chat-panel")?.classList.remove("hidden");
          $("chat-input")?.focus();
        });
        box.append(h4, p, ul, ana, askBtn);
      }

      setActiveChatContext(`Web Link: ${data.title}`, `${data.title}\n${data.summary}\n${data.context_preview}`);
      if (statusEl) statusEl.textContent = `Analyzed live link & forged ${data.chunk_count} flashcards!`;
      if ($("note-title-input")) $("note-title-input").value = data.title;
    } catch (err) {
      if (box) box.textContent = err.message;
      if (statusEl) statusEl.textContent = err.message;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("live-call-btn")?.addEventListener("click", toggleLiveCall);
    $("vision-analyze-btn")?.addEventListener("click", runVisionUpload);
    $("hub-topic-filter")?.addEventListener("change", renderLearningHub);
    $("hub-level-filter")?.addEventListener("change", renderLearningHub);
    $("hub-search-input")?.addEventListener("input", renderLearningHub);
    $("drawer-zoom-in")?.addEventListener("click", () => applyDiagramZoom(diagramZoom + 0.2));
    $("drawer-zoom-out")?.addEventListener("click", () => applyDiagramZoom(diagramZoom - 0.2));
    $("drawer-zoom-reset")?.addEventListener("click", () => applyDiagramZoom(1));
    $("drawer-fullscreen-btn")?.addEventListener("click", toggleStudioFullscreen);
    $("drawer-svg-btn")?.addEventListener("click", downloadDiagramSvg);
    $("studio-mode-animated")?.addEventListener("click", () => setStudioMode("animated"));
    $("studio-mode-mermaid")?.addEventListener("click", () => setStudioMode("mermaid"));
    $("studio-play-btn")?.addEventListener("click", toggleStudioPlay);
    $("studio-prev-btn")?.addEventListener("click", () => { stopStudioPlayback(); highlightStudioStep(activeStepIdx - 1, true); });
    $("studio-next-btn")?.addEventListener("click", () => { stopStudioPlayback(); highlightStudioStep(activeStepIdx + 1, true); });
    $("close-drawer-btn")?.addEventListener("click", stopStudioPlayback);
    enableStageDragPan();

    const stepsContainer = $("drawer-steps");
    if (stepsContainer) {
      const obs = new MutationObserver(() => renderAnimatedStageFromSideSteps());
      obs.observe(stepsContainer, { childList: true });
    }
    $("forge-url-btn")?.addEventListener("click", analyzeWebLink);
    $("gemini-chat-fab")?.addEventListener("click", () => {
      $("gemini-chat-panel")?.classList.toggle("hidden");
      $("chat-input")?.focus();
    });
    $("chat-close-btn")?.addEventListener("click", () => $("gemini-chat-panel")?.classList.add("hidden"));
    $("chat-clear-btn")?.addEventListener("click", () => {
      chatHistory = [];
      if ($("chat-messages")) $("chat-messages").innerHTML = '<div class="chat-msg bot">Chat cleared. Ask any new doubt!</div>';
    });
    $("chat-send-btn")?.addEventListener("click", () => sendTutorChatMessage());
    $("chat-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        sendTutorChatMessage();
      }
    });
    document.querySelectorAll(".chat-chip").forEach((chip) => {
      chip.addEventListener("click", () => sendTutorChatMessage(chip.dataset.prompt || ""));
    });
    loadLearningHub();
  });
})();
