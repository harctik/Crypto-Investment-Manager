/* Hand-drawn SVG charts. No libraries: the page policy allows only same-origin
   scripts, and a chart this small does not need one. Styling is in app.css. */
(function () {
  "use strict";
  const QR = (window.QR = window.QR || {});
  const NS = "http://www.w3.org/2000/svg";
  const { fmt } = QR;
  let uid = 0;

  function s(tag, attrs, text) {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) node.setAttribute(k, v);
    if (text != null) node.textContent = text;
    return node;
  }

  function niceTicks(min, max, count) {
    const span = max - min || 1;
    const raw = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
    const out = [];
    for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-6; v += step) out.push(+v.toFixed(10));
    return out;
  }

  const axisMoney = (v) => fmt.money(v, { whole: Math.abs(v) >= 100 });

  function pathOf(values, x, y) {
    let d = "";
    let pen = false;
    values.forEach((v, i) => {
      if (v == null || !isFinite(v)) { pen = false; return; }
      d += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1);
      pen = true;
    });
    return d;
  }

  function bandPath(upper, lower, x, y) {
    const n = upper.length;
    const low = Array.isArray(lower) ? lower : new Array(n).fill(lower);
    let d = "";
    let i = 0;
    while (i < n) {
      if (upper[i] == null || low[i] == null) { i++; continue; }
      let j = i;
      while (j < n && upper[j] != null && low[j] != null) j++;
      let top = "";
      let bottom = "";
      for (let k = i; k < j; k++) {
        top += (k === i ? "M" : "L") + x(k).toFixed(1) + " " + y(upper[k]).toFixed(1);
        bottom = "L" + x(k).toFixed(1) + " " + y(low[k]).toFixed(1) + bottom;
      }
      d += top + bottom + "Z";
      i = j;
    }
    return d;
  }

  // ── Line chart with fills, markers, reference lines and a keyboard readout ─
  function line(host, options) {
    let opts = options;
    let index = null;
    let observer = null;
    const readout = opts.readout === false ? null : QR.el("div", { class: "readout", "aria-hidden": "true" });
    if (readout) host.parentNode.insertBefore(readout, host);
    const slider = QR.el("div", { class: "chart-slider", tabindex: "0", role: "slider", "aria-label": opts.aria || "Chart values by date", "aria-orientation": "horizontal" });
    let svg = null;
    let geometry = null;

    const count = () => opts.labels.length;
    const last = () => count() - 1;

    function rows() {
      return opts.rows || opts.series.map((r) => ({ name: r.name, values: r.values, fmt: opts.y && opts.y.format }));
    }

    function setIndex(i, quiet) {
      index = Math.max(0, Math.min(last(), i));
      if (!geometry) return;
      const { x, y, cursor, dots } = geometry;
      cursor.setAttribute("x1", x(index)); cursor.setAttribute("x2", x(index));
      cursor.style.display = "";
      dots.forEach((d) => {
        const v = d.values[index];
        if (v == null) { d.node.style.display = "none"; return; }
        d.node.style.display = "";
        d.node.setAttribute("cx", x(index)); d.node.setAttribute("cy", y(v));
      });
      const label = opts.labelAt ? opts.labelAt(index) : fmt.day(opts.labels[index]);
      if (readout) {
        readout.textContent = "";
        readout.append(QR.el("span", { class: "d", text: label }));
        rows().forEach((r) => {
          const v = r.values[index];
          if (v == null) return;
          readout.append(QR.el("span", { class: "r" }, QR.el("i", { text: r.name }), QR.el("b", { class: r.cls || "", text: (r.fmt || axisMoney)(v) })));
        });
      }
      const first = rows()[0];
      slider.setAttribute("aria-valuemin", "0");
      slider.setAttribute("aria-valuemax", String(last()));
      slider.setAttribute("aria-valuenow", String(index));
      slider.setAttribute("aria-valuetext", label + (first && first.values[index] != null ? ", " + first.name + " " + (first.fmt || axisMoney)(first.values[index]) : ""));
      if (quiet) return;
    }

    function resting() {
      return opts.defaultIndex != null ? opts.defaultIndex : last();
    }

    function draw(animate) {
      const W = Math.max(host.clientWidth, 120);
      const H = Math.max(host.clientHeight, 120);
      const top = 14;
      const bottom = opts.xAxis === false ? 6 : 26;
      const plotH = H - top - bottom;
      const n = count();

      const all = [];
      opts.series.forEach((r) => r.values.forEach((v) => v != null && all.push(v)));
      (opts.fills || []).forEach((f) => { f.upper.forEach((v) => v != null && all.push(v)); if (Array.isArray(f.lower)) f.lower.forEach((v) => v != null && all.push(v)); });
      (opts.hlines || []).forEach((h) => h.value != null && all.push(h.value));
      (opts.markers || []).forEach((m) => m.value != null && all.push(m.value));
      let lo = Math.min(...all);
      let hi = Math.max(...all);
      const yo = opts.y || {};
      const pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
      lo = yo.min != null ? yo.min : lo - pad;
      hi = yo.max != null ? yo.max : hi + pad;
      const x = (i) => (n === 1 ? W / 2 : (i / (n - 1)) * W);
      const y = (v) => top + (1 - (v - lo) / (hi - lo || 1)) * plotH;

      if (svg) svg.remove();
      svg = s("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img", "aria-label": opts.aria || "Chart" });
      const clipId = "clip" + ++uid;
      const clip = s("clipPath", { id: clipId });
      const clipRect = s("rect", { x: 0, y: -20, width: W, height: H + 40 });
      clip.append(clipRect);
      svg.append(s("defs"));
      svg.firstChild.append(clip);

      const fmtY = yo.format || axisMoney;
      niceTicks(lo, hi, Math.max(2, Math.round(plotH / 70))).forEach((t) => {
        const gy = y(t);
        svg.append(s("line", { class: "grid", x1: 0, x2: W, y1: gy, y2: gy }));
        svg.append(s("text", { class: "halo", x: 2, y: gy - 5 }, fmtY(t)));
        svg.append(s("text", { x: 2, y: gy - 5 }, fmtY(t)));
      });

      if (opts.xAxis !== false) {
        const ticks = opts.xTicks || (function () {
          const k = Math.max(2, Math.min(7, Math.floor(W / 96)));
          return Array.from({ length: k }, (_, j) => Math.round((j * (n - 1)) / (k - 1)));
        })();
        svg.append(s("line", { class: "axis", x1: 0, x2: W, y1: H - bottom, y2: H - bottom }));
        ticks.forEach((i, j) => {
          const anchor = j === 0 ? "start" : j === ticks.length - 1 ? "end" : "middle";
          const text = opts.xTick ? opts.xTick(i) : fmt.month(opts.labels[i]);
          svg.append(s("text", { x: x(i), y: H - 6, "text-anchor": anchor }, text));
        });
      }

      const plot = s("g", { "clip-path": "url(#" + clipId + ")" });
      (opts.fills || []).forEach((f) => plot.append(s("path", { class: f.cls, d: bandPath(f.upper, f.lower, x, y) })));
      opts.series.forEach((r) => plot.append(s("path", { class: "line " + r.cls, d: pathOf(r.values, x, y) })));
      svg.append(plot);

      const hl = s("g", { class: "hlines" });
      (opts.hlines || []).forEach((h) => {
        if (h.value == null) return;
        const g = s("g", { "data-id": h.id || "" });
        g.style.transform = "translateY(" + y(h.value).toFixed(1) + "px)";
        g.style.transition = "transform .55s cubic-bezier(.2,.7,.2,1)";
        g.append(s("line", { class: "hline " + (h.cls || ""), x1: 0, x2: W, y1: 0, y2: 0 }));
        if (h.label) {
          g.append(s("text", { class: "halo", x: W - 2, y: h.below ? 16 : -6, "text-anchor": "end" }, h.label));
          g.append(s("text", { class: "hline-text " + (h.cls || ""), x: W - 2, y: h.below ? 16 : -6, "text-anchor": "end" }, h.label));
        }
        hl.append(g);
      });
      svg.append(hl);

      (opts.markers || []).forEach((m) => {
        if (m.value == null) return;
        const g = s("g");
        g.append(s("circle", { class: m.cls, cx: x(m.index), cy: y(m.value), r: m.r || 5 }));
        if (m.label) {
          const anchor = x(m.index) > W * 0.7 ? "end" : x(m.index) < W * 0.12 ? "start" : "middle";
          const dx = anchor === "end" ? -9 : anchor === "start" ? 9 : 0;
          const dy = m.above ? -11 : 20;
          g.append(s("text", { class: "halo", x: x(m.index) + dx, y: y(m.value) + dy, "text-anchor": anchor }, m.label));
          g.append(s("text", { x: x(m.index) + dx, y: y(m.value) + dy, "text-anchor": anchor }, m.label));
        }
        svg.append(g);
      });

      const cursor = s("line", { class: "cursor", y1: top, y2: H - bottom });
      cursor.style.display = "none";
      svg.append(cursor);
      const dots = (opts.dots || opts.series.slice(0, 1).map((r, i) => i)).map((si) => {
        const r = opts.series[si];
        const node = s("circle", { class: "dot", r: 4, stroke: "currentColor" });
        node.style.display = "none";
        node.style.color = "var(--text)";
        svg.append(node);
        return { node, values: r.values };
      });

      host.prepend(svg);
      if (!slider.parentNode) host.append(slider);
      geometry = { x, y, cursor, dots, lo, hi, W, H };
      setIndex(index == null ? resting() : index, true);

      if (animate && !QR.reduced()) {
        clipRect.setAttribute("width", "0");
        clipRect.animate([{ width: "0px" }, { width: W + "px" }], { duration: opts.duration || 1100, easing: "cubic-bezier(.3,.6,.2,1)", fill: "both" })
          .finished.then(() => clipRect.setAttribute("width", W)).catch(() => {});
      }
    }

    const fromPointer = (e) => {
      const box = slider.getBoundingClientRect();
      const frac = (e.clientX - box.left) / (box.width || 1);
      setIndex(Math.round(frac * last()));
    };
    slider.addEventListener("pointermove", fromPointer);
    slider.addEventListener("pointerdown", fromPointer);
    slider.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") { geometry.cursor.style.display = "none"; setIndex(resting()); geometry.cursor.style.display = "none"; } });
    slider.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 10 : 1;
      const at = index == null ? resting() : index;
      const target = { ArrowLeft: at - step, ArrowDown: at - step, ArrowRight: at + step, ArrowUp: at + step, Home: 0, End: last(), PageDown: at - 30, PageUp: at + 30 }[e.key];
      if (target == null) return;
      e.preventDefault();
      setIndex(target);
    });
    slider.addEventListener("blur", () => { if (geometry) { setIndex(resting()); geometry.cursor.style.display = "none"; } });

    host.textContent = "";
    draw(opts.animate !== false);
    if (geometry) geometry.cursor.style.display = "none";
    if ("ResizeObserver" in window) {
      let frame = 0;
      let width = host.clientWidth;
      observer = new ResizeObserver(() => {
        if (host.clientWidth === width && host.clientHeight === geometry.H) return;
        width = host.clientWidth;
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => { draw(false); });
      });
      observer.observe(host);
    }

    return {
      setHLine(id, value, label) {
        const found = (opts.hlines || []).find((h) => h.id === id);
        if (!found) return;
        found.value = value;
        if (label !== undefined) found.label = label;
        draw(false);
      },
      destroy() { if (observer) observer.disconnect(); host.textContent = ""; if (readout) readout.remove(); },
    };
  }

  // ── Scatter with a curve: the efficient frontier ──────────────────────────
  function scatter(host, o) {
    host.textContent = "";
    const W = Math.max(host.clientWidth, 160);
    const H = Math.max(host.clientHeight, 160);
    const top = 22, bottom = 44;
    const plotH = H - top - bottom;
    const xs = [], ys = [];
    o.curve.forEach((p) => { xs.push(p.x); ys.push(p.y); });
    o.points.forEach((p) => { xs.push(p.x); ys.push(p.y); });
    const span = (a) => (Math.max(...a) - Math.min(...a)) || 1;
    const x0 = Math.min(...xs) - span(xs) * 0.06, x1 = Math.max(...xs) + span(xs) * 0.1;
    const y0 = Math.min(...ys) - span(ys) * 0.1, y1 = Math.max(...ys) + span(ys) * 0.12;
    const X = (v) => 6 + ((v - x0) / (x1 - x0)) * (W - 12);
    const Y = (v) => top + (1 - (v - y0) / (y1 - y0)) * plotH;
    const svg = s("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img", "aria-label": o.aria });
    niceTicks(y0, y1, Math.max(2, Math.round(plotH / 70))).forEach((t) => {
      svg.append(s("line", { class: "grid", x1: 0, x2: W, y1: Y(t), y2: Y(t) }));
      svg.append(s("text", { class: "halo", x: 2, y: Y(t) - 5 }, fmt.pct(t, 0)));
      svg.append(s("text", { x: 2, y: Y(t) - 5 }, fmt.pct(t, 0)));
    });
    svg.append(s("line", { class: "axis", x1: 0, x2: W, y1: H - bottom, y2: H - bottom }));
    niceTicks(x0, x1, Math.max(2, Math.floor(W / 90))).forEach((t) => {
      svg.append(s("text", { x: X(t), y: H - bottom + 16, "text-anchor": "middle" }, fmt.pct(t, 0)));
    });
    svg.append(s("text", { x: W / 2, y: H - 6, "text-anchor": "middle" }, o.xTitle));
    svg.append(s("text", { class: "halo", x: 2, y: 12 }, o.yTitle));
    svg.append(s("text", { x: 2, y: 12 }, o.yTitle));
    const curve = s("path", { class: "frontier", d: pathOf(o.curve.map((p) => p.y), (i) => X(o.curve[i].x), Y) });
    svg.append(curve);
    o.points.forEach((p) => {
      const g = s("g");
      g.append(s("circle", { class: p.cls, cx: X(p.x), cy: Y(p.y), r: p.r || 5 }, null));
      const narrow = W < 520;
      if (narrow && p.cls === "pt") { g.append(s("title", {}, p.title || p.label)); svg.append(g); return; }
      const right = X(p.x) < W * 0.72;
      const dy = (narrow && p.narrowDy) || p.dy || -9;
      g.append(s("text", { class: "halo", x: X(p.x) + (right ? 9 : -9), y: Y(p.y) + dy, "text-anchor": right ? "start" : "end" }, p.label));
      g.append(s("text", { x: X(p.x) + (right ? 9 : -9), y: Y(p.y) + dy, "text-anchor": right ? "start" : "end" }, p.label));
      g.append(s("title", {}, p.title || p.label));
      svg.append(g);
    });
    host.append(svg);
    if (!QR.reduced()) {
      const len = curve.getTotalLength ? curve.getTotalLength() : 0;
      if (len) curve.animate([{ strokeDasharray: len, strokeDashoffset: len }, { strokeDasharray: len, strokeDashoffset: 0 }], { duration: 900, easing: "ease-out" });
    }
  }

  // ── Correlation grid, a real table so it reads aloud ──────────────────────
  function heatmap(host, data) {
    const names = data.symbols;
    const table = QR.el("table", { class: "heat" });
    const head = QR.el("tr", {}, QR.el("td", { class: "sr-only", text: "Coin" }), names.map((n) => QR.el("th", { scope: "col", text: n })));
    table.append(QR.el("thead", {}, head));
    const body = QR.el("tbody");
    data.matrix.forEach((row, r) => {
      const tr = QR.el("tr", {}, QR.el("th", { scope: "row", text: names[r] }));
      row.forEach((c, k) => {
        const td = QR.el("td", { class: r === k ? "self" : "", text: c.toFixed(2), title: names[r] + " and " + names[k] + ": " + c.toFixed(2) });
        if (r !== k) {
          const strength = Math.min(1, Math.abs(c)) * 60;
          td.style.background = "color-mix(in srgb, var(" + (c >= 0 ? "--warn" : "--cool") + ") " + strength.toFixed(0) + "%, transparent)";
        }
        tr.append(td);
      });
      body.append(tr);
    });
    table.append(body);
    host.textContent = "";
    host.append(table, QR.el("div", { class: "heat-key" }, QR.el("span", { text: "Move opposite" }), QR.el("i"), QR.el("span", { text: "Move together" })));
  }

  // ── Stacked weights bar with a legend ─────────────────────────────────────
  const SWATCHES = ["#c2ee2e", "#a9a4ff", "#f0b429", "#35c978", "#ff6a61", "#7fd4ff", "#e58bd0", "#b5b5a8"];
  function weights(list) {
    const bar = QR.el("div", { class: "stackbar", "aria-hidden": "true" });
    const legend = QR.el("div", { class: "legend" });
    list.filter((w) => w.pct > 0.05).forEach((w, i) => {
      const color = SWATCHES[i % SWATCHES.length];
      const seg = QR.el("i");
      seg.style.width = w.pct + "%"; seg.style.background = color;
      bar.append(seg);
      const item = QR.el("span", { text: w.symbol + " " + w.pct.toFixed(1) + "%" });
      item.style.setProperty("--swatch", color);
      legend.append(item);
    });
    return QR.el("div", {}, bar, legend);
  }

  // ── The signature chart: how far below its high the portfolio has been ────
  function waterline(host, data) {
    const n = data.drawdown.length;
    const a = fmt.parseDay(data.from), b = fmt.parseDay(data.to);
    const labels = data.drawdown.map((_, i) => new Date(a.getTime() + ((b - a) * i) / Math.max(1, n - 1)).toISOString().slice(0, 10));
    const fmtPct = (v) => fmt.pct(v, 1);
    return line(host, {
      labels,
      series: [{ name: "Below its high", values: data.drawdown, cls: "s-water", fmt: fmtPct }],
      fills: [{ upper: new Array(n).fill(0), lower: data.drawdown, cls: "fill-water" }],
      hlines: [{ id: "high", value: 0, label: "Highest value so far", cls: "hl-high", below: true }],
      markers: [{ index: data.deepest_index, value: data.drawdown[data.deepest_index], cls: "mk-deep", label: fmt.pct(-data.deepest_pct, 1), r: 5 }],
      y: { format: (v) => fmt.pct(v, 0), max: 0, min: Math.min(...data.drawdown) * 1.1 },
      rows: [{ name: "Below its high", values: data.drawdown, fmt: fmtPct, cls: "down" }],
      aria: "Example portfolio: percent below its highest value, by day",
      duration: 1800,
    });
  }

  QR.chart = { line, scatter, heatmap, weights, waterline, axisMoney, niceTicks };
})();
