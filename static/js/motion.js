/* QuantRisk motion: scroll reveals, first render of loaded content and the
   price-line trace. Presentation only; styles are in css/motion.css. */
(() => {
  "use strict";

  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  const canReveal = "IntersectionObserver" in window;
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  /* Restarts a CSS animation by taking the class off and putting it back */
  function replay(el, cls) {
    el.classList.remove(cls);
    void el.offsetWidth;
    el.classList.add(cls);
  }

  /* ── Reveals ───────────────────────────────────────────── */
  function show(el, order) {
    el.style.setProperty("--i", Math.min(order, 8));
    el.classList.remove("m-wait");
    el.classList.add("m-in");
    /* Drop the class afterwards so nothing stays animated or clipped */
    setTimeout(() => el.classList.remove("m-in"), 2000);
  }

  const watcher = canReveal && new IntersectionObserver(entries => {
    entries.filter(e => e.isIntersecting).forEach((e, n) => {
      watcher.unobserve(e.target);
      show(e.target, n);
    });
  });

  /* Elements already on screen play now; the rest wait until scrolled to */
  function reveal(elements) {
    if (!watcher || still.matches) return;
    let n = 0;
    elements.forEach(el => {
      if (el.getBoundingClientRect().top < window.innerHeight) show(el, n++);
      else { el.classList.add("m-wait"); watcher.observe(el); }
    });
  }

  /* Landing page: only what starts below the fold, the top has its own entrance */
  if (watcher && !still.matches) {
    $$(".band h2, .band .aside, .band pre, .rows > div, .landing-body tr, .footer-inner")
      .filter(el => el.getBoundingClientRect().top >= window.innerHeight)
      .forEach(el => { el.classList.add("m-wait"); watcher.observe(el); });
    /* Printing shows everything, scrolled to or not */
    window.addEventListener("beforeprint", () => $$(".m-wait").forEach(el => el.classList.remove("m-wait")));
  }

  /* ── Content loaded by the dashboard ───────────────────── */
  const containers = $$("#predGrid, #riskGrid, #mixesGrid, #newsGrid, #rulesContent, #stressContent, " +
    "#portfolioBody, #alertsList, #activeAlertsList, #triggeredAlertsList, #pnlSummary, #tradeLog, " +
    "#watchlistCoins, #searchResults, #btTradeBody");
  /* One reveal per visit to a view, so the 60 second refresh stays quiet */
  let played = new WeakSet();

  const contentObserver = new MutationObserver(records => {
    records.forEach(({ target }) => {
      if (played.has(target)) return;
      const rows = $$("tbody tr", target);
      const items = (rows.length ? rows : Array.from(target.children))
        .filter(el => !el.matches(".empty-state, .loading-state, .spinner") &&
                      !el.querySelector(".table-empty, .spinner"));
      if (!items.length) return;
      played.add(target);
      reveal(items);
    });
  });
  containers.forEach(el => contentObserver.observe(el, { childList: true }));

  /* ── Changing figures ──────────────────────────────────── */
  function onTextChange(elements, handler) {
    elements.forEach(el => {
      let last = el.textContent;
      new MutationObserver(() => {
        if (el.textContent === last) return;
        last = el.textContent;
        if (!still.matches) handler(el);
      }).observe(el, { childList: true, characterData: true, subtree: true });
    });
  }
  onTextChange($$(".dt-price"), el => replay(el.closest(".dt-coin"), "m-tick"));
  onTextChange($$(".tick-item > span:not(.tick-sym)"), el => replay(el.parentElement, "m-tick"));
  /* The portfolio total counts up in dashboard.js */
  onTextChange($$(".mc-value:not(#mv-total)"), el => replay(el, "m-set"));
  onTextChange($$("#breadcrumb"), el => replay(el, "m-set"));

  /* ── Signature: price lines are plotted left to right ──── */
  const TRACE_MS = 1100;
  const drawn = new Map();   /* canvas id -> series already plotted */

  const trace = {
    id: "trace",
    beforeDatasetsDraw(chart) {
      if (chart.config.type !== "line") return;
      const key = chart.data.datasets.map(d => d.label).join("|");
      if (chart.data.labels.length && drawn.get(chart.canvas.id) !== key) {
        drawn.set(chart.canvas.id, key);
        if (!still.matches) start(chart);
      }
      if (chart.$trace === undefined) return;
      const { left, width } = chart.chartArea;
      chart.ctx.save();
      chart.ctx.beginPath();
      chart.ctx.rect(left - 6, 0, (width + 12) * chart.$trace, chart.height);
      chart.ctx.clip();
      chart.$clipped = true;
    },
    afterDatasetsDraw(chart) {
      if (!chart.$clipped) return;
      chart.$clipped = false;
      chart.ctx.restore();
      drawPen(chart);
    },
  };

  function start(chart) {
    const t0 = performance.now();
    chart.$trace = 0;
    const step = now => {
      if (!chart.ctx || !chart.canvas?.isConnected) return;   /* destroyed */
      const t = Math.min(Math.max((now - t0) / TRACE_MS, 0), 1);
      chart.$trace = t < 1 ? t * t * (3 - 2 * t) : undefined;
      chart.draw();
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  /* A hairline with a dot riding each line at the edge of what is plotted */
  function drawPen(chart) {
    const { ctx, chartArea: { left, right, top, bottom, width } } = chart;
    const x = left - 6 + (width + 12) * chart.$trace;
    if (x < left || x > right) return;
    ctx.save();
    ctx.lineWidth = 1;
    ctx.globalAlpha = .5;
    ctx.strokeStyle = chart.data.datasets[0].borderColor;
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.stroke();
    ctx.globalAlpha = 1;
    chart.data.datasets.forEach((set, i) => {
      const points = chart.getDatasetMeta(i).data;
      const next = points.findIndex(p => p.x >= x);
      if (next < 1) return;
      const a = points[next - 1], b = points[next];
      const y = a.y + (b.y - a.y) * ((x - a.x) / (b.x - a.x || 1));
      ctx.fillStyle = set.borderColor;
      ctx.beginPath();
      ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();
  }

  if (window.Chart) window.Chart.register(trace);

  /* A new visit, or a new run, plays again */
  document.addEventListener("click", e => {
    if (e.target.closest(".sb-link, .sub-tab, .news-filter, #runMixBtn")) played = new WeakSet();
    if (e.target.closest("#runBacktestBtn")) { played = new WeakSet(); drawn.delete("btChart"); }
  }, true);
})();
