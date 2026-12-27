/* The signed-in app: six screens on one page, switched by the URL hash. */
(function () {
  "use strict";
  const { $, $$, el, fmt, api } = QR;
  const SCREENS = ["risk", "holdings", "outlook", "mixes", "backtest", "watch"];
  const MIX_NAMES = {
    lowest_risk: "Lowest risk",
    best_return: "Highest return",
    best_ratio: "Best return for the risk",
    yours: "Your holdings",
  };

  const app = {
    screen: null,
    overview: null,
    coins: [],          // [{coin_id, symbol, name}] used by every coin picker
    tokens: {},         // latest request per screen, so a slow answer never overwrites a newer one
    charts: {},         // chart controllers per screen, released before a redraw
    drawn: {},          // screens that have shown data at least once
    entering: Promise.resolve(),
    backtestRan: false,
  };

  // ── Small helpers ─────────────────────────────────────────────────────────
  const content = (name) => $('[data-screen="' + name + '"] [data-content]');
  const stateBox = (name) => $('[data-screen="' + name + '"] [data-state]');
  const money = fmt.money;
  const signed = (v) => money(v, { sign: true });

  function parseNumber(value, label) {
    const cleaned = String(value == null ? "" : value).trim().replace(/,/g, "");
    if (cleaned === "" || !/^[0-9]*\.?[0-9]+(e[+-]?\d+)?$/i.test(cleaned)) throw new Error(label + " must be a number above zero.");
    const n = Number(cleaned);
    if (!isFinite(n) || n <= 0) throw new Error(label + " must be a number above zero.");
    return n;
  }

  function release(name) {
    (app.charts[name] || []).forEach((c) => c.destroy && c.destroy());
    app.charts[name] = [];
  }
  function track(name, chart) { (app.charts[name] = app.charts[name] || []).push(chart); return chart; }

  function setSource(source) {
    const node = $("#source");
    if (!source) return;
    node.textContent = source.label;
    node.dataset.mode = source.mode;
  }

  function skeleton(kind) {
    const rows = kind === "chart"
      ? [el("i", { class: "big" }), el("i", { class: "chart-ph" })]
      : [el("i", { class: "big" }), el("i"), el("i"), el("i", { class: "chart-ph" })];
    return el("div", { class: "skeleton", "aria-hidden": "true" }, rows);
  }

  function showState(name, kind, o) {
    const box = stateBox(name);
    box.textContent = "";
    box.removeAttribute("role");
    if (!kind) return;
    const options = o || {};
    if (kind === "loading") {
      box.append(skeleton(options.kind), el("span", { class: "sr-only", role: "status", text: "Loading" }));
      return;
    }
    const actions = el("div", { class: "actions" });
    (options.actions || []).forEach((a) => actions.append(el("button", { type: "button", class: "btn " + (a.primary ? "btn-primary" : ""), onclick: a.run, text: a.label })));
    box.append(el("div", { class: "state", role: kind === "error" || kind === "offline" ? "alert" : null },
      el("h2", { text: options.title || (kind === "offline" ? "You are offline" : "Something went wrong") }),
      el("p", { text: options.text || "" }),
      options.actions && options.actions.length ? actions : null));
  }

  function emptyHoldings(name) {
    showState(name, "empty", {
      title: "No holdings yet",
      text: "Add the coins you own and this screen will show how far the portfolio has fallen, what a bad day could cost, and how the coins move together.",
      actions: [
        { label: "Add a holding", primary: true, run: () => openPosition() },
        { label: "Load an example portfolio", run: loadExample },
      ],
    });
    content(name).textContent = "";
  }

  async function loadExample() {
    try {
      await api("/api/position/example", { method: "POST", body: {} });
      QR.toast("Example portfolio loaded.");
      await refreshAll(false);
    } catch (err) { QR.toast(err.message, "error"); }
  }

  // Wrapper shared by every screen: loading, stale-answer protection, error and offline states.
  async function run(name, quiet) {
    const token = (app.tokens[name] = (app.tokens[name] || 0) + 1);
    const host = content(name);
    const first = !app.drawn[name];
    if (!quiet || first) showState(name, "loading", { kind: name === "backtest" ? "chart" : "" });
    else host.classList.add("data-stale");
    try {
      const data = await SCREEN[name].load();
      await app.entering;
      if (token !== app.tokens[name]) return;
      showState(name, null);
      host.classList.remove("data-stale");
      release(name);
      host.textContent = "";
      const outcome = SCREEN[name].draw(host, data, { animate: !quiet || first });
      app.drawn[name] = true;
      if (outcome === "empty") emptyHoldings(name);
    } catch (err) {
      if (err.name === "AbortError" || token !== app.tokens[name]) return;
      host.classList.remove("data-stale");
      if (app.drawn[name] && quiet) { QR.toast(err.message, "error"); return; }
      host.textContent = "";
      showState(name, err.offline ? "offline" : "error", {
        text: err.offline ? "Check your connection. The figures on screen will update when it returns." : err.message,
        title: err.offline ? "You are offline" : "This screen could not load",
        actions: [{ label: "Try again", primary: true, run: () => run(name) }],
      });
    }
  }

  // ── Ticker, notices and status ────────────────────────────────────────────
  function drawTicker(items) {
    const box = $("#ticker");
    items.forEach((t) => {
      let node = box.querySelector('[data-coin="' + t.coin_id + '"]');
      if (!node) {
        node = el("span", { class: "tick", role: "listitem", "data-coin": t.coin_id },
          el("b", { text: t.symbol }), el("span", { class: "px" }), el("span", { class: "chg" }));
        box.append(node);
      }
      QR.roll($(".px", node), money(t.price));
      const chg = $(".chg", node);
      chg.textContent = fmt.pct(t.change_24h, 1, true);
      chg.className = "chg " + fmt.tone(t.change_24h);
    });
    $$(".tick", box).forEach((n) => { if (!items.some((t) => t.coin_id === n.dataset.coin)) n.remove(); });
  }

  function drawNotices(o) {
    const box = $("#notices");
    $$("[data-kind='market']", box).forEach((n) => n.remove());
    (o.fired || []).forEach((a) => {
      const text = a.symbol + " is " + a.condition + " your " + money(a.target) + " alert at " + money(a.price) + ".";
      box.append(el("p", { class: "notice warn", "data-kind": "market", text }));
      QR.toast(text);
    });
    (o.movers || []).forEach((m) => {
      box.append(el("p", { class: "notice", "data-kind": "market", text: m.symbol + " moved " + fmt.pct(m.change_24h, 1, true) + " in the last 24 hours." }));
    });
  }

  async function refreshOverview() {
    const data = await api("/api/overview");
    app.overview = data;
    setSource(data.source);
    drawTicker(data.ticker || []);
    drawNotices(data);
    return data;
  }

  async function loadCoins() {
    try {
      const w = await api("/api/watchlist");
      app.coins = w.coins.map((c) => ({ coin_id: c.coin_id, symbol: c.symbol, name: c.name }));
    } catch (_) { /* pickers fall back to holdings */ }
    fillPickers();
  }

  function fillPickers() {
    const list = app.coins.slice();
    ((app.overview && app.overview.positions) || []).forEach((p) => {
      if (!list.some((c) => c.coin_id === p.coin_id)) list.push({ coin_id: p.coin_id, symbol: p.symbol, name: p.name });
    });
    $$("[data-coins]").forEach((select) => {
      const keep = select.value;
      select.textContent = "";
      list.forEach((c) => select.append(el("option", { value: c.coin_id, text: c.symbol + " - " + c.name })));
      if (keep && list.some((c) => c.coin_id === keep)) select.value = keep;
    });
  }

  // ── Risk ──────────────────────────────────────────────────────────────────
  const SCREEN = {};

  SCREEN.risk = {
    load: async () => {
      const [risk] = await Promise.all([api("/api/risk"), refreshOverview().catch(() => null)]);
      return risk;
    },
    draw(host, d, o) {
      setSource(d.source);
      if (d.empty) return "empty";
      const t = d.totals, h = d.headline;
      host.append(
        el("dl", { class: "summary" },
          el("div", {}, el("dt", { text: "Portfolio value" }), el("dd", { text: money(t.value) })),
          el("div", {}, el("dt", { text: "Profit or loss" }),
            el("dd", { class: fmt.tone(t.pnl) }, signed(t.pnl), el("small", { text: fmt.pct(t.pnl_pct, 1, true) }))),
          el("div", {}, el("dt", { text: "Today" }),
            el("dd", { class: fmt.tone(t.day_change) }, signed(t.day_change), el("small", { text: fmt.pct(t.day_change_pct, 1, true) })))));
      if (d.left_out && d.left_out.length) {
        host.append(el("p", { class: "notice warn", text: "Left out for lack of price history: " + d.left_out.join(", ") + "." }));
      }

      // The dominant figure and the waterline chart.
      const figure = el("strong", { class: "fall-figure" });
      const target = fmt.pct(-h.max_drawdown_pct, 1);
      const fall = el("section", { class: "fall", "aria-labelledby": "fall-label" },
        el("p", { class: "eyebrow", id: "fall-label", text: "Deepest fall in the past year" }),
        figure,
        el("p", { class: "cap" },
          "From ", el("strong", { text: money(h.peak_value, { whole: true }) }), " on " + fmt.day(h.peak_date) + " to ",
          el("strong", { text: money(h.trough_value, { whole: true }) }), " on " + fmt.day(h.trough_date) + ", if you had held today's amounts the whole time. Today the portfolio is ",
          el("strong", { text: fmt.pct(h.current_drawdown_pct, 1) }), " below that high."));
      if (QR.reduced() || !o.animate) QR.roll(figure, target);
      else { QR.roll(figure, fmt.pct(0, 1)); requestAnimationFrame(() => setTimeout(() => QR.roll(figure, target, 1), 250)); }
      host.append(fall);

      const chartHost = el("div", { class: "chart chart-tall" });
      fall.append(chartHost);
      const dates = d.series.dates, values = d.series.values;
      const highs = [];
      values.reduce((m, v, i) => (highs[i] = Math.max(m, v)), 0);
      const peakIdx = dates.indexOf(h.peak_date), troughIdx = dates.indexOf(h.trough_date);
      const water = values.map((v, i) => (highs[i] - v) / highs[i] * -100);
      const chart = track("risk", QR.chart.line(chartHost, {
        labels: dates,
        series: [{ name: "Value", values, cls: "s-main" }, { name: "Highest so far", values: highs, cls: "s-high" }],
        fills: [{ upper: highs, lower: values, cls: "fill-water" }],
        markers: [{ index: troughIdx, value: values[troughIdx], cls: "mk-deep", label: "Deepest", r: 5 },
                  { index: peakIdx, value: values[peakIdx], cls: "mk-high", label: "High", r: 5, above: true }].filter((m) => m.index >= 0),
        hlines: [{ id: "stress", value: null, cls: "", label: "", below: true }],
        rows: [{ name: "Value", values }, { name: "Highest so far", values: highs },
               { name: "Below its high", values: water, fmt: (v) => fmt.pct(v, 1), cls: "down" }],
        dots: [0],
        aria: "Portfolio value by day against its highest value so far. Use the arrow keys to move through the dates.",
        animate: o.animate,
        duration: 1500,
      }));
      fall.append(el("div", { class: "chart-key" },
        keyItem("Value of today's holdings", "var(--text)"),
        keyItem("Highest value so far", "var(--accent-text)"),
        keyItem("Distance below the high", "var(--down)", "area")));

      fall.append(el("dl", { class: "facts" },
        fact("Highest value", money(h.peak_value, { whole: true }), fmt.day(h.peak_date)),
        fact("Lowest value", money(h.trough_value, { whole: true }), fmt.day(h.trough_date)),
        fact("Lost at the worst point", money(-h.fall_usd, { whole: true }), "from high to low"),
        fact("Days of history", String(h.days), "daily closing prices")));

      host.append(stressBlock(d, chart));
      host.append(measuresBlock(d));
      host.append(rankingBlock(d));
      host.append(correlationBlock(d));
    },
  };

  const keyItem = (text, color, kind) => {
    const n = el("span", { "data-k": kind || null, text });
    n.style.setProperty("--swatch", color);
    return n;
  };
  const fact = (k, v, sub) => el("div", {}, el("dt", { text: k }), el("dd", {}, v, sub ? el("small", { text: sub }) : null));

  function stressBlock(d, chart) {
    const note = el("p", { class: "stress-note", "aria-live": "polite", text: "Pick a scenario to draw where the portfolio would land." });
    const chips = el("div", { class: "chips" });
    d.stress.forEach((s) => {
      const chip = el("button", { type: "button", class: "chip", "aria-pressed": "false", "data-key": s.key,
        text: s.name.charAt(0).toUpperCase() + s.name.slice(1) + " " + fmt.pct(s.bitcoin_move_pct, 0, true) });
      chip.addEventListener("click", () => {
        const on = chip.getAttribute("aria-pressed") !== "true";
        $$(".chip", chips).forEach((c) => c.setAttribute("aria-pressed", "false"));
        if (on) {
          chip.setAttribute("aria-pressed", "true");
          chart.setHLine("stress", s.value_after, "After " + s.name.toLowerCase() + ": " + money(s.value_after, { whole: true }));
          const verb = s.change_usd < 0 ? "lose" : "gain";
          note.textContent = "If Bitcoin moved " + fmt.pct(s.bitcoin_move_pct, 0, true) + ", this portfolio would " + verb + " about " +
            money(Math.abs(s.change_usd), { whole: true }) + " (" + fmt.pct(Math.abs(s.change_pct), 1) + "), leaving " + money(s.value_after, { whole: true }) +
            ". Each coin is moved in proportion to how closely it has followed Bitcoin.";
        } else {
          chart.setHLine("stress", null, "");
          note.textContent = "Pick a scenario to draw where the portfolio would land.";
        }
      });
      chips.append(chip);
    });
    return el("section", { class: "block stress reveal", "aria-labelledby": "stress-h" },
      el("h2", { id: "stress-h", text: "If the market falls again" }),
      el("fieldset", {}, el("legend", { text: "Choose a scenario" }), chips), note);
  }

  function measuresBlock(d) {
    const m = d.measures;
    const row = (k, v, small) => el("div", { class: "measure" }, el("p", { class: "k", text: k }), el("p", { class: "v" }, v, small ? el("small", { text: small }) : null));
    return el("section", { class: "block reveal", "aria-labelledby": "bad-h" },
      el("h2", { id: "bad-h", text: "What a bad day looks like" }),
      el("p", { text: "Measured from the same " + d.headline.days + " days of prices. These describe the past, not a limit on what can happen." }),
      el("div", { class: "measures" },
        row("One day in 20 has been worse than this.", fmt.pct(-m.var_pct, 1), money(-m.var_usd, { whole: true }) + " today"),
        row("The average of those worst days.", fmt.pct(-m.cvar_pct, 1), money(-m.cvar_usd, { whole: true }) + " today"),
        row("How far the value swings over a year, one standard deviation.", fmt.pct(m.volatility_pct, 1))));
  }

  const TIER = { lower: "Lower", medium: "Medium", high: "High" };
  function rankingBlock(d) {
    const rows = d.ranking;
    const maxVol = Math.max(...rows.map((r) => r.volatility_pct), 1);
    const tbody = el("tbody");
    rows.forEach((r) => {
      const open = el("button", { type: "button", class: "row-btn", "data-coin": r.coin_id, "aria-label": "Open " + r.name }, r.symbol);
      open.addEventListener("click", () => openCoin(r.coin_id));
      const bar = el("span", { class: "bar", "aria-hidden": "true" }, el("i"));
      bar.firstChild.style.width = Math.min(100, (r.volatility_pct / maxVol) * 100) + "%";
      tbody.append(el("tr", {},
        el("td", { class: "lead sym", "data-label": "Coin" }, open, el("span", { class: "sub", text: r.name + (r.held ? "" : ", not held") })),
        el("td", { class: "num", "data-label": "Share of portfolio", text: r.held ? fmt.pct(r.share, 1) : "n/a" }),
        el("td", { class: "num", "data-label": "Yearly swing" }, fmt.pct(r.volatility_pct, 1), bar),
        el("td", { class: "num down", "data-label": "Deepest fall", text: fmt.pct(-r.max_drawdown_pct, 1) }),
        el("td", { class: "num " + fmt.tone(r.return_pct), "data-label": "Past year", text: fmt.pct(r.return_pct, 1, true) }),
        el("td", { "data-label": "Risk level" }, el("span", { class: "tier", "data-tier": r.tier, text: TIER[r.tier] || r.tier }))));
    });
    const head = el("tr", {}, ["Coin", "Share", "Yearly swing", "Deepest fall", "Past year", "Risk level"].map((t, i) => el("th", { scope: "col", class: i > 0 && i < 5 ? "num" : "", text: t })));
    return el("section", { class: "block reveal", "aria-labelledby": "rank-h" },
      el("h2", { id: "rank-h", text: "Which coins carry the risk" }),
      el("p", { text: "Ranked from the riskiest down. Risk level is lower below a 3% typical daily move and high above 5%. Select a coin to see its chart." }),
      el("table", { class: "table" }, el("caption", { class: "sr-only", text: "Coins ranked by risk" }), el("thead", {}, head), tbody));
  }

  function correlationBlock(d) {
    const c = d.correlation;
    const block = el("section", { class: "block reveal", "aria-labelledby": "corr-h" },
      el("h2", { id: "corr-h", text: "How the coins move together" }));
    if (!c || !c.symbols || c.symbols.length < 2) {
      block.append(el("p", { text: "Add a second coin with a month of price history to compare how they move." }));
      return block;
    }
    block.append(el("p", { text: "1.00 means two coins rose and fell together every day. Near 0 means no link. Below 0 means they tended to move opposite ways. Coins that move together do not cushion each other. Based on " + c.days + " days." }));
    const host = el("div", { class: "heat-wrap" });
    block.append(host);
    QR.chart.heatmap(host, c);
    return block;
  }

  // ── Holdings, alerts, trades ──────────────────────────────────────────────
  SCREEN.holdings = {
    load: async () => {
      const [overview, alerts, trades] = await Promise.all([refreshOverview(), api("/api/price-alerts"), api("/api/trades")]);
      return { overview, alerts, trades };
    },
    draw(host, d) {
      fillPickers();
      drawAlerts(d.alerts.alerts);
      drawTrades(d.trades);
      const o = d.overview;
      if (!o.positions.length) return "empty";
      const tbody = el("tbody");
      o.positions.forEach((p) => {
        const open = el("button", { type: "button", class: "row-btn", "aria-label": "Open " + p.name }, p.symbol);
        open.addEventListener("click", () => openCoin(p.coin_id));
        const edit = el("button", { type: "button", class: "btn btn-quiet", "aria-label": "Edit " + p.symbol }, "Edit");
        edit.addEventListener("click", () => openPosition(p));
        const remove = el("button", { type: "button", class: "btn btn-quiet", "aria-label": "Remove " + p.symbol }, "Remove");
        remove.addEventListener("click", () => confirmAction({
          title: "Remove " + p.symbol + "?", text: "This takes " + p.name + " out of your holdings. Your trade log is not changed.", yes: "Remove",
          run: async () => { await api("/api/position/" + encodeURIComponent(p.coin_id), { method: "DELETE" }); QR.toast(p.symbol + " removed."); await refreshAll(true); },
        }));
        tbody.append(el("tr", {},
          el("td", { class: "lead sym", "data-label": "Coin" }, open, el("span", { class: "sub", text: p.name })),
          el("td", { class: "num", "data-label": "Amount", text: fmt.amount(p.amount) }),
          el("td", { class: "num", "data-label": "Average buy", text: money(p.avg_buy) }),
          el("td", { class: "num", "data-label": "Price now" }, money(p.price), el("span", { class: "sub " + fmt.tone(p.change_24h), text: fmt.pct(p.change_24h, 1, true) + " today" })),
          el("td", { class: "num", "data-label": "Value", text: money(p.value) }),
          el("td", { class: "num " + fmt.tone(p.pnl), "data-label": "Profit or loss" }, signed(p.pnl), el("span", { class: "sub", text: fmt.pct(p.pnl_pct, 1, true) })),
          el("td", { class: "num", "data-label": "Share", text: fmt.pct(p.share, 1) }),
          el("td", { class: "act" }, edit, remove)));
      });
      const head = el("tr", {}, ["Coin", "Amount", "Average buy", "Price now", "Value", "Profit or loss", "Share", ""].map((t, i) =>
        el("th", { scope: "col", class: i > 0 && i < 7 ? "num" : "", text: t }) ));
      const t = o.totals;
      host.append(
        el("dl", { class: "summary" },
          el("div", {}, el("dt", { text: "Value" }), el("dd", { text: money(t.value) })),
          el("div", {}, el("dt", { text: "Cost" }), el("dd", { text: money(t.cost) })),
          el("div", {}, el("dt", { text: "Profit or loss" }), el("dd", { class: fmt.tone(t.pnl) }, signed(t.pnl), el("small", { text: fmt.pct(t.pnl_pct, 1, true) })))),
        el("p", { class: "notice warn", hidden: !(t.unpriced && t.unpriced.length), text: "No price found for " + (t.unpriced || []).join(", ") + ". These are left out of the totals." }),
        el("table", { class: "table wide" }, el("caption", { class: "sr-only", text: "Your holdings" }), el("thead", {}, head), tbody),
        el("div", { class: "actions-row" },
          el("button", { type: "button", class: "btn btn-danger", text: "Remove all holdings", onclick: () => confirmAction({
            title: "Remove every holding?", text: "This clears the holdings table. Your trade log and alerts stay.", yes: "Remove all",
            run: async () => { await api("/api/position/clear-all", { method: "POST", body: {} }); QR.toast("Holdings cleared."); await refreshAll(true); },
          }) })));
    },
  };

  function drawAlerts(alerts) {
    const list = $("#alert-list");
    list.dataset.empty = "No alerts yet. Add one below.";
    list.textContent = "";
    alerts.forEach((a) => {
      const del = el("button", { type: "button", class: "btn btn-quiet", "aria-label": "Remove alert for " + a.symbol }, "Remove");
      del.addEventListener("click", async () => {
        try { await api("/api/price-alerts/" + a.id, { method: "DELETE" }); QR.toast("Alert removed."); drawAlerts(alerts.filter((x) => x.id !== a.id)); }
        catch (err) { QR.toast(err.message, "error"); }
      });
      list.append(el("li", {},
        el("span", {}, el("b", { text: a.symbol }), " " + a.condition + " ", el("span", { class: "mono", text: money(a.target) }),
          a.triggered ? el("span", { class: "tier", text: "Reached" }) : null),
        del));
    });
  }

  function drawTrades(data) {
    const box = $("#trade-list");
    box.textContent = "";
    if (!data.trades.length) { box.append(el("p", { class: "fine", text: "No trades recorded yet." })); return; }
    const tbody = el("tbody");
    data.trades.slice().sort((a, b) => String(b.traded_at).localeCompare(String(a.traded_at))).forEach((t) => {
      tbody.append(el("tr", {},
        el("td", { class: "lead sym", "data-label": "Coin", text: t.symbol }),
        el("td", { "data-label": "Date", text: fmt.day(t.traded_at) }),
        el("td", { "data-label": "Side", text: t.side === "buy" ? "Buy" : "Sell" }),
        el("td", { class: "num", "data-label": "Amount", text: fmt.amount(t.amount) }),
        el("td", { class: "num", "data-label": "Price", text: money(t.price) }),
        el("td", { class: "num", "data-label": "Fee", text: t.fee ? money(t.fee) : "none" })));
    });
    const head = el("tr", {}, ["Coin", "Date", "Side", "Amount", "Price", "Fee"].map((t, i) => el("th", { scope: "col", class: i > 2 ? "num" : "", text: t })));
    box.append(el("table", { class: "table" }, el("caption", { class: "sr-only", text: "Recorded trades" }), el("thead", {}, head), tbody));
    const realised = (data.realised || []).filter((r) => r.total_sold > 0);
    if (realised.length) {
      box.append(el("p", { class: "fine" }, "Realised profit or loss on coins you have sold: ",
        realised.map((r, i) => [i ? ", " : "", el("span", { class: fmt.tone(r.realised_pnl) }, r.symbol + " " + signed(r.realised_pnl))])));
    }
  }

  // ── Outlook ───────────────────────────────────────────────────────────────
  SCREEN.outlook = {
    load: async () => {
      const [sim, sig] = await Promise.all([api("/api/simulate"), api("/api/signals"), refreshOverview().catch(() => null)]);
      return { sim, sig };
    },
    draw(host, { sim, sig }, o) {
      setSource(sim.source);
      if (sim.empty) return "empty";
      const b = sim.bands;
      const days = sim.days;
      const labels = Array.from({ length: b.p50.length }, (_, i) => String(i));
      const fan = el("section", { class: "reveal", "aria-labelledby": "fan-h" },
        el("h2", { id: "fan-h", text: "Where the next " + days + " days could end" }),
        el("p", { class: "cap" },
          "We replayed " + sim.sims.toLocaleString("en-US") + " made-up months by drawing days at random from the last " + sim.history_days + " days of real moves. ",
          "The middle line is the typical outcome. The wide band holds 9 in 10 of the runs, the dark band half of them. This is a range of possibilities, not a forecast."));
      const chartHost = el("div", { class: "chart chart-tall" });
      fan.append(chartHost);
      host.append(fan);
      track("outlook", QR.chart.line(chartHost, {
        labels,
        labelAt: (i) => (i === 0 ? "Today" : "Day " + i),
        xTick: (i) => (i === 0 ? "Today" : "+" + i + "d"),
        series: [{ name: "Median", values: b.p50, cls: "s-median" }],
        fills: [{ upper: b.p95, lower: b.p5, cls: "fill-band" }, { upper: b.p75, lower: b.p25, cls: "fill-band-2" }],
        hlines: [{ id: "start", value: sim.start, cls: "", label: "Today " + money(sim.start, { whole: true }) }],
        rows: [{ name: "Median", values: b.p50 }, { name: "Low end (1 in 20)", values: b.p5 }, { name: "High end (1 in 20)", values: b.p95 }],
        defaultIndex: b.p50.length - 1,
        aria: "Range of possible portfolio values over the next " + days + " days. Use the arrow keys to move through the days.",
        animate: o.animate,
      }));
      fan.append(el("dl", { class: "facts" },
        fact("Typical value in " + days + " days", money(sim.end.p50, { whole: true }), "median of the runs"),
        fact("Low end", money(sim.end.p5, { whole: true }), "1 run in 20 ended lower"),
        fact("High end", money(sim.end.p95, { whole: true }), "1 run in 20 ended higher"),
        fact("Ended below today", fmt.pct(sim.chance_below_start_pct, 0), "of the runs")));
      if (sim.left_out && sim.left_out.length) fan.append(el("p", { class: "fine", text: "Left out for lack of price history: " + sim.left_out.join(", ") + "." }));

      host.append(signalsBlock(sig));
    },
  };

  const TREND = { up: "Rising", down: "Falling", flat: "Flat" };
  function signalsBlock(sig) {
    const block = el("section", { class: "block reveal", "aria-labelledby": "sig-h" },
      el("h2", { id: "sig-h", text: "Where each coin stands" }),
      el("p", { text: "Three standard readings of recent prices. They describe what already happened. None of them says what comes next." }));
    if (!sig.rows.length) { block.append(el("p", { class: "fine", text: "No coin has enough history for these readings yet." })); return block; }
    const tbody = el("tbody");
    sig.rows.forEach((r) => {
      const f = r.forecast;
      const forecast = f
        ? el("span", {}, fmt.pct(f.next_return_pct, 2, true), el("span", { class: "sub", text:
            "Typical miss " + fmt.pct(f.mean_error_pct, 2) + ", against " + fmt.pct(f.no_change_error_pct, 2) + " for guessing no change. Right direction " +
            fmt.pct(f.direction_hit_pct, 0) + " of " + f.test_days + " test days." + (f.beats_no_change ? "" : " It does not beat guessing no change.") }))
        : "n/a";
      tbody.append(el("tr", {},
        el("td", { class: "lead sym", "data-label": "Coin", text: r.symbol }),
        el("td", { "data-label": "Trend", text: TREND[r.trend] || r.trend }),
        el("td", { class: "num " + fmt.tone(r.ma_gap_pct), "data-label": "Short average vs long", text: fmt.pct(r.ma_gap_pct, 1, true) }),
        el("td", { class: "num", "data-label": "RSI", text: r.rsi == null ? "n/a" : r.rsi.toFixed(0) }),
        el("td", { class: "num", "data-label": "Position in bands", text: r.pct_b == null ? "n/a" : r.pct_b.toFixed(2) }),
        el("td", { "data-label": "Next-day estimate" }, forecast)));
    });
    const head = el("tr", {}, ["Coin", "Trend", "Short vs long average", "RSI", "Position in bands", "Next-day estimate"].map((t, i) => el("th", { scope: "col", class: i > 1 && i < 5 ? "num" : "", text: t })));
    block.append(
      el("table", { class: "table" }, el("caption", { class: "sr-only", text: "Indicator readings by coin" }), el("thead", {}, head), tbody),
      el("p", { class: "fine", text: "RSI runs from 0 to 100: under 30 is often called oversold, over 70 overbought. Position in bands runs from 0 at the lower Bollinger band to 1 at the upper. The next-day estimate was tested on the last " + sig.test_days + " days it had not seen, and is shown with how wrong it was." }));
    return block;
  }

  // ── Mixes and rules ───────────────────────────────────────────────────────
  SCREEN.mixes = {
    load: async () => {
      const [mixes, rules] = await Promise.all([api("/api/mixes"), api("/api/rules"), refreshOverview().catch(() => null)]);
      return { mixes, rules };
    },
    draw(host, { mixes, rules }, o) {
      setSource(mixes.source);
      if (mixes.empty) return "empty";
      if (mixes.error) {
        showState("mixes", "empty", { title: "Not enough to compare yet", text: mixes.error, actions: [{ label: "Add a holding", primary: true, run: () => openPosition() }] });
        return;
      }
      const section = el("section", { class: "reveal", "aria-labelledby": "mix-h" },
        el("h2", { id: "mix-h", text: "Ways to split the same coins" }),
        el("p", { class: "cap" }, "Each dot is one coin on its own. The curve is the best return available at each level of risk when the same coins are mixed, keeping at least " + mixes.floor_pct + "% of each. Both numbers come from the last " + mixes.days + " days, so they show what the mix would have done, not what it will do."));
      const chartHost = el("div", { class: "chart chart-tall" });
      section.append(chartHost);
      host.append(section);
      const points = mixes.assets.map((a) => ({ x: a.risk_pct, y: a.return_pct, label: a.symbol, cls: "pt", r: 4, title: a.symbol + ": risk " + fmt.pct(a.risk_pct, 1) + ", return " + fmt.pct(a.return_pct, 1, true) }));
      Object.entries(mixes.mixes).forEach(([key, m]) => {
        points.push({ x: m.risk_pct, y: m.return_pct, label: MIX_NAMES[key] || key, cls: key === "yours" ? "pt-yours" : "pt-mix", r: 6, dy: key === "best_return" ? -10 : 22, narrowDy: key === "lowest_risk" ? -10 : null,
          title: (MIX_NAMES[key] || key) + ": risk " + fmt.pct(m.risk_pct, 1) + ", return " + fmt.pct(m.return_pct, 1, true) });
      });
      QR.chart.scatter(chartHost, {
        curve: mixes.frontier.map((p) => ({ x: p.risk_pct, y: p.return_pct })),
        points, xTitle: "Risk: yearly swing", yTitle: "Return over the period",
        aria: "Risk and return of each coin and of the best mixes of them.",
      });
      const redraw = () => QR.chart.scatter(chartHost, {
        curve: mixes.frontier.map((p) => ({ x: p.risk_pct, y: p.return_pct })), points, xTitle: "Risk: yearly swing", yTitle: "Return over the period",
        aria: "Risk and return of each coin and of the best mixes of them." });
      if ("ResizeObserver" in window) {
        let w = chartHost.clientWidth;
        const ro = new ResizeObserver(() => { if (chartHost.clientWidth !== w) { w = chartHost.clientWidth; redraw(); } });
        ro.observe(chartHost);
        track("mixes", { destroy: () => ro.disconnect() });
      }

      const list = el("ul", { class: "mix-list" });
      Object.entries(mixes.mixes).forEach(([key, m]) => {
        list.append(el("li", {},
          el("h3", { text: MIX_NAMES[key] || key }),
          QR.chart.weights(m.weights),
          el("p", { class: "nums" },
            el("span", {}, el("small", { text: "Return" }), fmt.pct(m.return_pct, 1, true)),
            el("span", {}, el("small", { text: "Risk" }), fmt.pct(m.risk_pct, 1)),
            el("span", {}, el("small", { text: "Return per unit of risk" }), m.sharpe.toFixed(2)))));
      });
      host.append(list, el("p", { class: "fine", text: "Return per unit of risk subtracts a " + mixes.risk_free_pct + "% safe rate first. A negative number means the mix lost money over the period." }));
      host.append(rulesBlock(rules));
    },
  };

  function rulesBlock(r) {
    const block = el("section", { class: "block reveal", "aria-labelledby": "rules-h" },
      el("h2", { id: "rules-h", text: "Checked against three rules" }),
      el("p", { text: "No coin above " + r.cap_pct + "% of the portfolio. None below " + r.floor_pct + ". And no coin more than " + r.drift_points + " points from its risk parity share, the share at which every coin adds the same amount of risk." }));
    if (!r.rows.length) { block.append(el("p", { class: "fine", text: "Add holdings to see this check." })); return block; }
    const scale = Math.max(r.cap_pct + 10, ...r.rows.map((x) => Math.max(x.share, x.target))) * 1.05;
    block.append(el("p", { class: "rule-key" }, el("span", { class: "k-share", text: "Share held" }), el("span", { class: "k-target", text: "Risk parity share" }), el("span", { class: "k-cap", text: "Cap" })));
    r.rows.forEach((x) => {
      const share = el("i", { class: "share" });
      share.style.width = (x.share / scale) * 100 + "%";
      const target = el("i", { class: "target" });
      target.style.left = (x.target / scale) * 100 + "%";
      const cap = el("i", { class: "cap-line" });
      cap.style.left = (r.cap_pct / scale) * 100 + "%";
      block.append(el("div", { class: "rule-row", role: "group", "aria-label": x.symbol + ": holds " + fmt.pct(x.share, 1) + ", risk parity share " + fmt.pct(x.target, 1) },
        el("b", { text: x.symbol }), el("div", { class: "track" }, share, target, cap)));
    });
    if (r.findings.length) {
      block.append(el("ul", { class: "findings" }, r.findings.map((f) => el("li", { text: f.text }))));
    } else {
      block.append(el("p", { class: "notice", text: "Every holding is inside all three rules." }));
    }
    return block;
  }

  // ── Backtest ──────────────────────────────────────────────────────────────
  SCREEN.backtest = {
    load: async () => {
      fillPickers();
      return null;
    },
    draw() { /* the form drives this screen */ },
  };

  function backtestQuery() {
    const f = $("#backtest-form");
    const q = new URLSearchParams({ coin: f.elements.coin.value, strategy: f.elements.strategy.value, capital: String(parseNumber(f.elements.capital.value, "Starting amount")) });
    if (f.elements.strategy.value === "ma") {
      q.set("short_w", f.elements.short_w.value);
      q.set("long_w", f.elements.long_w.value);
    }
    return q;
  }

  async function runBacktest() {
    if (app.coinsReady) await app.coinsReady;
    const f = $("#backtest-form");
    const err = $(".form-error", f);
    err.hidden = true;
    const host = content("backtest");
    let q;
    try { q = backtestQuery(); } catch (e) { err.textContent = e.message; err.hidden = false; return; }
    const token = (app.tokens.backtest = (app.tokens.backtest || 0) + 1);
    showState("backtest", "loading", { kind: "chart" });
    const button = $("button[type=submit]", f);
    button.disabled = true;
    try {
      const d = await api("/api/backtest?" + q.toString());
      if (token !== app.tokens.backtest) return;
      showState("backtest", null);
      release("backtest");
      host.textContent = "";
      drawBacktest(host, d);
    } catch (e) {
      if (token !== app.tokens.backtest) return;
      host.textContent = "";
      showState("backtest", null);
      if (e.offline) showState("backtest", "offline", { title: "You are offline", text: "The replay needs the server. Try again when you are back online.", actions: [{ label: "Try again", primary: true, run: runBacktest }] });
      else { err.textContent = e.message; err.hidden = false; }
    } finally { button.disabled = false; }
  }

  function drawBacktest(host, d) {
    setSource(d.source);
    const r = d.result, h = d.hold;
    const cell = (v, small) => el("div", { class: "cell" }, v, small ? el("small", { text: small }) : null);
    const grid = el("div", { class: "compare" },
      el("h3", { text: "The rule" }), el("h3", { text: "Buy once and hold" }),
      cell(money(r.final_value), "ended with, from " + money(d.capital, { whole: true })), cell(money(h.final_value), "ended with"),
      cell(el("span", { class: fmt.tone(r.total_return) }, fmt.pct(r.total_return, 1, true)), "return"), cell(el("span", { class: fmt.tone(h.total_return) }, fmt.pct(h.total_return, 1, true)), "return"),
      cell(fmt.pct(-r.max_drawdown, 1), "deepest fall"), cell(fmt.pct(-h.max_drawdown, 1), "deepest fall"),
      cell(String(r.total_trades), r.total_trades ? fmt.pct(r.win_rate, 0) + " of trades made money" : "no trades"), cell("1", "purchase, never sold"));
    const chartHost = el("div", { class: "chart chart-tall" });
    const lead = r.final_value >= h.final_value;
    host.append(
      el("p", { class: "cap" }, el("strong", { text: d.symbol }), " over the last " + (d.dates.length - 1) + " days: the rule ended " +
        (lead ? "ahead of" : "behind") + " buying and holding by " + money(Math.abs(r.final_value - h.final_value), { whole: true }) + ". One run on one coin says little about the next one."),
      chartHost,
      el("div", { class: "chart-key" }, keyItem("The rule", "var(--lime)"), keyItem("Buy and hold", "var(--muted)", "dash"),
        keyItem("Bought", "var(--lime)"), keyItem("Sold", "var(--down)")),
      grid);
    const markers = [];
    d.trades.forEach((t) => {
      markers.push({ index: t.buy_index, value: d.equity[t.buy_index], cls: "mk-buy", r: 4 });
      if (t.sell_index != null) markers.push({ index: t.sell_index, value: d.equity[t.sell_index], cls: "mk-sell", r: 4 });
    });
    track("backtest", QR.chart.line(chartHost, {
      labels: d.dates,
      series: [{ name: "The rule", values: d.equity, cls: "s-rule" }, { name: "Buy and hold", values: d.hold_equity, cls: "s-hold" }],
      markers,
      dots: [0, 1],
      aria: "Value of the rule and of buying and holding, by day. Use the arrow keys to move through the dates.",
    }));
    if (d.open_since) host.append(el("p", { class: "fine", text: "A position opened on " + fmt.day(d.open_since) + " is still held at the end of the period." }));
    if (d.trades.length) {
      const tbody = el("tbody");
      d.trades.forEach((t) => tbody.append(el("tr", {},
        el("td", { class: "lead", "data-label": "Bought", text: fmt.day(t.bought) + " at " + money(t.buy_price) }),
        el("td", { "data-label": "Sold", text: fmt.day(t.sold) + " at " + money(t.sell_price) }),
        el("td", { class: "num " + fmt.tone(t.profit), "data-label": "Result", text: signed(t.profit) }))));
      host.append(el("section", { class: "block", "aria-labelledby": "bt-h" }, el("h2", { id: "bt-h", text: "Each trade" }),
        el("table", { class: "table" }, el("caption", { class: "sr-only", text: "Trades the rule made" }),
          el("thead", {}, el("tr", {}, el("th", { scope: "col", text: "Bought" }), el("th", { scope: "col", text: "Sold" }), el("th", { scope: "col", class: "num", text: "Result" }))), tbody)));
    }
  }

  // ── Watch ─────────────────────────────────────────────────────────────────
  SCREEN.watch = {
    load: async () => {
      const [w] = await Promise.all([api("/api/watchlist"), refreshOverview().catch(() => null)]);
      return w;
    },
    draw(host, w) {
      setSource(w.source);
      app.coins = w.coins.map((c) => ({ coin_id: c.coin_id, symbol: c.symbol, name: c.name }));
      fillPickers();
      app.watchLimit = w.limit;
      app.watchCount = w.coins.length;
      if (!w.coins.length) {
        host.append(el("div", { class: "state" }, el("h2", { text: "Nothing on the list" }), el("p", { text: "Search for a coin above to start following it." })));
        return;
      }
      const tbody = el("tbody");
      w.coins.forEach((c) => {
        const open = el("button", { type: "button", class: "row-btn", "aria-label": "Open " + c.name }, c.symbol);
        open.addEventListener("click", () => openCoin(c.coin_id));
        const remove = el("button", { type: "button", class: "btn btn-quiet", "aria-label": "Stop watching " + c.symbol }, "Remove");
        remove.addEventListener("click", async () => {
          try { await api("/api/watchlist/" + encodeURIComponent(c.coin_id), { method: "DELETE" }); QR.toast(c.symbol + " removed from the list."); await run("watch", true); }
          catch (err) { QR.toast(err.message, "error"); }
        });
        tbody.append(el("tr", {},
          el("td", { class: "lead sym", "data-label": "Coin" }, open, el("span", { class: "sub", text: c.name })),
          el("td", { class: "num", "data-label": "Price", text: c.price == null ? "n/a" : money(c.price) }),
          el("td", { class: "num " + fmt.tone(c.change_24h), "data-label": "Last 24 hours", text: fmt.pct(c.change_24h, 1, true) }),
          el("td", { "data-label": "Your note", text: c.note || "none" }),
          el("td", { class: "act" }, remove)));
      });
      const head = el("tr", {}, ["Coin", "Price", "Last 24 hours", "Your note", ""].map((t, i) => el("th", { scope: "col", class: i === 1 || i === 2 ? "num" : "", text: t })));
      host.append(el("table", { class: "table" }, el("caption", { class: "sr-only", text: "Coins you follow" }), el("thead", {}, head), tbody),
        el("p", { class: "fine", text: w.coins.length + " of " + w.limit + " places used." }));
    },
  };

  let searchTimer = 0, searchToken = 0;
  async function search(query) {
    const out = $("#search-results");
    const token = ++searchToken;
    out.textContent = "";
    if (query.length < 2) return;
    try {
      const data = await api("/api/watchlist/search?q=" + encodeURIComponent(query));
      if (token !== searchToken) return;
      if (!data.results.length) { out.append(el("li", { text: "No coin matched \"" + query + "\"." })); return; }
      data.results.forEach((c) => {
        const add = el("button", { type: "button", class: "btn", "aria-label": "Add " + c.name }, "Add");
        add.addEventListener("click", async () => {
          add.disabled = true;
          try {
            await api("/api/watchlist", { method: "POST", body: { coin_id: c.id } });
            QR.toast(c.name + " added.");
            $("#search-input").value = ""; out.textContent = "";
            await loadCoins();
            await run("watch", true);
          } catch (err) { QR.toast(err.message, "error"); add.disabled = false; }
        });
        out.append(el("li", {}, el("span", {}, el("b", { text: c.symbol }), " " + c.name), add));
      });
    } catch (err) {
      if (token !== searchToken) return;
      out.append(el("li", { text: err.message }));
    }
  }

  // ── Dialogs ───────────────────────────────────────────────────────────────
  let confirmRun = null;
  function confirmAction(o) {
    $("#confirm-title").textContent = o.title;
    $("#confirm-text").textContent = o.text;
    $("#confirm-yes").textContent = o.yes;
    confirmRun = o.run;
    QR.openDialog($("#confirm-dialog"));
  }

  function openPosition(p) {
    const form = $("#position-form");
    $(".form-error", form).hidden = true;
    $("#position-title").textContent = p ? "Edit " + p.symbol : "Add holding";
    form.elements.coin_id.disabled = false;
    if (p) {
      if (!$('option[value="' + p.coin_id + '"]', form.elements.coin_id)) form.elements.coin_id.append(el("option", { value: p.coin_id, text: p.symbol + " - " + p.name }));
      form.elements.coin_id.value = p.coin_id;
      form.elements.coin_id.disabled = true;
      form.elements.amount.value = String(p.amount);
      form.elements.avg_buy.value = String(p.avg_buy);
    } else {
      form.reset();
    }
    QR.openDialog($("#position-dialog"));
    form.elements[p ? "amount" : "coin_id"].focus();
  }

  async function openCoin(id) {
    const dialog = $("#coin-dialog");
    const body = $("#coin-body");
    const noteForm = $("#note-form");
    body.textContent = "";
    body.append(skeleton("chart"));
    $("#coin-title").textContent = "Loading";
    noteForm.hidden = true;
    QR.openDialog(dialog);
    try {
      const d = await api("/api/coin/" + encodeURIComponent(id));
      body.textContent = "";
      $("#coin-title").textContent = d.name + " (" + d.symbol + ")";
      const s = d.stats || {};
      const chartHost = el("div", { class: "chart" });
      body.append(
        el("p", { class: "dialog-price" }, el("span", { class: "mono", text: money(d.price) }), " ", el("span", { class: fmt.tone(d.change_24h), text: fmt.pct(d.change_24h, 1, true) + " in 24 hours" })),
        chartHost,
        el("div", { class: "chart-key" }, keyItem("Price", "var(--text)"), keyItem("Short average", "var(--lime)"), keyItem("Long average", "var(--cool)"), keyItem("Bollinger band", "var(--cool)", "area")),
        el("dl", { class: "coin-stats" },
          s.volatility_pct != null ? fact("Yearly swing", fmt.pct(s.volatility_pct, 1)) : null,
          s.max_drawdown_pct != null ? fact("Deepest fall", fmt.pct(-s.max_drawdown_pct, 1)) : null,
          s.return_pct != null ? fact("Past year", fmt.pct(s.return_pct, 1, true)) : null,
          s.var_pct != null ? fact("A bad day", fmt.pct(-s.var_pct, 1), "1 day in 20 is worse") : null,
          s.beta != null ? fact("Beta to Bitcoin", s.beta.toFixed(2)) : null,
          s.tier ? fact("Risk level", TIER[s.tier] || s.tier) : null));
      requestAnimationFrame(() => {
        const ctl = QR.chart.line(chartHost, {
          labels: d.dates,
          series: [{ name: "Price", values: d.prices, cls: "s-main" }, { name: "Short average", values: d.average_short, cls: "s-short" }, { name: "Long average", values: d.average_long, cls: "s-long" }],
          fills: [{ upper: d.band_upper, lower: d.band_lower, cls: "fill-bb" }],
          rows: [{ name: "Price", values: d.prices }, { name: "Short average", values: d.average_short }, { name: "Long average", values: d.average_long }],
          y: { format: (v) => money(v, { whole: v >= 100 }) },
          aria: d.name + " price by day with moving averages. Use the arrow keys to move through the dates.",
          animate: true,
        });
        dialog._chart = ctl;
      });
      noteForm.hidden = false;
      noteForm.dataset.coin = id;
      $("#note-input").value = d.note || "";
      $(".form-error", noteForm).hidden = true;
    } catch (err) {
      body.textContent = "";
      $("#coin-title").textContent = "Coin";
      body.append(el("div", { class: "state", role: "alert" }, el("h2", { text: "Could not load this coin" }), el("p", { text: err.message })));
    }
  }

  // ── Forms ─────────────────────────────────────────────────────────────────
  async function submitForm(form, work) {
    const err = $(".form-error", form);
    const button = $("button[type=submit]", form);
    err.hidden = true;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    try { await work(); return true; }
    catch (e) {
      err.textContent = e.message; err.hidden = false;
      const bad = e.field && form.elements[e.field];
      if (bad) bad.focus();
      return false;
    } finally { button.disabled = false; button.removeAttribute("aria-busy"); }
  }

  function wireForms() {
    $("#position-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.currentTarget;
      submitForm(f, async () => {
        const body = { coin_id: f.elements.coin_id.value, amount: parseNumber(f.elements.amount.value, "Amount"), avg_buy: parseNumber(f.elements.avg_buy.value, "Average buy price") };
        if (!body.coin_id) throw new Error("Choose a coin.");
        await api("/api/position", { method: "POST", body });
        QR.closeDialog($("#position-dialog"));
        QR.toast("Holding saved.");
        await refreshAll(true);
      });
    });

    $("#confirm-yes").addEventListener("click", async () => {
      const run = confirmRun;
      QR.closeDialog($("#confirm-dialog"));
      if (!run) return;
      try { await run(); } catch (err) { QR.toast(err.message, "error"); }
    });

    $("#alert-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.currentTarget;
      submitForm(f, async () => {
        await api("/api/price-alerts", { method: "POST", body: { coin_id: f.elements.coin_id.value, condition: f.elements.condition.value, target: parseNumber(f.elements.target.value, "Price") } });
        f.elements.target.value = "";
        QR.toast("Alert added.");
        await run("holdings", true);
      });
    });

    $("#trade-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.currentTarget;
      submitForm(f, async () => {
        const body = { coin_id: f.elements.coin_id.value, side: f.elements.side.value, amount: parseNumber(f.elements.amount.value, "Amount"), price: parseNumber(f.elements.price.value, "Price") };
        if (f.elements.fee.value.trim() !== "") body.fee = Number(f.elements.fee.value.replace(/,/g, ""));
        if (body.fee != null && (!isFinite(body.fee) || body.fee < 0)) throw new Error("Fee must be zero or more.");
        if (f.elements.date.value) body.date = f.elements.date.value;
        if (f.elements.note.value.trim()) body.note = f.elements.note.value.trim();
        await api("/api/trades", { method: "POST", body });
        ["amount", "price", "fee", "note"].forEach((n) => (f.elements[n].value = ""));
        QR.toast("Trade saved.");
        await run("holdings", true);
      });
    });

    $("#note-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.currentTarget;
      submitForm(f, async () => {
        await api("/api/notes/" + encodeURIComponent(f.dataset.coin), { method: "POST", body: { note: $("#note-input").value } });
        QR.toast("Note saved.");
        if (app.screen === "watch") run("watch", true);
      });
    });

    const bt = $("#backtest-form");
    const sync = () => $$("[data-ma]", bt).forEach((l) => (l.hidden = bt.elements.strategy.value !== "ma"));
    bt.elements.strategy.addEventListener("change", sync);
    sync();
    bt.addEventListener("submit", (e) => { e.preventDefault(); runBacktest(); });

    const sf = $("#search-form");
    sf.addEventListener("submit", (e) => { e.preventDefault(); clearTimeout(searchTimer); search($("#search-input").value.trim()); });
    $("#search-input").addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => search(e.target.value.trim()), 350);
    });

    $("#add-position").addEventListener("click", () => openPosition());
    $$("dialog").forEach((d) => {
      QR.wireDialog(d);
      d.addEventListener("close", () => { if (d._chart) { d._chart.destroy(); d._chart = null; } });
    });
  }

  // ── Theme and refresh ─────────────────────────────────────────────────────
  function wireChrome() {
    const toggle = $("#theme-toggle");
    toggle.addEventListener("click", async () => {
      const root = document.documentElement;
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      toggle.textContent = next === "dark" ? "Light" : "Dark";
      toggle.setAttribute("aria-label", "Switch to " + (next === "dark" ? "light" : "dark") + " theme");
      try { await api("/api/theme", { method: "POST", body: { theme: next } }); } catch (_) { /* the choice still applies on this page */ }
    });

    $("#refresh").addEventListener("click", async () => {
      const b = $("#refresh");
      b.disabled = true;
      try { await refreshAll(true); QR.toast("Prices updated."); }
      catch (err) { QR.toast(err.message, "error"); }
      finally { b.disabled = false; }
    });

    const notices = $("#notices");
    const offline = () => {
      if (!$("[data-kind='offline']", notices)) notices.prepend(el("p", { class: "notice warn", "data-kind": "offline", text: "You are offline. The figures below are from the last time they loaded." }));
    };
    window.addEventListener("offline", offline);
    window.addEventListener("online", () => { $$("[data-kind='offline']", notices).forEach((n) => n.remove()); refreshAll(true).catch(() => {}); });
    if (!navigator.onLine) offline();

    setInterval(() => {
      if (document.visibilityState === "visible" && navigator.onLine && !$("dialog[open]")) refreshAll(true).catch(() => {});
    }, 60000);
  }

  async function refreshAll(quiet) {
    await Promise.all([run(app.screen, quiet), loadCoins()]);
  }

  // ── Routing ───────────────────────────────────────────────────────────────
  function route() {
    let name = location.hash.replace(/^#/, "");
    if (!SCREENS.includes(name)) {
      name = "risk";
      history.replaceState(null, "", "#risk");
    }
    if (name === app.screen) return;
    const outgoing = app.screen && $('[data-screen="' + app.screen + '"]');
    const incoming = $('[data-screen="' + name + '"]');
    const direction = app.screen && SCREENS.indexOf(name) < SCREENS.indexOf(app.screen) ? -1 : 1;
    app.screen = name;
    $$("a[data-nav]").forEach((a) => {
      if (a.dataset.nav === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    document.title = incoming.querySelector("h1").textContent + " - QuantRisk";
    app.entering = QR.swap(outgoing, incoming, direction);
    app.entering.then(() => { window.scrollTo(0, 0); if (outgoing) $("#view").focus({ preventScroll: true }); });
    if (name === "backtest") {
      app.entering.then(() => { if (!app.backtestRan) { app.backtestRan = true; runBacktest(); } });
      run(name, false);
    } else run(name, false);
  }

  function boot() {
    wireForms();
    wireChrome();
    app.coinsReady = loadCoins();
    window.addEventListener("hashchange", route);
    route();
  }

  boot();
})();
