/* Prototype shared renderer + state machine for the New Subject AI Builder.
   Run by opening p2.html or d1.html ... d4.html. Not application code. */
(() => {
  const cfg = window.VARIANT || { id: 'p2', group: 'proposal', proposal: 'p2', draft: 'd2', chat: 'base' };
  const params = new URLSearchParams(location.search);
  const BASE_PROMPT = 'I want to learn distributed systems for backend interviews — consensus, replication, partitioning, and real system-design tradeoffs.';
  const VARIANTS = [
    ['p2', 'P2 · Draft change receipt', 'p2.html'],
    ['d1', 'D1 · Overview cards', 'd1.html'],
    ['d2', 'D2 · Syllabus document', 'd2.html'],
    ['d3', 'D3 · Bento overview', 'd3.html'],
    ['d4', 'D4 · Outline explorer', 'd4.html'],
  ];
  const SCENARIOS = [
    ['start', '1 · New chat'],
    ['chat', '2 · Proposal'],
    ['draft', '3 · Draft open'],
    ['edit', '4 · Edit draft'],
    ['accepted', '5 · Accepted'],
    ['blocked', '6 · Blocked'],
  ];
  const state = {
    scenario: ['start', 'chat', 'draft', 'edit', 'accepted', 'blocked'].includes(params.get('scenario')) ? params.get('scenario') : 'chat',
    theme: params.get('theme') === 'dark' ? 'dark' : 'default',
    draftOpen: false,
    draftMode: 'view',
    proposalState: 'pending',
    proposalType: (cfg.id === 'p2' && params.get('proposal') === 'topic') ? 'topic' : 'subtopic',
    draftWidth: null,
  };
  let regenTimer = null;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  const SPARK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg>`;
  const CHECK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>`;
  const PENCIL = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`;
  const CHEV = `<svg class="chev" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>`;
  const CLOSE = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>`;
  const CLOCK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`;

  const SOURCES = `
    <details class="inline-sources">
      <summary>
        <span style="display:inline-flex;align-items:center;gap:6px;"><span style="color:var(--wb-success-text-strong);">✓</span>Grounded in 2 read sources</span>
        <span class="src-link">Details ${CHEV}</span>
      </summary>
      <div class="source-list">
        <div class="source-chip">
          <div class="row"><span class="chip chip-success">Read</span><span class="title">Designing Data-Intensive Applications — notes</span><span class="mono" style="font-size:10px;color:var(--wb-ink-faint);">DDIA-NOTES</span></div>
          <a class="source-url mono" href="#" onclick="return false;">https://dataintensive.net/</a>
          <p class="excerpt">Replication keeps copies of the same data on multiple nodes so the system can continue after a node fails; the hard part is deciding what counts as committed when the leader disappears.</p>
        </div>
        <div class="source-chip">
          <div class="row"><span class="chip chip-success">Read</span><span class="title">MIT 6.824 — Distributed Systems lectures</span><span class="mono" style="font-size:10px;color:var(--wb-ink-faint);">MIT-6-824</span></div>
          <a class="source-url mono" href="#" onclick="return false;">https://pdos.csail.mit.edu/6.824/</a>
        </div>
      </div>
    </details>`;

  /* ============ Proposal templates (P2 change receipt: Subtopic + whole Topic) ============ */
  const LEARN_LONG = 'Explain how a leader-based replicated log recovers from a leader crash without losing acknowledged writes, and why a candidate must win a majority before the new leader can commit entries.';

  const p2CardActions = () => `
            <div class="p2-card-actions" data-edit-only>
              <button class="btn btn-outline btn-xs" type="button" data-action="inplace-cancel">Cancel</button>
              <button class="btn btn-primary btn-xs" type="button" data-action="inplace-save">✓ Save</button>
            </div>`;

  const p2CardTools = (editLabel) => `
            <span class="p2-card-tools">
              <span class="pill pill-pending" data-view-only>Pending</span>
              <button class="icon-tiny p2-card-edit" type="button" data-view-only data-action="inplace-edit" aria-label="${editLabel}">${PENCIL}</button>
              <span class="pill pill-soft" data-edit-only>Editing</span>
            </span>`;

  const p2OutcomeRow = (key, num, text, label = `Intended outcome ${num}`) => `
    <li class="p2-outcome">
      <span class="tick-mini" data-view-only>✓</span>
      <div class="p2-outcome-main">
        <span data-view-only data-field="${key}">${text}</span>
        <div class="p2-ifield p2-outcome-edit" data-edit-only>
          <span class="p2-ifield-head">${label}</span>
          <textarea class="p2-input p2-textarea" rows="2" data-edit-input="${key}" aria-label="${label}"></textarea>
        </div>
      </div>
    </li>`;

  const p2SubtopicCard = ({ title, desc, outcomes, whyNow, primary = false, editLabel = 'Edit new subtopic' }) => `
          <div class="tree-add p2-subtopic-card" data-p2-card data-editable data-edit-scope${primary ? ' data-sync-draft-title' : ''}>
            <div class="add-top">
              <span class="add-mark">+</span><span class="add-kind">New subtopic</span>
              ${p2CardTools(editLabel)}
            </div>
            <div class="p2-ifield">
              <span class="p2-ifield-head" data-edit-only>Subtopic title</span>
              <div class="add-title" data-view-only data-field="title">${title}</div>
              <input class="p2-input p2-input-title" type="text" data-edit-only data-edit-input="title" aria-label="Subtopic title" />
            </div>
            <div class="p2-ifield">
              <span class="p2-ifield-head" data-edit-only>Description</span>
              <p class="add-desc" data-view-only data-field="description">${desc}</p>
              <textarea class="p2-input p2-textarea" rows="3" data-edit-only data-edit-input="description" aria-label="Description"></textarea>
            </div>
            <div class="p2-learn-head">What you will learn</div>
            <ul class="add-outcomes p2-outcome-list">
              ${outcomes.map((o, i) => p2OutcomeRow(`outcome${i + 1}`, i + 1, o)).join('')}
            </ul>
            <div class="p2-why"><b>Why now</b><span>${whyNow}</span></div>
            ${p2CardActions()}
          </div>`;

  const p2TopicCard = ({ title, desc, whyNow }) => `
          <div class="tree-add p2-topic-add" data-p2-card data-editable data-edit-scope data-sync-draft-title>
            <div class="add-top">
              <span class="add-mark">+</span><span class="add-kind">New topic</span>
              ${p2CardTools('Edit new topic')}
            </div>
            <div class="p2-ifield">
              <span class="p2-ifield-head" data-edit-only>Topic title</span>
              <div class="add-title" data-view-only data-field="title">${title}</div>
              <input class="p2-input p2-input-title" type="text" data-edit-only data-edit-input="title" aria-label="Topic title" />
            </div>
            <div class="p2-ifield">
              <span class="p2-ifield-head" data-edit-only>Topic description</span>
              <p class="add-desc" data-view-only data-field="description">${desc}</p>
              <textarea class="p2-input p2-textarea" rows="2" data-edit-only data-edit-input="description" aria-label="Topic description"></textarea>
            </div>
            <div class="p2-why"><b>Why now</b><span>${whyNow}</span></div>
            ${p2CardActions()}
          </div>`;

  function p2SubtopicHtml() {
    return `
    <section class="proposal-card p2 p2-subtopic" data-proposal-card data-proposal-kind="subtopic" aria-label="Pending approval proposal for Subtopic">
      <div class="p2-head">
        <div class="p2-head-l">${PENCIL} Proposed change to Subject Draft</div>
        <span class="pill pill-pending" data-proposal-status-pill>1 addition · Awaiting approval</span>
      </div>
      <div class="p2-tree">
        <div class="tree-root"><svg class="folder" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/></svg>Distributed Systems</div>
        <div class="tree-branch">
          <div class="tree-row tree-row-topic tree-row-last">
            <div class="tree-topic"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 7v14"/><path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z"/></svg>Failure &amp; Replication <span class="meta">existing topic</span></div>
          </div>
          <div class="tree-branch tree-branch-nested">
            <div class="tree-row tree-row-last">
              ${p2SubtopicCard({
                primary: true,
                title: 'Leader failover &amp; log recovery',
                desc: 'Trace how a replicated log elects a new leader after a crash, wins a majority quorum, and commits entries.',
                outcomes: [
                  LEARN_LONG,
                  'Compare quorum commit rules and say which failure cases each rule tolerates.',
                  'Trace a split-vote scenario and explain how randomized election timeouts reduce repeated elections.'
                ],
                whyNow: 'Interviews hit leader crashes before partitions, so this earns its place under Failure &amp; Replication.'
              })}
            </div>
          </div>
        </div>
      </div>
      <div class="p2-src">${SOURCES}</div>
      <div class="p2-actions" data-proposal-actions>
        <button class="btn btn-ghost btn-xs" type="button" data-action="decline">Decline</button>
        <button class="btn btn-outline btn-xs" type="button" data-action="regenerate">Regenerate</button>
        <span class="spacer"></span>
        <button class="btn btn-primary btn-xs" type="button" data-action="accept">✓ Accept addition</button>
      </div>
    </section>`;
  }

  function p2TopicHtml() {
    return `
    <section class="proposal-card p2 p2-topic" data-proposal-card data-proposal-kind="topic" aria-label="Pending approval proposal for Topic">
      <div class="p2-head">
        <div class="p2-head-l">${PENCIL} Proposed change to Subject Draft</div>
        <span class="pill pill-pending" data-proposal-status-pill>1 new topic · Awaiting approval</span>
      </div>
      <div class="p2-tree">
        <div class="tree-root"><svg class="folder" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/></svg>Distributed Systems</div>
        <div class="tree-branch">
          <div class="tree-row tree-row-last">
            ${p2TopicCard({
              title: 'Partitioning &amp; Consistency',
              desc: 'How data is split across nodes, rebalanced when membership changes, and kept consistent under skewed load.',
              whyNow: 'Partitioning and rebalancing are the next interview probes after replication; proposing the topic with two subtopics lets you review the route together.'
            })}
          </div>
          <div class="tree-branch tree-branch-nested">
            <div class="tree-row">
              ${p2SubtopicCard({
                title: 'Range vs. hash partitioning',
                desc: 'Compare how keys map to partitions and when ordered scans matter more than even distribution.',
                outcomes: [
                  'Explain how range and hash partitioning place keys on nodes, and why a skewed key distribution can overload one replica even when the cluster has spare capacity elsewhere.',
                  'Choose a partitioning strategy for a given access pattern and justify the trade-off between range scans and even load.'
                ],
                whyNow: 'Keys map to partitions first; once that is clear, rebalancing and hot partitions build directly on it.',
                editLabel: 'Edit new subtopic Range vs. hash partitioning'
              })}
            </div>
            <div class="tree-row tree-row-last">
              ${p2SubtopicCard({
                title: 'Rebalancing &amp; hot partitions',
                desc: 'Move ranges or hash slots safely and detect hotspots caused by one dominant key.',
                outcomes: [
                  'Describe how a cluster rebalances partitions after nodes join or leave without pausing all reads and writes.',
                  'Diagnose a hot partition from request patterns and propose a mitigation such as salted keys or split partitions.'
                ],
                whyNow: 'Skew and hot partitions are the follow-up interview probe once basic partitioning is understood.',
                editLabel: 'Edit new subtopic Rebalancing and hot partitions'
              })}
            </div>
          </div>
        </div>
      </div>
      <div class="p2-src">${SOURCES}</div>
      <div class="p2-actions" data-proposal-actions>
        <button class="btn btn-ghost btn-xs" type="button" data-action="decline">Decline</button>
        <button class="btn btn-outline btn-xs" type="button" data-action="regenerate">Regenerate</button>
        <span class="spacer"></span>
        <button class="btn btn-primary btn-xs" type="button" data-action="accept">✓ Accept topic</button>
      </div>
    </section>`;
  }

  const PROPOSALS = {
    p2() {
      return state.proposalType === 'topic' ? p2TopicHtml() : p2SubtopicHtml();
    },
  };

  /* ============ Draft templates (display view) ============ */
  const DRAFTS = {
    d1() {
      const chev = `<svg class="chev" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>`;
      const pencilBtn = (label) => `<button class="icon-tiny" type="button" data-view-only data-action="inplace-edit" aria-label="${label}">${PENCIL}</button>`;
      const saveRow = `<div class="d1-card-actions" data-edit-only><button class="btn btn-outline btn-xs" type="button" data-action="inplace-cancel">Cancel</button><button class="btn btn-primary btn-xs" type="button" data-action="inplace-save">✓ Save</button></div>`;
      const milestoneRow = (n, label, desc) => `
        <div class="ms-row"><span class="ms-dot">${n}</span><div class="ms-body"><b data-field="ms${n}-label">${label}</b><span data-field="ms${n}-desc">${desc}</span></div></div>`;
      const milestoneEdit = (n) => `
        <div class="d1-ms-edit-row"><span class="ms-dot">${n}</span><div class="d1-ms-fields">
          <label class="inplace-field"><span class="inplace-field-head">Milestone ${n} label</span><input class="inplace-input" type="text" data-edit-input="ms${n}-label" aria-label="Milestone ${n} label" /></label>
          <label class="inplace-field"><span class="inplace-field-head">Milestone ${n} description</span><input class="inplace-input" type="text" data-edit-input="ms${n}-desc" aria-label="Milestone ${n} description" /></label>
        </div></div>`;
      const outcomeRow = (key, text) => `<li><span class="tick-mini">✓</span><span data-field="${key}">${text}</span></li>`;
      const subtopicGroup = ({ key, title, meta, desc, outcomes, proposed = false, expanded = false }) => `
        <div class="subtopic-group${proposed ? ' proposed' : ''}" data-subtopic-group data-editable data-edit-scope${proposed ? ' data-draft-proposal-item' : ''}>
          <div class="subtopic-row">
            <button class="tree-chevron" type="button" data-action="toggle-subtopic" aria-expanded="${expanded ? 'true' : 'false'}" aria-label="Toggle subtopic ${title}">${chev}</button>
            <div class="subtopic-row-main">
              <div data-view-only><span class="subtopic-name" data-field="${key}-title"${proposed ? ' data-draft-proposal-title' : ''}>${title}</span>${meta ? `<span class="subtopic-meta">${meta}</span>` : ''}</div>
              <div class="inplace-field subtopic-row-edit" data-edit-only>
                <span class="inplace-field-head">Subtopic title</span>
                <input class="inplace-input p2-input-sub" type="text" data-edit-input="${key}-title" aria-label="Subtopic title" />
              </div>
            </div>
            ${proposed ? `<span class="pill pill-pending" data-view-only data-draft-item-pill style="margin-left:auto;">Proposed</span>` : ''}
            ${pencilBtn(`Edit ${title}`)}
          </div>
          <div class="subtopic-panel${expanded ? '' : ' hidden'}" data-subtopic-panel>
            <div data-view-only>
              <p class="subtopic-desc" data-field="${key}-description">${desc}</p>
              <div class="p2-learn-head">What you will learn</div>
              <ul class="subtopic-outcomes">
                ${outcomes.map((o, i) => outcomeRow(`${key}-out${i + 1}`, o)).join('')}
              </ul>
            </div>
            <div class="d1-edit-block" data-edit-only>
              <label class="inplace-field"><span class="inplace-field-head">Subtopic description</span><textarea class="inplace-input" rows="2" data-edit-input="${key}-description" aria-label="Subtopic description"></textarea></label>
              ${outcomes.map((_, i) => `<label class="inplace-field"><span class="inplace-field-head">Intended outcome ${i + 1}</span><textarea class="inplace-input" rows="2" data-edit-input="${key}-out${i + 1}" aria-label="Intended outcome ${i + 1}"></textarea></label>`).join('')}
              ${saveRow}
            </div>
          </div>
        </div>`;

      return `
      <div class="dbody d1-body">
        <div class="pending-strip" data-draft-pending data-accepted-text="Added to draft — Leader failover &amp; log recovery" data-declined-text="Proposal declined — draft unchanged">
          <span class="red-dot"></span><span class="grow"><b>1 proposed change</b> awaits approval — <span data-draft-proposal-title>Leader failover &amp; log recovery</span></span><span class="link">Review</span>
        </div>

        <div class="dcard d-hero d1-card" data-editable data-dcard="subject">
          <div class="dcard-head" style="margin-bottom:4px;"><span class="eyebrow" style="color:var(--wb-primary-strong);">Subject</span>${pencilBtn('Edit Subject')}</div>
          <div data-view-only>
            <h3 data-field="subject-title" data-draft-title>Distributed Systems</h3>
            <p data-field="subject-description">Interview-ready distributed systems: consensus, replication, partitioning, and failure trade-offs.</p>
          </div>
          <div class="d1-edit-block" data-edit-only>
            <label class="inplace-field"><span class="inplace-field-head">Subject title</span><input class="inplace-input d1-title-input" type="text" data-edit-input="subject-title" aria-label="Subject title" /></label>
            <label class="inplace-field"><span class="inplace-field-head">Description</span><textarea class="inplace-input" rows="2" data-edit-input="subject-description" aria-label="Description"></textarea></label>
          </div>
          <div class="meta" data-view-only><span class="pill pill-success"><span class="dot-success"></span>Grounded · 2 sources read</span><span class="pill pill-soft">4×/week · 45 min</span></div>
          ${saveRow}
        </div>

        <div class="dcard d1-card" data-editable data-dcard="goal">
          <div class="dcard-head"><span class="eyebrow">Goal</span>${pencilBtn('Edit Goal')}</div>
          <div data-view-only>
            <p class="d-purpose" data-field="goal-purpose">Backend interviews at a practical depth — tradeoffs and failure modes over proofs.</p>
            <div class="chips">
              <span class="chip-tag warn"><span data-field="goal-urgency" data-format="cap">High</span> urgency</span>
              <span class="chip-tag"><span data-field="goal-depth" data-format="cap">Practical</span> depth</span>
              <span class="chip-tag" data-field="goal-date" data-empty-label="No target date">No target date</span>
            </div>
          </div>
          <div class="d1-edit-block" data-edit-only>
            <label class="inplace-field"><span class="inplace-field-head">Goal purpose</span><textarea class="inplace-input" rows="2" data-edit-input="goal-purpose" aria-label="Goal purpose"></textarea></label>
            <div class="d1-edit-grid">
              <label class="inplace-field"><span class="inplace-field-head">Urgency</span><select class="inplace-input" data-edit-input="goal-urgency" aria-label="Urgency"><option value="low">low</option><option value="medium">medium</option><option value="high">high</option></select></label>
              <label class="inplace-field"><span class="inplace-field-head">Target depth</span><select class="inplace-input" data-edit-input="goal-depth" aria-label="Target depth"><option value="practical">practical</option><option value="deep">deep</option><option value="hobby">hobby</option></select></label>
              <label class="inplace-field span2"><span class="inplace-field-head">Target date</span><input class="inplace-input" type="date" data-edit-input="goal-date" aria-label="Target date" /></label>
            </div>
          </div>
          ${saveRow}
        </div>

        <div class="dcard d1-card" data-editable data-dcard="cadence">
          <div class="dcard-head"><span class="eyebrow">Study cadence</span>${pencilBtn('Edit Study cadence')}</div>
          <div class="stat-grid" data-view-only>
            <div class="stat-card"><div class="num"><span data-field="cadence-sessions">4</span><span style="font-size:11px;font-weight:500;">×</span></div><div class="lbl">per week</div></div>
            <div class="stat-card"><div class="num"><span data-field="cadence-minutes">45</span><span style="font-size:11px;font-weight:500;"> min</span></div><div class="lbl">per session</div></div>
            <div class="stat-card"><div class="num"><span data-field="cadence-nudge">3</span><span style="font-size:11px;font-weight:500;"> days</span></div><div class="lbl">nudge after</div></div>
          </div>
          <div class="d1-edit-block" data-edit-only>
            <div class="d1-edit-grid three">
              <label class="inplace-field"><span class="inplace-field-head">Sessions / week</span><input class="inplace-input" type="number" min="1" data-edit-input="cadence-sessions" aria-label="Sessions per week" /></label>
              <label class="inplace-field"><span class="inplace-field-head">Minutes / session</span><input class="inplace-input" type="number" min="1" data-edit-input="cadence-minutes" aria-label="Session minutes" /></label>
              <label class="inplace-field"><span class="inplace-field-head">Nudge after days</span><input class="inplace-input" type="number" min="1" data-edit-input="cadence-nudge" aria-label="Nudge after days" /></label>
            </div>
          </div>
          ${saveRow}
        </div>

        <div class="dcard d1-card" data-editable data-dcard="milestones">
          <div class="dcard-head"><span class="eyebrow">Mastery milestones</span>${pencilBtn('Edit Mastery milestones')}</div>
          <div class="ms-list" data-view-only>
            ${milestoneRow(1, 'Base', 'Explain the basics and core vocabulary')}
            ${milestoneRow(2, 'Comfortable', 'Apply the core ideas in interview scenarios')}
            ${milestoneRow(3, 'Expert', 'Defend tradeoffs under follow-up questions')}
          </div>
          <div class="d1-edit-block" data-edit-only>
            ${milestoneEdit(1)}${milestoneEdit(2)}${milestoneEdit(3)}
          </div>
          ${saveRow}
        </div>

        <div class="dcard d1-card d-topics" data-dcard="topics">
          <div class="dcard-head"><span class="eyebrow">Topics · 1</span><span class="pill pill-soft" style="font-size:10px;">2 subtopics</span></div>
          <div class="topic-scope" data-editable>
            <div class="topic-line">
              <button class="tree-chevron" type="button" data-action="toggle-topic" aria-expanded="true" aria-label="Toggle topic Failure &amp; Replication">${chev}</button>
              <div class="topic-line-main">
                <div data-view-only><span class="topic-name" data-field="topic-title">Failure &amp; Replication</span></div>
                <div class="inplace-field" data-edit-only>
                  <span class="inplace-field-head">Topic title</span>
                  <input class="inplace-input d1-topic-input" type="text" data-edit-input="topic-title" aria-label="Topic title" />
                </div>
              </div>
              ${pencilBtn('Edit topic Failure & Replication')}
            </div>
            <div data-view-only><p class="topic-desc" data-field="topic-description">How replicated logs stay consistent when nodes fail or messages are delayed.</p></div>
            <div class="d1-edit-block" data-edit-only>
              <label class="inplace-field"><span class="inplace-field-head">Topic description</span><textarea class="inplace-input" rows="2" data-edit-input="topic-description" aria-label="Topic description"></textarea></label>
              ${saveRow}
            </div>
          </div>
          <div class="topic-subtopics">
            ${subtopicGroup({
              key: 'sub1', title: 'Leader election basics', meta: 'Core',
              desc: 'How Raft-style nodes detect a failed leader and start a new election term.',
              outcomes: [
                'Explain why a leader election needs a majority quorum before a new leader can act.',
                'Describe how randomized election timeouts reduce repeated split votes.'
              ],
              expanded: false
            })}
            ${subtopicGroup({
              key: 'sub2', title: 'Leader failover &amp; log recovery', meta: '',
              desc: 'Trace how a replicated log elects a new leader after a crash, wins a majority quorum, and commits entries.',
              outcomes: [
                LEARN_LONG,
                'Compare quorum commit rules and say which failure cases each rule tolerates.',
                'Trace a split-vote scenario and explain how randomized election timeouts reduce repeated elections.'
              ],
              proposed: true, expanded: true
            })}
          </div>
        </div>

        <div class="dcard d1-card d-source-card" data-editable data-dcard="sources">
          <div class="sources-head">
            <button class="sources-toggle" type="button" data-action="toggle-sources" aria-expanded="false" aria-label="Toggle grounded sources">
              <span class="sources-check">✓</span>
              <span class="sources-toggle-main"><b>Grounded in 2 read sources</b><span class="names">DDIA notes · MIT 6.824</span></span>
              ${chev}
            </button>
            ${pencilBtn('Edit grounded sources')}
          </div>
          <div class="sources-details hidden" data-sources-details>
            <div class="sources-view-list" data-view-only>
              <div class="d1-source-row">
                <span class="chip chip-success">Read</span>
                <div class="d1-source-main"><b data-field="source1-title">Designing Data-Intensive Applications — notes</b> <span class="mono" data-field="source1-id">DDIA-NOTES</span><a class="source-url mono" href="#" onclick="return false;" data-field="source1-url">https://dataintensive.net/</a><p class="read-excerpt">Replication keeps copies of the same data on multiple nodes so the system can continue after a node fails; the hard part is deciding what counts as committed when the leader disappears.</p></div>
              </div>
              <div class="d1-source-row">
                <span class="chip chip-success">Read</span>
                <div class="d1-source-main"><b data-field="source2-title">MIT 6.824 — Distributed Systems lectures</b> <span class="mono" data-field="source2-id">MIT-6-824</span><a class="source-url mono" href="#" onclick="return false;" data-field="source2-url">https://pdos.csail.mit.edu/6.824/</a></div>
              </div>
            </div>
            <div class="sources-edit-list" data-edit-only>
              <div class="d1-source-edit-card">
                <div class="d1-source-edit-head"><span class="chip chip-success">Read</span><span>Source 1</span></div>
                <label class="inplace-field"><span class="inplace-field-head">Source 1 title</span><input class="inplace-input" type="text" data-edit-input="source1-title" aria-label="Source 1 title" /></label>
                <div class="d1-source-edit-grid">
                  <label class="inplace-field"><span class="inplace-field-head">Source 1 ID</span><input class="inplace-input mono" type="text" data-edit-input="source1-id" aria-label="Source 1 ID" /></label>
                  <label class="inplace-field"><span class="inplace-field-head">Source 1 URL</span><input class="inplace-input mono" type="text" data-edit-input="source1-url" aria-label="Source 1 URL" /></label>
                </div>
              </div>
              <div class="d1-source-edit-card">
                <div class="d1-source-edit-head"><span class="chip chip-success">Read</span><span>Source 2</span></div>
                <label class="inplace-field"><span class="inplace-field-head">Source 2 title</span><input class="inplace-input" type="text" data-edit-input="source2-title" aria-label="Source 2 title" /></label>
                <div class="d1-source-edit-grid">
                  <label class="inplace-field"><span class="inplace-field-head">Source 2 ID</span><input class="inplace-input mono" type="text" data-edit-input="source2-id" aria-label="Source 2 ID" /></label>
                  <label class="inplace-field"><span class="inplace-field-head">Source 2 URL</span><input class="inplace-input mono" type="text" data-edit-input="source2-url" aria-label="Source 2 URL" /></label>
                </div>
              </div>
              ${saveRow}
            </div>
          </div>
        </div>

        <details class="d1-tech-details">
          <summary>Technical details — Subject ID, source IDs</summary>
          <div class="d1-tech-body"><div><span>Subject ID</span><span class="mono">distributed-systems</span></div><div><span>Read source IDs</span><span class="mono">DDIA-NOTES · MIT-6-824</span></div></div>
        </details>
      </div>`;
    },
    d2(proposalType = 'subtopic') {
      const topicMode = proposalType === 'topic';
      const pendingTopic = `
        <div class="doc-topic doc-topic-new" data-draft-proposal-item style="margin-top:12px;">
          <span class="doc-num">02</span>
          <div style="min-width:0;">
            <div class="doc-topic-title"><span data-draft-proposal-title>Partitioning &amp; Consistency</span> <span class="pill pill-pending" data-draft-item-pill style="margin-left:4px;">Proposed</span></div>
            <p class="doc-topic-desc">How data is split across nodes, rebalanced when membership changes, and kept consistent under skewed load.</p>
            <div class="doc-subtopic" style="margin-left:0;"><b>2 subtopics included</b><span>Range vs. hash partitioning · Rebalancing &amp; hot partitions</span></div>
          </div>
        </div>`;
      const pendingSubtopic = `<div class="doc-subtopic" data-draft-proposal-item><b><span data-draft-proposal-title>Leader failover &amp; log recovery</span> <span class="pill pill-pending" data-draft-item-pill style="margin-left:4px;">Proposed</span></b><span>Trace leader election after a crash, majority quorum, and commit rules.</span></div>`;
      return `
      <div class="doc-body">
        <div class="doc-top">
          <div>
            <div class="doc-kicker">Subject · Draft</div>
            <h3 class="doc-title" data-draft-title>Distributed Systems</h3>
            <p class="doc-sub">Prepared by Subject Builder · rev 4 · not live yet</p>
          </div>
        </div>
        <div class="doc-goal">
          <div class="lbl">Goal</div>
          <p>Get interview-ready on consensus, replication, and partitioning — practical depth, tradeoffs over proofs.</p>
          <div class="chips"><span class="chip-tag warn">High urgency</span><span class="chip-tag">Practical depth</span></div>
        </div>
        <div class="doc-meta-row">
          <span class="doc-meta-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M16 2v4"/><path d="M8 2v4"/><path d="M3 10h18"/></svg><b>4</b> sessions / week</span>
          <span class="doc-meta-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg><b>45</b> min each</span>
          <span class="doc-meta-item">Nudge after <b>3 days</b></span>
          <span class="doc-meta-item" style="margin-left:auto;color:var(--wb-success-text-strong);">✓ 2 sources read</span>
        </div>
        <div>
          <div class="doc-section-label"><span>Milestones</span><span style="font-weight:500;letter-spacing:0;text-transform:none;color:var(--wb-ink-faint);">3 stages</span></div>
          <div class="doc-timeline">
            <div class="doc-step"><span class="dot">1</span><b>Base</b><span>Explain the basics and core vocabulary</span></div>
            <div class="doc-step"><span class="dot">2</span><b>Comfortable</b><span>Apply the core ideas in interview scenarios</span></div>
            <div class="doc-step"><span class="dot">3</span><b>Expert</b><span>Defend tradeoffs under follow-up questions</span></div>
          </div>
        </div>
        <div>
          <div class="doc-section-label"><span>Topics</span><span data-draft-pending data-accepted-text="${topicMode ? '1 topic · 1 subtopic' : '1 topic · 1 subtopic'}" data-declined-text="1 topic · unchanged" style="font-weight:500;letter-spacing:0;text-transform:none;color:var(--wb-ink-faint);">${topicMode ? '1 topic · 1 proposed topic' : '1 topic · 1 proposed subtopic'}</span></div>
          <div class="doc-topic">
            <span class="doc-num">01</span>
            <div style="min-width:0;">
              <div class="doc-topic-title">Failure &amp; Replication</div>
              <p class="doc-topic-desc">How replicated logs stay consistent when nodes fail or messages are delayed.</p>
              ${topicMode ? '' : pendingSubtopic}
            </div>
          </div>
          ${topicMode ? pendingTopic : ''}
        </div>
        <div class="doc-sources">
          <span style="color:var(--wb-success-text-strong);font-weight:600;">✓ Grounded sources</span>
          <span><b>DDIA notes</b> — Designing Data-Intensive Applications</span>
          <span><b>MIT 6.824</b> — Distributed Systems lectures</span>
        </div>
      </div>`;
    },
    d3() {
      return `
      <div class="bento-wrap">
        <div class="pending-strip banner" data-draft-pending data-accepted-text="Builder added a subtopic — Leader failover &amp; log recovery" data-declined-text="Proposal declined — draft unchanged">
          <span class="red-dot"></span><span class="grow"><b>Builder updated Topics</b> · 1 proposed subtopic awaiting your approval</span><span class="link">Review</span>
        </div>
        <div class="bento-body">
          <div class="tile span2">
            <button class="icon-tiny edit" type="button" data-action="draft-edit" aria-label="Edit draft">${PENCIL}</button>
            <div class="tile-lbl">Subject · Goal</div>
            <div style="font-size:19px;line-height:24px;font-weight:680;letter-spacing:-.025em;margin-top:3px;" data-draft-title>Distributed Systems</div>
            <p class="tile-text">Interview-ready on consensus, replication, and partitioning — practical depth.</p>
            <div class="chips"><span class="chip-tag warn">High urgency</span><span class="chip-tag">Practical depth</span><span class="chip-tag ok">✓ Goal accepted</span></div>
          </div>
          <div class="tile">
            <button class="icon-tiny edit" type="button" data-action="draft-edit" aria-label="Edit draft">${PENCIL}</button>
            <div class="tile-lbl">Cadence</div>
            <div class="tile-big">4<small>× / week</small></div>
            <div class="tile-sub"><div class="row">45 min per session</div><div class="row">Nudge after 3 days</div></div>
          </div>
          <div class="tile ok">
            <button class="icon-tiny edit" type="button" data-action="draft-edit" aria-label="Edit draft">${PENCIL}</button>
            <div class="tile-lbl" style="color:var(--wb-success-text-strong);">Grounding</div>
            <div class="tile-big" style="color:var(--wb-success-text-strong);">2<small style="color:var(--wb-success-text-strong);"> sources read</small></div>
            <div class="tile-sub"><div class="row" style="color:var(--wb-success-text-strong);">✓ Ready to create</div><div class="row">DDIA notes · MIT 6.824</div></div>
          </div>
          <div class="tile span2">
            <button class="icon-tiny edit" type="button" data-action="draft-edit" aria-label="Edit draft">${PENCIL}</button>
            <div class="tile-lbl">Mastery milestones</div>
            <div class="tile-ms"><span style="border-color:var(--wb-primary-line);background:var(--wb-primary-soft);color:var(--wb-primary-strong);font-weight:600;">1 · Base</span><span>2 · Comfortable</span><span>3 · Expert</span></div>
            <div class="tile-sub" style="margin-top:9px;"><div class="row" style="color:var(--wb-ink-subtle);font-size:11px;">Base — Explain the basics · Comfortable — Apply in interviews · Expert — Defend tradeoffs</div></div>
          </div>
          <div class="tile span2">
            <button class="icon-tiny edit" type="button" data-action="draft-edit" aria-label="Edit draft">${PENCIL}</button>
            <div class="tile-lbl">Topics <span style="letter-spacing:0;font-weight:500;">· Failure &amp; Replication</span></div>
            <div class="tile-sub" style="gap:5px;margin-top:8px;">
              <div class="sub-item proposed" data-draft-proposal-item style="margin:0;"><span>+</span><span data-draft-proposal-title>Leader failover &amp; log recovery</span><span class="pill pill-pending" data-draft-item-pill style="margin-left:auto;">Proposed</span></div>
              <div class="row" style="font-size:11px;color:var(--wb-ink-subtle);">How replicated logs stay consistent when nodes fail or messages are delayed.</div>
            </div>
          </div>
        </div>
      </div>`;
    },
    d4() {
      return `
      <div class="d4-body">
        <nav class="outline" aria-label="Draft outline">
          <div class="outline-label">Draft outline</div>
          <div class="o-row"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>Subject &amp; Goal</div>
          <div class="o-row"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/></svg>Cadence <span class="count">4× · 45m</span></div>
          <div class="o-row"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h18"/><path d="m8 8 4-4 4 4"/></svg>Milestones <span class="count">3</span></div>
          <div class="o-row active" style="margin-top:4px;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 7v14"/><path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z"/></svg>Topics <span class="count">1</span></div>
          <div class="o-child">
            <div class="o-row">Failure &amp; Replication</div>
            <div class="o-sub"><div class="o-subrow proposed" data-draft-proposal-item><span>+</span><span data-draft-proposal-title>Leader failover &amp; log recovery</span></div></div>
          </div>
          <div class="o-row" style="margin-top:4px;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 22h14a2 2 0 0 0 2-2V7l-5-5H6a2 2 0 0 0-2 2v4"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>Sources <span class="count">2 read</span></div>
          <div style="margin-top:auto;padding:8px;border-top:1px solid var(--wb-border);font-size:10.5px;color:var(--wb-ink-subtle);line-height:1.45;">Staged only.<br/>Live Subject unchanged.</div>
        </nav>
        <div class="detail" data-draft-proposal-detail>
          <div class="detail-top">
            <div>
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;"><span class="pill pill-pending" data-draft-item-pill data-accepted-text="Added">Proposed Subtopic</span><span class="pill pill-soft" data-proposal-status-pill>Awaiting approval</span></div>
              <h4 data-draft-proposal-title>Leader failover &amp; log recovery</h4>
              <div class="parent">in Failure &amp; Replication <span>·</span><span class="mono">leader-failover-log-recovery</span></div>
            </div>
            <button class="btn btn-outline btn-xs" type="button" data-action="draft-edit">${PENCIL} Edit draft</button>
          </div>
          <p class="detail-desc">Trace how a replicated log elects a new leader after a crash, how a candidate wins a majority, and what an entry needs before it is committed.</p>
          <div>
            <div class="detail-block-lbl">Intended outcomes</div>
            <div class="detail-out"><span class="outcome-check" style="width:17px;height:17px;">${CHECK}</span>Explain crash recovery without losing acknowledged writes.</div>
            <div class="detail-out"><span class="outcome-check" style="width:17px;height:17px;">${CHECK}</span>Compare quorum commit rules and the failures each tolerates.</div>
            <div class="detail-out"><span class="outcome-check" style="width:17px;height:17px;">${CHECK}</span>Explain split votes and randomized election timeouts.</div>
          </div>
          <div class="detail-src"><span style="color:var(--wb-success-text-strong);">✓</span>Grounded in 2 read sources <span style="color:var(--wb-ink-faint);">· DDIA notes, MIT 6.824</span></div>
          <div class="detail-foot"><span>Decisions are made in chat →</span></div>
        </div>
        <div class="detail-fallback hidden" data-draft-declined-note>
          <div class="eyebrow">Proposed Subtopic</div>
          <p style="font-size:13px;line-height:1.55;color:var(--wb-ink-subtle);margin-top:6px;">This proposal was declined. The draft is unchanged — ask the Builder for a different Subtopic.</p>
        </div>
      </div>`;
    },
  };

  /* ============ Chat templates ============ */
  /* ============ Chat template (P2 layout kept for every page) ============ */
  const CHATS = {
    base() {
      return `
        <div class="turn"><div class="msg-user"><div class="msg-user-bubble" data-user-prompt>${BASE_PROMPT}</div></div></div>
        <div class="turn"><div class="msg-builder">
          <div class="builder-avatar" aria-hidden="true">${SPARK}</div>
          <div class="builder-body">
            <p class="builder-name">Subject Builder</p>
            <p class="builder-prose">Great starting point. Let's lock the goal first so the rest of the path fits your target. You mentioned backend interviews, so I'd suggest a practical depth focused on tradeoffs and failure modes rather than textbook proofs. Here's the first piece I'd suggest adding to your draft.</p>
            ${PROPOSALS.p2()}
          </div>
        </div></div>`;
    },
  };

  /* ============ Shared draft edit form ============ */
  const DRAFT_EDIT_HTML = `
    <p class="form-intro">Edit any value here. Pending proposals stay highlighted until you approve them in chat.</p>
    <div class="form-grid two">
      <label class="f-label span-2"><span>Subject Title</span><textarea class="input" rows="1" aria-label="Draft Subject Title" data-mirror-field="title">Distributed Systems</textarea></label>
      <label class="f-label"><span>Subject ID</span><input class="input mono" aria-label="Draft Subject ID" value="distributed-systems" /></label>
      <label class="f-label"><span>Description</span><textarea class="input" rows="2" aria-label="Draft Subject Description" placeholder="Add once the Builder proposes metadata"></textarea></label>
    </div>
    <div class="form-section" style="margin-top:12px;">
      <h5>Subject Goal</h5>
      <div class="form-grid two">
        <label class="f-label span-2"><span>Goal purpose</span><textarea class="input" rows="2" aria-label="Draft Subject Goal Purpose">Backend interviews at a practical depth — tradeoffs and failure modes over proofs.</textarea></label>
        <label class="f-label"><span>Urgency</span><select class="input" aria-label="Draft Subject Goal Urgency"><option>low</option><option>medium</option><option selected>high</option></select></label>
        <label class="f-label"><span>Target depth</span><select class="input" aria-label="Draft Subject Goal Target Depth"><option selected>practical</option><option>deep</option><option>hobby</option></select></label>
        <label class="f-label"><span>Target date</span><input class="input" type="date" /></label>
        <label class="f-label"><span>Coaching profile</span><input class="input" value="" /></label>
      </div>
      <div class="pending-notice"><span class="tag">Pending change</span><span class="body">purpose: Backend interviews at a practical depth • urgency: high • depth: practical</span></div>
    </div>
    <div class="form-section">
      <h5>Study Cadence</h5>
      <div class="form-grid four">
        <label class="f-label"><span>Frequency</span><input class="input" value="weekly" /></label>
        <label class="f-label"><span>Session minutes</span><input class="input" type="number" value="45" /></label>
        <label class="f-label"><span>Sessions per week</span><input class="input" type="number" value="4" /></label>
        <label class="f-label"><span>Nudge after (days)</span><input class="input" type="number" value="3" /></label>
      </div>
    </div>
    <div class="form-section">
      <h5>Mastery Milestones</h5>
      <div class="milestone-item"><div class="milestone-grid"><label class="f-label"><span>Label</span><input class="input small" aria-label="Milestone label 1" value="Base" /></label><label class="f-label"><span>Description</span><input class="input small" aria-label="Milestone description 1" value="Explain the basics and core vocabulary" /></label><button class="icon-mini" type="button" aria-label="Remove milestone 1"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></div></div>
      <div class="milestone-item"><div class="milestone-grid"><label class="f-label"><span>Label</span><input class="input small" aria-label="Milestone label 2" value="Comfortable" /></label><label class="f-label"><span>Description</span><input class="input small" aria-label="Milestone description 2" value="Apply the core ideas in interview scenarios" /></label><button class="icon-mini" type="button" aria-label="Remove milestone 2"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></div></div>
      <div class="milestone-item"><div class="milestone-grid"><label class="f-label"><span>Label</span><input class="input small" aria-label="Milestone label 3" value="Expert" /></label><label class="f-label"><span>Description</span><input class="input small" aria-label="Milestone description 3" value="Defend tradeoffs under follow-up questions" /></label><button class="icon-mini" type="button" aria-label="Remove milestone 3"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></div></div>
      <button class="add-btn" type="button"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5v14"/></svg> Add Milestone</button>
    </div>
    <div class="form-section">
      <h5>Topics &amp; Subtopics</h5>
      <div class="pending-notice" style="margin:0 0 10px;"><span class="tag">Pending change</span><span class="body">Leader failover &amp; log recovery under Failure &amp; Replication</span></div>
      <div class="topic-card">
        <div class="topic-head"><div class="form-grid two" style="flex:1;"><label class="f-label"><span>Topic ID</span><input class="input small mono" value="failure-replication" /></label><label class="f-label"><span>Topic title</span><input class="input small" value="Failure &amp; Replication" /></label></div><button class="icon-mini" type="button" aria-label="Remove topic"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></div>
        <label class="f-label" style="margin-top:8px;"><span>Description</span><textarea class="input small" rows="2">How replicated logs stay consistent when nodes fail or messages are delayed.</textarea></label>
      </div>
      <button class="add-btn" type="button"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5v14"/></svg> Add Topic</button>
    </div>
    <div class="form-section">
      <h5>Sources (2)</h5>
      <div class="sources-list">
        <div class="source-row"><div class="read-row"><span class="chip chip-success">Read</span><input class="input small mono" style="width:120px;" value="DDIA-NOTES" aria-label="Source ID 1" /><input class="input small" style="flex:1; min-width:100px;" value="Designing Data-Intensive Applications — notes" aria-label="Source title 1" /><button class="icon-mini" type="button" aria-label="Remove source 1"><svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/></svg></button></div><input class="input small mono" style="margin-top:6px;" value="https://dataintensive.net/" aria-label="Source URL 1" /></div>
        <div class="source-row"><div class="read-row"><span class="chip chip-success">Read</span><input class="input small mono" style="width:120px;" value="MIT-6-824" aria-label="Source ID 2" /><input class="input small" style="flex:1; min-width:100px;" value="MIT 6.824 — Distributed Systems lectures" aria-label="Source title 2" /><button class="icon-mini" type="button" aria-label="Remove source 2"><svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/></svg></button></div><input class="input small mono" style="margin-top:6px;" value="https://pdos.csail.mit.edu/6.824/" aria-label="Source URL 2" /></div>
      </div>
    </div>
    <div class="form-section" style="border-color:var(--wb-success-line); background:color-mix(in srgb, var(--wb-success-soft) 35%, transparent);">
      <h5>Read Source Material (2)</h5>
      <div class="source-row"><div class="read-row"><span class="chip chip-success">Read</span><span style="font-weight:500; color:var(--wb-ink-secondary);">Designing Data-Intensive Applications — notes</span></div><a class="source-url mono" href="#" onclick="return false;">https://dataintensive.net/</a><p class="read-excerpt">Replication keeps copies of the same data on multiple nodes so the system can continue after a node fails; the hard part is deciding what counts as committed when the leader disappears.</p></div>
    </div>`;

  /* ============ Shell helpers ============ */
  const groundingAlertHtml = () => `
    <div class="alert hidden" id="groundingAlert" role="alert">
      <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>
      <div class="alert-body">
        <p class="alert-title">Create Subject blocked: source grounding required</p>
        <p class="alert-text">AI creation needs a working keyed search provider and successfully read source material for the current scope. Your draft is safe — fix search settings and retry research.</p>
        <div class="alert-actions">
          <button class="btn btn-primary btn-sm" type="button">Retry research</button>
          <button class="btn btn-secondary btn-sm" type="button">Open Search Settings</button>
        </div>
      </div>
    </div>`;

  function draftHeadHtml(style) {
    const meta = `<span class="mono">draft-8f3a21c4</span> · rev 4 · staged only`;
    const close = `<button class="icon-btn" type="button" data-action="close-draft" aria-label="Close draft panel">${CLOSE}</button>`;
    const editBtn = (label = 'Edit draft') => `<button class="btn btn-outline btn-xs" type="button" data-action="toggle-edit" aria-label="${esc(label)}"><span data-edit-label>${label}</span></button>`;
    if (style === 'plain' || (style === 'seg' && cfg.inPlaceDraft)) {
      return `<div class="draft-head">
        <div class="draft-head-title"><h2>Subject Draft</h2><p>${meta}</p></div>
        <div class="draft-head-actions"><span class="pill pill-success"><span class="dot-success"></span>Grounded</span>${close}</div>
      </div>`;
    }
    if (style === 'seg') {
      return `<div class="draft-head">
        <div class="draft-head-title"><h2>Subject Draft</h2><p>${meta}</p></div>
        <div class="draft-head-actions"><div class="seg"><button type="button" data-action="draft-view" aria-pressed="true">View</button><button type="button" data-action="draft-edit" aria-pressed="false">Edit</button></div>${close}</div>
      </div>`;
    }
    if (style === 'd4') {
      return `<div class="draft-head">
        <div class="draft-head-title"><h2>Subject Draft · Distributed Systems</h2><p>${meta}</p></div>
        <div class="draft-head-actions"><span class="pill pill-success"><span class="dot-success"></span>Grounded</span>${editBtn()}${close}</div>
      </div>`;
    }
    if (style === 'd3') {
      return `<div class="draft-head">
        <div class="draft-head-title"><h2>Subject Draft</h2><p>5 decisions staged · rev 4</p></div>
        <div class="draft-head-actions">${editBtn()}${close}</div>
      </div>`;
    }
    return `<div class="draft-head">
      <div class="draft-head-title"><h2>Draft preview</h2><p>What the Subject will look like</p></div>
      <div class="draft-head-actions"><span class="pill pill-success"><span class="dot-success"></span>Grounded</span>${editBtn()}${close}</div>
    </div>`;
  }

  function renderShell() {
    const draftId = cfg.draft || 'd2';
    const headStyle = cfg.inPlaceDraft ? 'plain' : (draftId === 'd3' ? 'd3' : draftId === 'd4' ? 'd4' : 'd2');
    const draftView = draftId === 'd2' ? DRAFTS.d2(state.proposalType) : ((DRAFTS[draftId] || DRAFTS.d2)());
    const conversationInner = CHATS.base();

    const options = VARIANTS.map(([id, label, file]) => `<option value="${file}"${id === cfg.id ? ' selected' : ''}>${esc(label)}</option>`).join('');
    const scenarioBtns = SCENARIOS.map(([id, label]) => `<button class="proto-btn" type="button" data-scenario="${id}" aria-pressed="false">${esc(label)}</button>`).join('');
    const proposalTypeControl = cfg.id === 'p2'
      ? `<span class="proto-sep"></span><span class="proto-label" style="padding-left:2px;">Proposal</span><select class="proto-select" id="proposalTypeSelect" aria-label="Proposal type"><option value="subtopic"${state.proposalType === 'subtopic' ? ' selected' : ''}>Subtopic</option><option value="topic"${state.proposalType === 'topic' ? ' selected' : ''}>Whole topic</option></select>`
      : '';

    document.getElementById('app').innerHTML = `
      <div class="app-shell">
        <header class="app-topbar" aria-hidden="true">
          <div class="brand">
            <span class="brand-mark"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg></span>
            <span class="brand-text">Study Workbench</span>
          </div>
          <div class="topbar-right">
            <span class="chip" style="background:var(--wb-surface-muted); color:var(--wb-ink-muted);">Debug off</span>
            <span class="chip chip-success" style="display:inline-flex; align-items:center; gap:5px;"><span class="dot"></span>Ready</span>
          </div>
        </header>
        <main class="creator-page" id="creatorPage">
          <header class="creator-header">
            <div class="creator-head-left">
              <button class="icon-btn" type="button" aria-label="Leave New Subject" title="Leave New Subject"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 19-7-7 7-7"/><path d="M19 12H5"/></svg></button>
              <div class="creator-title-wrap">
                <h1 class="creator-title">${SPARK}<span>New Subject</span></h1>
                <span class="draft-meta hidden" id="draftMeta">Subject Draft <span class="mono">draft-8f3a21c4</span> · rev 4</span>
                <span class="status-chip grounded hidden" id="groundChip"><span class="dot"></span>Grounded</span>
              </div>
            </div>
            <div class="creator-head-right">
              <span class="create-reason hidden" id="createReason"></span>
              <button class="btn btn-secondary btn-sm hidden" id="draftToggle" type="button" aria-pressed="false">Draft <span class="count-badge" id="draftBadge">1</span></button>
              <button class="btn btn-primary btn-sm hidden" id="createBtn" type="button">✓ Create Subject</button>
            </div>
          </header>
          <div class="creator-body" id="creatorBody">
            <section class="chat-pane" aria-label="Subject Builder chat">
              <div class="chat-scroll" id="chatScroll">
                <div class="chat-column start" id="startState">
                  <div class="start-hero">
                    <div class="hero-mark">${SPARK}</div>
                    <h2>What do you want to learn?</h2>
                    <p>Describe a Subject and the Builder will shape it with you — one decision at a time, grounded in sources you can review before anything goes live.</p>
                    <div class="suggestion-chips" aria-label="Example prompts">
                      <button class="suggestion" type="button" data-fill="I want to learn distributed systems for backend interviews — consensus, replication, partitioning, and real system-design tradeoffs.">Distributed systems for interviews</button>
                      <button class="suggestion" type="button" data-fill="I want to learn Rust systems programming — ownership, async, and building reliable CLI tools.">Rust systems programming</button>
                      <button class="suggestion" type="button" data-fill="I want to learn linear algebra well enough to understand machine learning papers.">Linear algebra for ML</button>
                    </div>
                    <p class="import-line">Already have a curriculum bundle? <a href="#" onclick="return false;">Import JSON instead</a></p>
                  </div>
                </div>
                <div class="chat-column hidden" id="conversationState">
                  ${groundingAlertHtml()}
                  ${conversationInner}
                </div>
              </div>
              <div class="composer-wrap">
                <div class="composer-inner">
                  <form class="composer-box" id="composerForm" onsubmit="return false;">
                    <textarea id="composerInput" rows="1" aria-label="Curriculum prompt"></textarea>
                    <div class="composer-controls">
                      <span class="composer-hint" id="composerHint">Enter to send · Shift+Enter for a new line</span>
                      <button class="send-btn" id="sendBtn" type="submit" aria-label="Send" title="Send"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg></button>
                    </div>
                  </form>
                  <p class="composer-note" id="composerNote">Nothing becomes a live Subject until you approve Create Subject.</p>
                </div>
              </div>
            </section>

            <aside class="draft-pane hidden" id="draftPane" data-mode="view" aria-label="Subject Draft">
              <div class="draft-resizer" data-draft-resizer role="separator" aria-orientation="vertical" aria-label="Resize Subject Draft panel — drag, or use left and right arrow keys; double-click resets" tabindex="0"></div>
              ${draftHeadHtml(headStyle)}
              <div class="draft-scroll" id="draftScroll">
                <div class="draft-view" data-slot="draft-view">${draftView}</div>
                <div class="draft-edit hidden" data-slot="draft-edit">${DRAFT_EDIT_HTML}</div>
              </div>
              <div class="draft-foot">
                <span class="note">${esc(cfg.draftFootNote || 'Staged only — live Subject unchanged')}</span>
                <button class="btn btn-secondary btn-sm" type="button">↻ Refresh research</button>
              </div>
            </aside>
          </div>
        </main>
      </div>
      <div class="proto-bar" role="toolbar" aria-label="Prototype controls" id="protoBar">
        <span class="proto-label">Prototype</span>
        <button class="proto-btn" type="button" data-nav="prev" title="Previous variant (←)">←</button>
        <select class="proto-select" id="variantSelect" aria-label="Prototype variant">${options}</select>
        <button class="proto-btn" type="button" data-nav="next" title="Next variant (→)">→</button>
        ${proposalTypeControl}
        <span class="proto-sep"></span>
        ${scenarioBtns}
        <span class="proto-sep"></span>
        <button class="proto-btn" type="button" id="themeBtn" aria-pressed="false">Dark</button>
        <a class="proto-link" href="variants.html">Gallery</a>
      </div>
      <div id="srStatus" class="sr-only" role="status" aria-live="polite"></div>`;

    document.body.dataset.variant = cfg.id;
    document.body.dataset.chat = 'base';
    document.body.classList.toggle('clean', params.get('clean') === '1');
    document.documentElement.dataset.theme = state.theme;
  }

  function announce(message) {
    const status = $('#srStatus');
    if (!status) return;
    status.textContent = '';
    setTimeout(() => { status.textContent = message; }, 20);
  }

  function syncUrl() {
    try {
      const p = new URLSearchParams(location.search);
      if (state.scenario === 'chat') p.delete('scenario'); else p.set('scenario', state.scenario);
      if (state.theme === 'default') p.delete('theme'); else p.set('theme', state.theme);
      const qs = p.toString();
      history.replaceState(null, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
    } catch (_) { /* file:// may block history; ignore */ }
  }

  /* ============ Draft open / mode / resize ============ */
  const DEFAULT_DRAFT_WIDTH = cfg.draftWidthDefault || (cfg.draft === 'd4' ? 700 : 520);
  function clampDraftWidth(w) {
    const min = 380;
    const max = Math.max(min, Math.min(820, window.innerWidth - 340));
    return Math.min(Math.max(w, min), max);
  }
  function applyDraftWidth() {
    const body = $('#creatorBody');
    if (!body) return;
    const w = state.draftWidth == null ? DEFAULT_DRAFT_WIDTH : clampDraftWidth(state.draftWidth);
    body.style.setProperty('--draft-width', `${w}px`);
    const handle = $('[data-draft-resizer]');
    if (handle) {
      handle.setAttribute('aria-valuemin', '380');
      handle.setAttribute('aria-valuemax', String(Math.round(Math.max(380, Math.min(820, window.innerWidth - 340)))));
      handle.setAttribute('aria-valuenow', String(Math.round(w)));
    }
  }
  function setDraftWidth(px) {
    state.draftWidth = clampDraftWidth(px);
    applyDraftWidth();
  }
  function setDraftOpen(open) {
    const pane = $('#draftPane');
    const body = $('#creatorBody');
    const toggle = $('#draftToggle');
    if (!pane || !body || !toggle) return;
    state.draftOpen = open;
    pane.classList.toggle('hidden', !open);
    body.classList.toggle('draft-open', open);
    toggle.classList.toggle('btn-active', open);
    toggle.setAttribute('aria-pressed', String(open));
  }

  function setDraftMode(mode) {
    state.draftMode = mode;
    const pane = $('#draftPane');
    if (!pane) return;
    pane.dataset.mode = mode;
    const view = $('[data-slot="draft-view"]', pane);
    const edit = $('[data-slot="draft-edit"]', pane);
    if (view) view.classList.toggle('hidden', mode !== 'view');
    if (edit) edit.classList.toggle('hidden', mode !== 'edit');
    pane.querySelectorAll('[data-action="draft-view"]').forEach(b => b.setAttribute('aria-pressed', String(mode === 'view')));
    pane.querySelectorAll('[data-action="draft-edit"]').forEach(b => b.setAttribute('aria-pressed', String(mode === 'edit')));
    const toggle = pane.querySelector('[data-action="toggle-edit"]');
    if (toggle) {
      const label = toggle.querySelector('[data-edit-label]');
      if (label) label.textContent = mode === 'edit' ? 'Done' : (cfg.editLabel || 'Edit draft');
      toggle.classList.toggle('btn-soft', mode === 'edit');
      toggle.classList.toggle('btn-outline', mode !== 'edit');
    }
  }

  /* ============ Proposal state ============ */
  function resolvedNoteHtml(st) {
    if (st === 'accepted') return `<div class="resolved-note"><span class="pill pill-success">✓ Accepted</span><span>Decision recorded · read-only in history</span></div>`;
    return `<div class="resolved-note"><span class="pill pill-soft">Declined</span><span>Decision recorded · draft unchanged</span></div>`;
  }

  function applyDraftState(st) {
    $$('[data-draft-proposal-item]').forEach(el => {
      el.classList.toggle('hidden', st === 'declined');
      el.classList.toggle('accepted', st === 'accepted');
      el.classList.toggle('proposed', st === 'pending');
    });
    $$('[data-draft-proposal-detail]').forEach(el => el.classList.toggle('hidden', st === 'declined'));
    $$('[data-draft-declined-note]').forEach(el => el.classList.toggle('hidden', st !== 'declined'));
    $$('[data-draft-pending]').forEach(el => {
      if (el.dataset.originalHtml == null) el.dataset.originalHtml = el.innerHTML;
      el.classList.toggle('accepted', st === 'accepted');
      el.classList.toggle('declined', st === 'declined');
      if (st === 'pending') {
        el.innerHTML = el.dataset.originalHtml;
      } else if (st === 'accepted') {
        el.textContent = el.dataset.acceptedText || 'Added to draft';
      } else {
        el.textContent = el.dataset.declinedText || 'Proposal declined — draft unchanged';
      }
    });
    $$('[data-draft-item-pill]').forEach(el => {
      if (el.dataset.initialText == null) el.dataset.initialText = el.textContent.trim();
      if (st === 'pending') el.textContent = el.dataset.initialText;
      else if (st === 'accepted') el.textContent = el.dataset.acceptedText || 'Added';
      else el.textContent = el.dataset.declinedText || 'Declined';
    });
  }

  function setProposalState(next, withAnnouncement = false) {
    state.proposalState = next;
    if (regenTimer) { clearTimeout(regenTimer); regenTimer = null; }
    $$('[data-proposal-card]').forEach(card => {
      card.dataset.state = next;
      delete card.dataset.busy;
      card.classList.toggle('resolved', next !== 'pending');
      card.classList.toggle('pending', next === 'pending');
      card.classList.toggle('accepted', next === 'accepted');
      card.classList.toggle('declined', next === 'declined');
      card.classList.remove('is-editing', 'editing-in-place');
      card.querySelectorAll('[data-editable].is-editing').forEach(c => c.classList.remove('is-editing'));
      delete card.dataset.editing;
      const footer = card.querySelector('[data-proposal-actions]');
      if (footer) {
        if (footer.dataset.originalHtml == null) footer.dataset.originalHtml = footer.innerHTML;
        if (next === 'pending') footer.innerHTML = footer.dataset.originalHtml;
        else footer.innerHTML = resolvedNoteHtml(next);
      }
    });
    $$('[data-proposal-status-pill]').forEach(pill => {
      if (pill.dataset.initialText == null) {
        pill.dataset.initialText = pill.textContent.trim();
        pill.dataset.initialClass = pill.className;
      }
      if (next === 'pending') {
        pill.textContent = pill.dataset.initialText;
        pill.className = pill.dataset.initialClass;
      } else if (next === 'accepted') {
        pill.textContent = 'Accepted';
        pill.className = 'pill pill-success';
      } else {
        pill.textContent = 'Declined';
        pill.className = 'pill pill-soft';
      }
    });
    applyDraftState(next);
    const badge = $('#draftBadge');
    if (badge) {
      badge.textContent = next === 'pending' ? '1' : '0';
      badge.classList.toggle('hidden', next !== 'pending');
    }
    if (withAnnouncement) {
      if (next === 'accepted') announce('Proposal accepted and added to the subject draft.');
      else if (next === 'declined') announce('Proposal declined. Draft unchanged.');
    }
  }

  /* ============ In-place editing (proposal receipt + D1 cards/subtopics) ============ */
  function syncInPlaceInputs(container) {
    const scope = container.closest('[data-edit-scope]') || container;
    container.querySelectorAll('[data-edit-input]').forEach(input => {
      const key = input.dataset.editInput;
      const disp = container.querySelector(`[data-field="${key}"]`) || scope.querySelector(`[data-field="${key}"]`);
      if (!disp) return;
      const text = disp.textContent.trim();
      if (input.tagName === 'SELECT') {
        const lower = text.toLowerCase();
        const opt = Array.from(input.options).find(o => o.value.toLowerCase() === lower || lower.includes(o.value.toLowerCase()));
        if (opt) input.value = opt.value;
      } else if (input.type === 'date') {
        input.value = /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : '';
      } else {
        input.value = text;
      }
    });
  }

  function formatDisplayValue(el, value) {
    if (!value && el.dataset.emptyLabel) return el.dataset.emptyLabel;
    if (el.dataset.format === 'cap') return value ? value.charAt(0).toUpperCase() + value.slice(1) : value;
    return value;
  }

  function saveInPlaceValues(container) {
    const scope = container.closest('[data-edit-scope]') || container;
    container.querySelectorAll('[data-edit-input]').forEach(input => {
      const key = input.dataset.editInput;
      const value = input.value.trim();
      scope.querySelectorAll(`[data-field="${key}"]`).forEach(el => {
        el.textContent = formatDisplayValue(el, value);
        if (el.tagName === 'A') el.setAttribute('href', value || '#');
      });
    });
    // Editing the proposed subtopic title in D1 should also update the pending strip / receipt title.
    const sub2 = container.querySelector('[data-edit-input="sub2-title"]');
    if (sub2) $$('[data-draft-proposal-title]').forEach(el => { el.textContent = sub2.value.trim(); });
    // Editing a P2 proposal card that mirrors the draft pending title updates the draft preview title too.
    const syncCard = container.closest('[data-sync-draft-title]');
    if (syncCard) {
      const titleInput = syncCard.querySelector('[data-edit-input="title"]');
      if (titleInput) {
        const v = titleInput.value.trim();
        if (v) $$('[data-draft-proposal-title]').forEach(el => { el.textContent = v; });
      }
    }
  }

  function syncProposalEditState(proposal) {
    if (!proposal) return;
    proposal.classList.toggle('editing-in-place', !!proposal.querySelector('[data-editable].is-editing'));
  }

  function closeInPlaceEdits(except = null) {
    $$('[data-editable].is-editing').forEach(c => {
      if (c !== except) c.classList.remove('is-editing');
    });
    $$('[data-proposal-card]').forEach(syncProposalEditState);
  }

  function openInPlaceEdit(container) {
    if (!container) return;
    if (container.classList.contains('is-editing')) return;
    const proposal = container.closest('[data-proposal-card]');
    if (proposal && (proposal.dataset.state !== 'pending' || proposal.dataset.busy === 'true')) return;
    closeInPlaceEdits(container);
    if (container.matches('[data-subtopic-group]')) {
      const panel = container.querySelector('[data-subtopic-panel]');
      const tg = container.querySelector('[data-action="toggle-subtopic"]');
      if (panel) panel.classList.remove('hidden');
      if (tg) tg.setAttribute('aria-expanded', 'true');
    }
    if (container.matches('.d-source-card')) {
      const details = container.querySelector('[data-sources-details]');
      const tg = container.querySelector('[data-action="toggle-sources"]');
      if (details) details.classList.remove('hidden');
      if (tg) tg.setAttribute('aria-expanded', 'true');
    }
    syncInPlaceInputs(container);
    container.classList.add('is-editing');
    syncProposalEditState(proposal);
    const first = container.querySelector('[data-edit-only] input:not([disabled]), [data-edit-only] textarea, [data-edit-only] select');
    if (first) first.focus({ preventScroll: true });
    announce('Editing section in place.');
  }

  function cancelInPlaceEdit(container) {
    if (!container) return;
    const proposal = container.closest('[data-proposal-card]');
    container.classList.remove('is-editing');
    syncProposalEditState(proposal);
  }

  function saveInPlaceEdit(container) {
    if (!container) return;
    const proposal = container.closest('[data-proposal-card]');
    saveInPlaceValues(container);
    container.classList.remove('is-editing');
    syncProposalEditState(proposal);
    announce(proposal ? 'Proposal values updated. Still pending approval.' : 'Draft section updated.');
  }

  function regenerateProposal() {
    const cards = $$('[data-proposal-card]').filter(c => c.dataset.state === 'pending');
    if (!cards.length) return;
    if (regenTimer) clearTimeout(regenTimer);
    cards.forEach(card => { card.dataset.busy = 'true'; });
    const pills = $$('[data-proposal-status-pill]');
    pills.forEach(pill => {
      if (pill.dataset.initialText == null) { pill.dataset.initialText = pill.textContent.trim(); pill.dataset.initialClass = pill.className; }
      pill.textContent = 'Regenerating…';
      pill.className = 'pill pill-soft';
    });
    $$('[data-proposal-actions]').forEach(f => { f.style.opacity = '.5'; f.style.pointerEvents = 'none'; });
    announce('Builder is regenerating the proposal.');
    const token = state.scenario;
    regenTimer = setTimeout(() => {
      regenTimer = null;
      if (state.scenario !== token || state.proposalState !== 'pending') return;
      cards.forEach(card => { delete card.dataset.busy; });
      pills.forEach(pill => {
        pill.textContent = 'Awaiting approval · revised';
        pill.className = pill.dataset.initialClass || 'pill pill-pending';
      });
      $$('[data-proposal-actions]').forEach(f => { f.style.opacity = ''; f.style.pointerEvents = ''; });
      announce('Proposal regenerated. Review the revised suggestion.');
    }, 900);
  }

  /* ============ Blocked / scenario ============ */
  function setBlocked(blocked) {
    const chip = $('#groundChip');
    const alert = $('#groundingAlert');
    const create = $('#createBtn');
    const reason = $('#createReason');
    if (!chip || !alert || !create || !reason) return;
    if (blocked) {
      chip.className = 'status-chip blocked';
      chip.innerHTML = `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/></svg>Needs sourced research`;
      alert.classList.remove('hidden');
      create.disabled = true;
      create.setAttribute('aria-disabled', 'true');
      create.title = 'Create Subject requires a working keyed search and successfully read source material.';
      reason.textContent = 'Keyed search grounding required';
      reason.className = 'create-reason warn';
    } else {
      chip.className = 'status-chip grounded';
      chip.innerHTML = `<span class="dot"></span>Grounded`;
      alert.classList.add('hidden');
      create.disabled = false;
      create.removeAttribute('aria-disabled');
      create.removeAttribute('title');
      reason.className = 'create-reason hidden';
    }
  }

  function syncComposer() {
    const input = $('#composerInput');
    const send = $('#sendBtn');
    if (!input || !send) return;
    send.disabled = !input.value.trim();
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 160) + 'px';
  }

  function setScenario(name) {
    if (regenTimer) { clearTimeout(regenTimer); regenTimer = null; }
    state.scenario = name;
    $$('[data-scenario]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.scenario === name)));
    const isStart = name === 'start';
    const startState = $('#startState');
    const conversation = $('#conversationState');
    const draftMeta = $('#draftMeta');
    const groundChip = $('#groundChip');
    const draftToggle = $('#draftToggle');
    const createBtn = $('#createBtn');
    const createReason = $('#createReason');
    const input = $('#composerInput');
    const send = $('#sendBtn');
    const hint = $('#composerHint');
    const note = $('#composerNote');
    const chatScroll = $('#chatScroll');
    if (startState) startState.classList.toggle('hidden', !isStart);
    if (conversation) conversation.classList.toggle('hidden', isStart);
    if (draftMeta) draftMeta.classList.toggle('hidden', isStart);
    if (groundChip) groundChip.classList.toggle('hidden', isStart);
    if (draftToggle) draftToggle.classList.toggle('hidden', isStart);
    if (createBtn) createBtn.classList.toggle('hidden', isStart);
    if (createReason) createReason.classList.add('hidden');

    // restore busy styles from regeneration
    $$('[data-proposal-actions]').forEach(f => { f.style.opacity = ''; f.style.pointerEvents = ''; });

    if (isStart) {
      setProposalState('pending', false);
      closeInPlaceEdits();
      setDraftOpen(false);
      setDraftMode('view');
      if (groundChip) groundChip.className = 'status-chip grounded hidden';
      if (input) {
        input.value = BASE_PROMPT;
        input.placeholder = 'Describe the Subject you want to learn…';
        input.setAttribute('aria-label', 'Curriculum prompt');
        input.style.height = 'auto';
      }
      if (send) send.setAttribute('aria-label', 'Draft Subject Curriculum');
      if (hint) hint.textContent = 'Enter to send · Shift+Enter for a new line';
      if (note) note.textContent = 'Nothing becomes a live Subject until you approve Create Subject.';
      syncComposer();
      syncUrl();
      return;
    }

    if (input) {
      input.value = '';
      input.placeholder = 'Message Subject Builder…';
      input.setAttribute('aria-label', 'Message Subject Builder');
    }
    if (send) send.setAttribute('aria-label', 'Send message');
    if (hint) hint.textContent = 'Enter to send · Shift+Enter for a new line';
    if (note) note.textContent = 'One proposal is active at a time. Nothing becomes a live Subject until Create Subject.';
    syncComposer();

    if (name === 'accepted') setProposalState('accepted', false);
    else setProposalState('pending', false);

    setBlocked(name === 'blocked');

    const shouldOpen = name === 'draft' || name === 'edit' || name === 'accepted';
    setDraftOpen(shouldOpen);
    if (cfg.inPlaceDraft) {
      closeInPlaceEdits();
      const pane = $('#draftPane');
      if (pane) {
        pane.dataset.mode = 'view';
        const view = $('[data-slot="draft-view"]', pane);
        const edit = $('[data-slot="draft-edit"]', pane);
        if (view) view.classList.remove('hidden');
        if (edit) edit.classList.add('hidden');
      }
      if (name === 'edit') {
        const first = $('#draftPane .draft-view [data-editable]');
        if (first) openInPlaceEdit(first);
      }
    } else {
      setDraftMode(name === 'edit' ? 'edit' : 'view');
    }
    if (chatScroll) chatScroll.scrollTop = 0;
    syncUrl();
  }

  /* ============ Theme ============ */
  function applyTheme(theme) {
    state.theme = theme;
    document.documentElement.dataset.theme = theme;
    const btn = $('#themeBtn');
    if (btn) {
      btn.setAttribute('aria-pressed', String(theme === 'dark'));
      btn.textContent = theme === 'dark' ? 'Light' : 'Dark';
    }
    syncUrl();
  }

  /* ============ Navigation ============ */
  function navToVariant(file) {
    const p = new URLSearchParams();
    if (state.scenario !== 'chat') p.set('scenario', state.scenario);
    if (state.theme === 'dark') p.set('theme', 'dark');
    if (params.get('clean') === '1') p.set('clean', '1');
    if (file === 'p2.html' && state.proposalType === 'topic') p.set('proposal', 'topic');
    const qs = p.toString();
    location.href = file + (qs ? '?' + qs : '');
  }

  function cycleVariant(dir) {
    const idx = VARIANTS.findIndex(v => v[0] === cfg.id);
    const next = VARIANTS[(idx + (dir > 0 ? 1 : -1) + VARIANTS.length) % VARIANTS.length];
    if (next) navToVariant(next[2]);
  }

  function wireEvents() {
    document.addEventListener('click', (e) => {
      const actionEl = e.target.closest('[data-action]');
      if (actionEl) {
        const action = actionEl.dataset.action;
        const card = actionEl.closest('[data-proposal-card]');
        const editContainer = actionEl.closest('[data-editable]');
        switch (action) {
          case 'close-draft': setDraftOpen(false); break;
          case 'draft-toggle': setDraftOpen(!state.draftOpen); break;
          case 'draft-view': setDraftMode('view'); break;
          case 'draft-edit': if ($('#draftPane')) { setDraftOpen(true); setDraftMode('edit'); } break;
          case 'toggle-edit': setDraftOpen(true); setDraftMode(state.draftMode === 'edit' ? 'view' : 'edit'); break;
          case 'draft-open': setDraftOpen(true); setDraftMode('view'); break;
          case 'accept':
            if (card && card.dataset.state === 'pending' && card.dataset.busy !== 'true') setProposalState('accepted', true);
            break;
          case 'decline':
            if (card && card.dataset.state === 'pending' && card.dataset.busy !== 'true') setProposalState('declined', true);
            break;
          case 'regenerate':
            if (card && card.dataset.state === 'pending' && card.dataset.busy !== 'true') regenerateProposal();
            break;
          case 'inplace-edit': openInPlaceEdit(editContainer); break;
          case 'inplace-cancel': cancelInPlaceEdit(editContainer); announce('Edit cancelled.'); break;
          case 'inplace-save': saveInPlaceEdit(editContainer); break;
          case 'toggle-topic': {
            const scope = actionEl.closest('.d-topics');
            if (scope) {
              const list = scope.querySelector('.topic-subtopics');
              if (list) {
                const hidden = list.classList.toggle('hidden');
                actionEl.setAttribute('aria-expanded', String(!hidden));
              }
            }
            break;
          }
          case 'toggle-subtopic': {
            const group = actionEl.closest('[data-subtopic-group]');
            if (group) {
              const panel = group.querySelector('[data-subtopic-panel]');
              if (panel) {
                if (group.classList.contains('is-editing')) { group.classList.remove('is-editing'); }
                const hidden = panel.classList.toggle('hidden');
                actionEl.setAttribute('aria-expanded', String(!hidden));
              }
            }
            break;
          }
          case 'toggle-sources': {
            const cardEl = actionEl.closest('.d-source-card');
            if (cardEl) {
              const details = cardEl.querySelector('[data-sources-details]');
              if (details) {
                if (cardEl.classList.contains('is-editing')) cardEl.classList.remove('is-editing');
                const hidden = details.classList.toggle('hidden');
                actionEl.setAttribute('aria-expanded', String(!hidden));
              }
            }
            break;
          }
          default: break;
        }
        return;
      }
      const draftToggle = e.target.closest('#draftToggle');
      if (draftToggle) { setDraftOpen(!state.draftOpen); return; }
      const scenarioBtn = e.target.closest('[data-scenario]');
      if (scenarioBtn) { setScenario(scenarioBtn.dataset.scenario); return; }
      const navBtn = e.target.closest('[data-nav]');
      if (navBtn) { cycleVariant(navBtn.dataset.nav === 'next' ? 1 : -1); return; }
      const suggestion = e.target.closest('.suggestion');
      if (suggestion) {
        const input = $('#composerInput');
        if (input) { input.value = suggestion.dataset.fill || ''; syncComposer(); input.focus(); }
        return;
      }
      const themeBtn = e.target.closest('#themeBtn');
      if (themeBtn) { applyTheme(state.theme === 'dark' ? 'default' : 'dark'); return; }
    });

    document.addEventListener('change', (e) => {
      if (e.target.id === 'variantSelect') navToVariant(e.target.value);
      if (e.target.id === 'proposalTypeSelect') {
        const p = new URLSearchParams();
        if (state.scenario !== 'chat') p.set('scenario', state.scenario);
        if (state.theme === 'dark') p.set('theme', 'dark');
        if (params.get('clean') === '1') p.set('clean', '1');
        if (e.target.value === 'topic') p.set('proposal', 'topic');
        const qs = p.toString();
        location.href = 'p2.html' + (qs ? '?' + qs : '');
      }
    });

    document.addEventListener('input', (e) => {
      if (e.target.id === 'composerInput') syncComposer();
      const mirror = e.target.closest('[data-mirror-field="title"]');
      if (mirror) $$('[data-draft-title]').forEach(n => { n.textContent = mirror.value; });
    });

    document.addEventListener('keydown', (e) => {
      const input = $('#composerInput');
      if (e.target === input) {
        if (e.key === 'Enter' && !e.shiftKey) {
          if (e.isComposing) return;
          e.preventDefault();
          submitComposer();
        }
        return;
      }
      const resizer = e.target.closest('[data-draft-resizer]');
      if (resizer && (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'Home')) {
        e.preventDefault();
        if (e.key === 'Home') { state.draftWidth = null; applyDraftWidth(); return; }
        const current = state.draftWidth == null ? DEFAULT_DRAFT_WIDTH : state.draftWidth;
        setDraftWidth(current + (e.key === 'ArrowLeft' ? 24 : -24));
        return;
      }
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        if (e.target.closest('input, textarea, select, [contenteditable="true"]')) return;
        e.preventDefault();
        cycleVariant(e.key === 'ArrowRight' ? 1 : -1);
      }
    });

    // Draft pane resize: drag the left edge, double-click to reset, arrow keys when focused.
    let dragState = null;
    document.addEventListener('pointerdown', (e) => {
      const handle = e.target.closest('[data-draft-resizer]');
      if (!handle || window.innerWidth <= 1024 || !state.draftOpen) return;
      e.preventDefault();
      const current = state.draftWidth == null ? DEFAULT_DRAFT_WIDTH : state.draftWidth;
      dragState = { pointerId: e.pointerId, handle, startX: e.clientX, startWidth: current };
      try { handle.setPointerCapture(e.pointerId); } catch (_) {}
      document.body.classList.add('resizing-draft');
    });
    document.addEventListener('pointermove', (e) => {
      if (!dragState || e.pointerId !== dragState.pointerId) return;
      setDraftWidth(dragState.startWidth + (dragState.startX - e.clientX));
    });
    const endDrag = (e) => {
      if (!dragState) return;
      if (e && e.pointerId !== undefined && e.pointerId !== dragState.pointerId) return;
      dragState = null;
      document.body.classList.remove('resizing-draft');
    };
    document.addEventListener('pointerup', endDrag);
    document.addEventListener('pointercancel', endDrag);
    document.addEventListener('dblclick', (e) => {
      if (e.target.closest('[data-draft-resizer]')) { state.draftWidth = null; applyDraftWidth(); }
    });
    window.addEventListener('resize', () => {
      if (state.draftWidth != null) applyDraftWidth();
    });

    const form = $('#composerForm');
    if (form) form.addEventListener('submit', (e) => {
      e.preventDefault();
      submitComposer();
    });
  }

  function submitComposer() {
    const input = $('#composerInput');
    if (!input || !input.value.trim()) return;
    const text = input.value.trim();
    if (state.scenario === 'start') {
      $$('[data-user-prompt]').forEach(n => { n.textContent = text; });
      setScenario('chat');
    } else if (state.scenario !== 'blocked') {
      appendChatTurn(text);
      input.value = '';
      syncComposer();
      input.focus();
    } else {
      announce('Builder is paused until source grounding is fixed. Use Retry research or Open Search Settings.');
    }
  }

  function appendChatTurn(text) {
    const conversation = $('#conversationState');
    if (!conversation || conversation.classList.contains('hidden')) return;
    const userTurn = document.createElement('div');
    userTurn.className = 'turn-user proto-late-msg';
    userTurn.innerHTML = `<div class="ub">${esc(text)}</div>`;
    conversation.appendChild(userTurn);
    const reply = document.createElement('div');
    reply.className = 'turn-agent proto-late-reply';
    reply.innerHTML = `<span class="spark" style="width:24px;height:24px;border-radius:7px;">${SPARK}</span><div class="agent-col"><div class="aname">Subject Builder</div><p class="aprose" style="font-size:12.5px;">Prototype reply — continue by reviewing the pending proposal with Accept, Edit, Regenerate, or Decline.</p></div>`;
    conversation.appendChild(reply);
    const chatScroll = $('#chatScroll');
    if (chatScroll) chatScroll.scrollTop = chatScroll.scrollHeight;
    announce('Message sent in prototype.');
  }

  /* ============ Boot ============ */
  renderShell();
  wireEvents();
  applyTheme(state.theme);
  applyDraftWidth();
  setProposalState('pending', false);
  setScenario(state.scenario);
})();
