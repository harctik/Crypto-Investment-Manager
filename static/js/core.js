/* Shared helpers: requests, number formatting, dialogs, toast, digit roll. */
(function () {
  "use strict";
  const QR = (window.QR = window.QR || {});
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");

  QR.reduced = () => motion.matches;
  QR.$ = (selector, root) => (root || document).querySelector(selector);
  QR.$$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  QR.el = function (tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === false || value == null) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat(Infinity)) {
      if (child == null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  };

  // ── Formatting ────────────────────────────────────────────────────────────
  const usd0 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
  const usd2 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const MINUS = "\u2212";

  function money(value, opts) {
    if (value == null || !isFinite(value)) return "n/a";
    const o = opts || {};
    const abs = Math.abs(value);
    let text;
    if (abs > 0 && abs < 1) text = "$" + abs.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: abs < 0.01 ? 8 : 6 });
    else text = (o.whole || abs >= 100000 ? usd0 : usd2).format(abs);
    if (value < 0) return MINUS + text;
    return o.sign && value > 0 ? "+" + text : text;
  }
  function pct(value, digits, sign) {
    if (value == null || !isFinite(value)) return "n/a";
    const d = digits == null ? 1 : digits;
    const text = Math.abs(value).toFixed(d) + "%";
    if (value < 0 && Number(Math.abs(value).toFixed(d)) !== 0) return MINUS + text;
    return sign && value > 0 ? "+" + text : text;
  }
  function amount(value) {
    if (value == null || !isFinite(value)) return "n/a";
    return value.toLocaleString("en-US", { maximumFractionDigits: Math.abs(value) < 1 ? 8 : 6 });
  }
  const dayFmt = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const monthFmt = new Intl.DateTimeFormat("en-GB", { month: "short", year: "2-digit", timeZone: "UTC" });
  function parseDay(text) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || "");
    return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])) : null;
  }
  QR.fmt = {
    money, pct, amount,
    day: (t) => { const d = parseDay(t); return d ? dayFmt.format(d) : String(t || ""); },
    month: (t) => { const d = parseDay(t); return d ? monthFmt.format(d) : String(t || ""); },
    parseDay,
    tone: (v) => (v > 0 ? "up" : v < 0 ? "down" : ""),
    time: (iso) => {
      const d = new Date(iso);
      return isNaN(d) ? "" : d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) + " UTC";
    },
  };

  // ── Requests ──────────────────────────────────────────────────────────────
  class ApiError extends Error {
    constructor(message, status, offline) { super(message); this.status = status; this.offline = !!offline; }
  }
  QR.ApiError = ApiError;
  QR.csrf = () => (QR.$('meta[name="csrf-token"]') || {}).content || "";

  QR.api = async function (path, options) {
    const o = options || {};
    const headers = { Accept: "application/json", "X-CSRF-Token": QR.csrf() };
    const init = { method: o.method || "GET", headers, credentials: "same-origin", signal: o.signal };
    if (o.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(o.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch (err) {
      if (err && err.name === "AbortError") throw err;
      throw new ApiError(navigator.onLine ? "The server did not answer." : "You are offline.", 0, true);
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* not JSON */ }
    if (res.status === 401 && o.redirectOn401 !== false) {
      window.location.assign("/login");
      throw new ApiError("Your session has ended. Sign in again.", 401);
    }
    if (!res.ok) {
      throw new ApiError((data && data.error) || "Something went wrong (" + res.status + ").", res.status);
    }
    if (data === null) throw new ApiError("The server sent something unreadable.", res.status);
    return data;
  };

  // ── Toast ─────────────────────────────────────────────────────────────────
  let toastTimer = 0;
  QR.toast = function (message, kind) {
    const node = QR.$("#toast");
    if (!node) return;
    node.textContent = message;
    node.dataset.kind = kind || "info";
    node.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove("show"), kind === "error" ? 6000 : 3200);
  };

  // ── Dialogs: native modal (focus trap, inert page, Esc) plus an exit animation
  QR.openDialog = function (dialog) {
    dialog.classList.remove("closing");
    if (!dialog.open) dialog.showModal();
  };
  QR.closeDialog = function (dialog) {
    if (!dialog.open || dialog.classList.contains("closing")) return;
    if (QR.reduced()) { dialog.close(); return; }
    dialog.classList.add("closing");
    const done = () => { dialog.classList.remove("closing"); dialog.close(); };
    dialog.addEventListener("animationend", done, { once: true });
    setTimeout(() => dialog.open && dialog.classList.contains("closing") && done(), 260);
  };
  QR.wireDialog = function (dialog) {
    dialog.addEventListener("cancel", (e) => { e.preventDefault(); QR.closeDialog(dialog); });
    dialog.addEventListener("click", (e) => {
      if (e.target === dialog) QR.closeDialog(dialog);
      if (e.target.closest && e.target.closest("[data-close]")) QR.closeDialog(dialog);
    });
  };

  // ── Digit roll: changed characters slide in, the rest stay put ────────────
  QR.roll = function (node, text, direction) {
    const previous = node.dataset.text;
    if (previous === text) return;
    node.dataset.text = text;
    const chars = Array.from(text);
    const old = previous ? Array.from(previous) : [];
    const animate = !QR.reduced() && node.isConnected;
    node.textContent = "";
    node.append(QR.el("span", { class: "sr-only", text }));
    const visual = QR.el("span", { "aria-hidden": "true" });
    chars.forEach((ch, i) => {
      const before = old[old.length - chars.length + i];
      const cell = QR.el("span", { class: "ch" }, QR.el("span", { text: ch }));
      visual.append(cell);
      if (animate && before !== ch && /\d/.test(ch)) {
        const up = direction == null ? !(before > ch) : direction > 0;
        cell.firstChild.animate(
          [{ transform: "translateY(" + (up ? "100%" : "-100%") + ")", opacity: 0 }, { transform: "none", opacity: 1 }],
          { duration: 420, delay: Math.min(i, 8) * 28, easing: "cubic-bezier(.2,.7,.2,1)", fill: "backwards" });
      }
    });
    node.append(visual);
  };

  // ── Section transition: View Transitions when present, else a short exit/enter
  QR.swap = function (outgoing, incoming, direction) {
    const finish = () => {
      if (outgoing) { outgoing.hidden = true; outgoing.classList.remove("is-out"); }
      if (incoming) incoming.hidden = false;
    };
    if (QR.reduced() || !outgoing) { finish(); return Promise.resolve(); }
    document.documentElement.style.setProperty("--dir", direction);
    if (document.startViewTransition) {
      const root = document.documentElement;
      root.classList.add("vt-screen");
      const t = document.startViewTransition(finish);
      return t.finished.catch(() => {}).then(() => root.classList.remove("vt-screen"));
    }
    return new Promise((resolve) => {
      outgoing.classList.add("is-out");
      let settled = false;
      const done = () => {
        if (settled) return; settled = true;
        finish();
        if (incoming) {
          incoming.classList.add("is-in");
          incoming.addEventListener("animationend", () => incoming.classList.remove("is-in"), { once: true });
        }
        resolve();
      };
      outgoing.addEventListener("animationend", done, { once: true });
      setTimeout(done, 220);
    });
  };
})();
