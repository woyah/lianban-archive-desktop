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

  function renderPrevious(plan, outcomeDate, editable) {
    if (!plan) return '<p class="review-empty">没有可关联的前一交易日预案。</p>';
    const candidates = (plan.candidates || []).map(candidate => {
      const outcome = candidate.outcome || {};
      const options = `<option value="" ${outcome.status ? "" : "selected"}>选择判断</option>` + Object.entries(states).map(([value, label]) => `<option value="${value}" ${outcome.status === value ? "selected" : ""}>${label}</option>`).join("");
      const coverage = candidate.coverage || {};
      const coverageLabel = value => ({missing: "未缓存", ok: "已缓存", match_only: "仅撮合", partial: "部分", error: "采集失败", failed: "采集失败"}[value] || value || "未缓存");
      const coverageText = `09:25竞价 ${coverageLabel(coverage.auction)} · 分时 ${coverageLabel(coverage.minutes)}`;
      return `<article class="review-prior-candidate" data-outcome-code="${escapeHTML(candidate.code)}"><div><strong>${escapeHTML(candidate.name)} ${escapeHTML(candidate.code)}</strong><p>${escapeHTML(candidate.role)}</p><p>当日覆盖：${escapeHTML(coverageText)}</p></div><div><p>预期：${escapeHTML(candidate.expectation)}</p><p>确认：${escapeHTML(candidate.confirm)}</p><p>失效：${escapeHTML(candidate.invalidation)}</p><p>动作：${escapeHTML(candidate.action)}</p></div><div class="review-outcome"><label>次日判断</label><select data-outcome-status ${editable ? "" : "disabled"}>${options}</select><textarea data-outcome-evidence rows="2" maxlength="1000" placeholder="记录观察依据" ${editable ? "" : "disabled"}>${escapeHTML(outcome.evidence || "")}</textarea><button type="button" class="button secondary small" data-save-outcome="${escapeHTML(candidate.code)}" data-plan-date="${escapeHTML(plan.date)}" data-outcome-date="${escapeHTML(outcomeDate)}" ${editable ? "" : "disabled"}>保存核验</button></div></article>`;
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
  const api = {renderMarket, renderCandidate, renderPrevious, init, load: (...args) => page?.load(...args)};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else window.ReviewFlow = api;
  if (typeof window !== "undefined" && window.document) page = init(window.document);
})();
