/* NoteForge Tutor — shared request helper. Asks for the access key only when the server requires one. */

(() => {
  "use strict";

  const KEY = "noteforge_access_key";
  let memoryKey = "";

  function readKey() {
    try {
      return sessionStorage.getItem(KEY) || memoryKey;
    } catch (_) {
      return memoryKey;
    }
  }

  function saveKey(value) {
    memoryKey = value;
    try {
      sessionStorage.setItem(KEY, value);
    } catch (_) {
      /* storage unavailable: keep the key for this page only */
    }
  }

  let pendingPrompt = null;

  function askForKey() {
    // Several requests can fail at once on load; share one prompt between them.
    pendingPrompt ??= new Promise((resolve) => {
      const value = (window.prompt("This NoteForge site is private. Enter the access key:") || "").trim();
      if (value) saveKey(value);
      setTimeout(() => {
        pendingPrompt = null;
      }, 1000);
      resolve(value);
    });
    return pendingPrompt;
  }

  window.nfFetch = async (url, options = {}) => {
    const send = (key) => {
      const headers = new Headers(options.headers || {});
      if (key) headers.set("X-API-Key", key);
      return fetch(url, { ...options, headers });
    };
    const used = readKey();
    const resp = await send(used);
    if (resp.status !== 401) return resp;
    const current = readKey();
    const key = current && current !== used ? current : await askForKey();
    return key ? send(key) : resp;
  };
})();
