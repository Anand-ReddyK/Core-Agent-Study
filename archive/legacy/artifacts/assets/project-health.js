(() => {
  "use strict";
  const root = document.getElementById("project-health-root");
  const data = window.PROJECT_HEALTH_DATA;
  if (!root) return;
  if (!data) {
    root.innerHTML = "<p class='empty'>Project-health data failed to load. Run <code>python3 scripts/study.py health render</code>.</p>";
    return;
  }
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));
  const table = (headers, rows) => {
    if (!rows.length) return "<p class='empty'>None recorded.</p>";
    return `<table><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>` +
      `<tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  };
  const countRows = (obj) => Object.entries(obj || {}).map(([key, value]) => [`<code>${esc(key)}</code>`, esc(value)]);

  const unresolved = data.unresolved_high_findings || {};
  let html = "";
  if ((unresolved.count || 0) > 0) {
    html += `<section class="panel alert" aria-labelledby="unresolved-high-title">
      <h2 id="unresolved-high-title">Unresolved high-severity verification findings: ${esc(unresolved.count)}</h2>
      <p>These open blocking findings are prominent because they block normal session finish. They are maintainer/operational follow-ups, not learner weaknesses.</p>
      ${table(["Finding", "Session", "Summary", "Affected artifacts"], (unresolved.findings || []).map((item) => [
        `<code>${esc(item.finding_id)}</code>`,
        `<code>${esc(item.session_id || "")}</code>`,
        esc(item.summary),
        (item.affected_artifacts || []).map((ref) => `<code>${esc(ref)}</code>`).join(", ") || "—",
      ]))}
    </section>`;
  } else {
    html += `<section class="panel" aria-labelledby="unresolved-high-title">
      <h2 id="unresolved-high-title">Unresolved high-severity verification findings: 0</h2>
      <p class="muted">No open blocking verification findings.</p>
    </section>`;
  }

  const frequency = data.frequency || {};
  const quarantined = data.quarantined_content || {};
  const reliability = data.agent_tool_reliability || {};
  const verification = data.verification || {};
  html += `<section class="panel">
    <h2>Summary</h2>
    <div class="grid">
      <div><div class="kpi">${esc(frequency.total ?? 0)}</div><div class="kpi-label">Project-health events</div></div>
      <div><div class="kpi">${esc(quarantined.total ?? 0)}</div><div class="kpi-label">Quarantined content (legacy ${esc(quarantined.legacy ?? 0)}, non-legacy ${esc(quarantined.non_legacy ?? 0)})</div></div>
      <div><div class="kpi">${esc(reliability.tool_failure_events ?? 0)}</div><div class="kpi-label">Tool failure events</div></div>
      <div><div class="kpi">${esc(verification.overridden_runs ?? 0)}</div><div class="kpi-label">Overridden verification runs</div></div>
    </div>
  </section>`;

  html += `<section class="panel">
    <h2>Event frequency</h2>
    <div class="grid">
      <div><h3>By type</h3>${table(["Type", "Count"], countRows(frequency.by_type))}</div>
      <div><h3>By severity</h3>${table(["Severity", "Count"], countRows(frequency.by_severity))}</div>
      <div><h3>By status</h3>${table(["Status", "Count"], countRows(frequency.by_status))}</div>
    </div>
  </section>`;

  const affected = data.affected || {};
  html += `<section class="panel">
    <h2>Affected scope</h2>
    <div class="grid">
      <div><h3>Targets</h3>${table(["Target", "Events"], countRows(affected.targets))}</div>
      <div><h3>Topics</h3>${table(["Topic", "Events"], countRows(affected.topics))}</div>
      <div><h3>Subjects</h3>${table(["Subject", "Events"], countRows(affected.subjects))}</div>
    </div>
  </section>`;

  const repeated = data.repeated_corrections || {};
  html += `<section class="panel">
    <h2>Repeated corrections</h2>
    ${table(["Kind", "Identifier", "Count", "Corrections"], (repeated.repeated || []).map((item) => [
      esc(item.kind), `<code>${esc(item.id)}</code>`, esc(item.count),
      (item.correction_ids || []).map((id) => `<code>${esc(id)}</code>`).join(", "),
    ]))}
  </section>`;

  html += `<section class="panel">
    <h2>Quarantined content</h2>
    <div class="grid">
      <div><h3>By type</h3>${table(["Type", "Count"], countRows(quarantined.by_type))}</div>
      <div><h3>By target</h3>${table(["Target", "Count"], countRows(quarantined.by_target))}</div>
    </div>
  </section>`;

  html += `<section class="panel">
    <h2>Verification and agent/tool reliability</h2>
    <p class="muted">${esc((reliability.definitions || {}).artifact_test_failure_rate || "")}</p>
    <p class="muted">${esc((reliability.definitions || {}).verification_failure_rate || "")}</p>
    <div class="grid">
      <div><h3>Verification runs</h3>${table(["Status", "Count"], countRows(verification.by_status))}
        <p>Open findings: ${esc(verification.open_findings_total ?? 0)} (${esc(JSON.stringify(verification.open_findings_by_severity || {}))})</p></div>
      <div><h3>Artifact tests</h3>${table(["Status", "Count"], Object.entries(reliability.artifact_tests || {}).filter(([key]) => key !== "denominator").map(([key, value]) => [esc(key), esc(value)]))}
        <p>Failed artifact rate: ${esc((reliability.artifact_test_failure_rate || {}).value ?? "n/a")}
        (${esc((reliability.artifact_test_failure_rate || {}).numerator ?? 0)}/${esc((reliability.artifact_test_failure_rate || {}).denominator ?? 0)})</p>
        <p>Verification failure rate: ${esc((reliability.verification_failure_rate || {}).value ?? "n/a")}
        (${esc((reliability.verification_failure_rate || {}).numerator ?? 0)}/${esc((reliability.verification_failure_rate || {}).denominator ?? 0)})</p></div>
    </div>
  </section>`;

  const links = data.links || {};
  html += `<section class="panel">
    <h2>Linked audit records</h2>
    <h3>Sessions</h3>${table(["Session", "Mode", "Status", "Path", "Events"], (links.sessions || []).map((item) => [
      `<code>${esc(item.id)}</code>`, esc(item.mode), esc(item.status), `<code>${esc(item.path)}</code>`, esc(item.health_event_count),
    ]))}
    <h3>Knowledge-pack revisions</h3>${table(["Pack", "Target", "Status", "Active/Latest", "Revisions"], (links.knowledge_packs || []).map((item) => [
      `<code>${esc(item.pack_id)}</code>`, `<code>${esc(item.target)}</code>`, esc(item.status),
      `${esc(item.active_revision ?? "—")} / ${esc(item.latest_revision ?? "—")}`,
      (item.revisions || []).map((rev) => `<code>r${esc(rev.revision)}</code> ${esc(rev.status)}`).join(", "),
    ]))}
    <h3>Source versions</h3>${table(["Source", "Status", "Authorities", "Versions"], (links.sources || []).map((item) => [
      `<code>${esc(item.id)}</code>`, esc(item.status), esc(item.authority_type),
      esc((item.versions || []).join(", ") || item.version_scope || "—"),
    ]))}
    <h3>Affected artifacts</h3>${table(["Artifact", "Target", "Status", "Events"], (links.artifacts || []).map((item) => [
      `<code>${esc(item.path)}</code>`, `<code>${esc(item.target || "")}</code>`, esc(item.status || "missing"), esc(item.health_event_count),
    ]))}
    <h3>Corrections</h3>${table(["Correction", "Actor", "Targets", "Content", "Sessions"], (links.corrections || []).map((item) => [
      `<code>${esc(item.correction_id)}</code>`, esc(item.actor), esc((item.affected_targets || []).join(", ") || "—"),
      esc(item.affected_content_count), esc(item.affected_session_count),
    ]))}
  </section>`;

  html += `<section class="panel">
    <h2>Recent health events</h2>
    ${table(["Timestamp", "Type", "Severity", "Status", "Message", "Targets", "Backfilled"], (data.recent_events || []).slice().reverse().map((item) => [
      `<code>${esc(item.timestamp)}</code>`, `<code>${esc(item.type)}</code>`, esc(item.severity), esc(item.status),
      esc(item.message), (item.targets || []).map((t) => `<code>${esc(t)}</code>`).join(", ") || "—",
      item.backfilled ? "yes" : "no",
    ]))}
  </section>`;

  html += `<section class="panel">
    <h2>Retention and privacy</h2>
    <p>${esc((data.notes || {}).retention || "")}</p>
    <p>${esc((data.notes || {}).non_punitive || "")}</p>
  </section>`;

  root.innerHTML = html;
})();
