(function (root) {
  "use strict";
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char]));
  const number = value => Number(value).toFixed(2);
  const percent = value => `${value > 0 ? "+" : ""}${number(value)}%`;

  const AUCTION_START = 9 * 3600 + 15 * 60;
  const AUCTION_END = AUCTION_START + 600;
  const MODES = {auction: "竞价分时", day: "全天分时", overview: "竞价与分时"};
  const chartModes = auctionOnly => auctionOnly ? ["auction"] : ["auction", "day"];
  const positive = value => Number.isFinite(value) && value > 0;
  const quantity = value => Number.isFinite(value) && value >= 0;
  const changeAt = (price, previous) => (price / previous - 1) * 100;
  const direction = change => change > 0 ? "up" : change < 0 ? "down" : "flat";
  const lots = value => `${number(value / 100)} 手`;
  const volumeScaleLabel = value => {
    const hand = value / 100;
    return hand >= 10000 ? `${number(hand / 10000).replace(/\.00$/, ".0")} 万手`
      : `${number(hand).replace(/\.00$/, ".0")} 手`;
  };
  const clockSecond = clock => {
    const [hour, minute, second = 0] = clock.split(":").map(Number);
    return hour * 3600 + minute * 60 + second;
  };
  const auctionClock = second => {
    const minutes = Math.floor(second / 60);
    return `09:${minutes % 60}:${String(second % 60).padStart(2, "0")}`;
  };
  const unmatchedLabel = point => ({buy: "未匹配买量", sell: "未匹配卖量"}[point.unmatched_side] || "未匹配量");
  const hasUnmatchedVolume = ({actual, indicative}) => quantity(actual?.unmatched_volume) || indicative.some(point => quantity(point.unmatched_volume));
  const actualTrade = data => data.auction?.points?.find(point => point.time === "09:25" && positive(point.price));

  function withPreviousClose(data) {
    if (!data || positive(data.previous_close)) return data;
    const fromAuction = data.auction?.history?.previous_close;
    if (positive(fromAuction)) return {...data, previous_close: fromAuction, reference_basis: "竞价行情昨收"};
    const {close, pct_change: change} = data.stock || {};
    if (positive(close) && Number.isFinite(change) && change > -100) {
      return {...data, previous_close: Number(number(close / (1 + change / 100))), reference_basis: "按当日收盘价和涨幅推算昨收"};
    }
    return data;
  }

  function chartSamples(data) {
    const history = data.auction?.history;
    const process = (history?.points || []).filter(point => positive(point.price) &&
      /^09:(?:(?:1[5-9]|2[0-4]):[0-5]\d|25:00)$/.test(point.time));
    const final = process.find(point => point.time === "09:25:00" && point.kind !== "indicative");
    const actual = actualTrade(data) || (final && {
      ...final, time: "09:25", volume: final.matched_volume, amount: final.matched_volume * final.price,
    });
    const indicative = process.filter(point => point !== final);
    const points = (data.points || []).filter(point =>
      positive(point.price) && Number.isInteger(point.slot) && point.slot >= 0 && point.slot <= 240);
    let previous = null;
    const minutes = points.map(point => {
      const tradeIncluded = actual && quantity(actual.volume) && point.volume >= actual.volume &&
        (point.includes_auction === true || point.time === "09:30" && Number.isFinite(point.amount) && point.amount + 0.1 >= actual.amount);
      const afternoon = point.time >= "13:00";
      const sameSession = previous?.afternoon === afternoon;
      const move = !sameSession || point.slot - previous.slot > 1;
      const sample = {...point, afternoon, move,
        volume: tradeIncluded ? point.volume - actual.volume : point.volume,
        direction: direction(point.price - (previous?.price ?? data.previous_close)),
      };
      previous = sample;
      return sample;
    });
    return {history, actual, indicative, minutes};
  }

  function auctionChangeRate(data) {
    data = withPreviousClose(data);
    if (!positive(data?.previous_close)) return null;
    const {actual, indicative} = chartSamples(data);
    const opening = actual || indicative.at(-1);
    return positive(opening?.price) ? changeAt(opening.price, data.previous_close) : null;
  }

  async function auctionRates(day, rows, getData) {
    const rates = Object.create(null);
    await Promise.all((rows || []).filter(row => row?.code && !row.suspended).map(async row => {
      try {
        const data = await getData(String(row.code), row.date || day);
        rates[row.code] = auctionChangeRate(data);
      } catch {
        rates[row.code] = null;
      }
    }));
    return rates;
  }

  function chartLayout(mode, width, minutes) {
    const compact = mode === "overview" || mode === "auction-compact";
    const combined = mode !== "auction" && mode !== "auction-compact";
    const left = compact ? 39 : 49, right = width - (compact ? 43 : 57);
    const auctionShare = compact ? .28 : width < 500 ? .26 : .21;
    const split = combined ? left + (right - left) * auctionShare : right;
    // Sources with a 13:00 sample use the same slot as 11:30. Give it the next minute position.
    const afternoonOffset = combined && minutes.some(point => point.time === "13:00") ? 1 : 0;
    const minuteStep = (right - split) / (241 + afternoonOffset);
    const dayLeft = split + minuteStep;
    const auctionEnd = split - (combined ? 4 : 7);
    const priceTop = compact ? 13 : 22;
    const priceBottom = compact ? 111 : width < 500 ? 206 : 268;
    const volumeTop = priceBottom + (compact ? 7 : 12);
    const volumeBottom = volumeTop + (compact ? 52 : 111);
    const bandMiddle = volumeTop + (volumeBottom - volumeTop) / 2;
    const staggerAuctionTick = combined && split - left < 68;
    const height = volumeBottom + (compact ? 20 : 28) + (staggerAuctionTick ? 14 : 0);
    return {width, height, left, right, split, dayLeft, minuteStep, auctionEnd,
      afternoonOffset, priceTop, priceBottom, volumeTop, bandMiddle, volumeBottom, compact, combined, staggerAuctionTick,
      auctionX: time => left + (clockSecond(time) - AUCTION_START) / (AUCTION_END - AUCTION_START) * (auctionEnd - left),
      dayX: (slot, afternoon = slot > 120) => dayLeft + (slot + (afternoon ? afternoonOffset : 0)) * minuteStep,
    };
  }

  function priceScale(previous, prices, lines) {
    const radius = prices.reduce((max, price) => Math.max(max, Math.abs(price - previous)), 0);
    const target = Math.max(radius * 1.025, previous * .003, .01 * lines) / lines;
    const order = 10 ** Math.floor(Math.log10(target));
    const step = ([1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7.5, 8, 10].find(factor => factor * order >= target) || 10) * order;
    return {step, extent: step * lines};
  }

  function pricePath(points, x, y, key, name) {
    let path = "", count = 0;
    const dots = [];
    points.forEach((point, index) => {
      if (!positive(point[key])) { count = 0; return; }
      const xx = number(x(point)), yy = number(y(point[key]));
      const move = !count || point.move;
      const next = points[index + 1];
      path += `${move ? "M" : "L"}${xx},${yy} `;
      if (move && (!next || next.move || !positive(next[key]))) dots.push(`<circle cx="${xx}" cy="${yy}" r="1.45" class="${name}-dot"/>`);
      count++;
    });
    return `<path class="${name}" d="${path.trim()}"/>${dots.join("")}`;
  }

  function chartPlot(data, samples, mode, width) {
    const {actual, indicative, minutes} = samples;
    const layout = chartLayout(mode, width, minutes);
    const {compact, combined, height, left, right, split, dayLeft, minuteStep, auctionEnd, priceTop, priceBottom,
      volumeTop, bandMiddle, volumeBottom, auctionX, dayX, staggerAuctionTick} = layout;
    const previous = data.previous_close;
    const actualX = combined ? split : split - 1.5;
    const prices = [
      ...indicative.map(point => point.price), ...(actual ? [actual.price] : []),
      ...(combined ? minutes.flatMap(point => positive(point.average) ? [point.price, point.average] : [point.price]) : []),
    ];
    const lines = compact ? 2 : 3;
    const {step, extent} = priceScale(previous, prices, lines);
    const y = price => priceTop + (previous + extent - price) / (2 * extent) * (priceBottom - priceTop);
    const axes = Array.from({length: lines * 2 + 1}, (_, index) => {
      const offset = lines - index, price = previous + step * offset, yy = number(y(price));
      const cls = direction(offset);
      return `<path d="M${left} ${yy}H${right}" class="card-chart-grid${offset ? "" : " card-chart-zero"}"/>
        <text class="card-chart-axis ${cls}" x="${left - 5}" y="${+yy + 3}" text-anchor="end">${price > 0 ? number(price) : "—"}</text>
        <text class="card-chart-axis ${cls}" x="${right + 5}" y="${+yy + 3}">${percent(offset * step / previous * 100)}</text>`;
    }).join("");
    const tick = (xx, label, anchor = "middle", offset = 0) =>
      `<text x="${number(xx)}" y="${volumeBottom + (compact ? 15 : 19) + offset}" text-anchor="${anchor}">${label}</text>`;
    const guide = (xx, type = "") => `<path d="M${number(xx)} ${priceTop}V${volumeBottom}" class="card-chart-divider ${type}"/>`;
    const frame = `<path d="M${left} ${priceTop}H${right}V${priceBottom}H${left}Z M${left} ${volumeTop}H${right}V${volumeBottom}H${left}Z" class="card-chart-frame"/>`;
    const empty = (xx, yy, label) => `<text x="${xx}" y="${yy}" text-anchor="middle" class="card-chart-gap">${label}</text>`;
    const bar = (xx, ww, base, top, value, max, cls, label) => {
      if (!quantity(value) || value === 0) return "";
      const hh = Math.max(.55, value / max * (base - top));
      const start = Math.max(left, xx - ww / 2);
      const stop = Math.min(right, xx + ww / 2);
      return `<rect x="${number(start)}" y="${number(base - hh)}" width="${number(stop - start)}" height="${number(hh)}" class="card-chart-volume ${cls}"><title>${label} ${lots(value)}</title></rect>`;
    };
    const barFromTop = (xx, ww, top, bottom, value, max, cls, label) => {
      if (!quantity(value) || value === 0) return "";
      const hh = Math.max(.55, value / max * (bottom - top));
      const start = Math.max(left, xx - ww / 2);
      const stop = Math.min(right, xx + ww / 2);
      return `<rect x="${number(start)}" y="${number(top)}" width="${number(stop - start)}" height="${number(hh)}" class="card-chart-volume ${cls}"><title>${label} ${lots(value)}</title></rect>`;
    };

    const middle = auctionX("09:20"), center = (split + left) / 2;
    const matchedMax = indicative.reduce((max, point) => Math.max(max, point.matched_volume || 0), actual?.volume || 0);
    const unmatchedMax = indicative.reduce((max, point) => Math.max(max, point.unmatched_volume || 0), 0);
    const unmatchedAvailable = hasUnmatchedVolume(samples);
    const auctionBarWidth = Math.min(compact ? 1.25 : 4, Math.max(.85, (auctionEnd - left) / 200));
    const lastIndicative = indicative.at(-1);
    const auctionPrices = combined && actual && lastIndicative && clockSecond(lastIndicative.time) >= AUCTION_END - 10
      ? [...indicative, actual] : indicative;
    const auctionLabels = !combined || split - left >= 150;
    const showAuctionEmpty = compact || !combined || width >= 640;
    const actualBarWidth = combined ? Math.min(3, minuteStep * 1.5) : 3;
    const actualMarker = actual ? `<circle class="card-chart-auction" cx="${actualX}" cy="${number(y(actual.price))}" r="${compact ? 2.4 : 4}"><title>09:25 正式撮合 ${number(actual.price)} 元</title></circle>` : "";
    const auctionPlot = `
        ${combined ? guide(split, "card-chart-session") : ""}${guide(middle, "card-chart-session")}
        <path d="M${left} ${bandMiddle}H${split}" class="card-chart-grid"/>
        ${pricePath(auctionPrices, point => point === actual ? actualX : auctionX(point.time), y, "price", "card-chart-auction-line")}
        ${showAuctionEmpty && !indicative.length ? empty(center, (priceTop + priceBottom) / 2 + (actual ? 12 : 0), "竞价过程暂无数据") : ""}
        ${indicative.map(point => `
          ${barFromTop(auctionX(point.time), auctionBarWidth, volumeTop + 3, bandMiddle, point.matched_volume, matchedMax, "card-chart-match-volume", `${escape(point.time)} 匹配量`)}
          ${bar(auctionX(point.time), auctionBarWidth, volumeBottom, bandMiddle + 3, point.unmatched_volume, unmatchedMax, `card-chart-unmatched-${point.unmatched_side === "sell" ? "sell" : "buy"}`, `${escape(point.time)} ${unmatchedLabel(point)}`)}`).join("")}
        ${actual ? barFromTop(actualX, actualBarWidth, volumeTop + 3, bandMiddle, actual.volume, matchedMax, "card-chart-actual-volume", "09:25 撮合量") : ""}
        ${showAuctionEmpty && !unmatchedAvailable ? empty(center, (bandMiddle + volumeBottom) / 2 + 2, "未匹配量暂无数据") : ""}
        ${compact || !auctionLabels ? "" : `<text x="${left + 8}" y="${volumeTop + 14}" class="card-chart-band-label">匹配量 / 手</text>
          <text x="${left + 8}" y="${bandMiddle + 14}" class="card-chart-band-label">未匹配量 / 手</text>${matchedMax ? `<text class="card-chart-volume-label" x="${split - 6}" y="${volumeTop + 14}" text-anchor="end">${volumeScaleLabel(matchedMax)}</text>` : ""}
          ${unmatchedAvailable && unmatchedMax ? `<text class="card-chart-volume-label" x="${split - 6}" y="${bandMiddle + 14}" text-anchor="end">${volumeScaleLabel(unmatchedMax)}</text>` : ""}`}
        ${tick(left, "09:15", "start")}${compact || auctionLabels ? tick(middle, "09:20") : ""}
        ${staggerAuctionTick ? tick(split, "09:25", "middle", 14) : tick(combined ? split - 4 : split, "09:25", combined ? "end" : "middle")}`;

    let dayPlot = "";
    if (combined) {
      const noon = dayX(120), afternoon = dayX(121 - layout.afternoonOffset, true);
      const maxVolume = minutes.reduce((max, point) => Math.max(max, point.volume || 0), 0);
      const minuteX = point => point === actual ? actualX : dayX(point.slot, point.afternoon);
      const barWidth = Math.max(.6, minuteStep * .79);
      const joinsAuction = actual && minutes[0]?.slot <= 1;
      const dayPrices = minutes.map((point, index) => {
        const previousPoint = minutes[index - 1];
        const joinsLunch = point.afternoon && previousPoint?.slot === 120 && !previousPoint.afternoon &&
          point.slot + layout.afternoonOffset === 121;
        return joinsLunch || (!index && joinsAuction) ? {...point, move: false} : point;
      });
      dayPlot = `
        ${guide(dayX(60))}${guide(dayX(180))}
        <path d="M${split} ${bandMiddle}H${right}" class="card-chart-grid"/>
        ${pricePath(dayPrices, minuteX, y, "average", "card-chart-average")}
        ${pricePath(joinsAuction ? [actual, ...dayPrices] : dayPrices, minuteX, y, "price", "card-chart-price")}
        ${!minutes.length ? empty((dayLeft + right) / 2, (priceTop + priceBottom) / 2, "分时暂无数据") : ""}
        ${minutes.map(point => bar(minuteX(point), barWidth, volumeBottom, volumeTop + 3, point.volume, maxVolume,
          `card-chart-volume-${point.direction}`, `${escape(point.time)} 成交量`)).join("")}
        ${compact ? "" : `<text x="${dayLeft + 8}" y="${volumeTop + 14}" class="card-chart-band-label">成交量 / 手</text>
          <text class="card-chart-volume-label" x="${right - 6}" y="${volumeTop + 14}" text-anchor="end">${maxVolume ? lots(maxVolume) : ""}</text>
          <text class="card-chart-volume-label" x="${right - 6}" y="${bandMiddle - 4}" text-anchor="end">${maxVolume ? lots(maxVolume / 2) : ""}</text>`}
        ${tick(split + 4, "09:30", "start")}${!compact && width >= 470 ? tick(dayX(60), "10:30") : ""}
        ${tick((noon + afternoon) / 2, "11:30 / 13:00")}
        ${!compact && width >= 470 ? tick(dayX(180), "14:00") : ""}${tick(right, "15:00", "end")}`;
    }

    const name = escape(data.stock?.name || data.stock?.code);
    const cursor = compact ? "" : `<g class="card-chart-cursor" aria-hidden="true" visibility="hidden">
      <path data-chart-cursor-time/><path data-chart-cursor-price/><circle r="3.2" data-chart-cursor-point/>
    </g>`;
    const svg = `<svg class="card-chart-svg" viewBox="0 0 ${width} ${height}" role="img"
      aria-label="${name} ${escape(data.date)} ${MODES[mode] || MODES.auction}，左侧价格，右侧涨幅，下方成交量"${compact ? "" : ' tabindex="0" aria-describedby="card-chart-keyboard"'} >
      <rect x="${left}" y="${priceTop}" width="${split - left}" height="${volumeBottom - priceTop}" class="card-chart-auction-zone"/>
      ${compact ? "" : `<text x="${left - 5}" y="12" text-anchor="end">价格 / 元</text><text x="${right + 5}" y="12">涨跌幅</text>`}
      ${axes}${frame}${auctionPlot}${dayPlot}${actualMarker}${cursor}
    </svg>`;
    return {...layout, actualX, y, svg};
  }

  function chartHTML(data, {auctionOnly = false} = {}) {
    data = withPreviousClose(data);
    if (!positive(data?.previous_close)) return '<span class="card-chart-empty">暂无可用价格参考，无法绘图</span>';
    const samples = chartSamples(data);
    const {actual, indicative, minutes, history} = samples;
    if (auctionOnly) {
      const opening = actual || indicative.at(-1);
      if (!indicative.length && !actual) return '<span class="card-chart-empty">竞价暂无数据</span>';
      const quote = opening
        ? `<span>竞价 <b class="${direction(opening.price - data.previous_close)}">${percent(changeAt(opening.price, data.previous_close))}</b></span>`
        : '<span>竞价暂无数据</span>';
      return `<span class="card-chart-quotes">${quote}</span>
        ${chartPlot(data, samples, "auction-compact", 400).svg}
        ${history?.refresh_error ? '<span class="card-chart-status">竞价过程刷新失败，保留已有记录</span>' : ""}`;
    }
    if (!minutes.length && !indicative.length && !actual) return '<span class="card-chart-empty">竞价与分时暂无数据</span>';
    const last = minutes.at(-1);
    const quote = (point, label) => point ? `${label} <b class="${direction(point.price - data.previous_close)}">${percent(changeAt(point.price, data.previous_close))}</b>` : `${label}暂无数据`;
    return `<span class="card-chart-quotes"><span>${quote(actual, "竞价")}</span><span>${quote(last, last ? escape(last.time) : "分时")}</span></span>
      ${chartPlot(data, samples, "overview", 400).svg}
      ${data.status === "partial" || data.refresh_error ? `<span class="card-chart-status">${data.refresh_error ? "本次获取未完成，保留已有数据" : "部分分时"}</span>` : ""}
      ${history?.refresh_error ? '<span class="card-chart-status">竞价过程刷新失败，保留已有记录</span>' : ""}`;
  }

  function adjacentDay(dates, day, step) {
    const calendar = [...new Set(dates)].sort();
    return step < 0 ? calendar.filter(date => date < day).at(-1) || "" : calendar.find(date => date > day) || "";
  }

  function nearestAuctionPoint(points, second) {
    let nearest = null, distance = 11;
    for (const point of points) {
      const diff = Math.abs(clockSecond(point.time) - second);
      if (diff < distance && diff <= 10) { nearest = point; distance = diff; }
      if (clockSecond(point.time) > second) break;
    }
    return nearest;
  }

  function auctionHoverPoint({actual, indicative}, second, selectActual) {
    return (selectActual && actual) || nearestAuctionPoint(indicative, second);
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
            const data = await load(job.day, job.code, current, job.retry, job.options);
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
      get(code, retry = false, day = selected, options = {}) {
        const key = `${day}|${code}|${options.allowCollection === false ? "readonly" : "default"}`, cached = cache.get(key);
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
        queue.push({key, day, code, generation, entry, resolve, reject, retry, options});
        pump();
        return promise;
      },
    };
  }

  if (typeof module === "object" && module.exports) module.exports = {chartHTML, chartSamples, chartPlot, createLoader, adjacentDay, auctionHoverPoint, auctionChangeRate, auctionRates, chartModes};
  if (!root.document) return;

  let loader, minuteLoad, container, chartObserver, onLoaded, selectedDay = "", revision = 0, calendar = [], dialogState = null;
  const loaded = new WeakMap(), chartRows = new WeakMap(), chartOptions = new WeakMap();
  const heading = (row, day, auctionOnly = false) => `<div class="card-chart-heading"><span>${auctionOnly ? "竞价练习 · 竞价分时" : "竞价＋分时"}</span><time>${escape(day)}</time></div>${auctionOnly ? "" : `<div class="card-chart-dates"><button type="button" data-card-chart-step="-1"${adjacentDay(calendar, day, -1) ? "" : " disabled"} aria-label="查看${escape(row.name)}前一交易日的竞价分时">‹ 前一日</button><button type="button" data-card-chart-step="1"${adjacentDay(calendar, day, 1) ? "" : " disabled"} aria-label="查看${escape(row.name)}后一交易日的竞价分时">后一日 ›</button></div>`}`;
  const placeholder = (row, day, options = {}) => `${heading(row, day, options.auctionOnly)}<button type="button" class="card-chart-open" aria-label="加载${escape(row.name)}的${options.auctionOnly ? "竞价分时" : "竞价与分时"}"><span class="card-chart-empty">正在读取${options.auctionOnly ? "竞价" : "竞价与分时"}…</span></button>`;
  const visible = node => { const box = node.getBoundingClientRect(); return box.bottom > 0 && box.top < root.innerHeight && box.right > 0 && box.left < root.innerWidth; };

  function selectDate(day, load, dates = []) {
    selectedDay = day || "";
    calendar = dates;
    minuteLoad = load;
    loader ||= createLoader((date, code, current, retry, options = {}) => minuteLoad(date, code, `card-chart-${date}-${code}`, current, {force: retry, ...options}));
    loader.select(selectedDay);
  }

  async function loadAuctionRates(day, rows, load, dates = []) {
    selectDate(day, load, dates);
    return auctionRates(day, rows, (code, date) => loader.get(code, false, date,
      {allowCollection: false, auctionOnly: true}));
  }

  async function show(node, retry = false) {
    const day = node.dataset.cardChartDate, token = revision, code = node.dataset.cardChartCode, row = chartRows.get(node);
    const existing = loaded.get(node);
    if (!row || !day || existing?.loading) return;
    if (!retry && existing?.data && !existing.data.provisional && !existing.data.needs_refresh) return;
    const previous = existing?.data;
    loaded.set(node, {loading: true, data: previous});
    const current = () => token === revision && day === node.dataset.cardChartDate && node.isConnected;
    node.setAttribute("aria-busy", "true");
    const options = chartOptions.get(node) || {};
    if (!node.querySelector("svg")) node.innerHTML = `${heading(row, day, options.auctionOnly)}<span class="card-chart-empty">正在读取${options.auctionOnly ? "竞价" : "竞价与分时"}…</span>`;
    try {
      const data = await loader.get(code, retry, day, options.auctionOnly
        ? {allowCollection: false, auctionOnly: true} : {});
      if (!current()) return;
      if (!data) throw new Error("读取已中断，请重试");
      loaded.set(node, {data});
      if (day === selectedDay) onLoaded?.(data);
      node.innerHTML = `${heading(row, day, options.auctionOnly)}<button type="button" class="card-chart-open" aria-label="放大${escape(row.name)}在${escape(day)}的${options.auctionOnly ? "竞价分时" : "竞价与分时"}" title="点击放大">${chartHTML(data, options)}</button><div class="card-chart-actions"><span>${options.auctionOnly ? "点开查看竞价过程" : "点开查看竞价与全天分时"}</span><button type="button" data-card-chart-retry aria-label="${options.auctionOnly ? `重新读取${escape(row.name)}的竞价` : `重新获取${escape(row.name)}的分时`}">刷新</button></div>`;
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

  async function changeDay(node, step) {
    const next = adjacentDay(calendar, node.dataset.cardChartDate, step);
    if (!next) return null;
    node.dataset.cardChartDate = next;
    loaded.delete(node);
    const row = chartRows.get(node);
    node.innerHTML = placeholder(row, next);
    await show(node);
    return node.isConnected && node.dataset.cardChartDate === next ? loaded.get(node)?.data : null;
  }

  function minuteClock(slot, afternoon) {
    const minute = slot + (afternoon ? 660 : 570);
    return `${Math.floor(minute / 60)}:${String(minute % 60).padStart(2, "0")}`.padStart(5, "0");
  }

  function chartReading(data, auction, point, time) {
    const metric = (label, value, cls = "") => `<span><span>${label}</span><b class="${cls}">${value}</b></span>`;
    if (!point) return time
      ? `${metric("时间", escape(time))}<span class="card-chart-readout-empty">${auction ? "此时段暂无竞价快照" : "该分钟暂无数据"}</span>`
      : '<span class="card-chart-readout-empty">暂无行情读数</span>';
    const delta = changeAt(point.price, data.previous_close);
    const volume = value => quantity(value) ? lots(value) : "—";
    const priceFields = `${metric("时间", escape(point.time))}${metric("价格", `${number(point.price)} 元`, direction(delta))}${metric("涨跌幅", percent(delta), direction(delta))}`;
    if (!auction) return `${priceFields}${metric("均价", positive(point.average) ? `${number(point.average)} 元` : "—")}${metric("成交量", volume(point.volume))}`;
    const process = point.time !== "09:25";
    return `${priceFields}${metric(process ? "匹配量" : "正式撮合量", volume(process ? point.matched_volume : point.volume))}
      ${process ? metric(unmatchedLabel(point), volume(point.unmatched_volume)) : ""}`;
  }

  function bindChartCursor(svg, layout, data, samples, reading) {
    const {combined, actualX, auctionEnd, dayLeft, minuteStep, afternoonOffset} = layout;
    const {actual, indicative, minutes} = samples;
    const points = [...indicative, ...(actual ? [actual] : []), ...(combined ? minutes : [])];
    const minutesByTime = new Map(minutes.map(point => [point.time, point]));
    const cursor = svg.querySelector(".card-chart-cursor");
    const vertical = svg.querySelector("[data-chart-cursor-time]");
    const horizontal = svg.querySelector("[data-chart-cursor-price]");
    const marker = svg.querySelector("[data-chart-cursor-point]");
    let lastReading = "";
    const read = (point, time = point?.time) => {
      const html = chartReading(data, time && time < "09:30", point, time);
      if (html === lastReading) return;
      lastReading = html;
      reading.innerHTML = html;
    };
    let selected = points.length - 1, hovering = false;
    const clear = () => {
      cursor.setAttribute("visibility", "hidden");
      read(points.at(-1));
      selected = points.length - 1;
      hovering = false;
    };
    const select = (point, time, xx) => {
      if (point) {
        selected = points.indexOf(point);
        xx = point === actual ? actualX : point.time < "09:30" ? layout.auctionX(point.time) : layout.dayX(point.slot, point.afternoon);
      }
      cursor.setAttribute("visibility", "visible");
      vertical.setAttribute("d", `M${xx} ${layout.priceTop}V${layout.volumeBottom}`);
      horizontal.toggleAttribute("hidden", !point);
      marker.toggleAttribute("hidden", !point);
      if (point) {
        const yy = layout.y(point.price);
        horizontal.setAttribute("d", `M${layout.left} ${yy}H${layout.right}`);
        marker.setAttribute("cx", xx);
        marker.setAttribute("cy", yy);
      }
      read(point, time);
    };
    function pointAtPointer(event) {
      const box = svg.getBoundingClientRect();
      const xx = (event.clientX - box.left) / box.width * layout.width;
      const yy = (event.clientY - box.top) / box.height * layout.height;
      if (xx < layout.left || xx > layout.right || yy < layout.priceTop || yy > layout.volumeBottom) {
        if (hovering) clear();
        return;
      }
      hovering = true;
      if (!combined || xx < (actualX + dayLeft) / 2) {
        const second = Math.round(AUCTION_START + Math.min(1, (xx - layout.left) / (auctionEnd - layout.left)) * (AUCTION_END - AUCTION_START));
        const point = auctionHoverPoint(samples, second, xx >= (actualX + auctionEnd) / 2);
        select(point, point?.time || auctionClock(second), xx);
      } else {
        const position = Math.round((xx - dayLeft) / minuteStep);
        const afternoon = position > 120;
        const slot = afternoon ? position - afternoonOffset : position;
        const time = minuteClock(slot, afternoon);
        select(minutesByTime.get(time), time, layout.dayX(slot, afternoon));
      }
    }
    svg.addEventListener("pointermove", event => { if (event.pointerType === "mouse") pointAtPointer(event); });
    svg.addEventListener("pointerleave", event => { if (event.pointerType === "mouse") clear(); });
    svg.addEventListener("pointerup", event => { if (event.pointerType !== "mouse") pointAtPointer(event); });
    svg.addEventListener("keydown", event => {
      if (!points.length || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      if (event.key === "Home") selected = 0;
      else if (event.key === "End") selected = points.length - 1;
      else selected = Math.max(0, Math.min(points.length - 1, selected + (event.key === "ArrowLeft" ? -1 : 1)));
      select(points[selected], points[selected].time);
    });
    read(points.at(-1));
  }

  function renderChartPanel(dialog, entry) {
    const {data, mode, samples} = entry;
    const panel = dialog.querySelector(".card-chart-large");
    const plot = panel.querySelector(".card-chart-plot");
    const reading = panel.querySelector(".card-chart-reading");
    const width = Math.max(240, plot.clientWidth || 840);
    const chartKey = `${mode}:${width}`;
    if (entry.chartKey === chartKey) return;
    entry.chartKey = chartKey;
    const refocus = root.document.activeElement === plot.querySelector("svg");
    const {history, actual, indicative, minutes} = samples;
    const auction = mode === "auction";
    const legend = (name, cls) => `<span class="card-chart-key ${cls}">${name}</span>`;
    const hasAverage = minutes.some(point => positive(point.average));
    panel.setAttribute("aria-labelledby", `card-chart-tab-${mode}`);
    for (const button of dialog.querySelectorAll("[data-chart-mode]")) {
      const active = button.dataset.chartMode === mode;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
    }
    const auctionLegend = `${legend("虚拟竞价", "auction")}${legend("正式撮合", "actual")}${legend("匹配量", "match")}${legend("未匹配买量", "up")}${legend("未匹配卖量", "down")}`;
    const minuteLegend = `${legend("分时价", "price")}${hasAverage ? legend("成交均价", "average") : '<span>均价暂无数据</span>'}`;
    panel.querySelector(".card-chart-legend").innerHTML = auction ? auctionLegend : auctionLegend + minuteLegend;
    const status = panel.querySelector(".card-chart-status");
    status.textContent = [
      history?.refresh_error ? "竞价过程刷新失败，显示已有记录" : "",
      !actual ? "正式撮合暂无数据" : "",
      !auction && width < 640 && !indicative.length ? "竞价过程暂无数据" : "",
      !auction && width < 640 && !hasUnmatchedVolume(samples) ? "未匹配量暂无数据" : "",
      !auction && data.refresh_error ? "本次获取未完成，显示已有数据" : "",
      !auction && !data.refresh_error && data.status === "partial" && minutes.length ? "部分分时" : "",
    ].filter(Boolean).join(" · ");
    dialog.querySelector(".card-chart-source").textContent = [...new Set([
      history?.source, indicative.length ? "" : history?.note, actual && data.auction?.source, indicative.length ? "" : data.auction?.note,
      ...(!auction ? [data.source, data.note] : []), data.reference_basis,
    ].filter(Boolean))].join(" · ");
    if (!positive(data.previous_close) || (!indicative.length && !actual && (auction || !minutes.length))) {
      plot.innerHTML = `<p class="card-chart-empty">${!positive(data.previous_close) ? "暂无可用价格参考" : auction ? "竞价暂无数据" : "竞价与分时暂无数据"}</p>`;
      reading.innerHTML = chartReading(data, auction);
      return;
    }
    const layout = chartPlot(data, samples, mode, width);
    plot.innerHTML = layout.svg;
    const svg = plot.querySelector("svg");
    bindChartCursor(svg, layout, data, samples, reading);
    if (refocus) svg.focus({preventScroll: true});
  }

  function openDetail(data, node = null) {
    data = withPreviousClose(data);
    let dialog = root.document.getElementById("card-chart-dialog");
    if (!dialog) {
      dialog = root.document.createElement("dialog");
      dialog.id = "card-chart-dialog";
      dialog.className = "card-chart-dialog";
      dialog.setAttribute("aria-labelledby", "card-chart-dialog-title");
      root.document.body.append(dialog);
      dialog.addEventListener("close", () => {
        if (dialog.open) return;
        dialogState?.observer.disconnect();
        dialogState = null;
      });
      dialog.addEventListener("click", event => {
        if (event.target.closest("[data-close-card-chart]")) dialog.close();
        if (event.target === dialog) {
          const box = dialog.getBoundingClientRect();
          if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
        }
      });
    }
    dialogState?.observer.disconnect();
    const samples = chartSamples(data);
    const auctionOnly = Boolean(node && chartOptions.get(node)?.auctionOnly);
    const mode = auctionOnly ? "auction" : dialog.open && dialogState?.node === node ? dialogState.mode : "day";
    const dateButton = (step, label) => `<button type="button" data-dialog-chart-step="${step}"${adjacentDay(calendar, data.date, step) ? "" : " disabled"}>${label}</button>`;
    dialog.innerHTML = `<header><div><h2 id="card-chart-dialog-title">${escape(data.stock.name || data.stock.code)} <small>${escape(data.stock.code)}</small></h2>
      <time datetime="${escape(data.date)}">${escape(data.date)}</time></div><button type="button" data-close-card-chart aria-label="关闭${auctionOnly ? "竞价" : "分时"}大图">关闭</button></header>
      <div class="card-chart-toolbar"><div class="card-chart-tabs" role="tablist" aria-label="行情时段">${chartModes(auctionOnly).map(value => `<button type="button" role="tab" id="card-chart-tab-${value}" data-chart-mode="${value}" aria-controls="card-chart-panel">${MODES[value]}</button>`).join("")}</div>
        ${node && !auctionOnly ? `<div class="card-chart-dialog-dates" aria-label="切换交易日">${dateButton(-1, "‹ 前一交易日")}${dateButton(1, "后一交易日 ›")}</div>` : ""}</div>
      <div class="card-chart-large" id="card-chart-panel" role="tabpanel">
        <div class="card-chart-reading" aria-live="polite"></div>
        <div class="card-chart-legend" aria-label="图例"></div>
        <div class="card-chart-plot"></div>
        <p class="card-chart-status" role="status"></p>
      </div>
      <p class="card-chart-disclosure" id="card-chart-keyboard">悬停、轻触或用左右方向键查看价量。</p><p class="card-chart-source"></p>`;
    const observer = new ResizeObserver(() => { if (dialog.open && dialogState === entry && !entry.loading) renderChartPanel(dialog, entry); });
    const entry = {data, samples, mode, node, observer, auctionOnly};
    dialogState = entry;
    const tabs = [...dialog.querySelectorAll("[data-chart-mode]")];
    const changeMode = target => { entry.mode = target.dataset.chartMode; renderChartPanel(dialog, entry); };
    for (const button of tabs) {
      button.addEventListener("click", () => changeMode(button));
      button.addEventListener("keydown", event => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1) : tabs.find(tab => tab !== button);
        changeMode(next);
        next.focus();
      });
    }
    const dateButtons = [...dialog.querySelectorAll("[data-dialog-chart-step]")];
    for (const button of dateButtons) button.addEventListener("click", async () => {
      const step = Number(button.dataset.dialogChartStep), next = adjacentDay(calendar, node.dataset.cardChartDate, step);
      if (!next || entry.loading) return;
      entry.loading = true;
      const mountedRevision = revision;
      dateButtons.forEach(control => { control.disabled = true; });
      const status = dialog.querySelector(".card-chart-status");
      status.textContent = `正在读取 ${next}…`;
      const result = await changeDay(node, step);
      if (!dialog.open || dialogState !== entry) return;
      entry.loading = false;
      if (result && mountedRevision === revision) {
        openDetail(result, node);
        dialog.querySelector(`[data-dialog-chart-step="${step}"]:not(:disabled)`)?.focus();
      } else {
        status.textContent = `未能读取 ${next}，当前显示 ${data.date}。`;
        dateButtons.forEach(control => { control.disabled = !adjacentDay(calendar, node.dataset.cardChartDate, Number(control.dataset.dialogChartStep)); });
      }
    });
    if (!dialog.open) dialog.showModal();
    renderChartPanel(dialog, entry);
    observer.observe(dialog.querySelector(".card-chart-plot"));
    if (!dialog.contains(root.document.activeElement)) tabs.find(tab => tab.dataset.chartMode === mode)?.focus();
  }

  function openChart(node) {
    const data = loaded.get(node)?.data;
    if (data) openDetail(data, node);
    else show(node, true);
  }

  root.StockCardCharts = {
    preload(day, rows, load, dates = []) {
      selectDate(day, load, dates);
      if (!day || typeof root.IntersectionObserver === "function") return;
      // Match mount's eager fallback on older WebViews. The loader deduplicates by date and code.
      for (const row of rows || []) {
        if (row.code && !row.suspended) void loader.get(row.code, false, row.date || day).catch(() => {});
      }
    },
    loadAuctionRates,
    openDetail,
    mount(area, day, rows, load, dates = [], onData = null, options = {}) {
      revision++; container = area;
      onLoaded = onData;
      selectDate(day, load, dates);
      chartObserver?.disconnect();
      chartObserver = null;
      if (!day) return;
      if (typeof root.IntersectionObserver === "function") {
        const observer = new root.IntersectionObserver(entries => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            observer.unobserve(entry.target);
            void show(entry.target);
          }
        }, {rootMargin: "240px 0px"});
        chartObserver = observer;
      }
      const rowsByDate = new Map((rows || []).filter(row => !row.suspended).map(row => [`${row.date || day}|${row.code}`, row]));
      for (const card of area.querySelectorAll("[data-card-code]")) {
        const code = card.dataset.cardCode, cardDay = card.dataset.cardDate || day;
        const row = rowsByDate.get(`${cardDay}|${code}`);
        if (!row) continue;
        let node = card.querySelector("[data-card-chart-code]");
        if (!node) {
          node = root.document.createElement("section");
          node.className = "stock-card-chart";
          node.dataset.cardChartCode = code;
          node.dataset.cardChartDate = cardDay;
          node.innerHTML = placeholder(row, cardDay, options);
          card.insertBefore(node, card.querySelector(".stock-note-row"));
          node.addEventListener("click", event => {
            const step = event.target.closest("[data-card-chart-step]");
            if (step) changeDay(node, Number(step.dataset.cardChartStep));
            else if (event.target.closest("[data-card-chart-retry]")) show(node, true);
            else if (event.target.closest(".card-chart-open")) openChart(node);
          });
        }
        chartRows.set(node, row);
        chartOptions.set(node, options);
        if (chartObserver) chartObserver.observe(node);
        else void show(node);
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
