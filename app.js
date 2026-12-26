"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const svgNS = "http://www.w3.org/2000/svg";
  const finite = (x) => typeof x === "number" && Number.isFinite(x);
  const pct = (x) =>
    finite(x) ? `${x > 0 ? "+" : ""}${(x * 100).toFixed(2)}%` : "—";
  const num = (x) =>
    finite(x)
      ? x.toLocaleString("en-US", { maximumFractionDigits: x < 1 ? 5 : 2 })
      : "—";
  const tone = (x) =>
    !finite(x) ? "neutral" : x >= 0 ? "positive" : "negative";
  const hkTime = (x) => {
    const d = new Date(x);
    return isNaN(d)
      ? "未取得"
      : new Intl.DateTimeFormat("zh-HK", {
          timeZone: "Asia/Hong_Kong",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        }).format(d) + " HKT";
  };
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const sEl = (tag, attrs = {}) => {
    const n = document.createElementNS(svgNS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };
  const clear = (n) => n.replaceChildren();
  const button = (text, fn, cls = "button") => {
    const n = el("button", text, cls);
    n.type = "button";
    n.addEventListener("click", fn);
    return n;
  };
  const link = (text, url) => {
    const n = el("a", text);
    try {
      const u = new URL(url);
      if (u.protocol === "https:") {
        n.href = u.href;
        n.target = "_blank";
        n.rel = "noopener";
      }
    } catch {}
    return n;
  };
  const loadLocal = (key, fallback) => {
    try {
      return JSON.parse(localStorage.getItem(key)) ?? fallback;
    } catch {
      return fallback;
    }
  };
  const saveLocal = (key, value) => {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {}
  };
  const colors = [
    "#167b66",
    "#3f76d1",
    "#e28c32",
    "#a05bba",
    "#db5568",
    "#4aa0ae",
    "#8b8c3d",
    "#6875ae",
    "#97664a",
    "#329c94",
  ];
  const views = {
    sps: ["XSP 認沽價差", "SPS RESEARCH", "市況訊號、前瞻紀錄與歷史回測"],
    overview: ["市場總覽", "MARKET OVERVIEW", "跨市場一齊睇，先知強弱喺邊。"],
    us: ["美股強弱", "US EQUITIES", "按已成功收集嘅標的排名，唔代表全美股。"],
    hk: ["港股強弱", "HONG KONG", "港元價格獨立記錄，留意各自交易日。"],
    crypto: ["加密貨幣", "CRYPTO MARKETS", "全天候市場，日線按來源 UTC 分界。"],
    fx: ["外匯", "FOREIGN EXCHANGE", "留意報價方向；幣對升幅唔等於美元升幅。"],
    commodities: [
      "大宗商品",
      "COMMODITIES",
      "期貨及 ETF 代理分開標示，未計轉倉成本。",
    ],
    etf: [
      "全球／板塊 ETF",
      "SECTORS / GLOBAL",
      "同一張表睇國家、板塊同主題走勢。",
    ],
    macro: [
      "宏觀與流動性",
      "MACRO / LIQUIDITY",
      "官方觀測日期、單位及修訂限制一齊睇。",
    ],
    compare: [
      "走勢比較",
      "COMPARE / PRICE PATH",
      "相同日期重設 100，方便比較價格路徑。",
    ],
    watchlist: ["我的觀察", "YOUR WATCHLIST", "個人觀察名單存喺呢個瀏覽器。ETF 研究記錄由 GitHub 更新。"],
    coverage: [
      "收集與方法",
      "DATA OPERATIONS",
      "收集範圍、來源缺口同計算規則公開可查。",
    ],
  };
  let data = null,
    context = null,
    rows = [],
    active = "overview",
    page = 0,
    loading = false;
  let xlyTracker = null,
    xlyTrackerState = "loading",
    xlyTrackerRequest = null;
  let watches = new Set(
    loadLocal("wml-watch-v1", []).filter((x) => typeof x === "string"),
  );
  let selected = loadLocal("wml-compare-v1", ["SPY", "QQQ", "SOXX"])
    .filter((x) => typeof x === "string")
    .slice(0, 10);
  const priceCache = new Map(),
    relativeCache = new Map();
  const intradayCache = new Map();
  function market(a) {
    if (a.sector === "商品") return "commodities";
    const key = String(a.market || "").toLowerCase();
    return (
      {
        stocks: "us",
        stock: "us",
        equities: "us",
        hong_kong: "hk",
        commodity: "commodities",
        forex: "fx",
        etfs: "etf",
        sectors: "etf",
      }[key] || key
    );
  }
  function findAsset(symbol) {
    const aliases = {
      "BTC-USD": ["BTCUSDT", "BTC"],
      "ETH-USD": ["ETHUSDT", "ETH"],
      BTC: ["BTC-USD", "BTCUSDT"],
    };
    return (
      rows.find((a) => a.symbol === symbol) ||
      rows.find((a) => (aliases[symbol] || []).includes(a.symbol))
    );
  }
  function series(a) {
    if (!a) return [];
    if (!priceCache.has(a.symbol)) {
      const points = new Map();
      for (const p of a.series || [])
        if (typeof p.date === "string" && finite(p.close) && p.close > 0)
          points.set(p.date, { ...p });
      priceCache.set(
        a.symbol,
        [...points.values()].sort((x, y) => x.date.localeCompare(y.date)),
      );
    }
    return priceCache.get(a.symbol);
  }
  function intradaySeries(a) {
    if (!a) return [];
    if (intradayCache.has(a.symbol)) return intradayCache.get(a.symbol);
    const points = new Map();
    for (const p of a.intraday?.bars || []) {
      const stamp = Date.parse(p.end);
      if (Number.isFinite(stamp) && finite(p.close) && p.close > 0)
        points.set(new Date(stamp).toISOString(), {
          date: new Date(stamp).toISOString(),
          close: p.close,
        });
    }
    return [...points.values()].sort((x, y) => x.date.localeCompare(y.date));
  }
  function benchmark(a, mode = "auto") {
    if (mode === "absolute") return null;
    if (mode === "spy") return findAsset("SPY");
    if (mode === "btc") return findAsset("BTC-USD");
    const m = market(a);
    return m === "crypto"
      ? findAsset("BTC-USD")
      : m === "hk"
        ? findAsset("2800.HK") || findAsset("^HSI")
        : ["us", "etf"].includes(m)
          ? findAsset("SPY")
          : null;
  }
  function paired(a, b, n = 20) {
    if (!b)
      return {
        value: a.returns?.["d" + n] ?? null,
        dates: null,
        base: "絕對升跌",
      };
    const key = a.symbol + ":" + b.symbol + ":" + n;
    if (relativeCache.has(key)) return relativeCache.get(key);
    const bm = new Map(series(b).map((p) => [p.date, p.close]));
    const points = series(a).filter((p) => bm.has(p.date));
    let result = { value: null, dates: null, base: b.symbol };
    if (points.length > n) {
      const end = points.at(-1),
        start = points.at(-1 - n);
      result = {
        value:
          end.close / start.close -
          1 -
          (bm.get(end.date) / bm.get(start.date) - 1),
        dates: [start.date, end.date],
        base: b.symbol,
      };
    }
    relativeCache.set(key, result);
    return result;
  }
  function score(a) {
    return paired(a, benchmark(a, $("benchmark").value)).value;
  }
  function cell(text, cls) {
    const n = el("td", text, cls);
    return n;
  }
  function table(headers, bodyRows, target) {
    const sc = el("div", null, "scroller"),
      t = el("table"),
      h = el("thead"),
      tr = el("tr");
    headers.forEach((x) => tr.append(el("th", x)));
    h.append(tr);
    const body = el("tbody");
    bodyRows.forEach((r) => body.append(r));
    t.append(h, body);
    sc.append(t);
    target.replaceChildren(sc);
    return t;
  }
  function spark(points, width = 84, height = 26, color) {
    const svg = sEl("svg", {
      viewBox: `0 0 ${width} ${height}`,
      class: "sparkline",
      "aria-label": "價格走勢",
    });
    const vals = points.filter(finite);
    if (vals.length < 2) return svg;
    const min = Math.min(...vals),
      range = Math.max(...vals) - min || 1;
    const path = vals
      .map(
        (v, i) =>
          (i ? "L" : "M") +
          ((i * (width - 4)) / (vals.length - 1) + 2).toFixed(2) +
          "," +
          (height - 2 - ((v - min) * (height - 4)) / range).toFixed(2),
      )
      .join(" ");
    svg.append(
      sEl("path", {
        d: path,
        stroke:
          color ||
          (vals.at(-1) >= vals[0] ? "var(--positive)" : "var(--negative)"),
      }),
    );
    return svg;
  }
  const trendPrice = (a) =>
    finite(a.analysis_price) ? a.analysis_price : a.price;
  function ageText(a) {
    return a.price_asof?.slice(0, 10) || series(a).at(-1)?.date || "無報價";
  }
  function stateText(a) {
    const q = typeof a.quality === "object" ? a.quality.status : a.quality;
    const labels = {
      OBSERVED: "已觀測",
      HISTORICAL_CLOSE: "Nasdaq 歷史收市／最後價",
      CLOSE_VOLUME_UNKNOWN: "Nasdaq 歷史收市／最後價，成交量未確認",
      OFFICIAL_CLOSE: "Nasdaq 官方收市價",
      SOURCE_ERROR_PREVIOUS_RETAINED: "來源失敗，保留原值",
      SOURCE_ERROR: "來源失敗",
      AWAITING_FIRST_OBSERVATION: "待首次收集",
    };
    return (
      (labels[q] || (q && !["OK", "FRESH"].includes(q) ? q : "")) +
      (a.fx_quiet_window ? " · 外匯假期或週末，見報價時間" : "") +
      (a.fresh === false && a.price != null ? " · 較舊" : "")
    );
  }
  function toggleWatch(a) {
    if (watches.has(a.symbol)) watches.delete(a.symbol);
    else watches.add(a.symbol);
    saveLocal("wml-watch-v1", [...watches]);
    render();
  }
  function assetCell(a) {
    const td = cell();
    const pin = button(
      watches.has(a.symbol) ? "★" : "☆",
      () => toggleWatch(a),
      "pin",
    );
    pin.setAttribute("aria-label", "觀察 " + a.symbol);
    pin.setAttribute("aria-pressed", watches.has(a.symbol));
    td.append(
      pin,
      button(a.symbol, () => detail(a), "symbol"),
      el("small", a.name || a.symbol),
      el("small", a.sector || a.currency || ""),
      ...(a.identity_status === "UNVERIFIED_SYMBOL_MATCH"
        ? [el("small", "名稱映射待核實")]
        : []),
    );
    return td;
  }
  function trendCell(a) {
    const td = cell(),
      div = el("div", null, "lights");
    for (const k of ["d20", "d50", "d200"]) {
      const v = a.sma?.[k],
        up = finite(v) && finite(trendPrice(a));
      const light = el(
        "span",
        null,
        "light" + (up ? (trendPrice(a) >= v ? " up" : " down") : ""),
      );
      light.title = `${k.slice(1)} 日均線 ${num(v)}`;
      div.append(light);
    }
    td.append(div);
    return td;
  }
  function assetRow(a, rank, full = true) {
    const tr = el("tr");
    tr.append(cell(rank), assetCell(a));
    if (full) {
      const td = cell(num(a.price));
      td.append(el("small", a.currency || ""));
      tr.append(td);
    }
    const value = paired(a, benchmark(a, full ? $("benchmark").value : "auto"));
    const rs = cell(pct(value.value), tone(value.value));
    rs.title =
      value.base + (value.dates ? " · " + value.dates.join(" → ") : "");
    rs.append(
      el("small", value.base + (value.dates ? " · " + value.dates[1] : "")),
    );
    tr.append(rs);
    if (full)
      for (const period of ["h1", "h4"]) {
        const value = a.intraday?.returns?.[period];
        const td = cell(pct(value), tone(value));
        td.title =
          (a.intraday?.windows?.[period]?.join(" → ") ||
            "未納入／完整15分鐘bars不足") +
          " · " +
          (a.intraday?.quality || "未納入核心名單");
        if (a.intraday?.asof)
          td.append(
            el(
              "small",
              hkTime(a.intraday.asof) +
                (a.intraday.fresh === false ? " · 較舊" : ""),
            ),
          );
        tr.append(td);
      }
    for (const k of full
      ? ["d1", "d3", "d5", "d10", "d20", "d60", "d120"]
      : ["d1", "d5", "d20", "d60"])
      tr.append(cell(pct(a.returns?.[k]), tone(a.returns?.[k])));
    if (full) tr.append(trendCell(a));
    const sp = cell();
    sp.append(
      spark(
        series(a)
          .slice(-21)
          .map((p) => p.close),
      ),
    );
    tr.append(sp);
    const dt = cell(a.price_asof ? hkTime(a.price_asof) : "未取得");
    const pending = a.errors?.[0]?.close_check;
    if (pending?.indicative_last > 0 && pending.quote_asof > (a.price_asof || "")) {
      const note = document.createElement("small");
      note.textContent = "最新報價 " + pending.indicative_last + " · " + hkTime(pending.quote_asof) + "（收市價待核）";
      dt.appendChild(note);
    }
    if (["OFFICIAL_CLOSE","HISTORICAL_CLOSE","CLOSE_VOLUME_UNKNOWN"].includes(a.quality))
      dt.title = "報價時點係交易時段收市時間";
    dt.append(
      el(
        "small",
        "分析 " +
          (a.analytics_asof || "未取得") +
          (a.analytics_partial ? " · 未收市" : ""),
      ),
      el("small", stateText(a)),
    );
    tr.append(dt);
    const cp = cell();
    cp.append(button("＋", () => addCompare(a.symbol), "pin"));
    tr.append(cp);
    return tr;
  }
  function headers(full = true) {
    return full
      ? [
          "排名",
          "標的",
          "價格",
          "20 期超額¹",
          "1 小時²",
          "4 小時²",
          "1 日",
          "3 日",
          "5 日",
          "10 日",
          "20 日",
          "60 日",
          "120 日",
          "20/50/200 MA",
          "21 日走勢",
          "報價時間／分析日",
          "比較",
        ]
      : [
          "序號",
          "標的",
          "20 期超額¹",
          "1 日",
          "5 日",
          "20 日",
          "60 日",
          "21 日走勢",
          "報價時間／分析日",
          "比較",
        ];
  }
  function renderQuotes() {
    clear($("quote-strip"));
    for (const s of ["SPY", "QQQ", "BTC-USD", "GLD", "TLT", "UUP"]) {
      const a = findAsset(s),
        q = el("div", null, "quote");
      q.append(
        el("small", a?.name?.slice(0, 22) || s),
        el("strong", a ? num(a.price) : "—"),
      );
      const r = el(
        "span",
        a ? pct(a.returns?.d1) : "待首次收集",
        tone(a?.returns?.d1),
      );
      q.append(r, el("small", a ? `${a.symbol} · ${ageText(a)}` : s));
      if (a) q.addEventListener("click", () => detail(a));
      $("quote-strip").append(q);
    }
  }
  function renderOverview() {
    const usable = rows.filter((a) => finite(a.price));
    const us = usable.filter((a) => market(a) === "us");
    clear($("market-summary"));
    for (const [title, text] of [
      ["目前覆蓋", `${usable.length} 個有價格標的；目標及失敗數見收集頁。`],
      [
        "美股走勢",
        (() => {
          const valid = us.filter((a) => finite(a.sma?.d50));
          const up = valid.filter((a) => trendPrice(a) > a.sma.d50).length;
          return valid.length
            ? `${up}／${valid.length} 隻高於 50 日線。只代表本名單。`
            : "等待足夠日線。";
        })(),
      ],
      ["資料時鐘", "每次公開快照保留原報價日。收集時間唔等於即時報價。"],
    ]) {
      const r = el("div", null, "summary-row");
      r.append(el("strong", title), el("p", text));
      $("market-summary").append(r);
    }
    clear($("breadth"));
    for (const [name, m] of [
      ["美股", "us"],
      ["港股", "hk"],
      ["Crypto", "crypto"],
      ["ETF", "etf"],
    ]) {
      const group = usable.filter((a) => market(a) === m && finite(a.sma?.d50));
      const count = group.filter((a) => trendPrice(a) >= a.sma.d50).length;
      const title = el("div", null, "bar-label");
      title.append(
        el("span", name + " 高於 50 日線"),
        el(
          "span",
          group.length
            ? `${count} / ${group.length} · ${Math.round((count / group.length) * 100)}%`
            : "待收集",
        ),
      );
      const meter = el("div", null, "meter"),
        fill = el("span");
      fill.style.width = group.length
        ? `${(count / group.length) * 100}%`
        : "0%";
      meter.append(fill);
      $("breadth").append(title, meter);
    }
    const keys = [
      "SPY",
      "QQQ",
      "IWM",
      "GLD",
      "SLV",
      "USO",
      "DBA",
      "COPX",
      "TLT",
      "HYG",
      "UUP",
      "FXI",
      "VGK",
      "INDA",
      "EWJ",
      "EWY",
      "EEM",
      "2800.HK",
      "3033.HK",
      "BTC-USD",
      "ETH-USD",
    ];
    const cross = keys.map(findAsset).filter(Boolean);
    table(
      headers(false),
      cross.map((a, i) => assetRow(a, i + 1, false)),
      $("cross-table"),
    );
    const leaders = us
      .filter((a) => finite(paired(a, findAsset("SPY"), 5).value))
      .sort(
        (a, b) =>
          paired(b, findAsset("SPY"), 5).value -
          paired(a, findAsset("SPY"), 5).value,
      );
    for (const [id, group] of [
      ["leaders", leaders.slice(0, 5)],
      ["laggards", leaders.slice(-5).reverse()],
    ]) {
      clear($(id));
      for (const a of group) {
        const r = el("div", null, "leader-row"),
          txt = el("div");
        txt.append(
          button(a.symbol, () => detail(a), "symbol"),
          el("small", a.name),
        );
        r.append(
          txt,
          el(
            "span",
            pct(paired(a, findAsset("SPY"), 5).value),
            "return " + tone(paired(a, findAsset("SPY"), 5).value),
          ),
        );
        $(id).append(r);
      }
      if (!group.length)
        $(id).append(el("p", "等待共同日期嘅 SPY 比較資料。", "empty"));
    }
  }
  function renderMarket(resetSectors = false) {
    let group =
      active === "watchlist"
        ? rows.filter((a) => watches.has(a.symbol))
        : rows.filter((a) => market(a) === active);
    if (resetSectors) {
      const prior = $("sector-filter").value;
      clear($("sector-filter"));
      $("sector-filter").append(new Option("全部", ""));
      [...new Set(group.map((a) => a.sector).filter(Boolean))]
        .sort()
        .forEach((x) => $("sector-filter").append(new Option(x, x)));
      $("sector-filter").value = [...$("sector-filter").options].some(
        (x) => x.value === prior,
      )
        ? prior
        : "";
    }
    const query = $("market-search").value.trim().toLowerCase(),
      sector = $("sector-filter").value,
      trend = $("trend-filter").value;
    let filtered = group.filter(
      (a) =>
        (!query ||
          [a.symbol, a.name, a.sector]
            .join(" ")
            .toLowerCase()
            .includes(query)) &&
        (!sector || a.sector === sector),
    );
    filtered = filtered.filter(
      (a) =>
        trend === "all" ||
        (trend === "intraday" && !!a.intraday?.asof) ||
        (trend === "above20" &&
          finite(a.sma?.d20) &&
          trendPrice(a) >= a.sma.d20) ||
        (["green", "red"].includes(trend) &&
          ["d20", "d50", "d200"].every(
            (k) =>
              finite(a.sma?.[k]) &&
              (trend === "green"
                ? trendPrice(a) >= a.sma[k]
                : trendPrice(a) < a.sma[k]),
          )),
    );
    const sort = $("sort").value;
    filtered.sort((a, b) =>
      sort === "symbol"
        ? a.symbol.localeCompare(b.symbol)
        : ((sort === "rs"
            ? score(b)
            : sort.startsWith("h")
              ? b.intraday?.returns?.[sort]
              : b.returns?.[sort]) ?? -Infinity) -
            ((sort === "rs"
              ? score(a)
              : sort.startsWith("h")
                ? a.intraday?.returns?.[sort]
                : a.returns?.[sort]) ?? -Infinity) ||
          a.symbol.localeCompare(b.symbol),
    );
    const max = Math.max(0, Math.ceil(filtered.length / 40) - 1);
    page = Math.min(page, max);
    table(
      headers(),
      filtered
        .slice(page * 40, page * 40 + 40)
        .map((a, i) => assetRow(a, page * 40 + i + 1)),
      $("market-table"),
    );
    $("market-page").textContent =
      `${filtered.length} 個標的 · ${page + 1} / ${max + 1} 頁`;
    $("prev-page").disabled = page === 0;
    $("next-page").disabled = page === max;
    $("market-coverage").textContent =
      `已存 ${group.filter((a) => finite(a.price)).length}／${group.length} 個名單標的；篩選後 ${filtered.length} 個。¹ 超額＝同窗價格升幅減基準升幅，使用共同日期；FX／商品預設用絕對升幅。留意各行報價日，舊資料唔代表今日排名。² 分時欄只涵蓋核心名單，按完整15分鐘bars計，逐項顯示實際時點。`;
    $("heatmap").hidden = active !== "etf";
    if (active === "etf") {
      clear($("heatmap"));
      for (const a of group
        .filter((x) => finite(x.returns?.d20))
        .slice(0, 24)) {
        const b = button(
          "",
          () => detail(a),
          "heat-tile " + tone(a.returns.d20),
        );
        b.append(
          el("strong", a.symbol),
          el("small", (a.name || "").slice(0, 25)),
          el("b", pct(a.returns.d20)),
          el("small", "20 日 · " + ageText(a)),
        );
        $("heatmap").append(b);
      }
    }
  }
  const trackerStatuses = {
    waiting_for_signal: "等候首個月底訊號",
    pending_data: "等候核實輸入數據",
    tracking: "追蹤中",
    missed_signal: "已過入場收市，今期未能登記",
  };
  const isIsoDay = (value) =>
    typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
  function trackerRows(payload) {
    const actual = new Map(
      payload.scores
        .filter((r) => r && isIsoDay(r.signal) && finite(r.actual))
        .map((r) => [r.signal, r.actual]),
    );
    return payload.forecasts
      .filter((r) => r && isIsoDay(r.signal) && isIsoDay(r.entry) && isIsoDay(r.exit))
      .map((r) => ({ ...r, actual: actual.get(r.signal) ?? null }))
      .sort((a, b) => b.signal.localeCompare(a.signal));
  }
  function renderXlyTracker() {
    const status = $("xly-ab-status"), dates = $("xly-ab-dates"),
      summary = $("xly-ab-summary"), history = $("xly-ab-history");
    clear(summary);
    clear(history);
    dates.textContent = "";
    $("xly-ab-source").hidden = !xlyTracker;
    if (!xlyTracker) {
      status.className = xlyTrackerState === "loading" ? "badge" : "badge warn";
      status.textContent = xlyTrackerState === "loading" ? "讀取中" : "暫未取得";
      dates.textContent = xlyTrackerState === "loading"
        ? "讀取 GitHub 追蹤記錄。"
        : "GitHub 追蹤記錄暫未取得，請稍後刷新。";
      return;
    }
    const state = xlyTracker.status;
    status.className = "badge " + (state === "tracking" && xlyTrackerState !== "stale" ? "good" : "warn");
    status.textContent = Object.hasOwn(trackerStatuses, state)
      ? trackerStatuses[state]
      : "狀態待更新";
    const dateLabels = [];
    if (isIsoDay(xlyTracker.next_signal_date))
      dateLabels.push("下次美股月底訊號 " + xlyTracker.next_signal_date);
    if (typeof xlyTracker.generated_at === "string")
      dateLabels.push("更新 " + hkTime(xlyTracker.generated_at));
    if (xlyTrackerState === "stale") dateLabels.push("保留上次讀取記錄");
    dates.textContent = dateLabels.join(" · ");
    const validation = xlyTracker.validation || {};
    const scoreRows = [["所有月底窗口", validation.monthly], ["互不重疊季度", validation.quarterly]]
      .map(([label, result]) => {
        const tr = el("tr");
        tr.append(
          cell(label),
          cell(Number.isSafeInteger(result?.n) && result.n >= 0 ? result.n : "—"),
          cell(pct(result?.improvement_vs_a), tone(result?.improvement_vs_a)),
          cell(pct(result?.improvement_vs_mean), tone(result?.improvement_vs_mean)),
        );
        return tr;
      });
    table(["評分樣本", "已結算", "B 對 A 誤差改善", "B 對歷史平均誤差改善"], scoreRows, summary)
      .setAttribute("aria-label", "XLY 前瞻預測評分");
    const records = trackerRows(xlyTracker);
    if (!records.length) {
      history.append(el("p", "暫未有已登記嘅前瞻預測。", "empty"));
      return;
    }
    history.append(el("h3", "最近前瞻預測（美股日期）"));
    const log = el("div");
    const returns = records.slice(0, 12).map((r) => {
      const tr = el("tr"), signal = cell(r.signal);
      if (r.quarter_phase === true) signal.append(el("small", "季度評分"));
      if (typeof r.recorded_at === "string") signal.title = "登記時間 " + hkTime(r.recorded_at);
      tr.append(signal, cell(r.entry), cell(r.exit), cell(pct(r.a)), cell(pct(r.b)),
        cell(pct(r.mean)), cell(num(r.beta)),
        cell(finite(r.actual) ? pct(r.actual) : "待結算", tone(r.actual)));
      return tr;
    });
    table(["訊號", "入場", "到期", "A 預測", "B 預測", "歷史平均", "SPY beta", "實際對沖回報"], returns, log)
      .setAttribute("aria-label", "XLY 最近前瞻預測及實際對沖回報");
    history.append(log);
  }
  function refreshXlyTracker() {
    if (xlyTrackerRequest) return xlyTrackerRequest;
    xlyTrackerRequest = (async () => {
      try {
        const response = await fetch("./data/xly_ab.json", { cache: "no-store" });
        if (!response.ok) throw Error("tracker unavailable");
        const payload = await response.json();
        if (payload?.schema_version !== 1 || !Array.isArray(payload.forecasts) || !Array.isArray(payload.scores))
          throw Error("invalid tracker schema");
        xlyTracker = payload;
        xlyTrackerState = "available";
      } catch {
        xlyTrackerState = xlyTracker ? "stale" : "unavailable";
      } finally {
        xlyTrackerRequest = null;
      }
      if (active === "watchlist") renderXlyTracker();
    })();
    return xlyTrackerRequest;
  }
  function contextCard(label, value, unit, date, status, url, points) {
    const c = el("div", null, "context-card");
    c.append(
      el("span", label),
      el("strong", num(value)),
      el("small", unit || ""),
      el("p", `觀測 ${date || "未取得"} · ${status || "待接駁"}`),
    );
    if (points?.length) c.append(spark(points, 160, 30));
    if (url) c.append(link("官方來源 ↗", url));
    return c;
  }
  function renderMacro() {
    clear($("macro-cards"));
    clear($("context-sources"));
    if (!context) {
      $("macro-cards").append(el("p", "宏觀來源等待首次收集。", "empty"));
      return;
    }
    const units = {
      million_usd: "百萬美元",
      billion_usd: "十億美元",
      percent: "%",
      percent_sa: "%（季調）",
      percentage_points: "百分點",
      basis_points: "基點（bp）",
      persons_sa: "人（季調）",
      thousand_persons_sa: "千人（季調）",
      index_1982_84_100_sa: "指數（1982–84＝100，季調）",
    };
    for (const a of context.macro?.derived || [])
      $("macro-cards").append(
        contextCard(
          a.label,
          a.value,
          units[a.units] || a.units,
          a.date,
          a.status,
          null,
        ),
      );
    for (const a of context.macro?.series || []) {
      if (a.status === "LINK_ONLY_SOURCE_RESTRICTION") {
        const r = el("div", null, "context-row");
        const t = el("div");
        t.append(el("strong", a.label), el("p", a.reason));
        r.append(t, link("官方頁面 ↗", a.source_url));
        $("context-sources").append(r);
      } else
        $("macro-cards").append(
          contextCard(
            a.label,
            a.latest?.value,
            units[a.units] || a.units,
            a.latest?.date,
            a.status,
            a.source_url,
            a.observations?.map((p) => p.value),
          ),
        );
    }
    const cr = context.crypto_derivatives;
    if (cr) {
      $("macro-cards").append(
        contextCard(
          "BTC 永續合約上次 funding",
          cr.funding?.rate_percent,
          "%，按來源結算週期",
          cr.funding?.observed_at_utc,
          cr.status,
          cr.source_url,
        ),
      );
      $("macro-cards").append(
        contextCard(
          "BTC 永續未平倉量",
          cr.open_interest?.quantity,
          cr.open_interest?.units,
          cr.open_interest?.observed_at_utc,
          cr.status,
          cr.source_url,
        ),
      );
    }
    for (const note of context.limitations || [])
      $("context-sources").append(el("p", note, "caption"));
    const sec = context.sec_13f;
    if (sec) {
      const row = el("div", null, "context-row");
      const left = el("div");
      left.append(
        el("strong", "機構投資人申報"),
        el("p", `狀態：${sec.status}。完整持倉及季度變動未啟用。`),
      );
      const right = el("div");
      for (const a of sec.watchlist || [])
        right.append(link(a.label + " ↗ ", a.source_url), el("br"));
      row.append(left, right);
      $("context-sources").append(row);
      for (const f of sec.filings || [])
        $("context-sources").append(
          link(
            `${f.manager} · ${f.form} · 申報 ${f.filed_date} · 期末 ${f.report_period}`,
            f.source_url,
          ),
        );
    }
  }
  function stat(parent, label, value) {
    const n = el("div", null, "stat");
    n.append(el("span", label), el("strong", value));
    parent.append(n);
  }
  function renderCoverage() {
    clear($("coverage-stats"));
    const groups = data?.coverage?.groups || [];
    stat(
      $("coverage-stats"),
      "有價格標的",
      rows.filter((a) => finite(a.price)).length,
    );
    stat(
      $("coverage-stats"),
      "目標標的",
      groups.reduce((s, g) => s + (g.target || 0), 0) || "見名單",
    );
    stat(
      $("coverage-stats"),
      "本輪成功",
      groups.reduce((s, g) => s + (g.updated || 0), 0),
    );
    stat(
      $("coverage-stats"),
      "本輪失敗",
      groups.reduce((s, g) => s + (g.failed || 0), 0),
    );
    table(
      ["市場", "目標", "已存", "新鮮", "較舊", "本輪成功", "失敗"],
      groups.map((g) => {
        const r = el("tr");
        [
          g.market,
          g.target,
          g.stored,
          g.fresh,
          g.stale,
          g.updated,
          g.failed,
        ].forEach((v) => r.append(cell(v ?? "—")));
        return r;
      }),
      $("coverage-table"),
    );
    const intraday = data?.coverage?.intraday;
    if (intraday)
      $("coverage-table").append(
        el(
          "p",
          `15分鐘核心：目標 ${intraday.target ?? "—"}，已存 ${intraday.stored ?? "—"}，新鮮 ${intraday.fresh ?? "—"}，本輪更新 ${intraday.updated ?? "—"}，本輪失敗 ${intraday.failed ?? "—"}。日線及日內共用180請求上限；刷新並非所有標的同步。`,
          "caption",
        ),
      );
    clear($("method"));
    for (const t of [
      "資料流程：GitHub Actions 直接取得公開行情 → 保存版本化公開快照及日線 → GitHub Pages 自動更新。開頁會自動讀取，毋須 Google Drive、Mac 或手動匯入。私人研究庫、授權原始數據及帳戶資料繼續獨立保存。",
      "相對強弱：20 個共同觀測期間嘅標的價格回報，減同日期基準價格回報。美股／ETF 預設 SPY，Crypto 用 BTC，港股用 2800.HK；FX／商品預設絕對升幅。更換基準可重新排序。呢個係自家公開公式，唔係 RSR／URSR／NRSR 或 LazyRS 嘅專有分數。",
      "1／3／5／10／20／60／120 日指日線觀測間距；美股按交易日，Crypto 包含週末。MA 係可用日線收市價簡單均線。三燈使用同口徑分析價格（唔用未調整即時價混算），由左至右對應有冇高於 20／50／200 日線。缺歷史顯示空值。",
      "比較圖只使用共同日期，每條線由共同起點重設 100。價格幣別按原資產；未做匯率對沖，未計稅或費用。Yahoo 供應商調整價可能包含拆股及股息再投資；Crypto 為現貨價，口徑各有不同。原始歷史亦可能修訂，並非嚴格 PIT 投資績效／回測。",
      "市場寬度同排名只基於已成功收集名單，名單可能有存活偏差。新鮮度按行情時鐘判斷，收集成功唔代表報價即時。來源失敗保留上次成功數據及原日期；各市場休市日不同，勿混作同步可成交價。",
      "15分鐘線只涵蓋核心60個標的，獨立輪換；每輪最多156個日線＋24個日內請求。1／4小時採完整、連續4／16根15分鐘bars；缺bar或跨休市唔填補。港股午休會令連續4小時欄空白。日內比較用完全相同UTC結束時間，屬原始價格口徑。",
      "宏觀資料係現時可見嘅修訂版本，唔係歷史發布 vintage。利率用百分點、金額標明百萬／十億，流動性代理冇經交易效果驗證。",
    ])
      $("method").append(el("p", t));
    const scope = [
      [
        "跨市場／美股／港股／ETF／FX／商品",
        "已啟用",
        "實際數目見上表；有缺口保留原日期",
      ],
      [
        "300 種 Crypto 價格",
        "輪流更新",
        "實際成功名單按來源，唔保證全數每15分鐘刷新",
      ],
      ["日線走勢／共同日期比較／觀察名單", "已啟用", "上限10條線，可下載圖表"],
      ["官方宏觀／流動性", "部分啟用", "來源觀測日期及修訂限制另列"],
      ["Crypto funding／OI", "BTC 部分啟用", "一個永續合約，唔係全市場持倉"],
      [
        "既有15m／1h及期權原始收集",
        "獨立原流程",
        "私人存檔照常；本網站唔會公開私人原始庫",
      ],
      ["RSR／URSR／NRSR 正式排行", "未接網站", "唔以簡化相對強弱取代正式策略"],
      [
        "Google 搜尋情緒",
        "來源資格待接",
        "官方 API 有限 alpha；唔以價格動能冒充搜尋量",
      ],
      [
        "投資人持倉／申報異動",
        "待接完整資訊表",
        "現階段只列官方入口及有接駁嘅申報元資料",
      ],
      ["VIX／信用利差", "官方連結", "再發布資格未核實，唔公開其數值"],
      [
        "15分鐘線／1h及4h回報",
        "核心60部分啟用",
        "完整bars、實際時點、精確UTC比較；唔保證60個同時刷新",
      ],
      ["歷史名次／反彈比", "待擴充", "唔以事後現有成分倒填歷史排名"],
      ["策略回測／研究報告", "私人庫保留", "未獲公開授權嘅報告唔放公開 GitHub"],
    ];
    table(
      ["功能", "狀態", "覆蓋／限制"],
      scope.map((line) => {
        const r = el("tr");
        line.forEach((v) => r.append(cell(v)));
        return r;
      }),
      $("scope-table"),
    );
    const detail = el(
      "p",
      `來源名單：${data?.metadata?.directory?.source || data?.metadata?.directory?.status || "見 GitHub universe 設定"}。公開收集器版本：${data?.schema_version || "—"}。`,
      "caption",
    );
    $("method").append(
      detail,
      link("參考介面：LazyRS ↗", "https://lazyrs.trade/"),
      el("span", " · "),
      link("程式與名單 ↗", "https://github.com/pepe760/market-data-pipeline"),
    );
  }
  async function ensureSeries(a) {
    if (!a?.series_path || a._seriesLoaded) return;
    if (!/^data\/series\/[a-zA-Z0-9_.-]+\.json$/.test(a.series_path)) return;
    try {
      const r = await fetch("./" + a.series_path);
      if (!r.ok) throw Error("not found");
      const payload = await r.json();
      if (
        payload.symbol !== a.symbol ||
        payload.analytics_asof !== a.analytics_asof
      )
        return;
      const points = payload.series;
      if (Array.isArray(points)) {
        a.series = points;
        priceCache.delete(a.symbol);
        relativeCache.clear();
        a._seriesLoaded = true;
      }
    } catch {}
  }
  async function ensureIntraday(a) {
    const path = a?.intraday?.series_path;
    if (
      !path ||
      !/^data\/intraday\/[a-zA-Z0-9_.-]+\.json$/.test(path) ||
      intradayCache.has(a.symbol)
    )
      return;
    try {
      const response = await fetch("./" + path);
      if (!response.ok) return;
      const payload = await response.json();
      if (
        payload.symbol !== a.symbol ||
        payload.asof !== a.intraday.asof ||
        !Array.isArray(payload.bars)
      )
        return;
      const parsed = intradaySeries({ ...a, intraday: { bars: payload.bars } });
      intradayCache.set(a.symbol, parsed);
    } catch {}
  }
  function addCompare(symbol) {
    const a = findAsset(symbol.trim().toUpperCase());
    if (!a) {
      $("compare-note").textContent = "呢個代號未有公開價格。";
      return;
    }
    if (selected.includes(a.symbol)) {
      location.hash = "compare";
      return;
    }
    if (selected.length >= 10) {
      $("compare-note").textContent = "最多比較 10 個標的，請先移除一個。";
      return;
    }
    selected.push(a.symbol);
    saveLocal("wml-compare-v1", selected);
    location.hash = "compare";
    renderCompare();
  }
  function commonChart(assets, limit = 90, frequency = "daily") {
    const getSeries = frequency === "15m" ? intradaySeries : series;
    const maps = assets.map(
      (a) => new Map(getSeries(a).map((p) => [p.date, p.close])),
    );
    let days = assets.length
      ? getSeries(assets[0])
          .map((p) => p.date)
          .filter((d) => maps.every((m) => m.has(d)))
      : [];
    days = days.slice(-limit);
    return {
      days,
      lines: assets.map((a, i) => ({
        a,
        color: colors[i % colors.length],
        values: days.map((d) => (maps[i].get(d) / maps[i].get(days[0])) * 100),
      })),
    };
  }
  function plot(target, chart) {
    clear(target);
    if (chart.days.length < 2) {
      target.append(
        el("p", "共同日期不足，等資料更新，或減少比較標的。", "empty"),
      );
      return null;
    }
    const w = 980,
      h = 360,
      p = { l: 58, r: 24, t: 22, b: 39 };
    const all = chart.lines.flatMap((x) => x.values);
    let min = Math.min(...all),
      max = Math.max(...all);
    const pad = (max - min) * 0.08 || 1;
    min -= pad;
    max += pad;
    const x = (i) => p.l + (i * (w - p.l - p.r)) / (chart.days.length - 1),
      y = (v) => p.t + ((max - v) * (h - p.t - p.b)) / (max - min);
    const svg = sEl("svg", {
      viewBox: `0 0 ${w} ${h}`,
      role: "img",
      "aria-label": "共同日期價格比較圖，起點100",
    });
    const background = sEl("rect", {
      x: 0,
      y: 0,
      width: w,
      height: h,
      fill: "var(--panel)",
    });
    svg.append(background);
    for (let i = 0; i < 5; i++) {
      const value = min + ((max - min) * i) / 4,
        yy = y(value);
      svg.append(sEl("line", { x1: p.l, y1: yy, x2: w - p.r, y2: yy }));
      const t = sEl("text", { x: p.l - 8, y: yy + 4, "text-anchor": "end" });
      t.textContent = value.toFixed(0);
      svg.append(t);
    }
    for (const i of [
      0,
      Math.floor((chart.days.length - 1) / 2),
      chart.days.length - 1,
    ]) {
      const t = sEl("text", {
        x: x(i),
        y: h - 12,
        "text-anchor":
          i === 0 ? "start" : i === chart.days.length - 1 ? "end" : "middle",
      });
      t.textContent =
        chart.days[i].length > 10
          ? chart.days[i].slice(5, 16).replace("T", " ") + "Z"
          : chart.days[i];
      svg.append(t);
    }
    for (const line of chart.lines) {
      svg.append(
        sEl("path", {
          d: line.values
            .map(
              (v, i) =>
                (i ? "L" : "M") + x(i).toFixed(2) + "," + y(v).toFixed(2),
            )
            .join(" "),
          stroke: line.color,
        }),
      );
    }
    const cursor = sEl("line", {
      x1: p.l,
      y1: p.t,
      x2: p.l,
      y2: h - p.b,
      visibility: "hidden",
      "stroke-dasharray": "3 4",
    });
    svg.append(cursor);
    svg.addEventListener("pointermove", (event) => {
      const box = svg.getBoundingClientRect();
      const px = ((event.clientX - box.left) / box.width) * w;
      const i = Math.max(
        0,
        Math.min(
          chart.days.length - 1,
          Math.round(((px - p.l) / (w - p.l - p.r)) * (chart.days.length - 1)),
        ),
      );
      cursor.setAttribute("x1", x(i));
      cursor.setAttribute("x2", x(i));
      cursor.setAttribute("visibility", "visible");
      $("chart-cursor").textContent =
        chart.days[i] +
        " · " +
        chart.lines
          .map((l) => `${l.a.symbol} ${l.values[i].toFixed(2)}`)
          .join("  /  ");
    });
    svg.addEventListener("pointerleave", () =>
      cursor.setAttribute("visibility", "hidden"),
    );
    target.append(svg);
    return svg;
  }
  let comparisonGeneration = 0;
  async function renderCompare() {
    const generation = ++comparisonGeneration;
    const assets = selected.map(findAsset).filter(Boolean);
    clear($("compare-tags"));
    assets.forEach((a, i) => {
      const b = button(
        "",
        () => {
          selected = selected.filter((s) => s !== a.symbol);
          saveLocal("wml-compare-v1", selected);
          renderCompare();
        },
        "compare-tag",
      );
      const dot = el("span");
      dot.style.background = colors[i % colors.length];
      b.append(dot, document.createTextNode(a.symbol + " ×"));
      b.title = "移除 " + a.symbol;
      $("compare-tags").append(b);
    });
    const frequency = $("compare-frequency").value;
    await Promise.all(
      assets.map(frequency === "15m" ? ensureIntraday : ensureSeries),
    );
    if (generation !== comparisonGeneration) return;
    const chart = commonChart(
      assets,
      Number($("compare-range").value),
      frequency,
    );
    plot($("compare-chart"), chart);
    $("compare-note").textContent = chart.days.length
      ? `${chart.days[0]} → ${chart.days.at(-1)} · ${chart.days.length} 個共同${frequency === "15m" ? "15分鐘bar（UTC）" : "觀測日"} · 本幣價格重設100，${frequency === "15m" ? "完整bars嘅原始價格，唔補跨市休市空格" : "Yahoo 使用供應商調整價（可能含股息），Crypto 用現貨價"}；未換匯或扣費，唔係策略回測。`
      : frequency === "15m"
        ? "15分鐘比較暫限核心名單；需要至少兩個共同完整bars，資料不足唔會填補。"
        : "先加入已收集嘅標的。";
    $("export-chart").disabled = chart.days.length < 2;
  }
  async function detail(a) {
    $("asset-title").textContent = `${a.symbol} · ${a.name || ""}`;
    clear($("asset-body"));
    const metrics = el("div", null, "detail-metrics");
    for (const [label, v] of [
      ["價格", `${num(a.price)} ${a.currency || ""}`],
      ["1小時", pct(a.intraday?.returns?.h1)],
      ["4小時", pct(a.intraday?.returns?.h4)],
      [`1h 超額（${a.intraday?.benchmark || "—"}）`, pct(a.intraday?.rs?.h1)],
      [`4h 超額（${a.intraday?.benchmark || "—"}）`, pct(a.intraday?.rs?.h4)],
      ["20日", pct(a.returns?.d20)],
      ["60日", pct(a.returns?.d60)],
      ["20日年化波幅", pct(a.vol20)],
    ]) {
      const box = el("div");
      box.append(el("small", label), el("strong", v));
      metrics.append(box);
    }
    $("asset-body").append(
      metrics,
      el(
        "p",
        `報價 ${a.price_asof || ageText(a)} · 接收 ${a.received_at || "未提供"} · ${stateText(a) || "來源正常"}。分析日 ${a.analytics_asof || "未取得"}${a.analytics_partial ? "（未收市日線）" : ""}。`,
        "caption",
      ),
    );
    if (a.intraday)
      $("asset-body").append(
        el(
          "p",
          `日內分析 ${a.intraday.asof || "未取得"} · ${a.intraday.quality || "待收集"}；精確窗口見各欄提示。`,
          "caption",
        ),
      );
    if (a.identity_status === "UNVERIFIED_SYMBOL_MATCH")
      $("asset-body").append(
        el(
          "p",
          "Crypto 價格以 Binance 幣對為準；顯示名稱只經同代號配對，項目身份未完成獨立核實。",
          "caption",
        ),
      );
    const chart = el("div", null, "chart");
    $("asset-body").append(chart);
    $("asset-body").append(
      button(
        "加入走勢比較",
        () => {
          addCompare(a.symbol);
          $("asset-detail").close();
        },
        "button primary",
      ),
    );
    if (a.source_url)
      $("asset-body").append(
        el("span", " · "),
        link("行情來源 ↗", a.source_url),
      );
    if (!$("asset-detail").open) $("asset-detail").showModal();
    await ensureSeries(a);
    if ($("asset-title").textContent.startsWith(a.symbol + " ·"))
      plot(chart, commonChart([a], 180));
  }
  function weeklyOutlookStage(deadlines, now = Date.now()) {
    const next = deadlines.findIndex((deadline) => Date.parse(deadline) > now);
    return next === -1 ? deadlines.length : next;
  }
  function renderWeeklyOutlook() {
    const panel = $("weekly-sector-outlook");
    if (!panel) return;
    const steps = [...panel.querySelectorAll("[data-week-stage]")];
    const stage = weeklyOutlookStage(steps.map((step) => step.querySelector("time").dateTime));
    const label = steps[stage]?.dataset.weekStage ?? "第 4 週比較收市已過";
    const status = $("weekly-sector-status");
    if (status.textContent !== label) status.textContent = label;
    steps.forEach((step, index) => {
      step.classList.toggle("reached", index < stage);
      if (index === stage) step.setAttribute("aria-current", "step");
      else step.removeAttribute("aria-current");
    });
  }
  // SPS research. Run only on #sps. No broker access or user data in public assets.
  const spsHistory = {
    "全期 · 各自樣本": [
      ["A", 1132, 11549.92, 10.2, 1338.6, -1152.44, 27, 48],
      ["B", 1113, 13795.28, 12.39, 1799.64, -1152.44, 21, 48],
      ["C", 928, 8818.68, 9.5, 2939.48, -981.44, 17, 48],
      ["D", 1098, 5237.88, 4.77, 1974.16, -489.44, 26, 48],
      ["E", 975, 8954.0, 9.18, 1337.52, -1152.44, 15, 48],
    ],
    "年份 2020": [
      ["A", 125, 713.0, 5.7, 1338.6, -516.44, 10, 19],
      ["B", 119, 1352.64, 11.37, 982.28, -516.44, 8, 19],
      ["C", 105, 800.8, 7.63, 994.28, -518.44, 6, 19],
      ["D", 125, 33.0, 0.26, 1366.6, -481.44, 10, 19],
      ["E", 105, 334.8, 3.19, 1092.6, -516.44, 7, 19],
    ],
    "年份 2021": [
      ["A", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
      ["B", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
      ["C", 101, 448.56, 4.44, 525.12, -500.44, 1, 3],
      ["D", 109, 155.04, 1.42, 599.12, -488.44, 1, 3],
      ["E", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
    ],
    "年份 2022": [
      ["A", 129, 2211.24, 17.14, 1274.64, -481.44, 7, 16],
      ["B", 125, 3077.0, 24.62, 1799.64, -905.44, 5, 16],
      ["C", 118, 3236.08, 27.42, 1799.64, -905.44, 5, 16],
      ["D", 128, 2215.68, 17.31, 1274.64, -483.44, 7, 16],
      ["E", 39, -48.16, -1.23, 697.68, -561.44, 1, 16],
    ],
    "年份 2023": [
      ["A", 193, 2446.08, 12.67, 395.44, -395.44, 0, 1],
      ["B", 193, 2692.08, 13.95, 395.44, -395.44, 0, 1],
      ["C", 193, 2555.08, 13.24, 396.44, -396.44, 0, 1],
      ["D", 193, 1786.08, 9.25, 398.44, -398.44, 0, 1],
      ["E", 186, 2226.16, 11.97, 395.44, -395.44, 0, 1],
    ],
    "年份 2024": [
      ["A", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
      ["B", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
      ["C", 181, 1027.36, 5.68, 905.76, -709.44, 2, 3],
      ["D", 195, 327.2, 1.68, 1126.52, -483.44, 3, 3],
      ["E", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
    ],
    "年份 2025": [
      ["A", 205, 1314.8, 6.41, 1283.88, -1152.44, 5, 5],
      ["B", 200, 2276.0, 11.38, 1283.88, -1152.44, 3, 5],
      ["C", 147, 1246.32, 8.48, 1287.96, -981.44, 2, 5],
      ["D", 194, 231.64, 1.19, 1365.32, -489.44, 4, 5],
      ["E", 178, 1294.68, 7.27, 1283.88, -1152.44, 2, 5],
    ],
    "年份 2026": [
      ["A", 171, 2846.76, 16.65, 875.88, -612.44, 1, 1],
      ["B", 167, 2379.52, 14.25, 1339.88, -908.44, 1, 1],
      ["C", 83, -495.52, -5.97, 2207.96, -908.44, 1, 1],
      ["D", 154, 489.24, 3.18, 1282.76, -489.44, 1, 1],
      ["E", 158, 3128.48, 19.8, 706.6, -612.44, 1, 1],
    ],
    年線下方: [
      ["A", 197, 3916.32, 19.88, 1274.64, -452.44, 14, 27],
      ["B", 178, 6161.68, 34.62, 1799.64, -908.44, 8, 27],
      ["C", 178, 6161.68, 34.62, 1799.64, -908.44, 8, 27],
      ["D", 197, 3916.32, 19.88, 1274.64, -452.44, 14, 27],
      ["E", 40, 1320.4, 33.01, 561.44, -561.44, 2, 27],
    ],
    年線上方: [
      ["A", 935, 7633.6, 8.16, 1337.52, -1152.44, 13, 21],
      ["B", 935, 7633.6, 8.16, 1337.52, -1152.44, 13, 21],
      ["C", 750, 2657.0, 3.54, 1792.72, -981.44, 9, 21],
      ["D", 901, 1321.56, 1.47, 1502.36, -489.44, 12, 21],
      ["E", 935, 7633.6, 8.16, 1337.52, -1152.44, 13, 21],
    ],
    "共同 785 日": [
      ["A", 785, 4472.6, 5.7, 1869.72, -1152.44, 11, 48],
      ["B", 785, 4831.6, 6.15, 1869.72, -1152.44, 11, 48],
      ["C", 785, 3905.6, 4.98, 1792.72, -981.44, 11, 48],
      ["D", 785, 1272.6, 1.62, 1413.72, -489.44, 11, 48],
      ["E", 785, 4936.6, 6.29, 1869.72, -1152.44, 11, 48],
    ],
    "剔除 2022": [
      ["A", 1003, 9338.68, 9.31, 1338.6, -1152.44, 20, 32],
      ["B", 988, 10718.28, 10.85, 1339.88, -1152.44, 16, 32],
      ["C", 810, 5582.6, 6.89, 2939.48, -981.44, 12, 32],
      ["D", 970, 3022.2, 3.12, 1974.16, -489.44, 19, 32],
      ["E", 936, 9002.16, 9.62, 1337.52, -1152.44, 14, 32],
    ],
    "VD11 例外版": [
      ["A", 1043, 9946.08, 9.54, 1542.0, -1152.44, 24, 35],
      ["B", 1028, 10893.68, 10.6, 1337.52, -1152.44, 19, 35],
      ["C", 843, 5917.08, 7.02, 2701.16, -981.44, 15, 35],
      ["D", 1009, 3634.04, 3.6, 2261.96, -489.44, 23, 35],
      ["E", 952, 8522.12, 8.95, 1337.52, -1152.44, 14, 35],
    ],
    "VD11 例外版 · 2020": [
      ["A", 120, 954.2, 7.95, 982.28, -516.44, 9, 13],
      ["B", 116, 1124.96, 9.7, 982.28, -516.44, 8, 13],
      ["C", 102, 573.12, 5.62, 994.28, -518.44, 6, 13],
      ["D", 120, 274.2, 2.28, 991.28, -481.44, 9, 13],
      ["E", 105, 334.8, 3.19, 1092.6, -516.44, 7, 13],
    ],
    "VD11 例外版 · 2021": [
      ["A", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
      ["B", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
      ["C", 101, 448.56, 4.44, 525.12, -500.44, 1, 3],
      ["D", 109, 155.04, 1.42, 599.12, -488.44, 1, 3],
      ["E", 109, 820.04, 7.52, 505.68, -498.44, 1, 3],
    ],
    "VD11 例外版 · 2022": [
      ["A", 69, 1015.64, 14.72, 828.64, -481.44, 5, 9],
      ["B", 66, 1519.96, 23.03, 937.32, -581.44, 3, 9],
      ["C", 59, 1679.04, 28.46, 818.64, -581.44, 3, 9],
      ["D", 68, 1020.08, 15.0, 818.2, -483.44, 5, 9],
      ["E", 23, -181.12, -7.87, 643.52, -481.44, 0, 9],
    ],
    "VD11 例外版 · 2023": [
      ["A", 184, 2137.04, 11.61, 395.44, -395.44, 0, 1],
      ["B", 184, 2280.04, 12.39, 395.44, -395.44, 0, 1],
      ["C", 184, 2143.04, 11.65, 396.44, -396.44, 0, 1],
      ["D", 184, 1477.04, 8.03, 398.44, -398.44, 0, 1],
      ["E", 179, 1927.24, 10.77, 395.44, -395.44, 0, 1],
    ],
    "VD11 例外版 · 2024": [
      ["A", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
      ["B", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
      ["C", 181, 1027.36, 5.68, 905.76, -709.44, 2, 3],
      ["D", 195, 327.2, 1.68, 1126.52, -483.44, 3, 3],
      ["E", 200, 1198.0, 5.99, 1337.52, -708.44, 3, 3],
    ],
    "VD11 例外版 · 2025": [
      ["A", 196, 811.76, 4.14, 1542.0, -1152.44, 5, 5],
      ["B", 191, 1508.96, 7.9, 1283.88, -1152.44, 3, 5],
      ["C", 138, 479.28, 3.47, 1287.96, -981.44, 2, 5],
      ["D", 185, -271.4, -1.47, 1653.12, -489.44, 4, 5],
      ["E", 178, 1294.68, 7.27, 1283.88, -1152.44, 2, 5],
    ],
    "VD11 例外版 · 2026": [
      ["A", 165, 3009.4, 18.24, 706.6, -612.44, 1, 1],
      ["B", 162, 2441.72, 15.07, 908.44, -908.44, 1, 1],
      ["C", 78, -433.32, -5.56, 1969.64, -908.44, 1, 1],
      ["D", 148, 651.88, 4.4, 1003.0, -489.44, 1, 1],
      ["E", 158, 3128.48, 19.8, 706.6, -612.44, 1, 1],
    ],
    "下方 · VD3 ON": [
      ["A", 101, 2098.56, 20.78, 651.96, -449.44, 10, 21],
      ["B", 86, 3576.16, 41.58, 610.64, -581.44, 5, 21],
      ["C", 86, 3576.16, 41.58, 610.64, -581.44, 5, 21],
      ["D", 101, 2098.56, 20.78, 651.96, -449.44, 10, 21],
      ["E", 6, 76.36, 12.73, 222.44, -222.44, 1, 21],
    ],
    "下方 · VD3 OFF": [
      ["A", 96, 1817.76, 18.94, 1179.2, -452.44, 4, 6],
      ["B", 92, 2585.52, 28.1, 1722.2, -908.44, 3, 6],
      ["C", 92, 2585.52, 28.1, 1722.2, -908.44, 3, 6],
      ["D", 96, 1817.76, 18.94, 1179.2, -452.44, 4, 6],
      ["E", 34, 1244.04, 36.59, 561.44, -561.44, 1, 6],
    ],
    "下方 · VD4＊ ON": [
      ["A", 137, 3414.72, 24.92, 866.76, -449.44, 12, 23],
      ["B", 123, 5168.88, 42.02, 1288.76, -905.44, 7, 23],
      ["C", 123, 5168.88, 42.02, 1288.76, -905.44, 7, 23],
      ["D", 137, 3414.72, 24.92, 866.76, -449.44, 12, 23],
      ["E", 15, 561.4, 37.43, 222.44, -222.44, 1, 23],
    ],
    "下方 · VD4＊ OFF": [
      ["A", 60, 501.6, 8.36, 1334.52, -452.44, 2, 4],
      ["B", 55, 992.8, 18.05, 1339.88, -908.44, 1, 4],
      ["C", 55, 992.8, 18.05, 1339.88, -908.44, 1, 4],
      ["D", 60, 501.6, 8.36, 1334.52, -452.44, 2, 4],
      ["E", 25, 759.0, 30.36, 561.44, -561.44, 1, 4],
    ],
    "下方 · VD5 ON": [
      ["A", 133, 2546.48, 19.15, 1384.36, -449.44, 9, 19],
      ["B", 114, 4269.84, 37.45, 1339.88, -908.44, 3, 19],
      ["C", 114, 4269.84, 37.45, 1339.88, -908.44, 3, 19],
      ["D", 133, 2546.48, 19.15, 1384.36, -449.44, 9, 19],
      ["E", 22, 1270.32, 57.74, 58.44, -58.44, 0, 19],
    ],
    "下方 · VD5 OFF": [
      ["A", 64, 1369.84, 21.4, 1112.76, -452.44, 5, 8],
      ["B", 64, 1891.84, 29.56, 1672.76, -905.44, 5, 8],
      ["C", 64, 1891.84, 29.56, 1672.76, -905.44, 5, 8],
      ["D", 64, 1369.84, 21.4, 1112.76, -452.44, 5, 8],
      ["E", 18, 50.08, 2.78, 561.44, -561.44, 2, 8],
    ],
    "下方 · VD6 ON": [
      ["A", 103, 1548.68, 15.04, 1274.64, -452.44, 7, 14],
      ["B", 95, 1643.2, 17.3, 1799.64, -908.44, 5, 14],
      ["C", 95, 1643.2, 17.3, 1799.64, -908.44, 5, 14],
      ["D", 103, 1548.68, 15.04, 1274.64, -452.44, 7, 14],
      ["E", 13, 50.28, 3.87, 561.44, -561.44, 1, 14],
    ],
    "下方 · VD6 OFF": [
      ["A", 93, 2333.08, 25.09, 906.96, -449.44, 7, 13],
      ["B", 82, 4470.92, 54.52, 551.44, -551.44, 3, 13],
      ["C", 82, 4470.92, 54.52, 551.44, -551.44, 3, 13],
      ["D", 93, 2333.08, 25.09, 906.96, -449.44, 7, 13],
      ["E", 27, 1270.12, 47.04, 222.44, -222.44, 1, 13],
    ],
    "下方 · VD10 ON": [
      ["A", 28, 167.68, 5.99, 457.32, -449.44, 3, 9],
      ["B", 23, 871.88, 37.91, 551.44, -551.44, 1, 9],
      ["C", 23, 871.88, 37.91, 551.44, -551.44, 1, 9],
      ["D", 28, 167.68, 5.99, 457.32, -449.44, 3, 9],
      ["E", 7, 455.92, 65.13, 0.0, 52.56, 0, 9],
    ],
    "下方 · VD10 OFF": [
      ["A", 169, 3748.64, 22.18, 1274.64, -452.44, 11, 18],
      ["B", 155, 5289.8, 34.13, 1799.64, -908.44, 7, 18],
      ["C", 155, 5289.8, 34.13, 1799.64, -908.44, 7, 18],
      ["D", 169, 3748.64, 22.18, 1274.64, -452.44, 11, 18],
      ["E", 33, 864.48, 26.2, 561.44, -561.44, 2, 18],
    ],
    "下方 · VD11 ON": [
      ["A", 108, 2312.48, 21.41, 1001.48, -449.44, 11, 14],
      ["B", 93, 3260.08, 35.05, 908.44, -908.44, 6, 14],
      ["C", 93, 3260.08, 35.05, 908.44, -908.44, 6, 14],
      ["D", 108, 2312.48, 21.41, 1001.48, -449.44, 11, 14],
      ["E", 17, 888.52, 52.27, 222.44, -222.44, 1, 14],
    ],
    "下方 · VD11 OFF": [
      ["A", 89, 1603.84, 18.02, 1274.64, -452.44, 3, 13],
      ["B", 85, 2901.6, 34.14, 1799.64, -905.44, 2, 13],
      ["C", 85, 2901.6, 34.14, 1799.64, -905.44, 2, 13],
      ["D", 89, 1603.84, 18.02, 1274.64, -452.44, 3, 13],
      ["E", 23, 431.88, 18.78, 561.44, -561.44, 1, 13],
    ],
  };
  const spsSectors = "XLB XLE XLF XLI XLK XLP XLU XLV XLY".split(" ");
  const spsMomentum = ["MTUM", "SPMO", "XMMO", "PDP"];
  const avg = (a) => a.reduce((s, x) => s + x, 0) / a.length;
  function spsCorr(x, y) {
    const a = avg(x),
      b = avg(y);
    let xx = 0,
      yy = 0,
      xy = 0;
    x.forEach((v, i) => {
      xx += (v - a) ** 2;
      yy += (y[i] - b) ** 2;
      xy += (v - a) * (y[i] - b);
    });
    return { beta: xy / yy, r: xy / Math.sqrt(xx * yy) };
  }
  function spsFlip(prices) {
    // OLS residuals on SPY with the beta estimated through t-1.
    const ret = prices.map((a) => a.slice(1).map((x, i) => x / a[i] - 1)),
      market = ret[0];
    const res = ret
      .slice(1)
      .map((x) =>
        x
          .slice(126)
          .map(
            (v, i) =>
              v -
              market[i + 126] *
                spsCorr(x.slice(i, i + 126), market.slice(i, i + 126)).beta,
          ),
      );
    const counts = [];
    for (let t = 20; t <= res[0].length; t++) {
      const c = [];
      res.forEach((x, i) =>
        res
          .slice(0, i)
          .forEach((y) =>
            c.push(spsCorr(x.slice(t - 20, t), y.slice(t - 20, t)).r),
          ),
      );
      if (c.some((v) => !finite(v))) return null;
      counts.push(c);
    }
    const flips = counts
      .slice(5)
      .map((x, i) => x.filter((v, j) => v > 0.15 && counts[i][j] < -0.15).length);
    // Require a quiet interval to remove dependency on pre-window cooldown.
    let last = -Infinity,
      known = false,
      quiet = 0;
    for (let i = 1; i < flips.length; i++) {
      if (flips[i] >= 2 && flips[i - 1] < 2) {
        if (known && i - last > 20) last = i;
        quiet = 0;
      } else if (++quiet >= 20) known = true;
    }
    if (!known || flips.length < 31) return null;
    return [flips.at(-1), Math.max(0, 10 - (flips.length - 1 - last))];
  }
  function spsState(assets, macro) {
    const get = (s) => assets.find((x) => x.symbol === s);
    const bars = (a) =>
      a?.series?.filter(
        (x) =>
          x.date <= a.analytics_asof &&
          x.close > 0 &&
          finite(x.close) &&
          (!a.analytics_partial || x.date < a.analytics_asof),
      ) || [];
    const spy = get("SPY"),
      dates = bars(spy).map((x) => x.date);
    const aligned = (s, n) => {
      const a = get(s),
        b = bars(a).slice(-n);
      if (
        !a?.analytics_basis?.includes("adjusted daily close") ||
        b.length !== n ||
        dates.length < n ||
        !b.every((v, i) => v.date === dates.at(i - n))
      )
        return null;
      return b.map((x) => x.close);
    };
    const date = dates.at(-1),
      signals = [];
    const add = (name, value, info, asof = date) =>
      signals.push([name, value ?? "資料不足", info, value == null ? "—" : asof]);
    const p = aligned("SPY", 200),
      price = p?.at(-1),
      ma = p && avg(p);
    let gap = null,
      draw = null,
      er = null,
      vd = null;
    if (p) {
      gap = price / ma - 1;
      draw = price / Math.max(...p.slice(-63)) - 1;
      const path = p.slice(-11),
        dist = path
          .slice(1)
          .reduce((s, x, i) => s + Math.abs(Math.log(x / path[i])), 0);
      if (dist > 0) {
        er = Math.abs(Math.log(price / p.at(-11))) / dist;
        vd = draw <= -0.05 + 1e-12 && er <= 0.35;
      }
    }
    const sectors = spsSectors.map((x) => aligned(x, 201));
    let breadth = null,
      change = null,
      below = null,
      flip = null;
    if (sectors.every(Boolean)) {
      const before = sectors.filter(
        (x) => x.at(-2) > avg(x.slice(0, 200)),
      ).length;
      breadth = sectors.filter((x) => x.at(-1) > avg(x.slice(1))).length;
      below = sectors.filter((x) => x.at(-1) < avg(x.slice(1))).length;
      change =
        before +
        " → " +
        breadth +
        (before >= 5 && breadth <= 4 ? " · 新觸發" : " · 無新觸發");
      const n = Math.min(dates.length, 400),
        all = ["SPY", ...spsSectors].map((s) => aligned(s, n));
      if (n >= 184 && all.every(Boolean)) flip = spsFlip(all);
    }
    add(
      "VD1　高波幅候選",
      null,
      "SPY 低於年線兼 VIX > VIX3M。公開源未接波幅指數，完整評分未核實。",
    );
    add(
      "VD2　廣度轉弱",
      change,
      "九板塊站上年線嘅數目由至少 5 跌到 4 或以下。只記穿越日，觀察期 14 日。",
    );
    add(
      "VD3　14 日預測",
      null,
      "SPY RV10 同 VIX 模型。20% 係年化波幅警戒線，未接核實預測。",
    );
    add(
      "VD4　年線下板塊",
      below == null ? null : below + " / 9",
      "九個原有板塊 ETF 低於各自 200 日線嘅數目。",
    );
    const momentum = spsMomentum.map((s) => aligned(s, 30));
    const ranks = momentum.every(Boolean)
      ? momentum.map(
          (x) =>
            x.filter((v) => v < x.at(-1)).length +
            (1 + x.filter((v) => v === x.at(-1)).length) / 2,
        )
      : null;
    add(
      "VD5　動能廣度",
      ranks ? ranks.filter((x) => x > 18).length + " / 4" : null,
      "MTUM、SPMO、XMMO、PDP 近 30 日排名嚴格高於 60%。SCS 放行要求至少 3 隻。",
    );
    const series = (id) =>
      new Map(
        (macro?.series?.find((x) => x.id === id)?.observations || [])
          .filter((x) => finite(x.value))
          .map((x) => [x.date, x.value]),
      );
    const bp = (x) => (x > 0 ? "+" : "") + x + " bp";
    const lag = (id) => {
      const m = series(id),
        i = dates.findLastIndex((d) => m.has(d));
      if (i < 0) return [];
      if (i < 20 || !m.has(dates[i - 20]))
        return [dates[i], m.get(dates[i]), null];
      return [
        dates[i],
        m.get(dates[i]),
        Math.round(100 * (m.get(dates[i]) - m.get(dates[i - 20]))),
      ];
    };
    const [two, twoRate, step] = lag("DGS2"),
      [ten, rate, delta] = lag("DGS10");
    add(
      "VD6　兩年債息",
      two
        ? twoRate.toFixed(2) + "% · " + (step == null ? "20日缺值" : bp(step))
        : null,
      "美國兩年期國債息相隔 20 個 SPY 交易日嘅變動。",
      two,
    );
    const sofr = series("SOFR"),
      iorb = series("IORB");
    const spread = dates.map((d) =>
      sofr.has(d) && iorb.has(d)
        ? Math.round((sofr.get(d) - iorb.get(d)) * 100)
        : null,
    );
    const j = spread.findLastIndex(finite);
    for (const l of [5, 0]) {
      const val = (i) =>
        finite(spread[i]) && finite(spread[i - l])
          ? spread[i] - (l ? spread[i - l] : 0)
          : null;
      const v = val(j),
        prev = val(j - 1);
      add(
        l ? "VD7　息差擴闊" : "VD8　融資息差",
        finite(v)
          ? bp(v) +
              (prev == null
                ? " · 前值缺失"
                : prev < 5 && v >= 5
                  ? " · 新觸發"
                  : " · 無新觸發")
          : null,
        (l ? "SOFR − IORB 相隔五個交易日嘅變動" : "SOFR − IORB 水平") +
          "，由低於 +5 bp 升至至少 +5 bp。",
        dates[j],
      );
    }
    add(
      "VD9　十年債息",
      ten
        ? rate.toFixed(2) + "% · " + (delta == null ? "20日缺值" : bp(delta))
        : null,
      "十年期水平同 20 日變動分開睇，未設單一門檻。",
      ten,
    );
    add(
      "VD10　板塊共振",
      flip
        ? flip[0] + " 對 · " + (flip[1] ? "停開餘 " + flip[1] + " 日" : "無停開")
        : null,
      "36 對板塊扣除 SPY 後嘅 20 日相關，由五日前低於 −0.15 轉到高於 +0.15。首次達兩對，冷卻超過 20 日，之後 10 日屬 SCS 停開期。",
    );
    add(
      "VD11　跌後打橫",
      vd == null ? null : (vd ? "符合" : "未符合") + " · ER " + er.toFixed(2),
      "SPY 距 63 日最高收市回落至少 5%，10 日淨對數變幅絕對值 ÷ 每日絕對對數變幅總和 ≤ 0.35。",
    );
    return { date, gap, price, ma, draw, er, vd, below, signals, p };
  }
  const spsHeader =
    "entry,expiry,strategy,spx_state,short_strike,long_strike,credit_points,fee_usd,settlement";
  function spsLedger(csv, today) {
    const lines = csv.trim().split(/\r?\n/);
    if (lines.shift() !== spsHeader || !lines.length)
      throw Error("請用指定欄名，並加入已結算紀錄。");
    const seen = new Set(),
      book = { A: [], B: [] };
    function validDate(d) {
      return (
        /^\d{4}-\d\d-\d\d$/.test(d) &&
        Number.isFinite(Date.parse(d)) &&
        new Date(d).toISOString().startsWith(d) &&
        ![0, 6].includes(new Date(d).getUTCDay())
      );
    }
    lines.forEach((line, i) => {
      const a = line.split(",").map((x) => x.trim()),
        [d, f, k, s] = a,
        [hi, lo, cr, fee, settle] = a.slice(4).map(Number);
      const w = s === "UP" ? 15 : k === "A" ? 5 : 10;
      if (
        a.length !== 9 ||
        !["A", "B"].includes(k) ||
        !["UP", "DOWN"].includes(s) ||
        !validDate(d) ||
        !validDate(f) ||
        d <= "2026-12-13" ||
        f <= d ||
        f > today ||
        Date.parse(f) - Date.parse(d) > 5 * 864e5 ||
        seen.has(k + d) ||
        !a.slice(4).every((x) => /^\d+(\.\d+)?$/.test(x) && finite(+x)) ||
        Math.abs(hi - lo - w) > 1e-7 ||
        lo <= 0 ||
        settle <= 0 ||
        cr <= 0 ||
        cr >= w
      )
        throw Error("第 " + (i + 2) + " 行格式、日期、重複入場或翼距有誤。");
      seen.add(k + d);
      book[k].push({
        d,
        f,
        pnl:
          Math.round(
            100 * ((cr - Math.min(w, Math.max(0, hi - settle))) * 100 - fee),
          ) / 100,
      });
    });
    for (const trades of Object.values(book)) {
      trades.sort((a, b) => a.d.localeCompare(b.d));
      if (trades.some((t, i) => i && trades[i - 1].f > t.d))
        throw Error("上張未到期前已跨日再開，請核對 1 DTE。");
    }
    return book;
  }
  let spsBook = null,
    spsVersion = 0;
  function spsTable(host, headers, body) {
    const wrap = el("div", null, "scroller"),
      table = el("table"),
      head = el("thead"),
      tr = el("tr"),
      tb = el("tbody");
    headers.forEach((h) => tr.append(el("th", h)));
    head.append(tr);
    body.forEach((r) => {
      const row = el("tr");
      r.forEach((v) => row.append(el("td", v)));
      tb.append(row);
    });
    table.append(head, tb);
    wrap.append(table);
    host.append(wrap);
  }
  function spsMoney(v) {
    return finite(v)
      ? v.toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })
      : "—";
  }
  function spsForward() {
    const host = $("sps-log");
    clear(host);
    const report = ["A", "B"].map((k) => {
      const g = spsBook?.[k];
      if (!g?.length) return [k, "未有核實樣本", "—", "—", "—", "—"];
      let sum = 0,
        peak = 0,
        dd = 0;
      for (const t of g) {
        sum += t.pnl;
        peak = Math.max(peak, sum);
        dd = Math.max(dd, peak - sum);
      }
      return [
        k,
        g.at(-1).f,
        g.length,
        spsMoney(sum),
        spsMoney(dd),
        pct(g.filter((t) => t.pnl > 0).length / g.length),
      ];
    });
    spsTable(
      host,
      ["策略", "最近結算", "筆數", "淨損益 USD", "最大回撤", "勝率"],
      report,
    );
  }
  function spsBacktest() {
    const host = $("sps-matrix");
    clear(host);
    const block = spsHistory[$("sps-window").value];
    spsTable(
      host,
      [
        "組合",
        "上 / 下翼距",
        "筆數",
        "淨損益 USD",
        "每筆平均",
        "最大回撤",
        "最差一筆",
        "大跌覆蓋",
      ],
      block.map(([k, n, p, e, m, w, r, t], i) => [
        k,
        ["15 / 5", "15 / 10", "10 / 10", "5 / 5", "15 / 15"][i],
        n,
        spsMoney(p),
        spsMoney(e),
        spsMoney(m),
        spsMoney(w),
        r + " / " + t,
      ]),
    );
  }
  function spsBoot() {
    for (const k of Object.keys(spsHistory))
      $("sps-window").add(new Option(k, k));
    $("sps-window").onchange = spsBacktest;
    spsBacktest();
    spsForward();
    $("sps-csv").onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        if (file.size > 500000) throw Error("檔案太大");
        const day = new Intl.DateTimeFormat("sv-SE", {
          timeZone: "America/New_York",
        }).format(new Date());
        spsBook = spsLedger(await file.text(), day);
        spsForward();
        $("sps-msg").textContent = "已按本機檔計算，未經獨立核實。";
      } catch (err) {
        $("sps-msg").textContent = "未載入，保留原有結果。" + err.message;
      }
      e.target.value = "";
    };
    $("sps-template").onclick = () => {
      const a = el("a");
      a.download = "sps_forward.csv";
      a.href = URL.createObjectURL(
        new Blob([spsHeader + "\n"], { type: "text/csv" }),
      );
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    };
  }
  async function renderSps() {
    const seq = ++spsVersion,
      assets = rows.filter((a) =>
        ["SPY", ...spsSectors, ...spsMomentum].includes(a.symbol),
      );
    $("sps-status").textContent = "核對收市資料中…";
    await Promise.all(assets.map(ensureSeries));
    if (seq !== spsVersion || active !== "sps") return;
    const x = spsState(assets, context?.macro),
      host = $("sps-signals");
    clear(host);
    $("sps-status").textContent = x.date
      ? "SPY 收市 · " +
        x.date +
        (Date.now() - Date.parse(x.date) > 4 * 864e5 ? " · 舊資料" : "")
      : "未取得完整收市資料";
    $("sps-state").textContent =
      x.gap == null
        ? "資料不足"
        : (x.gap > 0 ? "年線上方" : x.gap < 0 ? "年線下方" : "年線持平") +
          " · " +
          pct(x.gap);
    $("sps-desc").textContent = x.ma
      ? "SPY " +
        spsMoney(x.price) +
        "　／　SMA200 " +
        spsMoney(x.ma) +
        "　／　63 日回撤 " +
        pct(x.draw)
      : "需要 200 日完整調整收市價";
    $("sps-vd").textContent =
      x.vd == null ? "待核實" : x.vd ? "符合跌後打橫" : "未符合跌後打橫";
    $("sps-breadth").textContent = x.below == null ? "—" : x.below + " / 9";
    x.signals.forEach(([name, val, info, asof]) => {
      const item = el("details"),
        top = el("summary");
      top.append(el("span", name), el("b", val), el("small", asof));
      item.append(top, el("p", info));
      host.append(item);
    });
    const svg = $("sps-chart");
    clear(svg);
    if (x.p) {
      const lo = Math.min(...x.p),
        hi = Math.max(...x.p),
        y = (v) => 84 - ((v - lo) * 78) / (hi - lo || 1);
      const path = sEl("polyline", {
        points: x.p.map((v, i) => [i * 2, y(v)].join(",")).join(" "),
        stroke: "currentColor",
        fill: "none",
        "stroke-width": 2,
      });
      svg.append(
        sEl("line", {
          x1: 0,
          x2: 398,
          y1: y(x.ma),
          y2: y(x.ma),
          stroke: "currentColor",
          "stroke-dasharray": "5 5",
          opacity: 0.5,
        }),
        path,
      );
    }
  }
  function render() {
    $("sps-view").hidden = active !== "sps";
    $("quote-strip").hidden = active === "sps";
    if (!data && active !== "watchlist" && active !== "sps") {
      $("market-view").hidden = true;
      return;
    }
    const info = views[active] || views.overview;
    $("page-title").textContent = info[0];
    $("eyebrow").textContent = info[1];
    $("subtitle").textContent = info[2];
    document.title = info[0] + " · 市場研究台";
    document.querySelectorAll("[data-tab]").forEach((n) => {
      if (n.dataset.tab === active) n.setAttribute("aria-current", "page");
      else n.removeAttribute("aria-current");
    });
    $("watch-count").textContent = watches.size || "";
    [
      "overview",
      "market-view",
      "macro-view",
      "compare-view",
      "coverage-view",
    ].forEach((id) => ($(id).hidden = true));
    const reboundLink = $("spy-rebound-link");
    if (reboundLink) reboundLink.hidden = active !== "watchlist";
    $("xly-ab").hidden = active !== "watchlist";
    $("sector-factor-study").hidden = active !== "watchlist";
    const weeklyOutlook = $("weekly-sector-outlook");
    if (weeklyOutlook) weeklyOutlook.hidden = active !== "watchlist";
    if (active === "watchlist") renderWeeklyOutlook();
    if (active === "sps") {
      renderSps().catch(() => { $("sps-status").textContent = "收市資料未能核實"; });
      return;
    }
    renderQuotes();
    if (active === "overview") {
      $("overview").hidden = false;
      renderOverview();
    } else if (active === "macro") {
      $("macro-view").hidden = false;
      renderMacro();
    } else if (active === "compare") {
      $("compare-view").hidden = false;
      renderCompare();
    } else if (active === "coverage") {
      $("coverage-view").hidden = false;
      renderCoverage();
    } else {
      $("market-view").hidden = false;
      if (active === "watchlist") renderXlyTracker();
      renderMarket(true);
    }
  }
  function route() {
    active = location.hash.slice(1);
    if (!views[active]) active = "overview";
    page = 0;
    render();
    if (active === "watchlist") refreshXlyTracker();
  }
  async function load() {
    if (loading) return;
    if (active === "watchlist") refreshXlyTracker();
    loading = true;
    $("refresh").disabled = true;
    $("connection").textContent = "更新中";
    try {
      const response = await fetch("./data/latest.json", { cache: "no-store" });
      if (!response.ok) throw Error("HTTP " + response.status);
      const next = await response.json();
      if (
        next.schema_version !== 1 ||
        !Array.isArray(next.markets) ||
        !next.generated_at
      )
        throw Error("INVALID_SCHEMA");
      data = next;
      rows = next.markets.filter((a) => typeof a.symbol === "string");
      priceCache.clear();
      relativeCache.clear();
      intradayCache.clear();
      context = next.context?.macro ? next.context : null;
      if (!context) {
        try {
          const c = await fetch("./data/context.json", { cache: "no-store" });
          if (c.ok) context = await c.json();
        } catch {}
      }
      const lag = Date.now() - Date.parse(data.generated_at);
      $("connection").textContent =
        lag > 5 * 3600000
          ? "快照較舊"
          : ["OK", "COMPLETE"].includes(data.status)
            ? "自動資料已載入"
            : "部分覆蓋";
      $("connection").className =
        "status " +
        (lag > 5 * 3600000 || !["OK", "COMPLETE"].includes(data.status)
          ? "warn"
          : "good");
      $("collected-at").textContent = hkTime(data.generated_at);
      $("footer-time").textContent = "公開快照 · " + hkTime(data.generated_at);
      $("update-note").textContent =
        data.cadence || "定時收集，價格時點逐行顯示";
      $("notice").hidden = lag <= 5 * 3600000;
      $("notice").textContent =
        "最近公開快照已超過5小時，請查看 GitHub 收集記錄；以下仍顯示原日期。";
      clear($("asset-options"));
      rows.forEach((a) => {
        const o = el("option");
        o.value = a.symbol;
        o.label = a.name || a.symbol;
        $("asset-options").append(o);
      });
      render();
    } catch (error) {
      $("connection").textContent = "暫未更新";
      $("connection").className = "status warn";
      $("notice").hidden = false;
      $("notice").textContent = data
        ? "新快照暫未取得，保留上次已載入資料。"
        : "公開快照尚未載入，請稍後刷新或查看 GitHub Actions。";
    } finally {
      loading = false;
      $("refresh").disabled = false;
    }
  }
  // Exercise the exact browser calculation functions in Node without booting a DOM.
  if (typeof module === "object" && module.exports) {
    module.exports = {
      spsState, spsLedger, spsHeader, spsHistory, spsFlip,
      paired,
      commonChart,
      trackerRows,
      weeklyOutlookStage,
      setAssets(assets) {
        rows = assets;
        priceCache.clear();
        relativeCache.clear();
        intradayCache.clear();
      },
    };
    return;
  }
  spsBoot();
  $("theme").addEventListener("click", () => {
    const theme =
      document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    saveLocal("wml-theme-v1", theme);
  });
  document.documentElement.dataset.theme = loadLocal("wml-theme-v1", "light");
  $("refresh").addEventListener("click", load);
  window.addEventListener("hashchange", route);
  for (const id of [
    "market-search",
    "sort",
    "benchmark",
    "trend-filter",
    "sector-filter",
  ])
    $(id).addEventListener(id === "market-search" ? "input" : "change", () => {
      page = 0;
      renderMarket();
    });
  $("prev-page").addEventListener("click", () => {
    page = Math.max(0, page - 1);
    renderMarket();
  });
  $("next-page").addEventListener("click", () => {
    page++;
    renderMarket();
  });
  $("add-compare").addEventListener("click", () => {
    addCompare($("compare-input").value);
    $("compare-input").value = "";
  });
  $("compare-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("add-compare").click();
  });
  $("compare-range").addEventListener("change", renderCompare);
  $("compare-frequency").addEventListener("change", () => {
    const label = $("compare-frequency").value === "15m" ? "bars" : "觀測日";
    for (const o of $("compare-range").options)
      o.textContent = `最近 ${o.value} 個共同${label}`;
    renderCompare();
  });
  $("asset-detail").addEventListener("click", (e) => {
    if (e.target === $("asset-detail")) $("asset-detail").close();
  });
  $("export-chart").addEventListener("click", async () => {
    const svg = $("compare-chart").querySelector("svg");
    if (!svg) return;
    const clone = svg.cloneNode(true),
      styles = getComputedStyle(document.documentElement);
    clone.querySelectorAll("*").forEach((n) => {
      for (const attr of ["stroke", "fill"]) {
        const v = n.getAttribute(attr);
        const m = v?.match(/^var\((--[^)]+)\)$/);
        if (m) n.setAttribute(attr, styles.getPropertyValue(m[1]).trim());
      }
      if (n.tagName === "text") {
        n.setAttribute("fill", styles.getPropertyValue("--muted").trim());
        n.setAttribute("font-family", "sans-serif");
        n.setAttribute("font-size", "10");
      }
      if (n.tagName === "path") {
        n.setAttribute("fill", "none");
        n.setAttribute("stroke-width", "2");
      }
      if (n.tagName === "line")
        n.setAttribute("stroke", styles.getPropertyValue("--line").trim());
    });
    clone.setAttribute("xmlns", svgNS);
    const blob = new Blob([new XMLSerializer().serializeToString(clone)], {
      type: "image/svg+xml",
    });
    const url = URL.createObjectURL(blob),
      img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = 1960;
      canvas.height = 900;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = styles.getPropertyValue("--panel").trim();
      ctx.fillRect(0, 0, 1960, 900);
      ctx.drawImage(img, 0, 0, 1960, 720);
      let legendX = 35,
        legendY = 755;
      ctx.font = "22px sans-serif";
      selected
        .map(findAsset)
        .filter(Boolean)
        .forEach((a, i) => {
          const width = ctx.measureText(a.symbol).width + 62;
          if (legendX + width > 1900) {
            legendX = 35;
            legendY += 35;
          }
          ctx.fillStyle = colors[i % colors.length];
          ctx.fillRect(legendX, legendY - 14, 21, 5);
          ctx.fillStyle = styles.getPropertyValue("--ink").trim();
          ctx.fillText(a.symbol, legendX + 30, legendY);
          legendX += width;
        });
      ctx.font = "17px sans-serif";
      let line = "",
        lineY = legendY + 38;
      for (const char of $("compare-note").textContent) {
        if (ctx.measureText(line + char).width > 1890) {
          ctx.fillText(line, 35, lineY);
          line = "";
          lineY += 25;
        }
        line += char;
      }
      ctx.fillText(line, 35, lineY);
      canvas.toBlob((out) => {
        if (!out) return;
        const download = URL.createObjectURL(out),
          a = el("a");
        a.href = download;
        a.download = "william-market-comparison.png";
        a.click();
        setTimeout(() => URL.revokeObjectURL(download), 1000);
      });
      URL.revokeObjectURL(url);
    };
    img.src = url;
  });
  route();
  load();
  setInterval(() => {
    if (document.hidden) return;
    if (active === "watchlist") renderWeeklyOutlook();
    load();
  }, 60000);
})();
