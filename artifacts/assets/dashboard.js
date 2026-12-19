(() => {
  "use strict";

  const data = window.STUDY_DATA || { subjects: [], subtopics: [], suggestions: [], anomalies: [], activity: [], daily_activity: [], artifacts: [], source_links: {} };
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character]));
  const icon = (name, className = "icon") => `<svg class="${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const colors = {
    db: { name: "Databases", short: "DB", color: "var(--orange)", light: "var(--orange-light)", wash: "var(--orange-wash)", ink: "var(--orange-ink)" },
    oop: { name: "Object-Oriented Programming", short: "OOP", color: "var(--pink)", light: "var(--pink-light)", wash: "var(--pink-wash)", ink: "var(--pink-ink)" },
    os: { name: "Operating Systems", short: "OS", color: "var(--blue)", light: "var(--blue-light)", wash: "var(--blue-wash)", ink: "var(--blue-ink)" },
    cn: { name: "Computer Networks", short: "CN", color: "var(--green)", light: "var(--green-light)", wash: "var(--green-wash)", ink: "var(--green)" },
  };
  const modes = {
    learn: { label: "Learning", color: "var(--orange)", light: "var(--orange-light)" },
    revise: { label: "Revision", color: "var(--pink)", light: "var(--pink-light)" },
    interview: { label: "Interviews", color: "var(--blue)", light: "var(--blue-light)" },
  };
  const assessmentSeries = { label: "Assessments", color: "var(--green)" };
  const tableState = { subject: "all", tier: "all", evidence: "all", query: "", page: 1, pageSize: 5, sort: null };
  const chartVisible = new Set([...Object.keys(modes), "assessments"]);
  const chartSubjectVisible = new Set([...Object.keys(colors), "assessments"]);
  let chartView = "mode";
  let currentBuckets = [];
  let heatmapDays = [];
  let toastTimer;

  function dateLabel(value, includeYear = false) {
    if (!value) return "Never";
    return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", ...(includeYear ? { year: "numeric" } : {}) }).format(new Date(value));
  }

  function timeLabel(value) {
    return new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function ago(value) {
    if (!value) return "No activity";
    const days = Math.floor((Date.now() - new Date(value).getTime()) / 86400000);
    return days <= 0 ? "Today" : days === 1 ? "Yesterday" : `${days}d ago`;
  }

  function minutes(value) {
    const total = Math.round(value || 0);
    if (total < 60) return `${total}m`;
    const hours = Math.floor(total / 60);
    const remainder = total % 60;
    return remainder ? `${hours}h ${remainder}m` : `${hours}h`;
  }

  function dayKey(date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  function parseDay(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day, 12);
  }

  function addDays(date, amount) {
    const next = new Date(date);
    next.setDate(next.getDate() + amount);
    return next;
  }

  function dailySeconds(day) {
    return (day.learn_seconds || 0) + (day.revise_seconds || 0) + (day.interview_seconds || 0);
  }

  function fullDateLabel(value) {
    return new Intl.DateTimeFormat(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" }).format(parseDay(value));
  }

  function formatPriority(value) {
    const number = Number(value || 0);
    return Number.isInteger(number) ? String(number) : String(Math.round(number * 100) / 100);
  }

  function subjectName(item) {
    return item.subject_title || colors[item.subject]?.name || item.subject || "Unknown subject";
  }

  function priorityBreakdown(item) {
    return (item.priority_breakdown || []).map((part) => `${part.label} ${formatPriority(part.value)}`).join(" + ");
  }

  function empty(text) {
    return `<div class="empty-state">${esc(text)}</div>`;
  }

  function toast(message) {
    clearTimeout(toastTimer);
    $("toast").textContent = message;
    $("toast").hidden = false;
    $("action-status").textContent = message;
    toastTimer = setTimeout(() => { $("toast").hidden = true; }, 2800);
  }

  const timeCorrections = data.time_corrections || {};
  function eventSeconds(event) {
    const corrected = event.session_id ? timeCorrections[event.session_id] : undefined;
    if (typeof corrected === "number") return corrected;
    return event.data?.active_seconds ?? (event.data?.minutes || 0) * 60;
  }

  function period() {
    const days = Number($("period-select").value);
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    start.setDate(start.getDate() - days + 1);
    const end = new Date();
    end.setHours(23, 59, 59, 999);
    const previousStart = new Date(start);
    previousStart.setDate(previousStart.getDate() - days);
    const previousEnd = new Date(start.getTime() - 1);
    return { days, start, end, previousStart, previousEnd };
  }

  function inRange(event, start, end) {
    const timestamp = new Date(event.timestamp);
    return timestamp >= start && timestamp <= end;
  }

  function studyEvents(start, end) {
    return data.activity.filter((event) => ["session_finish", "external_study"].includes(event.type) && inRange(event, start, end));
  }

  function assessmentEvents(start, end) {
    return data.activity.filter((event) => event.type === "assessment" && event.data?.context !== "diagnostic" && inRange(event, start, end));
  }

  function totalSeconds(events) {
    return events.reduce((total, event) => total + eventSeconds(event), 0);
  }

  function percentDelta(current, previous) {
    if (!previous) return { text: current ? "New" : "0%", direction: current ? "positive" : "neutral", iconName: current ? "arrow" : "check" };
    const value = (current - previous) / previous * 100;
    return { text: `${value >= 0 ? "+" : ""}${Math.round(value)}%`, direction: value >= 0 ? "positive" : "negative", iconName: value >= 0 ? "arrow" : "chevron" };
  }

  function tickStrip(ratio, color) {
    const filled = Math.round(Math.max(0, Math.min(1, ratio)) * 20);
    return `<div class="tick-strip" style="--series:${color}" aria-hidden="true">${Array.from({ length: 20 }, (_, index) => `<i class="${index < filled ? "filled" : ""}"></i>`).join("")}</div>`;
  }

  function renderKpis() {
    const range = period();
    const currentStudy = studyEvents(range.start, range.end);
    const previousStudy = studyEvents(range.previousStart, range.previousEnd);
    const currentAssessments = assessmentEvents(range.start, range.end);
    const previousAssessments = assessmentEvents(range.previousStart, range.previousEnd);
    const currentMinutes = totalSeconds(currentStudy) / 60;
    const overrunSeconds = currentStudy.reduce((sum, event) => sum + Number(event.data?.overrun_seconds || 0), 0);
    const activeLearningMinutes = Math.max(0, currentMinutes - overrunSeconds / 60);
    const currentOverrunMinutes = overrunSeconds / 60;
    const previousMinutes = totalSeconds(previousStudy) / 60;
    const currentAverage = currentAssessments.length ? currentAssessments.reduce((sum, event) => sum + Number(event.data.score || 0), 0) / currentAssessments.length : 0;
    const previousAverage = previousAssessments.length ? previousAssessments.reduce((sum, event) => sum + Number(event.data.score || 0), 0) / previousAssessments.length : 0;
    const studyDelta = percentDelta(currentMinutes, previousMinutes);
    const assessmentDelta = percentDelta(currentAssessments.length, previousAssessments.length);
    const scoreDifference = currentAverage - previousAverage;
    const due = data.subtopics.filter((item) => item.next_review_at && new Date(item.next_review_at) <= new Date(Date.now() + 86400000)).length;
    const cards = [
      {
        id: "study-time", label: "Active learning", iconName: "clock", value: minutes(activeLearningMinutes), color: "var(--orange)", ratio: activeLearningMinutes / (300 * range.days / 30),
        comparison: studyDelta, comparisonLabel: `vs previous ${range.days}d`,
        info: `Active learning is engaged time inside the effective session budget: each gap between recorded events counts as at most ${data.policy?.idle_gap_minutes ?? 10} minutes, paused time does not consume budget, and corrected sessions use their corrected value. Time beyond the effective hard limit is separated as overrun time (see the Overrun time card and session banner). The tick target is 300 active-learning minutes per 30 days, prorated for this ${range.days}-day view. Headline totals include every session type; none of this changes mastery.`,
      },
      {
        id: "overrun-time", label: "Overrun time", iconName: "alert", value: minutes(currentOverrunMinutes), color: "var(--red)", ratio: currentOverrunMinutes / (30 * range.days / 30),
        comparison: { text: overrunSeconds ? "Review" : "None", direction: "neutral", iconName: "clock" }, comparisonLabel: `vs previous ${range.days}d`,
        info: `Engaged study time beyond the effective hard-limit budget (base ${data.policy?.pacing?.hard_limit_minutes ?? 35}m plus learner-approved time extensions) in the selected period. Paused time and idle gaps over the cap are not counted. Overrun is reported separately from active learning and never changes mastery, confidence, or review scheduling.`,
      },
      {
        id: "assessments", label: "Assessments", iconName: "check", value: String(currentAssessments.length), color: "var(--blue)", ratio: currentAssessments.length / (40 * range.days / 30),
        comparison: assessmentDelta, comparisonLabel: `vs previous ${range.days}d`,
        info: `Count of scored interview, learning-check, and revision items in the selected period. The tick target is 40 items per 30 days, prorated. Quantity does not replace answer quality or coverage.`,
      },
      {
        id: "average-score", label: "Average score", iconName: "chart", value: `${currentAverage.toFixed(2)} / 4`, color: "var(--green)", ratio: currentAverage / 3,
        comparison: { text: `${scoreDifference >= 0 ? "+" : ""}${scoreDifference.toFixed(2)}`, direction: scoreDifference >= 0 ? "positive" : "negative", iconName: scoreDifference >= 0 ? "arrow" : "chevron" },
        comparisonLabel: `vs previous ${range.days}d`,
        info: "Arithmetic mean of scored items in this period, not an employer cutoff. Level 2 is Interview Ready and level 3 is Prepared. The tick target is level 3. A period with no assessments displays 0.00 and should not be interpreted as failure.",
      },
      {
        id: "reviews-due", label: "Reviews due", iconName: "book", value: String(due), color: "var(--review)", ratio: due / 20,
        comparison: { text: "Now", direction: "neutral", iconName: "clock" }, comparisonLabel: "current snapshot · all subjects",
        info: "Current subtopics whose next-review timestamp is due now or within one day. This is a live snapshot, so it does not change with the activity period. The 0–20 tick scale represents review pressure, not mastery; lower is better.",
      },
    ];
    $("kpis").innerHTML = cards.map((card) => `
      <article class="kpi-card">
        <div class="kpi-top">${icon(card.iconName)}<span>${esc(card.label)}</span><button class="icon-button kpi-info" data-metric="${card.id}" aria-label="Explain ${esc(card.label)}"><svg class="icon"><use href="#i-dots"/></svg></button></div>
        <div class="kpi-well"><div class="kpi-value">${esc(card.value)}</div>${tickStrip(card.ratio, card.color)}<div class="kpi-comparison ${card.comparison.direction}">${icon(card.comparison.iconName)}<span>${esc(card.comparison.text)}</span><strong>${esc(card.comparisonLabel)}</strong></div></div>
      </article>`).join("");
    $("period-label").textContent = `Last ${range.days} days`;
    $("kpis").querySelectorAll("[data-metric]").forEach((button) => button.addEventListener("click", () => {
      const card = cards.find((item) => item.id === button.dataset.metric);
      showDetail(`<p class="eyebrow">METRIC DEFINITION</p><h2>${esc(card.label)}</h2><p>${esc(card.info)}</p>`, button);
    }));
  }

  function chartSeries() {
    if (chartView !== "subject") return modes;
    return Object.fromEntries(Object.entries(colors).map(([id, meta]) => [id, { label: meta.short, name: meta.name, color: meta.color, light: meta.light }]));
  }

  function chartVisibleSet() {
    return chartView === "subject" ? chartSubjectVisible : chartVisible;
  }

  function bucketValue(bucket, key) {
    return chartView === "subject" ? (bucket.subjectSeconds[key] || 0) : bucket.seconds[key];
  }

  function bucketize(range, events, assessments) {
    const buckets = [];
    const weekly = range.days === 90;
    const stepDays = weekly ? 7 : 1;
    for (let cursor = new Date(range.start); cursor <= range.end; cursor.setDate(cursor.getDate() + stepDays)) {
      const start = new Date(cursor);
      const end = new Date(Math.min(start.getTime() + (stepDays - 1) * 86400000 + 86399999, range.end.getTime()));
      buckets.push({ start, end, seconds: Object.fromEntries(Object.keys(modes).map((mode) => [mode, 0])), subjectSeconds: {}, assessments: 0 });
    }
    events.forEach((event) => {
      const timestamp = new Date(event.timestamp);
      const bucket = buckets.find((item) => timestamp >= item.start && timestamp <= item.end);
      if (!bucket) return;
      const mode = event.mode === "revise" ? "revise" : event.mode === "interview" ? "interview" : "learn";
      const eventMinutes = eventSeconds(event) / 60;
      bucket.seconds[mode] += eventMinutes;
      const subjects = (event.subjects || []).filter((subject) => colors[subject]);
      if (subjects.length) {
        const share = eventMinutes / subjects.length;
        subjects.forEach((subject) => { bucket.subjectSeconds[subject] = (bucket.subjectSeconds[subject] || 0) + share; });
      }
    });
    assessments.forEach((event) => {
      const timestamp = new Date(event.timestamp);
      const bucket = buckets.find((item) => timestamp >= item.start && timestamp <= item.end);
      if (bucket) bucket.assessments += 1;
    });
    return buckets;
  }

  function bucketTitle(bucket, weekly) {
    if (!weekly) return dateLabel(bucket.start, true);
    return `${dateLabel(bucket.start)} – ${dateLabel(bucket.end)}`;
  }

  function renderChart() {
    const weekly = period().days === 90;
    const series = chartSeries();
    const visible = chartVisibleSet();
    const visibleKeys = Object.keys(series).filter((key) => visible.has(key));
    const showAssessments = visible.has("assessments");
    const totals = currentBuckets.map((bucket) => visibleKeys.reduce((sum, key) => sum + bucketValue(bucket, key), 0));
    const maximum = Math.max(60, Math.ceil(Math.max(...totals, 0) / 60) * 60);
    const assessmentMaximum = Math.max(4, Math.ceil(Math.max(...currentBuckets.map((bucket) => bucket.assessments), 0) / 4) * 4);
    const width = Math.max(280, Math.round($("chart-wrap").clientWidth || 720));
    const left = width < 480 ? 34 : 45;
    const right = width < 480 ? 32 : 44;
    const top = 28, baseline = 215, plotHeight = 182;
    const plotWidth = width - left - right;
    const step = plotWidth / Math.max(1, currentBuckets.length);
    const barWidth = Math.min(22, step * 0.55);
    const defs = Object.entries(series).map(([key, meta]) => `
      <linearGradient id="gradient-${key}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${meta.light}"/><stop offset="1" stop-color="${meta.color}"/></linearGradient>
      <pattern id="current-${key}" width="7" height="7" patternUnits="userSpaceOnUse"><rect width="7" height="7" fill="url(#gradient-${key})"/><path d="M-2 2 2-2M0 7 7 0M5 9 9 5" stroke="var(--chart-stripe)" stroke-opacity=".42" stroke-width="1.2"/></pattern>`).join("");
    const ticks = Array.from({ length: 5 }, (_, index) => {
      const value = maximum * index / 4;
      const assessmentValue = assessmentMaximum * index / 4;
      const y = baseline - plotHeight * index / 4;
      return `<line class="chart-grid" x1="${left}" y1="${y}" x2="${width - right}" y2="${y}"/><text class="chart-label" x="${left - 8}" y="${y + 3}" text-anchor="end">${Math.round(value)}m</text>${showAssessments ? `<text class="chart-label chart-assessment-label" x="${width - right + 8}" y="${y + 3}" text-anchor="start">${assessmentValue}</text>` : ""}`;
    }).join("");
    const every = Math.max(1, Math.ceil(currentBuckets.length / (width < 480 ? 5 : 7)));
    const bars = currentBuckets.map((bucket, index) => {
      const center = left + step * index + step / 2;
      const isCurrent = Date.now() >= bucket.start.getTime() && Date.now() <= bucket.end.getTime();
      let cursor = baseline;
      const segments = visibleKeys.map((key) => {
        const value = bucketValue(bucket, key);
        if (!value) return "";
        const fullHeight = value / maximum * plotHeight;
        cursor -= fullHeight;
        const height = Math.max(0.5, fullHeight - 2);
        return `<rect x="${center - barWidth / 2}" y="${cursor + 1}" width="${barWidth}" height="${height}" rx="3" fill="${isCurrent ? `url(#current-${key})` : `url(#gradient-${key})`}"/>`;
      }).join("");
      const assessmentDescription = showAssessments ? ` Assessments ${bucket.assessments}.` : "";
      const description = `${bucketTitle(bucket, weekly)}. ${visibleKeys.map((key) => `${series[key].name || series[key].label} ${Math.round(bucketValue(bucket, key))} minutes`).join(", ")}. Total ${Math.round(totals[index])} minutes.${assessmentDescription}`;
      const scheduledLabel = index % every === 0 && !(currentBuckets.length > 2 && index === currentBuckets.length - 2);
      const label = scheduledLabel || index === currentBuckets.length - 1 ? `<text class="chart-label" x="${center}" y="${baseline + 20}" text-anchor="middle">${dateLabel(bucket.start)}</text>` : "";
      const currentY = totals[index] ? Math.max(11, cursor - 7) : 14;
      const currentTag = isCurrent ? `<text class="chart-label chart-now" x="${center}" y="${currentY}" text-anchor="middle">NOW</text>` : "";
      return `<line class="chart-guide" x1="${center}" y1="${top}" x2="${center}" y2="${baseline}"/><g class="activity-bar" data-bucket="${index}" tabindex="0" role="button" aria-label="${esc(description)}"><rect class="bar-hit" x="${Math.max(left, center - step / 2)}" y="${top}" width="${Math.min(step, width - right)}" height="${plotHeight}" rx="4"/>${segments}${currentTag}</g>${label}`;
    }).join("");
    const assessmentPoints = currentBuckets.map((bucket, index) => ({
      x: left + step * index + step / 2,
      y: baseline - bucket.assessments / assessmentMaximum * plotHeight,
      value: bucket.assessments,
    }));
    const assessmentLine = showAssessments ? `<polyline class="assessment-line" points="${assessmentPoints.map((point) => `${point.x},${point.y}`).join(" ")}"/>${assessmentPoints.map((point) => `<circle class="assessment-point" cx="${point.x}" cy="${point.y}" r="${point.value ? 3.5 : 2.3}"/>`).join("")}` : "";
    $("activity-chart").setAttribute("viewBox", `0 0 ${width} 250`);
    const breakdown = chartView === "subject" ? "subject" : "session type";
    $("activity-chart").innerHTML = `<title id="chart-title">Active study minutes and assessments</title><desc id="chart-description">Stacked active minutes by ${breakdown} with assessment counts on a secondary axis. Focus a bar for exact figures.</desc><defs>${defs}</defs>${ticks}${bars}${assessmentLine}<line class="chart-baseline" x1="${left}" y1="${baseline}" x2="${width - right}" y2="${baseline}"/>`;
    $("activity-chart").querySelectorAll(".activity-bar").forEach((bar) => {
      const index = Number(bar.dataset.bucket);
      bar.addEventListener("mouseenter", () => showChartTooltip(index));
      bar.addEventListener("mouseleave", hideChartTooltip);
      bar.addEventListener("focus", () => showChartTooltip(index));
      bar.addEventListener("blur", hideChartTooltip);
      bar.addEventListener("click", () => showChartTooltip(index));
      bar.addEventListener("keydown", (event) => {
        if (["Enter", " "].includes(event.key)) { event.preventDefault(); showChartTooltip(index); }
        if (event.key === "Escape") hideChartTooltip();
      });
    });
  }

  function showChartTooltip(index) {
    const bucket = currentBuckets[index];
    const weekly = period().days === 90;
    const series = chartSeries();
    const visible = chartVisibleSet();
    const visibleKeys = Object.keys(series).filter((key) => visible.has(key));
    const total = visibleKeys.reduce((sum, key) => sum + bucketValue(bucket, key), 0);
    const assessmentRow = visible.has("assessments") ? `<div class="tooltip-row"><span>Assessments</span><b>${bucket.assessments}</b></div>` : "";
    $("chart-tooltip").innerHTML = `<strong>${esc(bucketTitle(bucket, weekly))}</strong>${visibleKeys.map((key) => `<div class="tooltip-row"><span>${esc(series[key].name || series[key].label)}</span><b>${minutes(bucketValue(bucket, key))}</b></div>`).join("")}<div class="tooltip-row"><span>Total</span><b>${minutes(total)}</b></div>${assessmentRow}`;
    const wrap = $("chart-wrap").getBoundingClientRect();
    const hit = $("activity-chart").querySelector(`[data-bucket="${index}"] .bar-hit`).getBoundingClientRect();
    $("chart-tooltip").hidden = false;
    const tooltipWidth = $("chart-tooltip").offsetWidth;
    const desired = hit.left - wrap.left + hit.width / 2 - tooltipWidth / 2;
    $("chart-tooltip").style.left = `${Math.max(4, Math.min(wrap.width - tooltipWidth - 4, desired))}px`;
    $("chart-tooltip").style.top = "4px";
  }

  function hideChartTooltip() {
    $("chart-tooltip").hidden = true;
  }

  function renderLegend() {
    const series = { ...chartSeries(), assessments: assessmentSeries };
    const visible = chartVisibleSet();
    $("chart-legend").innerHTML = Object.entries(series).map(([key, meta]) => `<button class="legend-button" data-series="${key}" aria-pressed="${visible.has(key)}" style="--series:${meta.color}"><span class="legend-swatch ${key === "assessments" ? "line-swatch" : ""}"></span>${esc(meta.label)}</button>`).join("");
    $("chart-legend").querySelectorAll("[data-series]").forEach((button) => button.addEventListener("click", () => {
      const key = button.dataset.series;
      if (visible.has(key) && visible.size === 1) { toast("Keep at least one activity series visible."); return; }
      visible.has(key) ? visible.delete(key) : visible.add(key);
      renderLegend();
      renderChart();
      hideChartTooltip();
    }));
  }

  function setChartView(view) {
    if (view !== "mode" && view !== "subject") return;
    chartView = view;
    document.querySelectorAll("[data-chart-view]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.chartView === view));
    });
    const subtitle = $("chart-subtitle");
    if (subtitle) subtitle.textContent = view === "subject" ? "Active learning time by subject (overrun shown separately)" : "Active learning time by session type (overrun shown separately)";
    renderLegend();
    renderChart();
    hideChartTooltip();
  }

  function renderChannels(range, events) {
    const seconds = Object.fromEntries(Object.keys(colors).map((subject) => [subject, 0]));
    events.forEach((event) => {
      const subjects = event.subjects || [];
      if (!subjects.length) return;
      const share = eventSeconds(event) / subjects.length;
      subjects.forEach((subject) => { if (subject in seconds) seconds[subject] += share; });
    });
    const total = Object.values(seconds).reduce((sum, value) => sum + value, 0);
    const assessments = assessmentEvents(range.start, range.end).length;
    $("channel-total").textContent = minutes(total / 60);
    $("channel-assessments").textContent = `${assessments} assessment${assessments === 1 ? "" : "s"}`;
    $("channel-rows").innerHTML = data.subjects.map((subject) => {
      const meta = colors[subject.id];
      const value = seconds[subject.id] || 0;
      const share = total ? value / total * 100 : 0;
      return `<div class="channel-row"><div class="channel-row-top"><span class="channel-name">${esc(subject.title)}<b>${Math.round(share)}%</b></span><span class="channel-amount">${minutes(value / 60)}</span></div><div class="channel-track" aria-label="${esc(subject.title)} ${Math.round(share)} percent of active time"><div class="channel-fill" style="--series:${meta.color};--series-light:${meta.light};width:${share}%"></div>${share ? `<span class="channel-marker" style="--series:${meta.color};left:${share}%"></span>` : ""}</div></div>`;
    }).join("");
  }

  function renderActivity() {
    const range = period();
    const events = studyEvents(range.start, range.end);
    const assessments = assessmentEvents(range.start, range.end);
    currentBuckets = bucketize(range, events, assessments);
    const total = totalSeconds(events) / 60;
    $("chart-total").textContent = `${minutes(total)} active time`;
    $("chart-range").innerHTML = `${icon("clock")}${range.days === 90 ? "Weekly · 90 days" : `Daily · ${range.days} days`}`;
    renderChart();
    renderChannels(range, events);
  }

  function streakSummary(days) {
    const todayKey = dayKey(new Date());
    const qualifying = days.filter((day) => day.date <= todayKey && dailySeconds(day) > 0).map((day) => day.date).sort();
    const active = new Set(qualifying);
    let longest = 0;
    let run = 0;
    let previous = null;
    qualifying.forEach((date) => {
      const consecutive = previous && Math.round((parseDay(date) - parseDay(previous)) / 86400000) === 1;
      run = consecutive ? run + 1 : 1;
      longest = Math.max(longest, run);
      previous = date;
    });
    let cursor = new Date();
    cursor.setHours(12, 0, 0, 0);
    if (!active.has(dayKey(cursor))) cursor = addDays(cursor, -1);
    let current = 0;
    while (active.has(dayKey(cursor))) {
      current += 1;
      cursor = addDays(cursor, -1);
    }
    return { current, longest, activeDays: qualifying.length };
  }

  function renderConsistency() {
    const days = data.daily_activity || [];
    const byDay = new Map(days.map((day) => [day.date, day]));
    const stats = streakSummary(days);
    const dayLabel = (value) => `${value} day${value === 1 ? "" : "s"}`;
    $("current-streak").textContent = dayLabel(stats.current);
    $("longest-streak").textContent = dayLabel(stats.longest);
    $("active-days").textContent = dayLabel(stats.activeDays);

    const today = new Date();
    today.setHours(12, 0, 0, 0);
    const todayKey = dayKey(today);
    const currentMonday = addDays(today, -((today.getDay() + 6) % 7));
    const start = addDays(currentMonday, -52 * 7);
    const end = addDays(currentMonday, 6);
    const weeks = 53;
    const cell = 12;
    const step = 15;
    const left = 31;
    const top = 25;
    const width = left + weeks * step;
    const height = top + 7 * step;
    heatmapDays = [];
    const monthLabels = [];
    let previousMonth = null;
    let previousMonthX = -100;
    for (let week = 0; week < weeks; week += 1) {
      const date = addDays(start, week * 7);
      const x = left + week * step;
      if ((previousMonth === null || date.getMonth() !== previousMonth) && x - previousMonthX >= 42) {
        monthLabels.push(`<text class="chart-label" x="${x}" y="12">${new Intl.DateTimeFormat(undefined, { month: "short" }).format(date)}</text>`);
        previousMonth = date.getMonth();
        previousMonthX = x;
      }
    }
    const cells = [];
    for (let week = 0; week < weeks; week += 1) {
      for (let weekday = 0; weekday < 7; weekday += 1) {
        const index = week * 7 + weekday;
        const date = addDays(start, index);
        const key = dayKey(date);
        const future = key > todayKey;
        const record = byDay.get(key) || { date: key, learn_seconds: 0, revise_seconds: 0, interview_seconds: 0, assessments: 0 };
        const seconds = dailySeconds(record);
        const activeMinutes = seconds / 60;
        const level = future ? -1 : seconds === 0 ? 0 : activeMinutes < 30 ? 1 : activeMinutes < 60 ? 2 : activeMinutes < 90 ? 3 : 4;
        const x = left + week * step;
        const y = top + weekday * step;
        heatmapDays.push({ ...record, date: key, seconds, future, x, y });
        if (future) {
          cells.push(`<rect class="heatmap-day heatmap-future" x="${x}" y="${y}" width="${cell}" height="${cell}" rx="2" aria-hidden="true"/>`);
          continue;
        }
        const description = `${fullDateLabel(key)}. ${minutes(activeMinutes)} active. Learning ${minutes((record.learn_seconds || 0) / 60)}, revision ${minutes((record.revise_seconds || 0) / 60)}, interviews ${minutes((record.interview_seconds || 0) / 60)}${record.overrun_seconds ? `, overrun ${minutes(record.overrun_seconds / 60)}` : ""}, ${record.assessments || 0} assessments.`;
        cells.push(`<rect class="heatmap-day heatmap-level-${level}${key === todayKey ? " is-today" : ""}" data-heatmap-index="${index}" x="${x}" y="${y}" width="${cell}" height="${cell}" rx="2" tabindex="${key === todayKey ? 0 : -1}" role="button" aria-label="${esc(description)}"/>`);
      }
    }
    const weekdays = [0, 2, 4].map((weekday) => `<text class="chart-label" x="${left - 8}" y="${top + weekday * step + cell / 2}" text-anchor="end" dominant-baseline="middle">${["Mon", "Wed", "Fri"][weekday / 2]}</text>`).join("");
    const svg = $("activity-heatmap");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = `<title id="heatmap-title">Daily study activity</title><desc id="heatmap-description">A 52-week activity heatmap. Use arrow keys on a day cell to move between days and inspect exact activity.</desc>${monthLabels.join("")}${weekdays}${cells.join("")}`;
    $("heatmap-summary").textContent = `${dateLabel(start, true)} – ${dateLabel(end, true)} · active minutes`;
    const scroller = document.querySelector(".heatmap-scroll");
    scroller.scrollLeft = scroller.scrollWidth;
    svg.querySelectorAll("[data-heatmap-index]").forEach((dayCell) => {
      const index = Number(dayCell.dataset.heatmapIndex);
      dayCell.addEventListener("mouseenter", () => showHeatmapTooltip(index));
      dayCell.addEventListener("mouseleave", hideHeatmapTooltip);
      dayCell.addEventListener("focus", () => showHeatmapTooltip(index));
      dayCell.addEventListener("blur", () => {
        dayCell.setAttribute("tabindex", "-1");
        hideHeatmapTooltip();
      });
      dayCell.addEventListener("click", () => dayCell.focus());
      dayCell.addEventListener("keydown", (event) => {
        const offsets = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 };
        if (event.key in offsets) {
          event.preventDefault();
          const nextIndex = index + offsets[event.key];
          const next = heatmapDays[nextIndex];
          const target = svg.querySelector(`[data-heatmap-index="${nextIndex}"]`);
          if (next && !next.future && target) target.focus();
        } else if (["Enter", " "].includes(event.key)) {
          event.preventDefault();
          showHeatmapTooltip(index);
        } else if (event.key === "Escape") {
          hideHeatmapTooltip();
        }
      });
    });
  }

  function showHeatmapTooltip(index) {
    const day = heatmapDays[index];
    if (!day || day.future) return;
    $("heatmap-tooltip").innerHTML = `<strong>${esc(fullDateLabel(day.date))}</strong><div class="tooltip-row"><span>Learning</span><b>${minutes((day.learn_seconds || 0) / 60)}</b></div><div class="tooltip-row"><span>Revision</span><b>${minutes((day.revise_seconds || 0) / 60)}</b></div><div class="tooltip-row"><span>Interviews</span><b>${minutes((day.interview_seconds || 0) / 60)}</b></div><div class="tooltip-row"><span>Total active</span><b>${minutes(day.seconds / 60)}</b></div><div class="tooltip-row"><span>Active learning</span><b>${minutes((day.active_learning_seconds ?? day.seconds) / 60)}</b></div><div class="tooltip-row"><span>Overrun</span><b>${minutes((day.overrun_seconds || 0) / 60)}</b></div><div class="tooltip-row"><span>Assessments</span><b>${day.assessments || 0}</b></div><div class="heatmap-status">${day.seconds > 0 ? "Qualifying streak day" : "No active study"}</div>`;
    const wrap = $("heatmap-wrap").getBoundingClientRect();
    const hit = $("activity-heatmap").querySelector(`[data-heatmap-index="${index}"]`).getBoundingClientRect();
    const tooltip = $("heatmap-tooltip");
    tooltip.hidden = false;
    const tooltipWidth = tooltip.offsetWidth;
    const tooltipHeight = tooltip.offsetHeight;
    const gap = 8;
    const spaceBelow = window.innerHeight - hit.bottom;
    const spaceAbove = hit.top;
    const placement = spaceBelow >= tooltipHeight + gap || spaceBelow >= spaceAbove ? "bottom" : "top";
    const alignRight = hit.left + hit.width / 2 >= wrap.left + wrap.width / 2;
    const desiredLeft = alignRight ? hit.right - wrap.left - tooltipWidth : hit.left - wrap.left;
    const left = Math.max(4, Math.min(Math.max(4, wrap.width - tooltipWidth - 4), desiredLeft));
    const top = placement === "bottom" ? hit.bottom - wrap.top + gap : hit.top - wrap.top - tooltipHeight - gap;
    const arrowLeft = Math.max(12, Math.min(tooltipWidth - 12, hit.left + hit.width / 2 - wrap.left - left));
    tooltip.dataset.placement = placement;
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
    tooltip.style.setProperty("--arrow-left", `${arrowLeft}px`);
  }

  function hideHeatmapTooltip() {
    $("heatmap-tooltip").hidden = true;
  }

  function renderSubjects() {
    $("subjects").innerHTML = data.subjects.map((subject) => {
      const meta = colors[subject.id];
      const completed = subject.core_ready + subject.safe_practical_ready;
      const required = subject.core_total + subject.safe_practical_total;
      const share = required ? Math.round(completed / required * 100) : 0;
      return `<article class="subject-card" style="--subject:${meta.color};--subject-wash:${meta.wash};--subject-ink:${meta.ink}"><div class="subject-top"><span class="subject-icon">${esc(meta.short)}</span><h3>${esc(subject.title)}</h3><span class="subject-percent">${share}%</span></div><p>Core ${subject.core_ready}/${subject.core_total} · Practical ${subject.safe_practical_ready}/${subject.safe_practical_total}</p><div class="subject-track"><div class="subject-fill" style="width:${share}%"></div></div><div class="subject-meta"><span class="badge ${subject.interview_ready_passed ? "pass" : ""}">IR gate ${subject.interview_ready_passed ? "passed" : "open"}</span><span class="badge ${subject.prepared_passed ? "pass" : ""}">Prepared ${subject.prepared_passed ? "passed" : "open"}</span></div></article>`;
    }).join("");
  }

  function showDetail(html, trigger) {
    $("detail-content").innerHTML = html;
    openDialog($("detail-dialog"), trigger);
  }

  function openDialog(dialog, trigger) {
    dialog._returnFocus = trigger || document.activeElement;
    if (!dialog.open) dialog.showModal();
  }

  function studyPrompt(item) {
    if (!item) return "Show my learning dashboard and suggest what I should do next.";
    if (item.action === "REVIEW") return `Revise ${item.title} (${item.target}).`;
    if (item.action.includes("INTERVIEW")) return `Interview me: ${item.title}. Use the current curriculum targets and my recorded evidence.`;
    return `Teach me ${item.title} (${item.target}).`;
  }

  function openStudyDialog(index, trigger) {
    const item = data.suggestions[index];
    const prompt = studyPrompt(item);
    $("next-dialog").dataset.prompt = prompt;
    $("next-dialog-content").innerHTML = item ? `<p class="eyebrow">${esc(item.action)} · ${esc(item.skill)} · ${esc(subjectName(item))}</p><h2>${esc(item.title)}</h2><p><strong>Priority ${esc(formatPriority(item.priority))}</strong>${priorityBreakdown(item) ? ` · ${esc(priorityBreakdown(item))}` : ""}</p><p>${esc(item.reason)}</p><div class="next-prompt"><strong>Continue this in your agent</strong><p>The dashboard cannot honestly start a study session. Copy this request into your agent; <code>coach</code> or the named skill will use the recorder.</p><code>${esc(prompt)}</code></div><div class="dialog-actions"><a class="button secondary" href="../curriculum.json" target="_blank" rel="noopener">Open curriculum</a><button id="copy-study-prompt" class="button primary">Copy study request</button></div>` : `<h2>No default action remains</h2><p>Your Safe Target may be complete. Ask <code>coach</code> for a status review or explicitly request Prepared or Expert material.</p>`;
    openDialog($("next-dialog"), trigger);
    $("copy-study-prompt")?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(prompt);
      } catch {
        const textarea = document.createElement("textarea");
        textarea.value = prompt;
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand("copy");
        textarea.remove();
      }
      toast("Study request copied.");
    });
  }

  function renderSuggestions() {
    $("nav-action-count").textContent = data.suggestions.length;
    $("suggestions").innerHTML = data.suggestions.length ? data.suggestions.map((item, index) => {
      const breakdown = priorityBreakdown(item);
      return `<article class="suggestion"><div class="suggestion-main"><div class="suggestion-context"><span class="action-label">${esc(item.action)} · ${esc(item.skill)}</span><span class="suggestion-subject">${esc(subjectName(item))}</span></div><button class="subtopic-button suggestion-title" data-study-index="${index}"><strong>${esc(item.title)}</strong></button></div><div class="suggestion-side"><div class="suggestion-score" aria-label="Priority score ${esc(item.priority)}"><strong>${esc(formatPriority(item.priority))}</strong><span>priority</span></div><span class="suggestion-meta">~${item.estimated_minutes}m</span></div><p class="suggestion-reason">${esc(item.reason)}</p>${breakdown ? `<p class="suggestion-breakdown"><strong>Priority breakdown</strong><span>${esc(breakdown)}</span></p>` : ""}</article>`;
    }).join("") : empty("No default actions remain. Prepared or Expert work requires an explicit request.");
    $("suggestions").querySelectorAll("[data-study-index]").forEach((button) => button.addEventListener("click", () => openStudyDialog(Number(button.dataset.studyIndex), button)));
    const next = data.suggestions[0];
    $("next-note-title").textContent = next?.title || "Safe Target complete";
    $("next-note-detail").textContent = next ? `${subjectName(next)} · ${formatPriority(next.priority)} priority · ~${next.estimated_minutes} min` : "Ask coach for a status review";
  }

  function renderAnomalies() {
    $("anomalies").innerHTML = data.anomalies.length ? data.anomalies.map((item) => `<article class="anomaly">${icon("alert")}<div><strong>${esc(item.title)}</strong><p>${esc(item.detail)}</p></div></article>`).join("") : empty("No activity anomalies detected. Keep the evidence balanced.");
  }

  function isDue(item) {
    return Boolean(item.next_review_at && new Date(item.next_review_at) <= new Date(Date.now() + 86400000));
  }

  function filteredSubtopics() {
    const query = tableState.query.toLowerCase();
    const rows = data.subtopics.filter((item) => {
      if (tableState.subject !== "all" && item.subject !== tableState.subject) return false;
      if (tableState.tier !== "all" && item.tier !== tableState.tier) return false;
      if (query && !`${item.title} ${item.id} ${item.topic_title} ${item.subject_title}`.toLowerCase().includes(query)) return false;
      const assessed = (item.assessments || 0) > 0;
      const met = assessed && item.mastery >= item.required_level && (item.required_level < 3 || (item.prepared_evidence || 0) > 0);
      if (tableState.evidence === "met" && !met) return false;
      if (tableState.evidence === "unassessed" && assessed) return false;
      if (tableState.evidence === "due" && !isDue(item)) return false;
      if (tableState.evidence === "attention" && !((assessed && !met) || isDue(item))) return false;
      return true;
    });
    if (tableState.sort) rows.sort((a, b) => (a.mastery - b.mastery) * (tableState.sort === "ascending" ? 1 : -1));
    return rows;
  }

  function renderTable() {
    const rows = filteredSubtopics();
    const pages = Math.max(1, Math.ceil(rows.length / tableState.pageSize));
    tableState.page = Math.min(tableState.page, pages);
    const start = (tableState.page - 1) * tableState.pageSize;
    const visible = rows.slice(start, start + tableState.pageSize);
    $("subtopic-rows").innerHTML = visible.map((item) => {
      const scoreColor = item.mastery >= item.required_level ? "var(--green)" : item.mastery >= 1.5 ? "var(--amber)" : "var(--red)";
      return `<tr><td><button class="subtopic-button" data-subtopic="${esc(item.id)}"><strong>${esc(item.title)}</strong><small>${esc(item.id)}</small></button></td><td>${esc(item.subject_title)}<small>${esc(item.tier)}${item.safe_practical ? " · practical" : ""}</small></td><td class="score-cell"><div class="score-line"><span>${item.mastery.toFixed(2)}</span><div class="score-track"><div class="score-fill" style="--score:${scoreColor};width:${item.mastery / 4 * 100}%"></div></div><small>L${item.required_level}</small></div></td><td>${esc(evidenceCell(item))}</td><td class="date-cell">${dateLabel(item.last_studied_at)}<small>${ago(item.last_studied_at)}</small></td><td class="date-cell ${isDue(item) ? "review-due" : ""}">${item.next_review_at ? dateLabel(item.next_review_at) : "Unscheduled"}${isDue(item) ? "<small>Due</small>" : ""}</td></tr>`;
    }).join("");
    $("empty-results").hidden = rows.length > 0;
    document.querySelector(".table-scroll").hidden = rows.length === 0;
    $("result-range").textContent = rows.length ? `${start + 1}–${Math.min(start + tableState.pageSize, rows.length)} of ${rows.length} competencies` : "No matching competencies";
    $("page-number").textContent = `Page ${tableState.page} / ${pages}`;
    $("previous-page").disabled = tableState.page <= 1;
    $("next-page").disabled = tableState.page >= pages;
    $("mastery-header").setAttribute("aria-sort", tableState.sort || "none");
    $("sort-mastery").querySelector("span").textContent = tableState.sort === "ascending" ? "↑" : tableState.sort === "descending" ? "↓" : "↕";
    $("subtopic-rows").querySelectorAll("[data-subtopic]").forEach((button) => button.addEventListener("click", () => showSubtopic(button.dataset.subtopic, button)));
  }

  function evidenceCell(item) {
    const contexts = item.evidence_summary?.contexts || {};
    const parts = Object.entries(contexts)
      .filter(([name]) => name !== "diagnostic")
      .map(([name, count]) => `${count} ${name.replaceAll("_", " ")}`);
    const headline = parts.length ? parts.join(" · ") : `${item.assessments || 0} scored`;
    const retention = item.recall_streak ? ` · retention streak ${item.recall_streak}` : "";
    const prepared = item.prepared_evidence ? ` · ${item.prepared_evidence} prepared` : "";
    return `${headline}<small>${item.study_sessions || 0} study · ${Math.round((item.confidence || 0) * 100)}% confidence${retention}${prepared}</small>`;
  }

  function evidenceHistoryLine(entry) {
    const scenario = entry.unseen_scenario === true ? "unseen" : entry.unseen_scenario === false ? "seen" : "scenario unknown";
    const flags = [
      entry.context || "legacy",
      entry.independence || "unknown independence",
      scenario,
      `follow-up ${entry.follow_up || "not_assessed"}`,
    ];
    if (entry.hints) flags.push(`${entry.hints} hint(s)`);
    if (entry.retention_credit) flags.push("retention credit");
    if (entry.prepared_eligible) flags.push("prepared evidence");
    if (entry.legacy_mapped) flags.push("legacy mapped");
    const concepts = entry.concepts?.length ? `<br><small>Concepts: ${esc(entry.concepts.join(", "))}</small>` : "";
    return `<p>• ${dateLabel(entry.timestamp)} · <strong>${entry.score}/4</strong> · ${esc(entry.kind)} · ${esc(flags.join(" · "))}${concepts}</p>`;
  }

  function showSubtopic(id, trigger) {
    const item = data.subtopics.find((subtopic) => subtopic.id === id);
    if (!item) return;
    const links = (item.source_ids || []).map((source) => data.source_links[source] ? `<a class="badge" href="${esc(data.source_links[source])}" target="_blank" rel="noopener">${esc(source)}</a>` : `<span class="badge">${esc(source)}</span>`).join(" ");
    const history = (item.history || []).slice(-5).reverse();
    const confidenceBasis = item.evidence_summary?.confidence_basis || {};
    const staleBox = item.flagged_for_reevaluation ? `<div class="outcome-box"><strong>Re-evaluation required</strong><p>${esc(item.stale_evidence_count || 0)} assessment record(s) were marked stale by a correction. Re-evaluate before relying on this subtopic.</p></div>` : "";
    showDetail(`<p class="eyebrow">${esc(item.subject_title)} · ${esc(item.tier)}</p><h2>${esc(item.title)}</h2><p><code>${esc(item.id)}</code></p>${staleBox}<div class="detail-hero"><div class="detail-score"><strong>${item.mastery.toFixed(2)} / 4</strong><span>Safe Target requires L${item.required_level}</span></div><div class="score-track" style="width:100%;margin-top:10px"><div class="score-fill" style="--score:${item.mastery >= item.required_level ? "var(--green)" : "var(--review)"};width:${item.mastery / 4 * 100}%"></div></div></div><div class="detail-grid"><div><span>Scored evidence</span><strong>${item.assessments || 0}</strong></div><div><span>Study sessions</span><strong>${item.study_sessions || 0}</strong></div><div><span>Confidence</span><strong>${Math.round((item.confidence || 0) * 100)}% (${confidenceBasis.sessions || 0} session(s), ${confidenceBasis.days || 0} day(s))</strong></div><div><span>Retention streak</span><strong>${item.recall_streak || 0}</strong></div><div><span>Prepared evidence</span><strong>${item.prepared_evidence || 0}</strong></div><div><span>Next review</span><strong>${item.next_review_at ? dateLabel(item.next_review_at) : "Unscheduled"}</strong></div></div><div class="outcome-box"><strong>Evidence contexts</strong><p>${esc(Object.entries(item.evidence_summary?.contexts || {}).map(([name, count]) => `${name}: ${count}`).join(" · ") || "No evidence contexts yet")}</p></div><div class="outcome-box"><strong>Interview Ready outcome</strong><p>${esc(item.outcomes?.interview_ready || "Not specified")}</p></div><br><div class="outcome-box"><strong>Prepared outcome</strong><p>${esc(item.outcomes?.prepared || "Not specified")}</p></div>${history.length ? `<h3>Recent evidence</h3>${history.map(evidenceHistoryLine).join("")}` : "<p>No scored evidence yet. Opening lessons does not change mastery.</p>"}${item.note_path ? `<p><a href="../${esc(item.note_path)}">Open durable notes →</a></p>` : ""}<h3>Sources</h3><div class="subject-meta">${links || "No sources registered"}</div>`, trigger);
  }

  function renderActivityList() {
    const events = [...data.activity].reverse().slice(0, 12);
    $("activity-list").innerHTML = events.length ? events.map((event) => `<article class="activity-item"><time class="activity-time">${dateLabel(event.timestamp)}<br>${timeLabel(event.timestamp)}</time><div><strong>${esc(event.type.replaceAll("_", " "))} · ${esc(event.mode)}</strong><p>${esc(event.message)}</p><small>${esc((event.targets || []).slice(0, 3).join(", "))}${(event.targets || []).length > 3 ? ` +${event.targets.length - 3} more` : ""}</small></div></article>`).join("") : empty("Your learning graph starts with the first recorded session.");
    $("artifact-list").innerHTML = data.artifacts.length ? data.artifacts.map((path) => `<a class="artifact-link" href="${esc(path.replace(/^artifacts\//, ""))}">${icon("file")}<span>${esc(path)}</span></a>`).join("") : empty("No visual lessons yet. Ask learn to teach a visual-friendly topic.");
  }

  function signalKey(item) { return `${item.kind}:${item.title}`; }
  function readSignals() {
    try { return new Set(JSON.parse(localStorage.getItem("cs-read-signals") || "[]")); } catch { return new Set(); }
  }
  function renderNotifications() {
    const read = readSignals();
    const unread = data.anomalies.filter((item) => !read.has(signalKey(item))).length;
    $("notification-dot").hidden = unread === 0;
    $("notification-content").innerHTML = data.anomalies.length ? data.anomalies.map((item) => `<article class="notification-item ${read.has(signalKey(item)) ? "" : "unread"}"><div><strong>${esc(item.title)}</strong><p>${esc(item.detail)}</p></div></article>`).join("") : empty("No learning signals right now.");
  }

  async function downloadProgress() {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `cs-core-progress-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("Progress JSON downloaded.");
  }

  function closeNotifications() {
    $("notification-panel").hidden = true;
    $("notification-button").setAttribute("aria-expanded", "false");
  }

  function syncThemeToggle() {
    const dark = document.documentElement.dataset.theme === "dark";
    const button = $("theme-toggle");
    const label = dark ? "Switch to light theme" : "Switch to dark theme";
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-pressed", String(dark));
    button.title = label;
    button.querySelector("use").setAttribute("href", dark ? "#i-sun" : "#i-moon");
    document.querySelector('meta[name="theme-color"]').content = dark ? "#101112" : "#F5F5F5";
  }

  function applyTheme(theme, persist = true) {
    document.documentElement.dataset.theme = theme;
    if (persist) {
      try { localStorage.setItem("cs-theme", theme); } catch { /* Keep the in-memory theme when storage is restricted. */ }
    }
    syncThemeToggle();
  }

  function initializeTheme() {
    syncThemeToggle();
    $("theme-toggle").addEventListener("click", () => {
      const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(theme);
      $("action-status").textContent = `${theme === "dark" ? "Dark" : "Light"} theme enabled.`;
    });
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    systemTheme.addEventListener?.("change", (event) => {
      let saved;
      try { saved = localStorage.getItem("cs-theme"); } catch { /* Follow the system when storage is unavailable. */ }
      if (saved !== "light" && saved !== "dark") applyTheme(event.matches ? "dark" : "light", false);
    });
  }

  function initializeEvents() {
    $("period-select").addEventListener("change", () => { renderKpis(); renderActivity(); });
    document.querySelector(".heatmap-scroll").addEventListener("scroll", hideHeatmapTooltip);
    window.addEventListener("resize", () => { renderChart(); hideChartTooltip(); hideHeatmapTooltip(); });
    $("download-progress").addEventListener("click", downloadProgress);
    $("study-next").addEventListener("click", (event) => openStudyDialog(0, event.currentTarget));
    document.querySelectorAll("[data-close-dialog]").forEach((button) => button.addEventListener("click", () => button.closest("dialog").close()));
    document.querySelectorAll("dialog").forEach((dialog) => {
      dialog.addEventListener("close", () => { if (dialog._returnFocus?.isConnected) dialog._returnFocus.focus(); });
      dialog.addEventListener("click", (event) => {
        if (event.target !== dialog) return;
        const bounds = dialog.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
      });
    });
    $("mobile-nav").innerHTML = document.querySelector(".nav-groups").innerHTML;
    document.querySelector("[data-open-drawer]").addEventListener("click", (event) => openDialog($("mobile-drawer"), event.currentTarget));
    $("mobile-nav").querySelectorAll("a").forEach((link) => link.addEventListener("click", () => $("mobile-drawer").close()));
    document.querySelectorAll(".sidebar .nav-link[href^='#']").forEach((link) => link.addEventListener("click", () => {
      document.querySelectorAll(".sidebar .nav-link").forEach((item) => item.classList.remove("active"));
      link.classList.add("active");
    }));
    $("notification-button").addEventListener("click", () => {
      const opening = $("notification-panel").hidden;
      $("notification-panel").hidden = !opening;
      $("notification-button").setAttribute("aria-expanded", String(opening));
    });
    $("mark-read").addEventListener("click", () => {
      const read = readSignals();
      data.anomalies.forEach((item) => read.add(signalKey(item)));
      try { localStorage.setItem("cs-read-signals", JSON.stringify([...read])); } catch { /* file storage may be restricted */ }
      renderNotifications();
      toast("Learning signals marked read.");
    });
    document.addEventListener("click", (event) => { if (!event.target.closest(".notification-wrap")) closeNotifications(); });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeNotifications(); });
    ["subject-filter", "tier-filter", "evidence-filter"].forEach((id) => $(id).addEventListener("change", () => { const key = id.replace("-filter", ""); tableState[key] = $(id).value; tableState.page = 1; renderTable(); }));
    $("search").addEventListener("input", () => { tableState.query = $("search").value.trim(); tableState.page = 1; renderTable(); });
    $("global-search").addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      $("search").value = event.currentTarget.value;
      tableState.query = event.currentTarget.value.trim();
      tableState.page = 1;
      renderTable();
      $("competencies").scrollIntoView({ behavior: "smooth", block: "start" });
      $("search").focus();
    });
    $("sort-mastery").addEventListener("click", () => { tableState.sort = tableState.sort === "ascending" ? "descending" : "ascending"; renderTable(); });
    $("previous-page").addEventListener("click", () => { tableState.page -= 1; renderTable(); });
    $("next-page").addEventListener("click", () => { tableState.page += 1; renderTable(); });
    $("clear-filters").addEventListener("click", () => {
      Object.assign(tableState, { subject: "all", tier: "all", evidence: "all", query: "", page: 1, sort: null });
      $("subject-filter").value = "all"; $("tier-filter").value = "all"; $("evidence-filter").value = "all"; $("search").value = ""; $("global-search").value = "";
      renderTable();
      toast("Filters cleared.");
    });
  }

  data.subjects.forEach((subject) => $("subject-filter").insertAdjacentHTML("beforeend", `<option value="${esc(subject.id)}">${esc(subject.title)}</option>`));
  $("table-total").textContent = `${data.subtopics.length} competencies`;
  if (data.current_session) {
    const banner = $("current-session");
    const current = data.current_session;
    const pacing = current.pacing || {};
    const budget = pacing.budget || current.budget || {};
    let pacingText;
    if (pacing.legacy || current.legacy_unphased) {
      pacingText = "pacing legacy/unphased (grandfathered)";
    } else {
      const overload = pacing.overload || current.overload || {};
      const repair = pacing.prerequisite_repair || current.prerequisite_repair || {};
      pacingText = `phase ${pacing.phase || current.phase} · active learning ${minutes((budget.active_learning_seconds || 0) / 60)} / hard limit ${minutes((budget.effective_hard_limit_seconds || 0) / 60)} · overrun ${minutes((budget.overrun_seconds || 0) / 60)} · extensions ${budget.extensions_count || 0}/${budget.max_extensions || 0}${overload.active ? " · overload consolidation" : ""}${repair.cycles ? ` · prerequisite repairs ${repair.cycles}/${repair.effective_max_cycles ?? repair.max_cycles}` : ""}`;
    }
    banner.hidden = false;
    banner.innerHTML = `<strong>Session in progress:</strong> ${esc(current.id)} <span>${esc(pacingText)}. Use <code>coach</code> to resume or close it deliberately.</span>`;
  }
  document.querySelector("footer").textContent += ` · Generated ${dateLabel(data.generated_at, true)}`;
  renderKpis();
  renderLegend();
  renderActivity();
  document.querySelectorAll("[data-chart-view]").forEach((button) => {
    button.addEventListener("click", () => setChartView(button.dataset.chartView));
  });
  renderConsistency();
  renderSubjects();
  renderSuggestions();
  renderAnomalies();
  renderTable();
  renderActivityList();
  renderNotifications();
  initializeTheme();
  initializeEvents();
})();
