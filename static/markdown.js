/* NoteForge Tutor — small, safe Markdown renderer. Builds DOM nodes and never parses model text as HTML. */

(() => {
  "use strict";

  const INLINE =
    /(`+)([\s\S]*?[^`])\1(?!`)|\*\*([^\s*](?:[\s\S]*?[^\s*])?)\*\*|(?<![\w*])\*([^\s*](?:[^*\n]*[^\s*])?)\*(?![\w*])|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/;

  function inline(parent, text) {
    let rest = text;
    while (rest) {
      const m = INLINE.exec(rest);
      if (!m) {
        parent.append(rest);
        return;
      }
      if (m.index) parent.append(rest.slice(0, m.index));
      if (m[2] !== undefined) {
        const el = document.createElement("code");
        el.textContent = m[2].trim();
        parent.append(el);
      } else if (m[5] !== undefined) {
        const el = document.createElement("a");
        el.href = m[6];
        el.target = "_blank";
        el.rel = "noopener noreferrer nofollow";
        inline(el, m[5]);
        parent.append(el);
      } else {
        const el = document.createElement(m[3] !== undefined ? "strong" : "em");
        inline(el, m[3] ?? m[4]);
        parent.append(el);
      }
      rest = rest.slice(m.index + m[0].length);
    }
  }

  const FENCE = /^(\s*)(`{3,}|~{3,})\s*([\w+#.-]*)/;
  const ITEM = /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/;
  const HEADING = /^\s{0,3}(#{1,6})\s+(.+?)\s*#*$/;
  const RULE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;
  const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/;
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

  function codeBlock(lang, code, onCode) {
    const wrap = document.createElement("div");
    wrap.className = "md-code";
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    const el = document.createElement("code");
    el.textContent = code;
    pre.append(el);
    wrap.append(pre);
    onCode?.(wrap, lang.toLowerCase(), code);
    return wrap;
  }

  function list(lines, start, parent, onCode) {
    const base = ITEM.exec(lines[start])[1].length;
    const ordered = /\d/.test(ITEM.exec(lines[start])[2]);
    const el = document.createElement(ordered ? "ol" : "ul");
    if (ordered) el.start = parseInt(ITEM.exec(lines[start])[2], 10);
    let i = start;
    while (i < lines.length) {
      const m = ITEM.exec(lines[i]);
      if (!m || m[1].length < base || m[1].length > base + 1 || /\d/.test(m[2]) !== ordered) break;
      const body = [m[3]];
      const indent = lines[i].length - m[3].length;
      i += 1;
      while (i < lines.length) {
        const next = ITEM.exec(lines[i]);
        if (next && next[1].length <= base + 1) break;
        const leading = lines[i].match(/^\s*/)[0].length;
        const blank = !lines[i].trim();
        if (blank) {
          const after = lines[i + 1];
          if (after === undefined || !after.trim() || after.match(/^\s*/)[0].length <= base) break;
        } else if (!leading && (FENCE.test(lines[i]) || HEADING.test(lines[i]) || !lines[i - 1].trim())) {
          break;
        }
        body.push(lines[i].slice(Math.min(leading, indent)));
        i += 1;
      }
      const li = document.createElement("li");
      blocks(body, li, onCode, true);
      el.append(li);
      while (i < lines.length && !lines[i].trim() && ITEM.test(lines[i + 1] || "")) i += 1;
    }
    parent.append(el);
    return i;
  }

  function blocks(lines, parent, onCode, tight = false) {
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i += 1;
        continue;
      }
      const fence = FENCE.exec(line);
      if (fence) {
        const code = [];
        i += 1;
        const close = new RegExp(`^\\s*${fence[2][0]}{${fence[2].length},}\\s*$`);
        while (i < lines.length && !close.test(lines[i])) {
          code.push(lines[i].startsWith(fence[1]) ? lines[i].slice(fence[1].length) : lines[i]);
          i += 1;
        }
        i += 1;
        parent.append(codeBlock(fence[3], code.join("\n"), onCode));
        continue;
      }
      const heading = HEADING.exec(line);
      if (heading) {
        // The chat title is an h3, so answers start at h4.
        const el = document.createElement(heading[1].length <= 2 ? "h4" : "h5");
        inline(el, heading[2]);
        parent.append(el);
        i += 1;
        continue;
      }
      if (RULE.test(line)) {
        parent.append(document.createElement("hr"));
        i += 1;
        continue;
      }
      if (ITEM.test(line)) {
        i = list(lines, i, parent, onCode);
        continue;
      }
      if (/^\s{0,3}>/.test(line)) {
        const quoted = [];
        while (i < lines.length && /^\s{0,3}>/.test(lines[i])) {
          quoted.push(lines[i].replace(/^\s{0,3}>\s?/, ""));
          i += 1;
        }
        const el = document.createElement("blockquote");
        blocks(quoted, el, onCode);
        parent.append(el);
        continue;
      }
      if (line.includes("|") && TABLE_RULE.test(lines[i + 1] || "")) {
        const table = document.createElement("table");
        const addRow = (values, tag, section) => {
          const tr = document.createElement("tr");
          values.forEach((value) => {
            const cell = document.createElement(tag);
            inline(cell, value);
            tr.append(cell);
          });
          section.append(tr);
        };
        addRow(cells(line), "th", table.createTHead());
        const tbody = table.createTBody();
        i += 2;
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          addRow(cells(lines[i]), "td", tbody);
          i += 1;
        }
        const wrap = document.createElement("div");
        wrap.className = "md-table";
        wrap.append(table);
        parent.append(wrap);
        continue;
      }
      const para = [line.trim()];
      i += 1;
      while (
        i < lines.length &&
        lines[i].trim() &&
        ![FENCE, HEADING, ITEM, RULE, /^\s{0,3}>/].some((re) => re.test(lines[i]))
      ) {
        para.push(lines[i].trim());
        i += 1;
      }
      const target = tight ? document.createElement("span") : document.createElement("p");
      inline(target, para.join("\n"));
      parent.append(target);
    }
  }

  /** Replace the contents of `parent` with rendered Markdown. `onCode(element, language, code)` decorates code blocks. */
  window.nfMarkdown = (parent, text, onCode) => {
    parent.replaceChildren();
    blocks(String(text || "").replace(/\r\n?/g, "\n").split("\n"), parent, onCode);
  };

  /** Plain text for reading aloud: code blocks are skipped and marks removed. */
  window.nfMarkdownToSpeech = (text) => {
    const holder = document.createElement("div");
    window.nfMarkdown(holder, text, (el) => el.replaceChildren(" Code example shown on screen. "));
    holder.querySelectorAll("p,li,h4,h5,td,th").forEach((el) => el.append(" "));
    return holder.textContent.replace(/\[\d+\]/g, "").replace(/\s+/g, " ").trim();
  };
})();
