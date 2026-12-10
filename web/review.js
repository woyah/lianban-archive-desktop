"use strict";

(() => {
  const fields = [
    ["code", "股票代码"], ["name", "股票名称"], ["role", "观察定位"], ["evidence", "盘前依据"],
    ["expectation", "次日预期"], ["confirm", "确认条件"], ["invalidation", "失效条件"], ["action", "条件动作"],
  ];
  const states = {met: "兑现", exceeded: "超预期", missed: "不及预期", unresolved: "未能验证"};
  const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
  const shown = value => value === null || value === undefined || value === "" ? "—" : String(value);

  function renderMarket(context = {}) {
    const rows = context.indices || [];
    const byCode = new Map(rows.map(row => [row.code, row]));
    const expected = [["sh000001", "上证指数"], ["sz399001", "深证成指"], ["sz399006", "创业板指"]];
    return expected.map(([code, name]) => {
      const row = byCode.get(code) || {};
      const change = Number(row.pct_change);
      const tone = Number.isFinite(change) ? change > 0 ? "positive" : change < 0 ? "negative" : "" : "";
      const changeText = Number.isFinite(change) ? `${change > 0 ? "+" : ""}${change.toFixed(2)}%` : "未取得";
      return `<article class="review-index"><span class="review-index-name">${name}</span><div class="review-index-values"><strong>${escapeHTML(shown(row.close))}</strong><span class="${tone}">${changeText}</span></div></article>`;
    }).join("");
  }

  function renderCandidate(candidate = {}, index = 0, readonly = false) {
    const content = fields.map(([field, label]) => {
      const wide = ["evidence", "expectation", "confirm", "invalidation", "action"].includes(field) ? " wide" : "";
      const control = field === "code" || field === "name" || field === "role"
        ? `<input name="${field}" maxlength="${field === "code" ? 6 : field === "name" ? 40 : 100}" value="${escapeHTML(candidate[field] || "")}" ${field === "code" || field === "name" ? "required" : ""} ${readonly ? "disabled" : ""}>`
        : `<textarea name="${field}" maxlength="${field === "evidence" || field === "expectation" ? 500 : 300}" rows="2" ${field === "expectation" ? "required" : ""} ${readonly ? "disabled" : ""}>${escapeHTML(candidate[field] || "")}</textarea>`;
      return `<label class="${wide.trim()}">${label}${control}</label>`;
    }).join("");
    return `<article class="review-candidate" data-candidate-index="${index}"><div class="review-candidate-heading"><strong>候选 ${index + 1}</strong><button class="text-button" type="button" data-review-remove="${index}" ${readonly ? "disabled" : ""}>移除</button></div><div class="review-candidate-fields">${content}</div></article>`;
  }

  function renderCandidateEvidence(coverage = {}) {
    const auction = coverage.auction_detail || {};
    const process = coverage.auction_process || {};
    const minutes = coverage.minutes_detail || (typeof coverage.minutes === "object" ? coverage.minutes : {});
    const price = coverage.price_feedback || {};
    const broken = coverage.broken_board || {};
    const related = coverage.related_board || {};
    const label = value => ({
      missing: "未缓存", unchecked: "未核查", unsupported_date: "来源不支持该日",
      unavailable: "不可核验", error: "采集失败", partial: "部分", ok: "完整",
      full_fields: "字段较完整", matched_only: "仅撮合", match_only: "仅撮合", available: "已取得",
    }[value] || value || "未缓存");
    const points = value => Number.isFinite(value) ? `${value} 点` : "—";
    const minuteStatus = minutes.status || (typeof coverage.minutes === "string" ? coverage.minutes : "missing");
    const opening = minutes.open ? `${minutes.open.time} ${minutes.open.price}` : "未取得";
    const processPoints = (process.points || process.key_points || []).map(point => {
      const unmatched = point.unmatched_volume === undefined ? "未提供未匹配量"
        : `${point.unmatched_side === "buy" ? "买" : point.unmatched_side === "sell" ? "卖" : "无方向"}${point.unmatched_volume}股未匹配`;
      return `<tr><td>${escapeHTML(point.time)}</td><td>${escapeHTML(point.price)}</td><td>${escapeHTML(point.matched_volume ?? "—")}</td><td>${escapeHTML(point.unmatched_volume ?? "未提供")}</td><td>${escapeHTML(point.unmatched_side === "buy" ? "买" : point.unmatched_side === "sell" ? "卖" : point.unmatched_side === "none" ? "无" : "未提供")}</td></tr>`;
    }).join("");
    const actual = auction.actual;
    const actualText = actual ? `${actual.price} · ${actual.volume ?? "—"}股 · ${actual.amount ?? "—"}元` : "未缓存实际撮合明细";
    const limitTimes = [price.first_limit_up && `首次封板 ${price.first_limit_up}`, price.last_limit_up && `末次封板 ${price.last_limit_up}`].filter(Boolean).join(" · ") || "封板时间未取得";
    const opens = price.open_times === null || price.open_times === undefined ? "开板次数未取得" : `开板 ${price.open_times} 次`;
    const brokenLabel = broken.available ? broken.present ? "在炸板池中" : "未列入当日炸板池" : "炸板池未缓存";
    const names = rows => (rows || []).map(row => `${row.name} ${row.code}${row.boards ? ` ${row.boards}板` : ""}`).join("、") || "未取得";
    const relatedLines = related.status === "unavailable" ? related.note || "同方向板块反馈未取得"
      : `${related.industry || "行业未标注"} · 领涨 ${names(related.leaders)} · 助攻候选 ${names(related.helpers)} · 掉队 ${names(related.dropouts)}`;
    return `<details class="review-evidence"><summary>竞价与盘中证据</summary><div class="review-evidence-grid">
      <p><strong>竞价过程</strong>${escapeHTML(label(process.status))} · ${escapeHTML(points(process.point_count))}</p>
      <div class="review-evidence-note"><strong>竞价过程点</strong>${processPoints ? `<details><summary>查看 ${escapeHTML(process.point_count)} 条时序快照</summary><div class="review-auction-table-wrap"><table class="review-auction-table"><thead><tr><th>时间</th><th>价格</th><th>匹配量（股）</th><th>未匹配量（股）</th><th>方向</th></tr></thead><tbody>${processPoints}</tbody></table></div></details><small>快照量变化可能来自委托新增、撮合或撤单，数据本身不能单独归因撤单。</small>` : "未取得竞价过程点"}</div>
      <p><strong>09:25 实际撮合</strong>${escapeHTML(label(auction.status || coverage.auction))} · ${escapeHTML(actualText)}</p>
      <p><strong>个股分时</strong>${escapeHTML(label(minuteStatus))} · ${escapeHTML(points(minutes.point_count))}</p>
      <p><strong>开盘附近</strong>${escapeHTML(opening)}</p>
      <p><strong>封板与开板</strong>${escapeHTML(limitTimes)} · ${escapeHTML(opens)}</p>
      <p><strong>炸板池</strong>${escapeHTML(brokenLabel)}</p>
      <p class="review-evidence-note"><strong>同方向板块</strong>${escapeHTML(relatedLines)}<br>${escapeHTML(related.note || "")}</p>
      <p class="review-evidence-note">来源：${escapeHTML([process.source, auction.source, minutes.source, price.source, broken.source].filter(Boolean).join("、") || "无缓存来源")}。缺失项保持未取得。</p>
    </div></details>`;
  }

  function renderPrevious(plan, outcomeDate, editable) {
    if (!plan) return '<p class="review-empty">没有可关联的前一交易日预案。</p>';
    const candidates = (plan.candidates || []).map(candidate => {
      const outcome = candidate.outcome || {};
      const options = `<option value="" ${outcome.status ? "" : "selected"}>选择判断</option>` + Object.entries(states).map(([value, label]) => `<option value="${value}" ${outcome.status === value ? "selected" : ""}>${label}</option>`).join("");
      const coverage = candidate.coverage || {};
      const coverageLabel = value => ({missing: "未缓存", ok: "已缓存", match_only: "仅撮合", partial: "部分", error: "采集失败", failed: "采集失败"}[value] || value || "未缓存");
      const minuteStatus = coverage.minutes_detail?.status || (typeof coverage.minutes === "string" ? coverage.minutes : coverage.minutes?.status);
      const coverageText = `09:25竞价 ${coverageLabel(coverage.auction)} · 分时 ${coverageLabel(minuteStatus)}`;
      return `<article class="review-prior-candidate" data-outcome-code="${escapeHTML(candidate.code)}"><div><strong>${escapeHTML(candidate.name)} ${escapeHTML(candidate.code)}</strong><p>${escapeHTML(candidate.role)}</p><p>当日覆盖：${escapeHTML(coverageText)}</p>${renderCandidateEvidence(coverage)}</div><div><p>预期：${escapeHTML(candidate.expectation)}</p><p>确认：${escapeHTML(candidate.confirm)}</p><p>失效：${escapeHTML(candidate.invalidation)}</p><p>动作：${escapeHTML(candidate.action)}</p></div><div class="review-outcome"><label>次日判断</label><select data-outcome-status ${editable ? "" : "disabled"}>${options}</select><textarea data-outcome-evidence rows="2" maxlength="1000" placeholder="记录观察依据" ${editable ? "" : "disabled"}>${escapeHTML(outcome.evidence || "")}</textarea><button type="button" class="button secondary small" data-save-outcome="${escapeHTML(candidate.code)}" data-plan-date="${escapeHTML(plan.date)}" data-outcome-date="${escapeHTML(outcomeDate)}" ${editable ? "" : "disabled"}>保存核验</button></div></article>`;
    }).join("") || '<p class="review-empty">前一交易日预案没有候选股票。</p>';
    return `<section class="review-prior"><h4>${escapeHTML(plan.date)} 预案回看</h4><p>${escapeHTML(plan.thesis || "未填写市场判断")}</p>${candidates}</section>`;
  }

  async function request(path, options = {}) {
    const response = await fetch(path, {headers: {Accept: "application/json", ...(options.body ? {"Content-Type": "application/json"} : {})}, ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `服务器返回 ${response.status}`);
    return data;
  }

  function init(document = window.document) {
    const $ = id => document.getElementById(id);
    const dateInput = $("trade-date");
    const candidateArea = $("review-candidates");
    let currentDate = "";
    let candidateDrafts = [];
    let editable = false;

    function drawCandidates() {
      candidateArea.innerHTML = candidateDrafts.map((candidate, index) => renderCandidate(candidate, index, !editable)).join("");
    }

    async function load(day = dateInput.value) {
      if (!day) {
        setTimeout(() => { if (dateInput.value) load(dateInput.value); }, 300);
        return;
      }
      currentDate = day;
      $("review-feedback").textContent = "正在读取预案和已缓存环境数据。";
      try {
        const data = await request(`/api/review?date=${encodeURIComponent(day)}`);
        if (currentDate !== day || dateInput.value !== day) return;
        editable = data.editable === true;
        const market = data.market_context || {};
        $("review-market-status").textContent = `${market.coverage || "环境数据未取得"}${market.indices?.some(row => row.fetched_at) ? ` · 最近采集 ${market.indices.find(row => row.fetched_at)?.fetched_at}` : ""}`;
        $("review-market-indices").innerHTML = renderMarket(market);
        $("review-market-note").textContent = market.note || "来源缺失项保持空缺。";
        $("review-market-collect").hidden = !editable;
        $("review-market-collect").disabled = !editable;
        $("review-readonly").hidden = editable;
        $("review-add-candidate").disabled = !editable;
        $("review-save-plan").disabled = !editable;
        $("review-thesis").disabled = !editable;
        $("review-thesis").value = data.current_plan?.thesis || "";
        candidateDrafts = data.current_plan?.candidates || [];
        drawCandidates();
        $("review-previous-plan").innerHTML = renderPrevious(data.previous_plan, day, editable);
        $("review-feedback").textContent = data.current_plan ? `已读取 ${day} 预案，可继续编辑并保存。` : `${day} 尚未建立预案。`;
      } catch (error) {
        if (currentDate !== day) return;
        $("review-market-status").textContent = "读取失败";
        $("review-market-indices").innerHTML = renderMarket();
        $("review-previous-plan").innerHTML = "";
        $("review-feedback").textContent = error.message;
      }
    }

    $("review-add-candidate").addEventListener("click", () => {
      candidateDrafts.push({});
      drawCandidates();
      candidateArea.lastElementChild?.querySelector('[name="code"]')?.focus();
    });
    candidateArea.addEventListener("click", event => {
      const button = event.target.closest("[data-review-remove]");
      if (!button) return;
      candidateDrafts.splice(Number(button.dataset.reviewRemove), 1);
      drawCandidates();
    });
    candidateArea.addEventListener("input", event => {
      const article = event.target.closest("[data-candidate-index]");
      if (!article) return;
      const candidate = candidateDrafts[Number(article.dataset.candidateIndex)];
      if (candidate) candidate[event.target.name] = event.target.value;
    });
    $("review-plan-form").addEventListener("submit", async event => {
      event.preventDefault();
      if (!editable || currentDate !== dateInput.value) return;
      try {
        const saved = await request("/api/review/plan", {method: "POST", body: JSON.stringify({date: currentDate, thesis: $("review-thesis").value, candidates: candidateDrafts})});
        candidateDrafts = saved.candidates || [];
        drawCandidates();
        $("review-feedback").textContent = `${currentDate} 预案已保存。`;
      } catch (error) { $("review-feedback").textContent = error.message; }
    });
    $("review-previous-plan").addEventListener("click", async event => {
      const button = event.target.closest("[data-save-outcome]");
      if (!button || !editable) return;
      const row = button.closest("[data-outcome-code]");
      try {
        await request("/api/review/outcome", {method: "POST", body: JSON.stringify({plan_date: button.dataset.planDate, date: button.dataset.outcomeDate,
          code: button.dataset.saveOutcome, status: row.querySelector("[data-outcome-status]").value,
          evidence: row.querySelector("[data-outcome-evidence]").value})});
        $("review-feedback").textContent = `${button.dataset.saveOutcome} 的次日核验已保存。`;
      } catch (error) { $("review-feedback").textContent = error.message; }
    });
    $("review-market-collect").addEventListener("click", async () => {
      if (!editable || currentDate !== dateInput.value) return;
      const button = $("review-market-collect");
      button.disabled = true;
      $("review-market-status").textContent = "正在采集指数收盘。";
      try {
        await request("/api/review/market-context/collect", {method: "POST", body: JSON.stringify({date: currentDate})});
        await load(currentDate);
      } catch (error) { $("review-market-status").textContent = error.message; }
      finally { button.disabled = !editable; }
    });
    dateInput.addEventListener("change", () => load(dateInput.value));
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => load());
    else load();
    return {load, drawCandidates};
  }

  let page;
  const api = {renderMarket, renderCandidate, renderCandidateEvidence, renderPrevious, init, load: (...args) => page?.load(...args)};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else window.ReviewFlow = api;
  if (typeof window !== "undefined" && window.document) page = init(window.document);
})();
