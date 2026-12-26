# Harness Grounding: Evidence, Citations, and Repair in Deep-Research Systems

**Date:** 2026-12-26  
**Scope:** Primary source inspection of open-source deep-research and citation-validation implementations, plus primary standards for DOI, Crossref, and OpenAlex metadata. Mapped to the Core Study Workbench research case: Resource Agent web research and auto-commit, Subject Builder source grounding, Research Graph approval, and live verification.  
**Method:** Pinned repositories were cloned into `/tmp/opencode/research` and read directly at the commits below. Public standards pages were fetched. No live workbench database, provider credential, research API, or benchmark dataset was queried. No workbench files were modified.  
**Evidence labels:** Sections marked **Observed** report code or documentation behavior at the pinned revision. Sections marked **Proposed** are recommendations for this workbench, not claims that the code already implements them.

## 1. Observed systems at inspected commits

| System | Commit inspected |
|---|---|
| OpenScholar | `0e9b8fb` |
| FIRE | `cd7cb4a` |
| VeriScore | `8714bca` |
| ALCE | `246c476` |
| PaperQA | `c692d0d` |
| STORM | `fb951af` |
| LangChain Open Deep Research | `1b7d2e8` |
| GPT Researcher | `5a97acc` |
| Lychee | `c9b8dba` |
| CiteEval | `88f567d` |
| Monarch `deep-research-client` | `2ef12e2` |
| `reliable-deep-research` | `4264a1e` |
| ScholarQABench | `95e6fc5` |
| `citecheck` | `41fffb4` |

A useful analytical distinction is the **grounding ladder** below. It is a proposed classification for this report, not a standard shared by the inspected code:

| Level | Question answered | Example pass condition |
|---|---|---|
| G0 Syntax | Is there a citation marker? | A `[n]` or link exists in range |
| G1 Reference integrity | Does the cited ID belong to the evidence set? | Citation key appears in admitted sources |
| G2 Resolution/liveness | Does URL/DOI resolve at all? | HTTP 2xx or resolver record exists |
| G3 Captured evidence | Was material actually fetched/read? | Successful fetch with stored excerpt/full text |
| G4 Claim support | Does the evidence entail the specific claim? | Claim-level attribution check passes |
| G5 Adequacy | Is the source authoritative, current, non-retracted, and not contradicted? | Metadata and counterevidence checks pass |

The central negative-case finding is that most implementations stop at G0–G3 and still call the result “verified.” A valid ID or live URL is not claim support.

## 2. Observed: claim-level citation validation

| System / file | Observed behavior | Boundary or negative case |
|---|---|---|
| **ALCE** — [`eval.py`](https://github.com/princeton-nlp/ALCE/blob/246c476/eval.py), [`post_hoc_cite.py`](https://github.com/princeton-nlp/ALCE/blob/246c476/post_hoc_cite.py) | Citation recall and precision use joint multi-citation entailment (`TFAutoAIS`); out-of-range citation markers are detected; over-citation is checked. | Post-hoc citation generation retrieves passages but does not apply the same entailment guard to every rewritten sentence. |
| **ScholarQABench** — [`citation_correctness_eval.py`](https://github.com/AkariAsai/ScholarQABench/blob/95e6fc5/scripts/citation_correctness_eval.py) | AutoAIS adjudicates attribution as `Attributable`, `Contradictory`, or `Extrapolatory`; checks out-of-range references; inherits citations from the previous sentence when a sentence has none; ignores very short citation sentences. | The assertion-level validator is stronger than string matching, but inheritance and short-sentence exemptions can let unsupported text pass untouched. |
| **CiteEval** — [`template_configs/citeeval-auto-12272024`](https://github.com/amazon-science/CiteEval/tree/88f567d/src/template_configs/citeeval-auto-12272024) | Separates attribution categories (`Query`, `Retrieval`, `Response`, `Model`) and scores citation quality on a 1–5 rubric; requires reasons for additions/deletions and treats claims attributed to the model as unsupported by retrieval. | Evaluation rubric, not an online write gate; it explicitly models citation quality beyond binary NLI. |
| **VeriScore** — [`search_API.py`](https://github.com/Yixiao-Song/VeriScore/blob/8714bca/veriscore/search_API.py), [`claim_verifier.py`](https://github.com/Yixiao-Song/VeriScore/blob/8714bca/veriscore/claim_verifier.py) | Extracts claims, searches per claim, then asks an LLM to label evidence snippets as supporting or unsupported. | Only title/snippet/link search results are stored; no page fetch. A supporting snippet label is not G3 captured evidence. |
| **OpenScholar** — [`open_scholar.py`](https://github.com/AkariAsai/OpenScholar/blob/0e9b8fb/src/open_scholar.py), [`instructions.py`](https://github.com/AkariAsai/OpenScholar/blob/0e9b8fb/src/instructions.py) | Self-feedback and post-hoc attribution loops; edited answers replace the original only if length stays above a ratio threshold; cited sentences are generally preserved. | The post-hoc attribution prompt says “but do your best to insert citation,” weakening the no-support/no-citation rule. The feedback-loop call site comments that it currently supports only non-retrieval feedback, so retrieval repair is limited. |
| **`citecheck`** — [`citecheck.py`](https://github.com/eugenelim9/citecheck/blob/41fffb4/src/citecheck/citecheck.py) | Fetches pages under robots and size constraints, optionally extracts PDFs, checks whether a supplied quote appears with a similarity threshold plus number/negation guards, and distinguishes unreachable, unverifiable, and unsupported. | Explicitly a quotation-excerpt presence checker, not fact checking. A close quote match does not prove that the source supports the surrounding claim, and a failed fetch does not prove fabrication. |

**Observed pattern:** Strong implementations check claim-to-passage attribution, citation range, over-citation, and contradiction. Weak implementations reduce verification to marker cleanup, snippet matching, or URL provenance. None of the inspected systems should be described as establishing truth solely from a citation check.

## 3. Observed: deep-research loops and bounded repair

### FIRE

[`verify_atomic_claim.py`](https://github.com/mbzuai-nlp/fire/blob/cd7cb4a/eval/fire/verify_atomic_claim.py) and [`config.py`](https://github.com/mbzuai-nlp/fire/blob/cd7cb4a/eval/fire/config.py) implement iterative search per atomized claim:

- Search, then either answer or generate another query.
- Diversity prompts encourage new queries and results when prior queries/results are similar.
- Defaults include `max_steps=5`, `max_retries=10`, `max_tolerance=2`, and confidence-based stopping.
- A final answer is forced after the loop budget is spent.

This is the clearest observed example of bounded iterative re-search with convergence and repetition stopping. It does not inherently ensure page-level reading or G5 adequacy.

### LangChain Open Deep Research

[`open_deep_research`](https://github.com/langchain-ai/open_deep_research/tree/1b7d2e8) derives source IDs from URLs, deduplicates sources, and instructs the model to produce inline citations and a Sources section. Post-write code does not impose a mandatory entailment validator or a mandatory repair loop; citation compliance remains largely prompt-driven.

### STORM

[`storm`](https://github.com/stanford-oval/storm/tree/fb951af) maps citation indices to URLs, caches snippets, and removes out-of-range citation markers during cleanup. This is marker and reference hygiene, not semantic support validation.

### `reliable-deep-research`

[`evidence.py`](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/evidence.py), [`report_audit.py`](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/report_audit.py), [`report_review.py`](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/report_review.py), and [`coverage_reporting.py`](https://github.com/hilzlzl/reliable-deep-research/blob/4264a1e/src/open_deep_research/coverage_reporting.py) implement the strongest observed approval-repair pattern:

- Typed evidence and claims; sentence audits check claims against adjacent cited evidence IDs.
- Constrained repair actions: `KEEP`, `MODIFY`, `DELETE`, or `SEARCH`.
- Replacement text is validated to contain only admitted evidence IDs.
- Repairs are independently re-audited; failed replacements are removed.
- Report review bounds rounds, detects oscillation, and rolls back regressions.
- Source audits compare report URLs with persisted evidence URLs.
- Question coverage is checked, and citation-only repairs are rechecked.
- The code comments explicitly state that a valid citation ID alone is not support.

The important lesson is not a specific prompt but the control structure: **repairs are constrained edits over known evidence, then re-verified, with rollback and preserved failure.**

## 4. Observed: URL identity, canonical IDs, liveness, and retractions

### GPT Researcher citation verifier

[`citation_verifier.py`](https://github.com/assafelovic/gpt-researcher/blob/5a97acc/gpt_researcher/actions/citation_verifier.py) is a deterministic, offline URL-provenance check:

- Normalizes scheme/host case, default ports, trailing slash/dot, fragments, tracking parameters, and sorted query parameters.
- Extracts Markdown links while excluding code, images, and generated reference entries.
- Verifies cited URLs against `visited_urls` and `research_sources`.
- Annotates unverified citations.

**Boundary:** it checks whether a URL belongs to the known URL set. That set can includesearch results as well as visited pages. It does not verify that the page was successfully read, that the link is live now, or that the passage supports the sentence.

### Monarch `deep-research-client`

[`article_ids.py`](https://github.com/monarch-initiative/deep-research-client/blob/2ef12e2/src/deep_research_client/article_ids.py) and [`publication_ids.py`](https://github.com/monarch-initiative/deep-research-client/blob/2ef12e2/src/deep_research_client/claims/publication_ids.py) canonicalize PMID, PMCID, DOI, GEO, NCT, and URLs with confidence, preserve unresolved raw identifiers, and handle percent-encoding/decoding for DOI URLs. Resolver lookup tolerates transient failures.

[`verification.py`](https://github.com/monarch-initiative/deep-research-client/blob/2ef12e2/src/deep_research_client/claims/verification.py), [`verification_citation.py`](https://github.com/monarch-initiative/deep-research-client/blob/2ef12e2/src/deep_research_client/claims/verification_citation.py), and [`triage.py`](https://github.com/monarch-initiative/deep-research-client/blob/2ef12e2/src/deep_research_client/claims/triage.py) explicitly separate:

- `CONFABULATED_CITATION` — machine-decidable `NOT_FOUND` identifier, with confidence below 1.0.
- `WEAK_CITATION` — human-review flag for an off-topic-looking resolved work.
- `UNCHECKED_CITATION` — agent/verification-required state.
- `UNRESOLVED_CITATION` — cited claim has no resolved citation.
- `UNVERIFIABLE` — resolver missing, skipped, or unavailable. This is not `NOT_FOUND`.

The code states that resolution plus topicality is not semantic support for the claim.

### PaperQA

[`types.py`](https://github.com/Future-House/paper-qa/blob/c692d0d/src/paperqa/types.py) lowercases DOIs, strips URL prefixes, builds deterministic document IDs from canonical DOI plus content hash, and formats a modern `doi.org` URL. [`retractions.py`](https://github.com/Future-House/paper-qa/blob/c692d0d/src/paperqa/clients/retractions.py) uses Retraction Watch/Crossref data to mark retracted articles; formatted records can include a `RETRACTED ARTICLE` marker. Citation-key handling accepts only `pqac-*` keys and strips hallucinated keys.

**Boundary:** the retraction flag is not observed as a hard exclusion from every retrieval path. A valid DOI can resolve to a retracted article.

### Lychee

[`lychee`](https://github.com/lycheeverse/lychee/tree/c9b8dba) checks link liveness, validates fragments, handles redirects and retries, and suggests a Wayback snapshot by directly requesting `https://web.archive.org/web/<url>` and following the 302 `Location`, rather than depending on a flaky availability JSON endpoint. It ignores non-404 errors for link-failure classification.

**Boundary:** a 200 page can be a soft-404, login wall, or JavaScript shell. A live URL can exist while the cited claim has disappeared from the page. A dead URL does not disprove a claim that was supported when read.

### Primary standards observed

- **DOI:** a DOI is a persistent identifier, not a claim-support guarantee; `https://doi.org/<prefix>/<suffix>` resolves through the DOI proxy. Source: [DOI Foundation](https://www.doi.org/the-identifier/what-is-a-doi/).
- **Crossref Retraction Watch:** retraction metadata uses `update-to` / `updated-by` relationships and is available through the production REST API as well as the Retraction Watch CSV. Source: [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch).
- **OpenAlex:** works expose `is_retracted` and `is_pulled`; `include_pulled` controls whether pulled works appear. OpenAlex documents source/lag differences between metadata sources and snapshots. Sources: [OpenAlex work attributes](https://help.openalex.org/data/works/attributes) and [DOIs on OpenAlex works](https://help.openalex.org/data/works/dois/).

## 5. Observed negative-case matrix

| Scenario | What observed code does | Grounding implication |
|---|---|---|
| Live URL, claim not supported | URL provenance verifiers pass; quote checkers may reject only exact/shifted quotes; ALCE/ScholarQABench attribution validators can catch unsupported attribution | URL liveness is not support; G4 needs separate validation |
| DOI resolves, but work is off topic | `deep-research-client` flags `WEAK_CITATION`; semantic support remains unjudged | Resolution + topicality ≠ support |
| Resolver returns 5xx/timeout | `deep-research-client` treats missing/unavailable resolver as `UNVERIFIABLE` | Do not collapse infrastructure failure into fabrication |
| DOI is retracted/withdrawn | PaperQA can mark `RETRACTED ARTICLE`; Crossref/OpenAlex expose retraction/withdrawal flags | Check retraction separately from resolution; avoid uncritical active citation |
| Search returns relevant snippet | VeriScore verifies against snippets; GPT Researcher tracks known/visited URLs | Snippet is a lead, not a successfully read source |
| Search returns a URL but no fetch succeeds | GPT Researcher URL verification only checks known URL sets | Membership can be mistaken for evidence |
| Page returns 401/403 | Workbench acquisition treats page rejection as source-specific, not keyed-search failure; no bypass | Record failure per source and continue alternatives |
| Fragment/anchor missing | Lychee validates fragments; archive snapshot can be suggested | Live page ≠ stable locator; archived replacement is a new evidence reference |
| Citation marker out of range or over-cited | ALCE, ScholarQABench, STORM detect/clean markers | G0/G1 hygiene is useful but not support |
| Post-hoc citation rewrite invents/changes source | OpenScholar prompt softens citation insertion; reliable-deep-research rejects unknown evidence IDs and re-audits | Silent substitution is the main failure mode to forbid |
| Repair makes report worse | reliable-deep-research re-audits and rolls back regressions | Keep history; reverify every repair |
| Source later goes dead | Lychee reports link failure; stored read provenance is separate | Historical support survives; flag link for reader context |

## 6. Observed workbench baseline

The following is current workspace code or agreed-spec status, kept separate from external findings.

- **Resource Agent local lookup:** `backend/app/runtime/resource_agent.py` performs deterministic lexical lookup over local material (`_search_resources` and per-type search functions). There is no vector retrieval path. Local answers are built from bounded excerpts and citations.
- **Resource Agent web path:** `research_resource_web`, `_select_web_target`, `_plan_web_source`, `_synthesize_web_answer`, `_build_web_claim_proposals`, and `_commit_web_claim` implement scope/target checks, read provenance, bounded excerpts, claim proposals, and active-pack commit. `_commit_web_claim` re-reads the active pack inside a transaction and rejects changed `pack_id`, revision, revision ID, or `content_digest` with `PACK_REVISION_CHANGED`.
- **Current claim-support check is shallow:** `_claim_supported_by_excerpt` accepts a statement when it shares at least two lexical tokens with the excerpt (or all statement tokens if fewer). That is a relevance heuristic, not entailment. `_build_web_claim_proposals` also requires claims to cite only the successfully read source and a non-empty locator, which is good reference discipline but does not prove the claim follows from the excerpt.
- **Acquisition provenance:** `backend/app/runtime/acquisition.py` tracks keyed-search success separately from DuckDuckGo fallback/local material, records `read_sources` only after successful read, handles HTTP 401/403 as source-specific failures, and reuses `source_identity.py` to match read provenance by identity and compatible URL/local path.
- **Research Graph grounding:** `backend/app/runtime/research_graph.py::_grounding_errors` requires at least one read source, checks that cited source IDs are read, and checks each claim cites at least one read source. It does not check locator validity, semantic entailment, source freshness, retraction, or whether the cited passage supports that specific claim.
- **Subject Builder policy:** `docs/specs/subject-builder-source-grounding.md` is marked “Agreed — not implemented.” It defines Read Source versus candidate, active versus superseded citations, source-specific 401/403 handling, scope-bound keyed-search proof, real read or explicit reviewed replacement before acceptance, no silent substitution, and preservation of audit history. Current draft code already has active citation inspection (`proposal_effective_citation_ids`, `active_citation_source_ids`), read replacement filtering (`read_replacement_candidates`), and pre-acceptance unread checks (`unread_citations_for_acceptance`).
- **Live verification:** `backend/app/runtime/live_verification.py` verifies completed learn turns against active pack material and emits corrective pointers with source/locator allowlists. Its presence does not establish network link liveness or independent claim entailment.
- **Spec 10 contract:** Resource Agent must search local first, reuse URL safety and read provenance for web fallback, commit a new active pack revision only for a verified missing fact supporting the active target subtopic, and change nothing on failure, off-topic input, or validation failure.

## 7. Proposed design and mapping to the study case

Everything in this section is **Proposed** unless explicitly referring to current baseline behavior.

### 7.1 Separate identifier state from evidence state

Store raw and normalized identifiers side by side; never overwrite the raw input.

- **URL identity:** lowercase scheme/host, drop default port and tracking parameters, normalize trailing slash/dot, keep fragments as locator metadata rather than page identity, preserve meaningful query parameters, and avoid collapsing `www`/non-`www` or distinct paths without evidence. Deduplicate only after normalization and keep alias history.
- **Publication identity:** normalize DOI case and resolver prefixes, decode safe percent-encoded DOI characters, preserve original/canonical keys, and keep unresolved raw strings. `deep-research-client` demonstrates that unresolved or unresolvable IDs must remain representable.
- **Independent status axes:** `resolved | unresolved | unverifiable | retracted/withdrawn` for external identity; `failed | fetched-unread | read | read-verified` for acquisition; `unsupported | supported | contradicted | unverifiable` for claim support. Resolver outage is `unverifiable`, not `unresolved`/fabricated.
- **Retraction:** query Crossref/OpenAlex/Retraction Watch metadata for DOI-backed sources. Treat a retracted active citation as a warning that blocks auto-promotion or requires explicit review, not as deletion of historical records.

### 7.2 Require a read-evidence contract for active claims

For any source used as active grounding, persist a record containing:

- Source ID and canonical URL/identifier plus raw original.
- Successful fetch/read metadata: time, status, content digest, extractor/version, and final URL after redirects.
- The exact excerpt used, with locator (section/paragraph/character span or quote hash) and bounded length.
- Read outcome separate from search discovery; snippets are leads, not read evidence.
- Explicit failure records for 401/403/fetch-extraction failure without access bypass.

For Resource Agent specifically: only claims derived from a successful read of the selected target source may enter `_build_web_claim_proposals` and `_commit_web_claim`. A search snippet or registered-but-unread source must not satisfy claim grounding. Page-level 401/403 remains source-specific; continue candidates within the fetch budget, prioritizing active/unread citations.

### 7.3 Strengthen claim-support validation and auto-commit gating

Current lexical overlap in `_claim_supported_by_excerpt` should be treated as a first-stage filter, not the final gate.

- Split generated material into atomic claims with numbers, dates, entities, and qualifications preserved.
- Check each claim against the specific read excerpt/locator, not just the source as a whole. A useful automated verdict set is `supported | partially_supported | contradicted | not_addressed | unverifiable`.
- Reject or mark for review unsupported numbers, new entities, causal claims, and claims that reverse negation or temporal scope.
- Before auto-commit, require every active new claim to have at least one read-verified supporting source and a non-empty locator. Require existing conflicts/contradictions to be surfaced rather than silently overwritten.
- Preserve existing atomic commit behavior: validate against current pack revision/content digest, make no mutation on fetch/validation/scope failure, update only the active target subtopic, preserve prior revisions, and write an audit event with the raw source, normalized ID, read record, claims, locators, and validator version.
- Do not let a semantically unrelated excerpt pass because it shares tokens. If the only available support is ambiguous, return “could not verify” and change nothing.

### 7.4 Bounded iterative re-search, not repeated identical queries

Adopt FIRE’s bounded convergence pattern with stronger evidence rules:

- Trigger re-search when claim support is `not_addressed`, evidence is snippet-only, the page failed, or sources contradict each other.
- Generate queries from the missing claim aspect, not just the page title.
- Reject near-duplicate queries/results; stop on sufficient read evidence, repeated results, no-progress tolerance, or max rounds.
- Read at least one candidate page before treating the iteration as evidence.
- Cap total fetches, LLM calls, and response budget; never bypass authentication or paywalls.
- On exhaustion, report an explicit unverified/insufficient outcome with residual gap, not a guessed answer.

### 7.5 Constrain repair and preserve history

Apply the `reliable-deep-research` repair pattern to workbench acceptance and live verification:

- Repairs operate only on named claims/sentences and admitted evidence IDs.
- Proposed actions are explicit: keep, revise text using known evidence, remove unsupported content, or search for additional evidence.
- Replacement source IDs must be read-verified; unknown/hallucinated IDs and out-of-range markers are rejected.
- Never silently substitute an alternate URL/source. A subject-builder replacement must be shown as a specific reviewed proposal; rejecting it leaves state unchanged.
- Re-run the validator after every edit; rollback on regression, new contradiction, or failed fetch.
- Persist rejected/superseded proposals and citation changes as audit history without counting them as active citations.

### 7.6 Approval gate and Subject Builder separation

Keep three independent proofs:

1. **Keyed search scope proof:** successful configured-provider search for the exact title/description/goal-purpose/target-depth scope. It survives outages and same-scope citation repair; a scope change invalidates it. DuckDuckGo fallback and local material never satisfy it.
2. **Read-source proof:** at least one relevant, usable source with successful read provenance. Only Read Sources can back active citations; discovered, unread, failed, and offered links remain candidates.
3. **Active citation support proof:** every citation that still supports the pending/accepted draft and active accepted recommendations is backed by a read source and claim/context validation. Superseded proposal metadata is audit history, not an active gate input.

Before proposal acceptance, if a citation is unread, either perform a permitted read or propose a specific supporting read replacement for explicit user review. A dead link later must be flagged as a link-health issue, not automatically treated as proof that the historical claim was never grounded.

For Research Graph approval:

- Include structured grounding status and citation diffs in the approval payload before `interrupt`.
- On resume, verify the pack `content_digest`/revision still matches the reviewed snapshot; if changed, discard stale approval and require re-review.
- Run `_grounding_errors` plus the new read/locator/support checks at acceptance and creation time, but scope validation to active citations only.
- Attach verification pointers to corrective text; do not mutate the frozen prompt prefix or silently swap citations.

### 7.7 Live verification boundary

Live verification should report claims that are unsupported, contradicted, stale, or based on unavailable/unread material using the source/locator allowlist. It should not equate a resolvable link with support. If correction cannot be made from active evidence, the proposed next action is a bounded Resource Agent lookup followed by a normal approval-gated commit, not an autonomous rewrite.

## 8. Proposed acceptance tests

Use temporary SQLite and fake only external search/fetch/LLM boundaries, consistent with workbench conventions.

| Case | Expected outcome |
|---|---|
| Snippet mentions the claim, page fetch fails or was never performed | No Read Source or active claim; no auto-commit |
| Page reads successfully but text does not entail the claim | Claim rejected or marked unverifiable; no commit |
| Excerpt shares two words but contradicts a number or negation | Lexical prefilter cannot pass final support gate |
| HTTP 401/403 on one source, another source reads | Source-specific failure; keyed-search status unchanged; alternate can ground |
| Redirect chain changes final URL | Provenance records final URL plus canonical/raw identity; claim cites correct final source |
| Resolver timeout vs no record | Timeout is `unverifiable`; no fabricated-citation flag |
| DOI resolves to retracted article | Retraction surfaced; active auto-promotion blocked or reviewed |
| URL variant (`utm`, fragment, case) points to same page | Deduplicated with alias preserved; no double source count |
| Near-duplicate re-search queries hit max rounds | Loop stops bounded; returns explicit gap, not fabricated answer |
| Repair cites unknown source ID or replaces source silently | Edit rejected; original and rejection preserved in history |
| Stale approval after pack digest changes | Approval invalidated; no stale write |
| Superseded unread citation in historical metadata | Does not block acceptance/creation; active citation still validated |
| Scope field changed | Prior keyed-search proof invalidated; fresh keyed search required |
| Same-scope citation repair or outage after prior keyed success | Keyed proof retained; creation still requires relevant Read Source |
| All research candidates fail | Draft remains editable; no fake read, no candidate promoted to source |
| Link dies after a previously valid read | Historical support retained; link flagged as broken for reader context |

## 9. Limitations and open questions

- Inspection was static code and standards reading, not benchmark execution. Prompt-driven behavior may differ at runtime; code-level guards are the stronger evidence.
- Several systems evaluate generated reports offline rather than acting as production approval gates. Their metrics are still useful for claim-level validation design but do not supply transaction or scope semantics.
- Automated entailment is itself fallible. A conservative design should distinguish `unverifiable` from `contradicted`, require readable locators, and keep human review for ambiguous or high-impact replacements.
- Policy question for the workbench: should creation require fresh network liveness for every active citation, or only stored read provenance plus cached metadata? The inspected systems and the agreed source-grounding spec support preserving historical read proof while surfacing link-health changes separately.
- Policy question: when an active source becomes retracted or contradicted, should a Resource Agent auto-commit only additive corrections, or must any replacement/removal go through explicit approval? Constrained repair findings favor explicit reviewed replacements and preserved history.

## 10. Primary links

- Standards: [DOI Foundation](https://www.doi.org/the-identifier/what-is-a-doi/), [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch), [OpenAlex work attributes](https://help.openalex.org/data/works/attributes), [OpenAlex DOIs](https://help.openalex.org/data/works/dois/).
- Workbench context: `docs/specs/10-minimal-frozen-context-and-resource-agent.md`, `docs/specs/subject-builder-source-grounding.md`, `backend/app/runtime/resource_agent.py`, `backend/app/runtime/acquisition.py`, `backend/app/runtime/source_identity.py`, `backend/app/runtime/research_graph.py`, `backend/app/runtime/live_verification.py`, `backend/app/features/subject_authoring/{drafts,builder}.py`.
- External repositories are linked inline at the inspected commit.
