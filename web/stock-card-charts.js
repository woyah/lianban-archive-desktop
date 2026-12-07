(function (root) {
  "use strict";
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char]));
  const number = value => Number(value).toFixed(2);
  const percent = value => `${value > 0 ? "+" : ""}${number(value)}%`;

  function chartHTML(data) {
    if (!(data?.previous_close > 0)) return '<p class="card-chart-empty">暂无可用价格参考，无法绘图</p>';
    const points = (data.points || []).filter(point => Number.isFinite(point.price) && Number.isFinite(point.slot));
    const history = data.auction?.history;
    const historyPoints = (history?.points || []).filter(point => Number.isFinite(point.price) && /^09:(1[5-9]|2[0-4]):[0-5]\d$|^09:25:00$/.test(point.time));
    const actual = data.auction?.points?.find(point => point.time === "09:25");
    const final = historyPoints.find(point => point.time === "09:25:00");
    const auction = actual || (final ? {...final, time: "09:25", volume: final.matched_volume, amount: final.matched_volume * final.price} : null);
    const auctionPoints = historyPoints.length ? historyPoints : auction ? [auction] : [];
    if (!points.length && !auctionPoints.length) return '<p class="card-chart-empty">竞价与分时暂无数据</p>';
    const change = price => (price / data.previous_close - 1) * 100;
    const limit = /^(30|68)/.test(data.stock?.code) ? 20.05 : /ST/i.test(data.stock?.name || "") ? 5.05 : 10.05;
    const largest = Math.max(limit, ...[...points, ...auctionPoints].flatMap(point => [Math.abs(change(point.price)), point.average > 0 ? Math.abs(change(point.average)) : 0]));
    const extent = largest > limit ? Math.ceil(largest) : limit;
    const x = slot => 146 + slot / 240 * 220;
    const auctionX = time => {
      const [h, m, sec = 0] = time.split(":").map(Number);
      return 32 + ((h * 60 + m - 555) * 60 + sec) / 600 * 108;
    };
    const y = price => 18 + (extent - change(price)) / (extent * 2) * 152;
    const path = key => {
      let previous = null;
      return points.map(point => {
        if (!(point[key] > 0)) { previous = null; return ""; }
        const move = previous === null || point.slot - previous > 1;
        previous = point.slot;
        return `${move ? "M" : "L"}${number(x(point.slot))},${number(y(point[key]))}`;
      }).join(" ");
    };
    const volumes = points.map(point => {
      const includesAuction = auction && point.volume >= auction.volume && (point.includes_auction === true || point.time === "09:30" && Number.isFinite(point.amount) && point.amount + 0.1 >= auction.amount);
      return {...point, volume: includesAuction ? Math.max(0, point.volume - auction.volume) : point.volume};
    });
    const maxVolume = Math.max(1, auction?.volume || 0, ...volumes.map(point => point.volume || 0));
    const bar = (xx, point, label, className = "") => Number.isFinite(point.volume) ? `<rect x="${number(xx - .5)}" y="${number(222 - point.volume / maxVolume * 43)}" width="1" height="${number(point.volume / maxVolume * 43)}" class="card-chart-volume ${className}"><title>${label} ${number(point.volume / 100)} 手</title></rect>` : "";
    const last = points.at(-1), ticks = [-1, -.75, -.5, -.25, 0, .25, .5, .75, 1];
    const auctionPath = auctionPoints.map((point, i) => `${i ? "L" : "M"}${number(auctionX(point.time))},${number(y(point.price))}`).join(" ");
    const matchedMax = Math.max(1, ...historyPoints.map(point => point.matched_volume || 0));
    const unmatchedMax = Math.max(1, ...historyPoints.map(point => point.unmatched_volume || 0));
    const auctionVolumes = historyPoints.map(point => {
      const xx = number(auctionX(point.time) - .35), matched = Number.isFinite(point.matched_volume) ? point.matched_volume / matchedMax * 21 : null;
      const unmatched = Number.isFinite(point.unmatched_volume) ? point.unmatched_volume / unmatchedMax * 21 : null;
      return `${matched === null ? "" : `<rect x="${xx}" y="${number(222 - matched)}" width=".7" height="${number(matched)}" class="card-chart-volume card-chart-match-volume"><title>${escape(point.time)} 匹配量 ${number(point.matched_volume / 100)} 手</title></rect>`}${unmatched === null ? "" : `<rect x="${xx}" y="175" width=".7" height="${number(unmatched)}" class="card-chart-volume card-chart-unmatched-${point.unmatched_side === "sell" ? "sell" : "buy"}"><title>${escape(point.time)} 未匹配${point.unmatched_side === "sell" ? "卖" : "买"}量 ${number(point.unmatched_volume / 100)} 手</title></rect>`}`;
    }).join("");
    return `<div class="card-chart-quotes"><span>${auction ? `竞价 <b>${percent(change(auction.price))}</b>` : "竞价暂无数据"}</span><span>${last ? `${escape(last.time)} <b>${percent(change(last.price))}</b>` : "分时暂无数据"}</span></div>
      <svg class="card-chart-svg" viewBox="0 0 400 244" role="img" aria-label="${escape(data.stock?.name || data.stock?.code)}，${escape(data.date)}竞价与分时，左侧价格、右侧涨幅，下方成交量">
        <rect x="32" y="18" width="110" height="206" class="card-chart-auction-zone"/>
        <rect x="363.25" y="18" width="2.75" height="206" class="card-chart-auction-zone"/>
        ${ticks.map(tick => {
          const yy = 94 - tick * 76, cls = tick > 0 ? "up" : tick < 0 ? "down" : "flat";
          return `<path d="M32 ${number(yy)}H366" class="card-chart-grid${tick === 0 ? " card-chart-zero" : ""}"/><text class="card-chart-axis ${cls}${Math.abs(tick) === .25 || Math.abs(tick) === .75 ? " card-chart-minor-label" : ""}" x="29" y="${number(yy + 3)}" text-anchor="end">${number(data.previous_close * (1 + tick * extent / 100))}</text><text class="card-chart-axis ${cls}${Math.abs(tick) === .25 || Math.abs(tick) === .75 ? " card-chart-minor-label" : ""}" x="369" y="${number(yy + 3)}">${percent(tick * extent)}</text>`;
        }).join("")}
        ${[86, 142, 256, 363.25].map(xx => `<path d="M${xx} 18V224" class="card-chart-divider"/>`).join("")}
        <path d="M32 18H366V224H32Z M32 174H366 M32 199H366" class="card-chart-frame"/>
        <path class="card-chart-average" d="${path("average")}"/>
        <path class="card-chart-price" d="${path("price")}"/>
        ${points.length === 1 ? `<circle cx="${number(x(points[0].slot))}" cy="${number(y(points[0].price))}" r="1.5" class="card-chart-single"/>` : ""}
        ${auctionPoints.length > 1 ? `<path class="card-chart-auction-line" d="${auctionPath}"/>` : '<text class="card-chart-gap" x="86" y="104" text-anchor="middle">竞价过程暂无数据</text>'}
        ${auction ? `<circle class="card-chart-auction" cx="${number(auctionX(auction.time))}" cy="${number(y(auction.price))}" r="2"><title>09:25 竞价 ${number(auction.price)} 元，${percent(change(auction.price))}</title></circle>${historyPoints.length ? "" : bar(auctionX(auction.time), auction, "09:25 撮合量", "card-chart-match-volume")}` : ""}
        ${auctionVolumes}${historyPoints.length && !history?.unmatched_available ? '<text class="card-chart-gap" x="86" y="188" text-anchor="middle">未匹配量暂无数据</text>' : ""}
        ${volumes.map((point, i) => bar(x(point.slot), point, `${escape(point.time)} 成交量`, point.price >= (i ? volumes[i - 1].price : data.previous_close) ? "card-chart-volume-up" : "card-chart-volume-down")).join("")}
        <text x="32" y="238" text-anchor="middle">09:15</text><text x="86" y="238" text-anchor="middle">09:20</text><text x="146" y="238" text-anchor="middle">09:30</text><text x="256" y="238" text-anchor="middle">11:30</text><text x="366" y="238" text-anchor="end">15:00</text>
      </svg>${data.status === "partial" || data.refresh_error ? `<p class="card-chart-status">${data.refresh_error ? "本次获取未完成，保留已有数据" : "部分分时"}</p>` : ""}${history?.refresh_error ? '<p class="card-chart-status">竞价过程刷新失败，保留已有记录</p>' : ""}`;
  }

  function adjacentDay(dates, day, step) {
    const calendar = [...new Set(dates)].sort();
    return step < 0 ? calendar.filter(date => date < day).at(-1) || "" : calendar.find(date => date > day) || "";
  }

  function createLoader(load, concurrency = 2) {
    let selected = "", generation = 0, active = 0;
    const cache = new Map(), queue = [];
    const pump = () => {
      while (active < concurrency && queue.length) {
        const job = queue.shift();
        active++;
        const current = () => generation === job.generation;
        const discard = () => { if (cache.get(job.key) === job.entry) cache.delete(job.key); };
        (async () => {
          try {
            const data = await load(job.day, job.code, current, job.retry);
            if (!data) { discard(); job.resolve(null); return; }
            if (data && (data.date !== job.day || data.stock?.code !== job.code)) throw new Error("返回数据与所选交易日或股票不符");
            job.entry.live = Boolean(data?.provisional || data?.needs_refresh || !data?.points?.length);
            job.entry.finished = Date.now();
            job.resolve(data);
          } catch (error) { discard(); job.reject(error); }
          finally { active--; pump(); }
        })();
      }
    };
    return {
      select(day) {
        if (selected === day) return;
        selected = day; generation++;
        for (const job of queue.splice(0)) { cache.delete(job.key); job.resolve(null); }
      },
      get(code, retry = false, day = selected) {
        const key = `${day}|${code}`, cached = cache.get(key);
        if (cached && !cached.finished && cached.generation === generation) return cached.promise;
        if (!retry && cached?.finished && !(cached.live && Date.now() - cached.finished > 60000)) return cached.promise;
        let resolve, reject;
        const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
        const entry = {promise, generation};
        cache.set(key, entry);
        // Bound retained historical charts without disturbing in-flight requests.
        if (cache.size > 200) for (const [oldKey, old] of cache) {
          if (old.finished) { cache.delete(oldKey); break; }
        }
        queue.push({key, day, code, generation, entry, resolve, reject, retry});
        pump();
        return promise;
      },
    };
  }

  if (typeof module === "object" && module.exports) module.exports = {chartHTML, createLoader, adjacentDay};
  if (!root.document) return;

  let loader, observer, container, selectedDay = "", rowsByCode = new Map(), revision = 0, calendar = [], dialogRevision = 0, dialogNode = null;
  const loaded = new WeakMap();
  const heading = (row, day) => `<div class="card-chart-heading"><span>竞价＋分时</span><time>${escape(day)}</time></div><div class="card-chart-dates"><button type="button" data-card-chart-step="-1"${adjacentDay(calendar, day, -1) ? "" : " disabled"} aria-label="查看${escape(row.name)}前一交易日的竞价分时">‹ 前一日</button><button type="button" data-card-chart-step="1"${adjacentDay(calendar, day, 1) ? "" : " disabled"} aria-label="查看${escape(row.name)}后一交易日的竞价分时">后一日 ›</button></div>`;
  const placeholder = (row, day) => `${heading(row, day)}<button type="button" class="card-chart-open" aria-label="加载${escape(row.name)}的竞价与分时"><span class="card-chart-empty">进入视野后加载</span></button>`;
  const visible = node => { const box = node.getBoundingClientRect(); return box.bottom > 0 && box.top < root.innerHeight && box.right > 0 && box.left < root.innerWidth; };

  async function show(node, retry = false) {
    const day = node.dataset.cardChartDate, token = revision, code = node.dataset.cardChartCode, row = rowsByCode.get(code);
    if (!row || !day || loaded.get(node)?.loading) return;
    const previous = loaded.get(node)?.data;
    loaded.set(node, {loading: true, data: previous});
    const current = () => token === revision && day === node.dataset.cardChartDate && node.isConnected;
    node.setAttribute("aria-busy", "true");
    if (!node.querySelector("svg")) node.innerHTML = `${heading(row, day)}<span class="card-chart-empty">正在读取竞价与分时…</span>`;
    try {
      const data = await loader.get(code, retry, day);
      if (!current()) return;
      if (!data) throw new Error("读取已中断，请重试");
      loaded.set(node, {data});
      node.innerHTML = `${heading(row, day)}<button type="button" class="card-chart-open" aria-label="放大${escape(row.name)}在${escape(day)}的竞价与分时" title="点击放大">${chartHTML(data)}</button><div class="card-chart-actions"><span>黑线竞价 · 青线价格 · 黄线均价</span><button type="button" data-card-chart-retry aria-label="重新获取${escape(row.name)}的分时">刷新</button></div>`;
    } catch (error) {
      if (!current()) return;
      loaded.set(node, {error, data: previous});
      if (previous) {
        node.querySelector(".card-chart-status")?.remove();
        node.insertAdjacentHTML("beforeend", `<p class="card-chart-status">刷新失败，保留已有图表。${escape(error.message)}</p>`);
      } else node.innerHTML = `${heading(row, day)}<p class="card-chart-empty">${escape(error.message || "读取失败")}</p><button type="button" data-card-chart-retry>重试</button>`;
    } finally {
      if (current()) node.setAttribute("aria-busy", "false");
    }
  }

  async function changeDay(node, step, reopen = false) {
    const next = adjacentDay(calendar, node.dataset.cardChartDate, step);
    if (!next) return;
    node.dataset.cardChartDate = next;
    loaded.delete(node);
    node.innerHTML = placeholder(rowsByCode.get(node.dataset.cardChartCode), next);
    const dialog = root.document.getElementById("card-chart-dialog");
    const ticket = ++dialogRevision, mountedRevision = revision;
    if (reopen && dialog?.open) {
      dialog.querySelector("header p").textContent = `${next} · 竞价与分时`;
      dialog.querySelector(".card-chart-dialog-dates time").textContent = next;
      dialog.querySelector(".card-chart-large").innerHTML = '<p class="card-chart-empty">正在读取竞价与分时…</p>';
      dialog.querySelector(".card-chart-source").textContent = "";
      dialog.querySelector(".card-chart-reading").textContent = `正在读取 ${next}…`;
      dialog.querySelectorAll("[data-dialog-chart-step]").forEach(button => { button.disabled = true; });
    }
    await show(node);
    if (reopen && dialog?.open && dialogNode === node && ticket === dialogRevision && mountedRevision === revision && node.isConnected && node.dataset.cardChartDate === next) {
      if (loaded.get(node)?.data) openChart(node);
      else {
        dialog.querySelector(".card-chart-reading").textContent = `未能读取 ${next}，请在卡片中重试。`;
        dialog.querySelectorAll("[data-dialog-chart-step]").forEach(button => { button.disabled = !adjacentDay(calendar, next, Number(button.dataset.dialogChartStep)); });
      }
    }
  }

  function openChart(node) {
    const data = loaded.get(node)?.data;
    if (!data) { show(node, true); return; }
    dialogNode = node;
    dialogRevision++;
    let dialog = root.document.getElementById("card-chart-dialog");
    if (!dialog) {
      dialog = root.document.createElement("dialog");
      dialog.id = "card-chart-dialog";
      dialog.className = "card-chart-dialog";
      dialog.setAttribute("aria-labelledby", "card-chart-dialog-title");
      root.document.body.append(dialog);
      dialog.addEventListener("close", () => { dialogRevision++; dialogNode = null; });
      dialog.addEventListener("click", event => {
        if (event.target.closest("[data-close-card-chart]")) dialog.close();
        if (event.target === dialog) {
          const box = dialog.getBoundingClientRect();
          if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
        }
      });
    }
    dialog.innerHTML = `<header><div><h2 id="card-chart-dialog-title">${escape(data.stock.name || data.stock.code)} <small>${escape(data.stock.code)}</small></h2><p>${escape(data.date)} · 竞价与分时</p></div><button type="button" data-close-card-chart aria-label="关闭分时大图">关闭</button></header><div class="card-chart-dialog-dates"><button type="button" data-dialog-chart-step="-1"${adjacentDay(calendar, data.date, -1) ? "" : " disabled"}>‹ 前一交易日</button><time>${escape(data.date)}</time><button type="button" data-dialog-chart-step="1"${adjacentDay(calendar, data.date, 1) ? "" : " disabled"}>后一交易日 ›</button></div><div class="card-chart-large">${chartHTML(data)}</div><p class="card-chart-reading" aria-live="polite">移动到图上查看价格和成交量</p><p class="card-chart-disclosure">灰色区域为集合竞价时段；上柱为未匹配量（红买绿卖），下柱为匹配量，分别缩放。未取得的数据留空；来源无记录的时刻不补造。</p><p class="card-chart-source">${escape([data.source, data.note, data.auction?.note, data.auction?.history?.source, data.auction?.history?.note, data.auction?.history?.refresh_error, data.reference_basis].filter(Boolean).join(" · "))}</p>`;
    for (const button of dialog.querySelectorAll("[data-dialog-chart-step]")) button.addEventListener("click", () => changeDay(node, Number(button.dataset.dialogChartStep), true));
    const svg = dialog.querySelector("svg");
    svg?.addEventListener("pointermove", event => {
      const box = svg.getBoundingClientRect(), xx = (event.clientX - box.left) / box.width * 400;
      const auction = xx < 143;
      const slot = Math.max(0, Math.min(240, Math.round((xx - 146) / 220 * 240)));
      const auctionMinute = 555 + Math.max(0, Math.min(10, Math.round((xx - 32) / 108 * 10)));
      const clock = `${String(Math.floor(auctionMinute / 60)).padStart(2, "0")}:${String(auctionMinute % 60).padStart(2, "0")}`;
      const second = 555 * 60 + Math.max(0, Math.min(600, (xx - 32) / 108 * 600));
      const historyPoints = data.auction?.history?.points || [];
      const auctionPoint = historyPoints.reduce((nearest, point) => {
        const [hour, minute, sec = 0] = point.time.split(":").map(Number);
        const distance = Math.abs(hour * 3600 + minute * 60 + sec - second);
        return !nearest || distance < nearest.distance ? {point, distance} : nearest;
      }, null);
      const point = auction ? auctionPoint?.distance <= 10 ? auctionPoint.point : data.auction?.points?.find(p => p.time.slice(0, 5) === clock) : data.points?.find(p => p.slot === slot);
      let text = auction ? "竞价暂无数据" : "该分钟暂无数据";
      if (point) {
        const match = data.auction?.points?.find(p => p.time === "09:25");
        const combined = !auction && match && point.volume >= match.volume && (point.includes_auction === true || point.time === "09:30" && Number.isFinite(point.amount) && point.amount + 0.1 >= match.amount);
        const volume = combined ? point.volume - match.volume : point.volume;
        if (auction && Number.isFinite(point.matched_volume)) {
          text = `${point.time}　${number(point.price)} 元　${percent((point.price / data.previous_close - 1) * 100)}　匹配 ${number(point.matched_volume / 100)} 手${Number.isFinite(point.unmatched_volume) ? `　未匹配${point.unmatched_side === "sell" ? "卖" : "买"}量 ${number(point.unmatched_volume / 100)} 手` : "　未匹配量暂无数据"}`;
          dialog.querySelector(".card-chart-reading").textContent = text;
          return;
        }
        text = `${point.time}　${number(point.price)} 元　${percent((point.price / data.previous_close - 1) * 100)}${Number.isFinite(volume) ? `　${auction ? "撮合量" : "成交量"} ${number(volume / 100)} 手` : ""}`;
      }
      dialog.querySelector(".card-chart-reading").textContent = text;
    });
    if (!dialog.open) dialog.showModal();
  }

  root.StockCardCharts = {
    mount(area, day, rows, load, dates = []) {
      revision++; selectedDay = day || ""; container = area;
      calendar = dates;
      rowsByCode = new Map((rows || []).filter(row => !row.suspended).map(row => [row.code, row]));
      loader ||= createLoader((date, code, current, retry) => load(date, code, `card-chart-${date}-${code}`, current, {force: retry}));
      loader.select(selectedDay);
      observer?.disconnect();
      if (!day) return;
      observer ||= new IntersectionObserver(entries => entries.forEach(entry => {
        if (entry.isIntersecting) { observer.unobserve(entry.target); show(entry.target); }
      }), {rootMargin: "80px", threshold: 0.01});
      for (const card of area.querySelectorAll("[data-card-code]")) {
        const code = card.dataset.cardCode, row = rowsByCode.get(code);
        if (!row) continue;
        let node = card.querySelector("[data-card-chart-code]");
        if (!node) {
          node = root.document.createElement("section");
          node.className = "stock-card-chart";
          node.dataset.cardChartCode = code;
          node.dataset.cardChartDate = day;
          node.innerHTML = placeholder(row, day);
          card.insertBefore(node, card.querySelector(".stock-note-row"));
          node.addEventListener("click", event => {
            const step = event.target.closest("[data-card-chart-step]");
            if (step) changeDay(node, Number(step.dataset.cardChartStep));
            else if (event.target.closest("[data-card-chart-retry]")) show(node, true);
            else if (event.target.closest(".card-chart-open")) openChart(node);
          });
        }
        // Existing nodes also rejoin pending requests after subgroup sorting.
        loaded.delete(node);
        observer.observe(node);
      }
    },
  };
  root.setInterval(() => {
    if (root.document.hidden || !container || !selectedDay) return;
    for (const node of container.querySelectorAll("[data-card-chart-code]")) {
      const data = loaded.get(node)?.data;
      if (data && (data.provisional || data.needs_refresh) && visible(node)) show(node);
    }
  }, 60000);
})(typeof window === "undefined" ? globalThis : window);
