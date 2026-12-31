/* NoteForge Tutor — Live Mind Stone × Thor Lightning HUD + Dynamic Learned/Asked Concept Chips */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const ASKED_STORAGE_KEY = "noteforge_asked_topics_v1";

  /* ==================== 1. DYNAMIC LEARNED & ASKED CHIPS (TAB 4) ==================== */
  function getAskedTopics() {
    try {
      const raw = localStorage.getItem(ASKED_STORAGE_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr : [];
    } catch (_) {
      return [];
    }
  }

  function recordAskedTopic(topic) {
    const clean = String(topic || "").trim().slice(0, 72);
    if (!clean || clean.length < 2) return;
    const list = getAskedTopics().filter((t) => t.toLowerCase() !== clean.toLowerCase());
    list.unshift(clean);
    try {
      localStorage.setItem(ASKED_STORAGE_KEY, JSON.stringify(list.slice(0, 8)));
    } catch (_) {
      /* ignore */
    }
    refreshDynamicBrainChips();
  }

  async function refreshDynamicBrainChips() {
    const container = $("brain-presets");
    if (!container) return;

    let learnedTitles = [];
    try {
      const resp = await window.nfFetch("/notes/concepts");
      if (resp.ok) {
        const concepts = await resp.json();
        learnedTitles = (concepts || []).map((c) => c.title).filter(Boolean);
      }
    } catch (_) {
      /* ignore */
    }

    const askedTitles = getAskedTopics();
    const seen = new Set();
    const combined = [];

    learnedTitles.slice(0, 6).forEach((title) => {
      const key = title.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        combined.push({ title, source: "Learned" });
      }
    });
    askedTitles.slice(0, 6).forEach((title) => {
      const key = title.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        combined.push({ title, source: "Asked" });
      }
    });

    container.innerHTML = "";
    if (!combined.length) {
      const hint = document.createElement("span");
      hint.className = "muted";
      hint.textContent = "Your learned notes & asked AI topics will appear here automatically as quick chips.";
      container.appendChild(hint);
      return;
    }

    combined.slice(0, 10).forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn dynamic-chip";
      btn.dataset.topic = item.title;
      const tag = document.createElement("span");
      tag.className = "chip-tag";
      tag.textContent = item.source;
      const label = document.createElement("span");
      label.textContent = item.title;
      btn.append(tag, label);
      btn.addEventListener("click", () => {
        if ($("brain-topic-input")) $("brain-topic-input").value = item.title;
        if ($("brain-question-input")) {
          $("brain-question-input").value = `Explain ${item.title} simply with a clear example.`;
        }
        triggerLightningSurge(1.4);
        $("brain-explain-btn")?.click();
      });
      container.appendChild(btn);
    });
  }

  /* ==================== 2. LIVE MIND STONE × THOR LIGHTNING CANVAS ==================== */
  let surgeEnergy = 0;
  let powerMode = "live"; // "live" | "overdrive" | "calm"
  let bolts = [];

  function triggerLightningSurge(boost = 1.0, originX = null, originY = null) {
    surgeEnergy = Math.min(2.6, surgeEnergy + boost);
    const canvas = $("mind-stone-canvas");
    if (!canvas) return;

    const orb = document.querySelector(".stone-orb");
    const rect = orb ? orb.getBoundingClientRect() : { left: 48, top: 38, width: 38, height: 38 };
    const sx = originX ?? rect.left + rect.width / 2;
    const sy = originY ?? rect.top + rect.height / 2;

    const count = powerMode === "overdrive" ? 5 : 3;
    for (let i = 0; i < count; i += 1) {
      const angle = Math.random() * Math.PI * 1.15 - 0.1;
      const dist = 180 + Math.random() * Math.min(canvas.width * 0.55, 620);
      const ex = Math.max(20, Math.min(canvas.width - 20, sx + Math.cos(angle) * dist));
      const ey = Math.max(20, Math.min(canvas.height - 20, sy + Math.sin(angle) * dist));
      bolts.push(createBolt(sx, sy, ex, ey, i % 2 === 0 ? "thor" : "mind"));
    }

    if (orb) {
      orb.classList.add("orb-surge");
      setTimeout(() => orb.classList.remove("orb-surge"), 520);
    }
  }

  function createBolt(x1, y1, x2, y2, flavor) {
    const segments = 14;
    const points = [{ x: x1, y: y1 }];
    for (let i = 1; i < segments; i += 1) {
      const t = i / segments;
      const jitter = (1 - Math.abs(t - 0.5) * 1.6) * 44;
      points.push({
        x: x1 + (x2 - x1) * t + (Math.random() - 0.5) * jitter,
        y: y1 + (y2 - y1) * t + (Math.random() - 0.5) * jitter,
      });
    }
    points.push({ x: x2, y: y2 });
    return { points, flavor, life: 1.0, decay: 0.045 + Math.random() * 0.03 };
  }

  function initMindStoneCanvas() {
    const canvas = $("mind-stone-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const particles = [];
    const mouse = { x: -999, y: -999 };
    const NODE_COUNT = 54;

    function resize() {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    }
    resize();
    window.addEventListener("resize", resize);
    window.addEventListener("mousemove", (e) => {
      mouse.x = e.clientX;
      mouse.y = e.clientY;
    });

    for (let i = 0; i < NODE_COUNT; i += 1) {
      particles.push({
        x: Math.random() * canvas.width,
        y: Math.random() * canvas.height,
        vx: (Math.random() - 0.5) * 0.55,
        vy: (Math.random() - 0.5) * 0.55,
        r: 1.4 + Math.random() * 2.1,
        hue: i % 3 === 0 ? "cyan" : "gold",
      });
    }

    let frame = 0;
    function tick() {
      frame += 1;
      ctx.clearRect(0, 0, canvas.width, canvas.height);

      // Ambient Mind Stone + Thor Storm glow near top-left orb
      const orb = document.querySelector(".stone-orb");
      const rect = orb ? orb.getBoundingClientRect() : { left: 48, top: 38, width: 38, height: 38 };
      const ox = rect.left + rect.width / 2;
      const oy = rect.top + rect.height / 2;

      const baseRadius = (160 + Math.sin(frame * 0.04) * 24) * (1 + surgeEnergy * 0.45);
      const grad = ctx.createRadialGradient(ox, oy, 4, ox, oy, baseRadius);
      grad.addColorStop(0, `rgba(253, 224, 71, ${0.26 + surgeEnergy * 0.14})`);
      grad.addColorStop(0.45, `rgba(56, 189, 248, ${0.09 + surgeEnergy * 0.1})`);
      grad.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(ox, oy, baseRadius, 0, Math.PI * 2);
      ctx.fill();

      // Periodic ambient Thor micro-lightning
      const boltChance = powerMode === "overdrive" ? 0.09 : powerMode === "live" ? 0.025 : 0.004;
      if (Math.random() < boltChance) {
        const angle = Math.random() * Math.PI * 0.9;
        const dist = 120 + Math.random() * 340;
        bolts.push(
          createBolt(
            ox,
            oy,
            ox + Math.cos(angle) * dist,
            oy + Math.sin(angle) * dist,
            Math.random() > 0.45 ? "thor" : "mind"
          )
        );
      }

      // Neural Mind Stone particles + filaments
      const speedMult = powerMode === "overdrive" ? 1.8 : powerMode === "calm" ? 0.45 : 1.0;
      for (let i = 0; i < particles.length; i += 1) {
        const p = particles[i];
        p.x += p.vx * (speedMult + surgeEnergy * 0.8);
        p.y += p.vy * (speedMult + surgeEnergy * 0.8);
        if (p.x < 0 || p.x > canvas.width) p.vx *= -1;
        if (p.y < 0 || p.y > canvas.height) p.vy *= -1;

        const dxm = mouse.x - p.x;
        const dym = mouse.y - p.y;
        const distM = Math.hypot(dxm, dym);
        if (distM < 150 && distM > 1) {
          p.x += (dxm / distM) * 0.45;
          p.y += (dym / distM) * 0.45;
        }

        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fillStyle = p.hue === "cyan" ? "rgba(56, 189, 248, 0.55)" : "rgba(245, 197, 66, 0.62)";
        ctx.fill();

        for (let j = i + 1; j < particles.length; j += 1) {
          const q = particles[j];
          const d = Math.hypot(p.x - q.x, p.y - q.y);
          if (d < 125) {
            ctx.strokeStyle =
              p.hue === "cyan" || q.hue === "cyan"
                ? `rgba(56, 189, 248, ${(1 - d / 125) * 0.18})`
                : `rgba(245, 197, 66, ${(1 - d / 125) * 0.2})`;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(q.x, q.y);
            ctx.stroke();
          }
        }
      }

      // Render active Thor + Mind Stone lightning bolts
      bolts = bolts.filter((b) => b.life > 0);
      bolts.forEach((b) => {
        b.life -= b.decay;
        const isThor = b.flavor === "thor";
        ctx.save();
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.shadowBlur = isThor ? 18 : 14;
        ctx.shadowColor = isThor ? "#38bdf8" : "#f5c542";
        ctx.strokeStyle = isThor
          ? `rgba(125, 211, 252, ${Math.max(0, b.life)})`
          : `rgba(253, 224, 71, ${Math.max(0, b.life)})`;
        ctx.lineWidth = isThor ? 2.1 : 1.7;
        ctx.beginPath();
        b.points.forEach((pt, idx) => {
          if (idx === 0) ctx.moveTo(pt.x, pt.y);
          else ctx.lineTo(pt.x, pt.y);
        });
        ctx.stroke();
        ctx.restore();
      });

      surgeEnergy = Math.max(0, surgeEnergy - 0.025);
      requestAnimationFrame(tick);
    }

    requestAnimationFrame(tick);
  }

  /* ==================== 3. HOOK EVENTS ==================== */
  document.addEventListener("DOMContentLoaded", () => {
    initMindStoneCanvas();
    refreshDynamicBrainChips();

    // Click Mind Stone Orb -> Thor Lightning Power Surge
    const orb = document.querySelector(".stone-orb");
    if (orb) {
      orb.title = "Click to unleash Mind Stone × Thor Power Surge";
      orb.addEventListener("click", () => triggerLightningSurge(2.0));
    }

    // Power Mode Toggle Button in topbar
    const powerBtn = $("power-mode-btn");
    if (powerBtn) {
      powerBtn.addEventListener("click", () => {
        const order = ["live", "overdrive", "calm"];
        powerMode = order[(order.indexOf(powerMode) + 1) % order.length];
        const labels = { live: "⚡ Storm: Live", overdrive: "⚡ Storm: Overdrive", calm: "⚡ Storm: Calm" };
        powerBtn.textContent = labels[powerMode];
        triggerLightningSurge(powerMode === "overdrive" ? 2.2 : 1.0);
      });
    }

    // Track asked topics from Tab 4 Brain & Floating Chatbot
    $("brain-explain-btn")?.addEventListener("click", () => {
      const topic = $("brain-topic-input")?.value || $("brain-question-input")?.value;
      recordAskedTopic(topic);
      triggerLightningSurge(1.2);
    });
    $("chat-send-btn")?.addEventListener("click", () => {
      const msg = $("chat-input")?.value;
      if (msg && msg.trim().length > 2) recordAskedTopic(msg.trim().slice(0, 48));
      triggerLightningSurge(1.0);
    });

    // Refresh learned chips after forging notes or analyzing URLs
    $("forge-notes-btn")?.addEventListener("click", () => {
      triggerLightningSurge(1.5);
      setTimeout(refreshDynamicBrainChips, 900);
    });
    $("forge-url-btn")?.addEventListener("click", () => {
      triggerLightningSurge(1.5);
      setTimeout(refreshDynamicBrainChips, 1800);
    });
    $("clear-notes-btn")?.addEventListener("click", () => {
      localStorage.removeItem(ASKED_STORAGE_KEY);
    });

    // Subtle surge on quiz starts
    $("qa-start-btn")?.addEventListener("click", () => triggerLightningSurge(1.1));
    $("qa-interview-btn")?.addEventListener("click", () => triggerLightningSurge(1.4));
  });
})();
