"use strict";

const state = { data: null, marketRealtime: null, marketEod: null, copilot: null, backtests: null, date: null, log: "system", timer: null, view: "overview", actionToken: null, actions: [] };
const titles = { overview: "交易总览", "market-realtime": "今日大盘", "market-eod": "盘后分析", copilot: "认知 Copilot", selection: "选股与持仓", execution: "信号与成交", backtest: "策略回测", operations: "任务与风控", logs: "系统日志", guide: "使用说明" };
const logNames = ["system", "data", "strategy", "broker", "risk", "audit", "error"];

const el = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "—").replace(/[&<>'"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[c]));
const money = (value) => Number(value || 0).toLocaleString("zh-CN", { style:"currency", currency:"CNY", maximumFractionDigits:2 });
const num = (value, digits=2) => Number(value || 0).toLocaleString("zh-CN", { maximumFractionDigits:digits });
const pct = (value) => `${(Number(value || 0) * 100).toFixed(2)}%`;
const marketPct = (value) => {
  if (value == null || value === "") return "—";
  const number = Number(value); if (!Number.isFinite(number)) return "—";
  return `${number > 0 ? "+" : ""}${number.toFixed(2)}%`;
};
const ratioPct = (value) => value == null || value === "" ? "—" : `${(Number(value) * 100).toFixed(2)}%`;
const flexiblePct = (value) => {
  if (value == null || value === "") return "—";
  const number = Number(value); if (!Number.isFinite(number)) return "—";
  return `${(Math.abs(number) <= 1 ? number * 100 : number).toFixed(2)}%`;
};
const humanAmount = (value) => {
  const number = Number(value); if (!Number.isFinite(number)) return "—";
  if (Math.abs(number) >= 1e8) return `${(number / 1e8).toFixed(2)} 亿`;
  if (Math.abs(number) >= 1e4) return `${(number / 1e4).toFixed(2)} 万`;
  return num(number, 0);
};
const time = (value) => value ? esc(String(value).replace("T", " ").slice(0, 19)) : "—";
const tone = (value) => Number(value) > 0 ? "positive" : Number(value) < 0 ? "negative" : "";
const emptyRow = (columns, text="暂无记录") => `<tr class="empty-row"><td colspan="${columns}">${text}</td></tr>`;
const pill = (value, extra="") => `<span class="pill ${esc(value)} ${extra}">${esc(value)}</span>`;
const tags = (values, warning=false) => {
  const items = Array.isArray(values) ? values : (values ? [values] : []);
  return items.length ? `<div class="tags">${items.map(v => `<span class="tag ${warning ? "warn" : ""}">${esc(v)}</span>`).join("")}</div>` : "—";
};
const pick = (source, keys, fallback=null) => {
  if (!source) return fallback;
  for (const key of keys) if (source[key] != null && source[key] !== "") return source[key];
  return fallback;
};
const list = (value) => Array.isArray(value) ? value : value ? [value] : [];
const shanghaiToday = () => {
  const parts = new Intl.DateTimeFormat("zh-CN", { timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit" }).formatToParts(new Date());
  const value = Object.fromEntries(parts.map(part => [part.type, part.value]));
  return `${value.year}-${value.month}-${value.day}`;
};

function card(label, value, foot, cls="") {
  return `<article class="kpi-card"><div class="kpi-label">${esc(label)}</div><div class="kpi-value ${cls}">${esc(value)}</div><div class="kpi-foot">${esc(foot)}</div></article>`;
}

function renderStatus(data) {
  const m = data.meta;
  const modeTone = m.mode === "PAPER" ? "green" : "red";
  el("versionText").textContent = m.version ? `v${String(m.version).replace(/\.0$/, "")}` : "v—";
  el("statusStrip").innerHTML = `${pill(m.mode, `badge ${modeTone}`)}<span>版本 ${esc(m.version)}</span><span class="divider"></span><span>策略 ${esc(m.strategy_id)}</span><span class="divider"></span><span>数据交易日 ${esc(m.trade_date)}</span><span class="divider"></span><span>数据库已连接</span><span class="divider"></span><span>${m.kill_switch ? "KILL_SWITCH 已触发" : "KILL_SWITCH 未触发"}</span>`;
  el("alertBar").classList.toggle("hidden", !m.kill_switch && m.mode !== "LIVE");
  el("alertBar").textContent = m.kill_switch
    ? "手动熔断文件 KILL_SWITCH 存在：禁止所有新开仓。"
    : m.mode === "LIVE"
      ? "当前配置为实盘模式。页面交易按钮已禁用；实盘任务仍须通过全部安全门。"
      : "";
  el("healthDot").className = "ok";
  el("healthText").textContent = `本机服务在线 · ${m.mode}`;
  el("updatedAt").textContent = `刷新于 ${time(m.generated_at)}`;
  const report = el("reportLink");
  report.classList.toggle("disabled", !m.report_available);
  report.href = m.report_url || "#";
}

function renderDates(meta) {
  const select = el("tradeDate");
  const dates = meta.available_dates.length ? meta.available_dates : [meta.trade_date];
  select.innerHTML = dates.map(d => `<option value="${esc(d)}" ${d === meta.trade_date ? "selected" : ""}>${esc(d)}</option>`).join("");
}

function renderSummary(data) {
  const s = data.summary;
  el("kpiGrid").innerHTML = [
    card("账户权益", money(s.equity), `可用资金 ${money(s.cash)}`),
    card("累计盈亏", money(s.total_pnl), "相对初始资金", tone(s.total_pnl)),
    card("股票仓位", pct(s.exposure), `市值 ${money(s.market_value)}`),
    card("候选 / 信号", `${s.candidates} / ${s.signals}`, "当日策略输出"),
    card("委托 / 成交", `${s.orders} / ${s.trades}`, `委托完全成交率 ${pct(s.fill_rate)}`),
    card("风控事件", String(s.risk_events), `回撤 ${pct(s.drawdown)}`, s.risk_events ? "negative" : ""),
  ].join("");
}

function renderRegime(regime) {
  if (!regime) { el("regimeCard").innerHTML = `<div class="empty-row">该交易日尚无市场状态</div>`; return; }
  const reasons = Array.isArray(regime.reasons) ? regime.reasons : [];
  el("regimeCard").innerHTML = `<div class="regime-hero"><div class="regime-orb ${esc(regime.regime)}">${esc(regime.regime)}</div><div class="regime-score"><strong>${num(regime.score, 1)}</strong><span>综合环境评分 · ${time(regime.as_of_time)}</span></div></div><ul class="reason-list">${reasons.map(r => `<li>${esc(r)}</li>`).join("") || "<li>未记录触发原因</li>"}</ul>`;
}

function renderChart(points) {
  const target = el("equityChart");
  if (!points.length) { target.textContent = "暂无账户权益快照"; return; }
  const values = points.map(p => Number(p.equity || 0));
  const min = Math.min(...values), max = Math.max(...values), spread = Math.max(max-min, Math.max(max*.002, 1));
  const W=760, H=225, left=58, right=16, top=18, bottom=30, iw=W-left-right, ih=H-top-bottom;
  const coords = values.map((v,i) => [left+(values.length===1 ? iw/2 : i*iw/(values.length-1)), top+(max-v+spread*.08)*ih/(spread*1.16)]);
  const line = coords.map(p => p.join(",")).join(" ");
  const area = `${left},${H-bottom} ${line} ${coords.at(-1)[0]},${H-bottom}`;
  const labels = [max, min].map((v,i) => `<text x="0" y="${i ? H-bottom : top+4}" class="chart-label">${esc(money(v))}</text>`).join("");
  target.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img"><defs><linearGradient id="equityFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#42e8a1" stop-opacity=".30"/><stop offset="1" stop-color="#42e8a1" stop-opacity="0"/></linearGradient></defs><line x1="${left}" x2="${W-right}" y1="${top}" y2="${top}" class="chart-grid"/><line x1="${left}" x2="${W-right}" y1="${H-bottom}" y2="${H-bottom}" class="chart-grid"/>${labels}<polygon points="${area}" class="chart-area"/><polyline points="${line}" class="chart-line"/><text x="${left}" y="${H-8}" class="chart-label">${esc(points[0].trade_date)}</text><text x="${W-right}" y="${H-8}" text-anchor="end" class="chart-label">${esc(points.at(-1).trade_date)}</text></svg>`;
}

function renderSources(rows) {
  el("sourceGrid").innerHTML = rows.map(r => `<div class="source-card"><header><strong>${esc(r.label)}</strong><code>${esc(r.table)}</code></header><div class="source-meta"><span>${num(r.rows,0)} 行 · ${esc(r.providers || "无数据")}</span><span>${time(r.latest)}</span></div></div>`).join("");
}

function stockLabel(row) {
  const code = String(row?.symbol ?? row?.code ?? "").trim();
  const name = String(row?.name ?? row?.stock_name ?? row?.["股票名称"] ?? "").trim();
  if (!code) return "—";
  if (!name) return `<strong>${esc(code)}</strong><span class="muted">（无名称）</span>`;
  return `<strong>${esc(code)}</strong><span>${esc(name)}</span>`;
}

function renderTables(data) {
  el("positionsBody").innerHTML = data.positions.map(r => `<tr><td class="symbol">${stockLabel(r)}</td><td>${num(r.quantity,0)}</td><td>${num(r.sellable_quantity,0)}</td><td>${num(r.average_cost)}</td><td>${num(r.market_price)}</td><td>${money(r.market_value)}</td><td class="${tone(r.unrealized_pnl)}">${money(r.unrealized_pnl)}</td><td>${esc(r.last_buy_date)}</td></tr>`).join("") || emptyRow(8);
  el("candidatesBody").innerHTML = data.candidates.map(r => `<tr><td class="symbol">${stockLabel(r)}</td><td class="score">${num(r.total_score)}</td><td>${num(r.current_price)}</td><td>${num(r.theoretical_limit)}</td><td>${pct(r.recommended_position)}</td><td>${pill(r.auto_order_allowed ? "允许" : "禁止", r.auto_order_allowed ? "allowed" : "blocked")}</td><td>${tags(r.reasons)}</td><td>${tags(r.warnings,true)}</td><td>${time(r.as_of_time)}<br><span class="source-tag">${esc(r.data_source)}</span></td></tr>`).join("") || emptyRow(9);
  el("signalsBody").innerHTML = data.signals.map(r => `<tr><td class="symbol">${stockLabel(r)}</td><td>${pill(r.side)}</td><td class="score">${num(r.score)}</td><td>${num(r.quantity,0)}</td><td>${num(r.limit_price)}</td><td>${pill(r.status)}</td><td>${esc(r.signal_version)}</td><td>${time(r.expires_at)}</td></tr>`).join("") || emptyRow(8);
  el("ordersBody").innerHTML = data.orders.map(r => `<tr><td><code>${esc(r.order_id)}</code></td><td class="symbol">${stockLabel(r)}</td><td>${pill(r.side)}</td><td>${num(r.quantity,0)} / ${num(r.filled_quantity,0)}</td><td>${num(r.limit_price)} / ${num(r.average_price)}</td><td>${pill(r.status)}</td><td>${esc(r.message)}</td><td>${time(r.created_at)}</td></tr>`).join("") || emptyRow(8);
  el("tradesBody").innerHTML = data.trades.map(r => `<tr><td><code>${esc(r.trade_id)}</code></td><td class="symbol">${stockLabel(r)}</td><td>${pill(r.side)}</td><td>${num(r.quantity,0)}</td><td>${num(r.price)}</td><td>${money(r.commission)}</td><td>${money(r.stamp_tax)}</td><td>${time(r.event_time)}</td></tr>`).join("") || emptyRow(8);
  el("jobsBody").innerHTML = data.jobs.map(r => `<tr><td>${esc(r.job_name)}</td><td>${esc(r.trade_date)}</td><td>${pill(r.status)}</td><td>${r.duration_seconds == null ? "—" : `${num(r.duration_seconds)}s`}</td><td>${time(r.started_at)}</td></tr>`).join("") || emptyRow(5);
  el("riskBody").innerHTML = data.risk_events.map(r => `<tr><td>${time(r.event_time)}</td><td class="symbol">${stockLabel(r)}</td><td>${esc(r.rule_name)}</td><td>${pill(r.allowed ? "通过" : "拒绝", r.allowed ? "allowed" : "blocked")}</td><td>${tags(r.details, !r.allowed)}</td></tr>`).join("") || emptyRow(5);
}

const indexName = (row) => pick(row, ["name", "index_name", "display_name"], row.symbol || "指数");
const indexChange = (row) => pick(row, ["pct_change", "change_pct", "percent"], null);

function analysisPanel(analysis, missingText) {
  if (!analysis) return `<div class="market-placeholder">${esc(missingText)}</div>`;
  const regime = String(analysis.regime || "UNKNOWN");
  const regimeClass = ["RISK_ON", "NEUTRAL", "RISK_OFF", "HALT"].includes(regime) ? regime : "NEUTRAL";
  const reasons = list(analysis.reasons);
  const warnings = list(analysis.warnings);
  const confidence = analysis.confidence == null ? "—" : flexiblePct(analysis.confidence);
  return `<div class="market-analysis-head"><div class="regime-orb ${regimeClass}">${esc(regime)}</div><div><strong class="market-score">${num(analysis.score, 1)}</strong><span>环境分 · 置信度 ${esc(confidence)}</span></div></div><p class="market-summary">${esc(analysis.summary || "本次分析未记录文字摘要。")}</p><h3>触发原因</h3>${reasons.length ? `<ul class="reason-list">${reasons.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : `<div class="market-placeholder compact">未记录触发原因</div>`}<h3>风险提示</h3>${warnings.length ? `<ul class="warning-list">${warnings.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : `<div class="market-placeholder compact">未记录额外风险提示</div>`}`;
}

function renderIndexCards(rows) {
  const order = ["000001", "399001", "399006", "000300", "000852"];
  const sorted = [...rows].sort((a, b) => {
    const ai = order.indexOf(String(a.symbol || a.code || "").replace(/^(sh|sz)/i, ""));
    const bi = order.indexOf(String(b.symbol || b.code || "").replace(/^(sh|sz)/i, ""));
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
  });
  const cards = sorted.map(row => {
    const change = indexChange(row);
    return `<article class="index-card"><header><strong>${esc(indexName(row))}</strong><code>${esc(row.symbol || row.code)}</code></header><div class="index-price">${num(pick(row, ["price", "close", "current"], 0), 2)}</div><div class="index-change ${tone(change)}">${esc(marketPct(change))}</div><footer><span>高 ${num(pick(row,["high"],0),2)}</span><span>低 ${num(pick(row,["low"],0),2)}</span></footer></article>`;
  });
  while (cards.length < 5) cards.push(`<article class="index-card missing"><strong>指数数据缺失</strong><span>核心指数未达到 5/5 质量门槛</span></article>`);
  el("realtimeIndexGrid").innerHTML = cards.slice(0, 5).join("");
}

function renderMarketQuality(snapshot, analysis) {
  const quality = analysis?.data_quality || {};
  const statuses = snapshot?.source_status || {};
  const coverage = pick(snapshot, ["quote_coverage"], pick(quality, ["quote_coverage", "coverage"], null));
  const lag = pick(snapshot, ["max_lag_seconds"], pick(quality, ["max_lag_seconds", "lag_seconds"], null));
  const total = pick(snapshot, ["total_symbols"], pick(quality, ["total_symbols"], null));
  const qualityRows = [
    ["沪深A股覆盖率", flexiblePct(coverage), Number(coverage || 0) >= 0.95 || Number(coverage || 0) >= 95],
    ["核心指数", `${(analysis?.metrics?.core_index_count ?? snapshot?.index_count ?? "—")} / 5`, Number(analysis?.metrics?.core_index_count ?? snapshot?.index_count ?? 0) >= 5],
    ["最大源端时滞", lag == null ? "—" : `${num(lag, 0)} 秒`, Number(lag || Infinity) <= 120],
    ["有效股票样本", total == null ? "—" : num(total, 0), Number(total || 0) > 0],
  ];
  const statusEntries = Array.isArray(statuses)
    ? statuses.map((value, index) => [value?.provider || `source-${index + 1}`, value])
    : Object.entries(statuses);
  const sourceRows = statusEntries.map(([name, value]) => {
    if (typeof value !== "object" || value == null) return `<li><span>${esc(name)}</span><code>${esc(value)}</code></li>`;
    const parts = [value.ok ? "可用" : "不可用"];
    if (value.rows != null) parts.push(`${num(value.rows, 0)} 行`);
    if (value.coverage != null) parts.push(`覆盖 ${flexiblePct(value.coverage)}`);
    if (value.error) parts.push(String(value.error));
    return `<li><span>${esc(name)}</span><code>${esc(parts.join(" · "))}</code></li>`;
  }).join("");
  el("realtimeQuality").innerHTML = `<div class="quality-grid">${qualityRows.map(([label,value,ok]) => `<div class="quality-item ${ok ? "quality-ok" : "quality-bad"}"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`).join("")}</div>${sourceRows ? `<ul class="source-status-list">${sourceRows}</ul>` : `<div class="market-placeholder compact">未记录分数据源状态</div>`}`;
}

function sectorRows(rows, includeTime) {
  const columns = includeTime ? 9 : 8;
  return rows.slice(0, 30).map(row => `<tr><td class="score">${num(row.rank_no,0)}</td><td class="symbol"><strong>${esc(row.sector_name)}</strong><span>${esc(row.sector_type || row.sector_code)}</span></td><td class="${tone(row.change_pct)}">${esc(marketPct(row.change_pct))}</td><td>${esc(flexiblePct(row.up_ratio))}</td><td>${num(row.limit_up_count,0)}</td><td>${humanAmount(row.amount)}</td><td class="score">${num(row.rotation_score,1)}</td><td>${num(row.constituent_count,0)} / ${esc(flexiblePct(row.quote_coverage))}</td>${includeTime ? `<td>${time(row.as_of_time)}<br><span class="source-tag">${esc(row.data_source)}</span></td>` : ""}</tr>`).join("") || emptyRow(columns, "该时点没有可用行业聚合数据");
}

function renderRealtime(data) {
  state.marketRealtime = data;
  const hasData = Boolean(data.snapshot || data.analysis);
  el("marketRealtimeEmpty").classList.toggle("hidden", hasData);
  el("marketRealtimeContent").classList.toggle("hidden", !hasData);
  if (!hasData) return;
  const s = data.snapshot || {};
  const context = el("realtimeContext");
  const notices = [];
  if (data.meta.trade_date !== shanghaiToday()) notices.push(`正在查看 ${data.meta.trade_date} 的历史快照，不是今日实时行情。`);
  if (data.meta.stale_reason) notices.push(data.meta.stale_reason);
  else if (data.meta.status !== "ok") notices.push("快照或分析结论不完整，不能通过实时质量门槛。");
  context.classList.toggle("hidden", !notices.length);
  context.textContent = notices.join(" ");
  el("realtimeFreshness").textContent = `${time(data.meta.as_of_time)} · ${data.meta.data_source || "来源未记录"}`;
  el("realtimeKpiGrid").innerHTML = [
    card("上涨 / 下跌", `${num(s.advancers,0)} / ${num(s.decliners,0)}`, `沪深A股样本 · 平盘 ${num(s.flat_count,0)}`),
    card("市场涨跌中位数", marketPct(s.median_pct_change), `平均 ${marketPct(s.mean_pct_change)}`, tone(s.median_pct_change)),
    card("封于涨停 / 跌停价", `${num(s.limit_up_count,0)} / ${num(s.limit_down_count,0)}`, "沪深逐股价格状态；与公开涨跌停池口径可能不同"),
    card("沪深A股成交额", humanAmount(s.total_amount), s.amount_change_pct == null ? "预计全天5日基线不足" : `预计全天较5日均值 ${marketPct(s.amount_change_pct)}`),
    card("行情覆盖率", flexiblePct(s.quote_coverage), `股票样本 ${num(s.total_symbols,0)}`),
    card("最大行情时滞", s.max_lag_seconds == null ? "—" : `${num(s.max_lag_seconds,0)} 秒`, `会话 ${s.session || "未标记"}`, Number(s.max_lag_seconds || 0) > 120 ? "negative" : ""),
  ].join("");
  renderIndexCards(data.indexes || []);
  el("realtimeAnalysis").innerHTML = analysisPanel(data.analysis, "该时点没有可用市场分析结论");
  renderMarketQuality(s, data.analysis);
  el("realtimeSectorsBody").innerHTML = sectorRows(data.sectors || [], true);
  const timeline = [...(data.timeline || [])].reverse().slice(0, 36);
  el("realtimeTimelineBody").innerHTML = timeline.map(row => `<tr><td>${time(row.as_of_time || row.event_time)}</td><td>${esc(row.session)}</td><td>${num(row.advancers,0)} / ${num(row.decliners,0)} / ${num(row.flat_count,0)}</td><td class="${tone(row.median_pct_change)}">${esc(marketPct(row.median_pct_change))}</td><td>${num(row.limit_up_count,0)} / ${num(row.limit_down_count,0)}</td><td>${humanAmount(row.total_amount)}</td><td>${esc(flexiblePct(row.quote_coverage))}</td><td>${row.max_lag_seconds == null ? "—" : `${num(row.max_lag_seconds,0)} 秒`}</td></tr>`).join("") || emptyRow(8, "该交易日尚无日内快照");
}

const metricLabels = {
  amount_vs_5d: "成交额 / 5 日均值", amount_vs_20d: "成交额 / 20 日均值",
  up_ratio_vs_5d: "上涨比例较 5 日", volatility_vs_20d: "波动率较 20 日",
  trend_score: "趋势分", breadth_score: "宽度分", volume_score: "量能分",
  sentiment_score: "情绪分", sector_score: "行业扩散分", market_score: "市场总分",
};

function metricGrid(value, emptyText) {
  const rows = value && typeof value === "object" && !Array.isArray(value) ? Object.entries(value) : [];
  if (!rows.length) return `<div class="market-placeholder">${esc(emptyText)}</div>`;
  return `<div class="comparison-grid">${rows.slice(0, 12).map(([key, raw]) => {
    const shown = typeof raw === "number" ? num(raw, 2) : typeof raw === "object" ? JSON.stringify(raw) : raw;
    return `<div><span>${esc(metricLabels[key] || key.replaceAll("_", " "))}</span><strong>${esc(shown)}</strong></div>`;
  }).join("")}</div>`;
}

function renderEod(data) {
  state.marketEod = data;
  const hasData = Boolean(data.summary || data.analysis);
  el("marketEodEmpty").classList.toggle("hidden", hasData);
  el("marketEodContent").classList.toggle("hidden", !hasData);
  if (!hasData) return;
  const summary = data.summary || {};
  const analysis = data.analysis || {};
  const context = el("eodContext");
  const notices = data.meta.status === "ok" ? [] : ["盘后汇总或分析结果不完整，当前内容仅供数据核对，不能视为完整复盘。"];
  context.classList.toggle("hidden", !notices.length);
  context.textContent = notices.join(" ");
  const metrics = { ...(analysis.metrics || {}), ...(summary.metrics || {}), ...(summary.comparisons || {}) };
  const values = { ...metrics, ...summary };
  const report = el("marketReviewLink");
  report.classList.toggle("disabled", !data.meta.report_url);
  report.href = data.meta.report_url || "#";
  el("eodFreshness").textContent = `${time(data.meta.as_of_time)} · ${data.meta.data_source || "来源未记录"}`;
  el("eodKpiGrid").innerHTML = [
    card("市场状态", analysis.regime || summary.regime || "—", `环境分 ${num(analysis.score ?? summary.score,1)}`),
    card("上涨 / 下跌", `${num(pick(values,["advancers","up_count"],0),0)} / ${num(pick(values,["decliners","down_count"],0),0)}`, `上涨比例 ${flexiblePct(pick(values,["up_ratio","advancing_ratio"],null))}`),
    card("封于涨停 / 跌停价", `${num(pick(values,["limit_up_count"],0),0)} / ${num(pick(values,["limit_down_count"],0),0)}`, `逐股价格口径 · 炸板 ${num(pick(values,["break_limit_count","broken_limit_count"],0),0)}`),
    card("收盘成交额", humanAmount(pick(values,["total_amount"],null)), `较 5 日 ${marketPct(pick(values,["amount_change_pct","amount_vs_5d_pct"],null))}`),
    card("行情覆盖率", flexiblePct(pick(values,["quote_coverage"],null)), `最大时滞 ${num(pick(values,["max_lag_seconds"],0),0)} 秒`),
    card("行业样本", num((data.sectors || []).length,0), "本地成分股聚合"),
  ].join("");
  el("eodAnalysis").innerHTML = analysisPanel(data.analysis, summary.summary || "该交易日没有可用盘后结论");
  el("eodComparisons").innerHTML = metricGrid(summary.comparisons || analysis.metrics, "尚无 5 日 / 20 日历史基线比较");
  el("eodSectorsBody").innerHTML = sectorRows(data.sectors || [], false);
  const warnings = [...new Set([...list(analysis.warnings), ...list(summary.limitations)])];
  const quality = analysis.data_quality || summary.data_quality || {};
  el("eodDisclosures").innerHTML = `<section><h3>数据质量</h3>${metricGrid(quality, "未记录结构化数据质量")}</section><section><h3>限制与风险</h3>${warnings.length ? `<ul class="warning-list">${warnings.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : `<div class="market-placeholder">未记录额外限制；免费行情仍可能受接口可用性影响。</div>`}</section>`;
}

function renderCopilot(data) {
  state.copilot = data;
  const r = data.reasoning;
  const hasData = Boolean(r);
  el("copilotEmpty").classList.toggle("hidden", hasData);
  el("copilotContent").classList.toggle("hidden", !hasData);
  if (!hasData) return;
  const report = el("copilotReportLink");
  report.classList.toggle("disabled", !r.report_available);
  report.href = r.report_url || "#";
  el("copilotKpiGrid").innerHTML = [
    card("认知立场", r.stance, `市场状态 ${r.market_regime}`),
    card("证据置信度", flexiblePct(r.confidence), `状态 ${r.status}`),
    card("证据条目", String(list(r.evidence).length), "全部绑定来源和内容哈希"),
    card("可证伪假设", String(list(r.hypotheses).length), "基准 / 强化 / 风险"),
    card("执行权限", r.execution_authority, "Copilot 永久只读"),
    card("人工确认", r.requires_human_confirmation ? "必须" : "异常", "资金动作不能自动放行"),
  ].join("");
  el("copilotSummary").innerHTML = `<div class="market-analysis-head"><div class="regime-orb ${esc(r.market_regime)}">${esc(r.market_regime)}</div><div><strong class="market-score">${esc(r.stance)}</strong><span>${time(r.as_of_time)} · ${esc(r.engine_version)}</span></div></div><p class="market-summary">${esc(r.summary)}</p>`;
  el("copilotActions").innerHTML = `<h3>建议调用的规则</h3>${tags(r.recommended_actions)}<h3>系统级禁止</h3>${tags(r.prohibited_actions, true)}`;
  el("copilotHypotheses").innerHTML = list(r.hypotheses).map(item => `<article class="hypothesis-card"><header><strong>${esc(item.name)}</strong><span>${flexiblePct(item.support_score)}</span></header><h3>确认条件</h3>${tags(item.confirmation)}<h3>失效条件</h3>${tags(item.invalidation, true)}<h3>规则响应</h3>${tags(item.rule_response)}</article>`).join("") || `<div class="market-placeholder">未生成市场假设</div>`;
  el("copilotFeedback").innerHTML = list(r.feedback).map(item => {
    const outcome = item.outcome || {}; const changes = outcome.changes || {};
    const lessons = list(item.lessons).map(x => x.text || x);
    return `<article class="feedback-card"><header><div><strong>${esc(item.outcome_status)}</strong><span>${esc(item.review_date)} · ${esc(item.evaluation_version)}</span></div>${pill(item.outcome_status)}</header><p>观测交易日 ${esc(item.source_trade_date)} · 市场评分变化 ${num(changes.score_delta, 2)} · 上涨比例变化 ${flexiblePct(changes.advancing_ratio_delta)}</p><div>${tags(lessons)}</div><code>${esc(item.outcome_hash)}</code></article>`;
  }).join("") || `<div class="market-placeholder">下一完整交易日收盘后可运行“校准历史判断”；系统不会提前使用未来行情。</div>`;
  el("copilotEvidenceBody").innerHTML = list(r.evidence).map(item => `<tr><td><strong>${esc(item.title)}</strong><br><span class="source-tag">${esc(item.evidence_type)}</span></td><td class="score">${flexiblePct(item.trust_score)}</td><td>${pill(item.freshness_status)}</td><td><code>${esc(item.source_table)}</code></td><td>${esc(item.data_source)}</td><td class="evidence-value">${esc(JSON.stringify(item.value))}</td></tr>`).join("") || emptyRow(6, "没有通过质量门的证据");
  el("copilotAsOf").textContent = `截止 ${time(r.as_of_time)}`;
  el("copilotLimitations").innerHTML = `<section><h3>限制披露</h3>${tags(r.limitations, true)}</section><section><h3>审计指纹</h3><div class="fingerprint"><span>input_hash</span><code>${esc(r.input_hash)}</code><span>config_hash</span><code>${esc(r.config_hash)}</code></div></section>`;
}

async function loadMarket(kind, showLoading=true) {
  if (showLoading) el("loading").classList.remove("hidden");
  try {
    const query = state.date ? `?trade_date=${encodeURIComponent(state.date)}` : "";
    const response = await fetch(`/api/market/${kind}${query}`, { cache:"no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (kind === "realtime") renderRealtime(data); else renderEod(data);
  } catch (error) {
    el("alertBar").classList.remove("hidden");
    el("alertBar").textContent = `${kind === "realtime" ? "今日大盘" : "盘后分析"}读取失败：${error.message}`;
  } finally { if (showLoading) el("loading").classList.add("hidden"); }
}

async function loadCopilot(showLoading=true) {
  if (showLoading) el("loading").classList.remove("hidden");
  try {
    const query = state.date ? `?trade_date=${encodeURIComponent(state.date)}` : "";
    const response = await fetch(`/api/copilot${query}`, { cache:"no-store" });
    if (!response.ok) throw new Error(`Copilot API ${response.status}`);
    renderCopilot(await response.json());
  } catch (error) {
    el("copilotEmpty").classList.remove("hidden");
    el("copilotContent").classList.add("hidden");
    el("copilotEmpty").querySelector("span").textContent = `读取失败：${error.message}`;
  } finally { if (showLoading) el("loading").classList.add("hidden"); }
}

function renderBacktests(payload) {
  state.backtests = payload;
  const selected = payload.selected;
  el("backtestEmpty").classList.toggle("hidden", Boolean(selected));
  el("backtestContent").classList.toggle("hidden", !selected);
  el("backtestRuns").innerHTML = (payload.runs || []).map(run => `<tr><td>${time(run.started_at)}</td><td>${esc(run.requested_start || "全部")} → ${esc(run.requested_end || "全部")}</td><td>${pill(run.status)}</td><td>${run.metrics ? pct(run.metrics.total_return) : "—"}</td><td>${run.metrics ? pct(run.metrics.max_drawdown) : "—"}</td><td>${run.metrics ? num(run.metrics.trade_count,0) : "—"}</td><td><button class="button ghost backtest-run-button" data-backtest-id="${esc(run.backtest_id)}">查看</button></td><td><button class="button ghost danger backtest-delete-button" data-backtest-delete="${esc(run.backtest_id)}">删除</button></td></tr>`).join("") || emptyRow(8);
  if (!selected) return;
  const m = selected.metrics || {};
  el("backtestKpis").innerHTML = [
    card("总收益", pct(m.total_return), `年化 ${pct(m.annualized_return)}`, tone(m.total_return)),
    card("最大回撤", pct(m.max_drawdown), `Calmar ${num(m.calmar)}`, "negative"),
    card("Sharpe / Sortino", `${num(m.sharpe)} / ${num(m.sortino)}`, "风险调整收益"),
    card("胜率", pct(m.win_rate), `盈亏比 ${num(m.profit_loss_ratio)}`),
    card("完成交易", num(m.trade_count,0), `平均持有 ${num(m.average_holding_days)} 个交易日`),
    card("未成交 / 风控拒绝", `${num(m.unfilled_count,0)} / ${num(m.risk_rejection_count,0)}`, `样本 ${num(selected.input_symbols,0)} 只股票`),
  ].join("");
  el("backtestRange").textContent = `${selected.requested_start || selected.input_start || "—"} → ${selected.requested_end || selected.input_end || "—"}`;
  const chart = el("backtestChart"); chart.src = selected.chart_url ? `${selected.chart_url}?t=${Date.now()}` : ""; chart.classList.toggle("hidden", !selected.chart_url);
  el("backtestDisclosure").innerHTML = `<section><h3>严格时序</h3><div class="fingerprint"><span>信号 ${esc(m.signal_timing)}</span><span>入场 ${esc(m.entry_timing)}</span><span>最早退出 ${esc(m.earliest_exit_timing)}</span><code>daily_proxy=${esc(m.daily_proxy)} · lookahead_free=${esc(m.lookahead_free)}</code></div></section><section><h3>限制</h3><p class="market-summary">${esc(m.limitations || "暂无说明")}</p><div class="tags"><span class="tag warn">历史成分股未重建：${m.survivorship_bias ? "存在幸存者偏差" : "否"}</span></div></section>`;
  el("backtestTrades").innerHTML = (selected.trades || []).map(row => `<tr><td class="symbol">${stockLabel(row)}</td><td>${esc(row.signal_date)}</td><td>${esc(row.entry_date)}</td><td>${esc(row.exit_date)}</td><td>${num(row.entry)} / ${num(row.exit)}</td><td>${num(row.quantity,0)}</td><td>${num(row.holding_days,0)}</td><td class="${tone(row.pnl)}">${money(row.pnl)}</td><td class="${tone(row.return)}">${pct(row.return)}</td></tr>`).join("") || emptyRow(9, "该区间没有完成交易；系统不会为凑交易而降低阈值。");
}

async function loadBacktests(backtestId=null, showLoading=true) {
  if (showLoading) el("loading").classList.remove("hidden");
  try {
    const url = backtestId ? `/api/backtests/${encodeURIComponent(backtestId)}` : "/api/backtests";
    const response = await fetch(url, {cache:"no-store"}); const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
    renderBacktests(payload);
  } catch (error) { showActionStatus(`回测结果读取失败：${error.message}`, "failed"); }
  finally { if (showLoading) el("loading").classList.add("hidden"); }
}

async function deleteBacktest(backtestId) {
  if (!backtestId) return;
  if (!window.confirm(`确认删除回测记录 ${backtestId.slice(0, 8)}…？\n将同时删除对应报告目录，且不可恢复。`)) return;
  try {
    if (!state.actionToken) await loadActions();
    const response = await fetch(`/api/backtests/${encodeURIComponent(backtestId)}`, {
      method: "DELETE",
      headers: { "X-Quant-Action-Token": state.actionToken },
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`);
    showActionStatus(`已删除回测 ${backtestId.slice(0, 8)}…`, "success");
    await loadBacktests(null, true);
  } catch (error) {
    showActionStatus(`删除回测失败：${error.message}`, "failed");
  }
}

function render(data) {
  state.data = data;
  state.date = data.meta.trade_date;
  renderStatus(data); renderDates(data.meta); renderSummary(data); renderRegime(data.regime);
  renderChart(data.equity_curve); renderSources(data.sources); renderTables(data);
}

async function loadDashboard(showLoading=true) {
  if (showLoading) el("loading").classList.remove("hidden");
  try {
    const query = state.date ? `?trade_date=${encodeURIComponent(state.date)}` : "";
    const response = await fetch(`/api/dashboard${query}`, { cache:"no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    render(await response.json());
  } catch (error) {
    el("healthDot").className = "bad"; el("healthText").textContent = "本机服务异常";
    el("alertBar").classList.remove("hidden"); el("alertBar").textContent = `看板读取失败：${error.message}`;
  } finally { el("loading").classList.add("hidden"); }
}

async function loadLog() {
  el("logOutput").textContent = "读取中…";
  try {
    const response = await fetch(`/api/logs/${state.log}?lines=180`, { cache:"no-store" });
    const data = await response.json();
    el("logOutput").textContent = data.lines.length ? data.lines.join("\n") : "日志文件尚无内容。";
    el("logOutput").scrollTop = el("logOutput").scrollHeight;
  } catch (error) { el("logOutput").textContent = `日志读取失败：${error.message}`; }
}

function showActionStatus(message, kind="running") {
  const box = el("actionStatus");
  box.className = `action-status ${kind === "running" ? "" : kind}`.trim();
  box.innerHTML = `<span>${esc(message)}</span>${kind === "running" ? `<span class="pill RUNNING">RUNNING</span>` : ""}`;
}

function renderActionGrid() {
  const grid = el("actionGrid");
  if (!grid) return;
  grid.innerHTML = state.actions.map(action => `<section class="action-card"><strong>${esc(action.label)}</strong><p>${esc(action.description)}</p><button class="button ${action.name === "market-realtime" ? "primary" : "ghost"} action-button" data-action="${esc(action.name)}" ${action.accepts_date ? 'data-use-date="true"' : ""} ${action.enabled ? "" : "disabled"}>${esc(action.label)}</button></section>`).join("");
}

async function loadActions() {
  const [listResponse, tokenResponse] = await Promise.all([
    fetch("/api/actions", { cache:"no-store" }),
    fetch("/api/action-token", { cache:"no-store" }),
  ]);
  if (!listResponse.ok || !tokenResponse.ok) throw new Error("任务控制初始化失败");
  const actionData = await listResponse.json();
  state.actions = actionData.actions || [];
  state.actionToken = (await tokenResponse.json()).token;
  renderActionGrid();
}

const pause = milliseconds => new Promise(resolve => window.setTimeout(resolve, milliseconds));

async function refreshAfterAction(name) {
  await loadDashboard(false);
  if (name === "market-realtime" || state.view === "market-realtime") await loadMarket("realtime", false);
  if (name === "market-eod" || state.view === "market-eod") await loadMarket("eod", false);
  if (name === "copilot" || state.view === "copilot") await loadCopilot(false);
  if (name === "backtest" || state.view === "backtest") await loadBacktests(null, false);
  if (["generate-signals", "execute-buy", "execute-sell", "plan-exits", "submit-exit-auction", "check-exit-auction", "fallback-exit", "reconcile", "eod", "report", "smoke-test"].includes(name)) await loadDashboard(false);
}

async function runAction(button) {
  const name = button.dataset.action;
  const spec = state.actions.find(item => item.name === name) || {};
  if (!state.actionToken) await loadActions();
  if (["execute-buy", "execute-sell", "plan-exits", "submit-exit-auction", "check-exit-auction", "fallback-exit", "smoke-test"].includes(name)) {
    const confirmed = window.confirm(`${spec.label || button.textContent}\n\n该操作仅在 PAPER 模式执行，并继续受时间窗、T+1 与风控约束。是否继续？`);
    if (!confirmed) return;
  }
  const useDate = button.dataset.useDate === "true" || spec.accepts_date;
  let query = useDate && state.date ? `?trade_date=${encodeURIComponent(state.date)}` : "";
  if (spec.accepts_range) {
    const start = el("backtestStart").value, end = el("backtestEnd").value;
    if (!start || !end) { showActionStatus("请选择完整的回测开始和结束日期。", "failed"); return; }
    if (start > end) { showActionStatus("回测开始日期不得晚于结束日期。", "failed"); return; }
    query = `?start_date=${encodeURIComponent(start)}&end_date=${encodeURIComponent(end)}`;
  }
  document.querySelectorAll(`[data-action="${CSS.escape(name)}"]`).forEach(item => { item.disabled = true; });
  showActionStatus(`正在启动：${spec.label || name}`);
  try {
    const response = await fetch(`/api/actions/${encodeURIComponent(name)}${query}`, {
      method:"POST",
      headers:{ "X-Quant-Action-Token":state.actionToken, "Content-Type":"application/json" },
      body:"{}",
      cache:"no-store",
    });
    const started = await response.json();
    if (!response.ok) throw new Error(started.detail || `HTTP ${response.status}`);
    let record = started;
    for (let attempt = 0; attempt < 900 && ["QUEUED", "RUNNING"].includes(record.status); attempt += 1) {
      await pause(1000);
      const statusResponse = await fetch(`/api/actions/status/${encodeURIComponent(record.action_id)}`, { cache:"no-store" });
      record = await statusResponse.json();
      if (!statusResponse.ok) throw new Error(record.detail || `HTTP ${statusResponse.status}`);
      showActionStatus(`${record.label}：${record.status === "QUEUED" ? "等待执行" : "正在运行"}`);
    }
    if (record.status === "SUCCESS") {
      showActionStatus(`${record.label}已完成。页面数据已刷新。`, "success");
      await refreshAfterAction(name);
    } else if (record.status === "FAILED") {
      throw new Error(record.error || "任务执行失败，请查看系统日志");
    } else {
      throw new Error("任务仍在后台运行，请稍后刷新查看 job_runs")
    }
  } catch (error) {
    showActionStatus(`${spec.label || name}失败：${error.message}`, "failed");
  } finally {
    document.querySelectorAll(`[data-action="${CSS.escape(name)}"]`).forEach(item => { item.disabled = spec.enabled === false; });
  }
}

function initNavigation() {
  document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => {
    const view = button.dataset.view;
    state.view = view;
    document.querySelectorAll(".nav-item").forEach(x => x.classList.toggle("active", x === button));
    document.querySelectorAll(".view").forEach(x => x.classList.toggle("active", x.dataset.viewPanel === view));
    el("pageTitle").textContent = titles[view];
    if (view === "logs") loadLog();
    if (view === "market-realtime") loadMarket("realtime", true);
    if (view === "market-eod") loadMarket("eod", true);
    if (view === "copilot") loadCopilot(true);
    if (view === "backtest") loadBacktests(null, true);
  }));
}

function initLogs() {
  el("logTabs").innerHTML = logNames.map(name => `<button class="tab ${name === state.log ? "active" : ""}" data-log="${name}">${name}.log</button>`).join("");
  el("logTabs").addEventListener("click", event => {
    const button = event.target.closest("[data-log]"); if (!button) return;
    state.log = button.dataset.log;
    document.querySelectorAll(".tab").forEach(x => x.classList.toggle("active", x === button)); loadLog();
  });
  el("reloadLogs").addEventListener("click", loadLog);
}

document.addEventListener("DOMContentLoaded", async () => {
  initNavigation(); initLogs();
  const defaultEnd = shanghaiToday();
  const defaultStartDate = new Date(`${defaultEnd}T00:00:00+08:00`);
  defaultStartDate.setMonth(defaultStartDate.getMonth() - 3);
  el("backtestEnd").value = defaultEnd;
  el("backtestStart").value = defaultStartDate.toISOString().slice(0, 10);
  el("reloadBacktests").addEventListener("click", () => loadBacktests(null, true));
  document.addEventListener("click", event => {
    const deleteButton = event.target.closest("[data-backtest-delete]");
    if (deleteButton) { deleteBacktest(deleteButton.dataset.backtestDelete); return; }
    const backtestButton = event.target.closest("[data-backtest-id]");
    if (backtestButton) { loadBacktests(backtestButton.dataset.backtestId, true); return; }
    const actionButton = event.target.closest("[data-action]");
    if (actionButton && !actionButton.disabled) { runAction(actionButton); return; }
    const jump = event.target.closest("[data-view-jump]");
    if (jump) document.querySelector(`.nav-item[data-view="${CSS.escape(jump.dataset.viewJump)}"]`)?.click();
  });
  el("refreshButton").addEventListener("click", async () => {
    await loadDashboard(true);
    if (state.view === "market-realtime") await loadMarket("realtime", true);
    if (state.view === "market-eod") await loadMarket("eod", true);
    if (state.view === "copilot") await loadCopilot(true);
    if (state.view === "backtest") await loadBacktests(null, true);
  });
  el("tradeDate").addEventListener("change", async event => {
    state.date = event.target.value;
    await loadDashboard(true);
    if (state.view === "market-realtime") await loadMarket("realtime", true);
    if (state.view === "market-eod") await loadMarket("eod", true);
    if (state.view === "copilot") await loadCopilot(true);
  });
  try { await loadActions(); } catch (error) { showActionStatus(error.message, "failed"); }
  await loadDashboard(true);
  const seconds = state.data?.meta?.auto_refresh_seconds || 30;
  state.timer = window.setInterval(async () => {
    await loadDashboard(false);
    if (state.view === "market-realtime") await loadMarket("realtime", false);
    if (state.view === "market-eod") await loadMarket("eod", false);
    if (state.view === "copilot") await loadCopilot(false);
    if (state.view === "backtest") await loadBacktests(null, false);
  }, seconds * 1000);
});
