# Subject Builder Source Grounding

- **Status**: Agreed — not implemented
- **Work tracking**: [#56 — Subject Builder Source Grounding](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/56) and the GitHub sub-issues below.
- **Background**: Builds on the now-closed predecessor work `#44` (Grounded Builder and Research acquisition) and `#45` (Conversational Subject Draft and creation), refining the grounding rules in Spec 06.

## Problem Statement

The Subject Builder can propose and accept a citation for a page it hasn't read, then reject the Subject Draft at creation time. Creation already requires both keyed search and successfully read material, but it also checks citations from every accepted proposal, even when a later decision superseded them. A successful research refresh can discard evidence for an earlier read and make a previously valid citation fail. A page that returns HTTP 403 can leave the learner with an unusable link and a grounding error even when another source is available.

The draft also lacks a clear distinction between discovered, unread, or failed links and material that was actually read. These candidates can leak into the draft source set and be cited as though grounded. Existing drafts add a compatibility case: obsolete unreferenced unread links should not block completion, while unread active citations still need honest reading or explicit correction. The relationship between Subject scope and keyed-search proof is also unspecified, creating ambiguity over when a previously successful search remains valid through an outage or citation repair, and when a scope change requires fresh keyed research.

## Solution

Define source grounding around two independent creation requirements: a successful keyed search for the current Subject scope, and at least one relevant source successfully read. Preserve a still-valid same-scope keyed-search success through an outage or source/citation correction, but require fresh keyed search after an actual scope change and carry prior read evidence only when it remains relevant to the new scope.

Treat discovered, unread, and failed links as research candidates only; only relevant, usable material that was successfully read becomes a Read Source. Handle page-level access rejections as source-specific, continue alternatives under the existing bounded fetch budget, prioritize cited or unread retries, and preserve still-valid read provenance across refreshes. Validate and repair only active citations before proposal acceptance, with real read attempts or explicitly reviewed specific replacements, while leaving historical and superseded metadata intact as audit history.

## User Stories

1. As a learner creating a new Subject with AI, I want creation to require both a successful keyed search for my current Subject scope and at least one relevant source that was actually read, so that model-only or search-only drafts cannot become a Subject.
2. As a learner, I want my draft to remain editable and creation blocked when keyed search has never succeeded for the current scope, so that I can recover later without losing work.
3. As a learner, I want a prior successful keyed search for the same Subject scope to remain valid through a temporary keyed-search outage, so that I can finish creating my Subject when search is briefly unavailable.
4. As a learner, I want changing my Subject's title, description, goal purpose, or target depth to require a fresh successful keyed search, so that the evidence behind my Subject matches its actual scope.
5. As a learner, I want source or citation fixes that do not change Subject scope to keep my existing keyed-search proof, so that correcting a reference does not force unrelated research or reset my progress.
6. As a learner, I want previously read sources to carry into a changed scope only when they remain relevant, so that old material is not silently reused as grounding for a different goal.
7. As a learner, I want only relevant, usable material that was successfully read to count as a Read Source, so that links I have merely discovered are not presented as evidence.
8. As a learner, I want approved local material to satisfy the read-source requirement but never the keyed-search requirement, so that my own references can ground a Subject while search-provider success is still enforced.
9. As a learner, I want DuckDuckGo fallback results never to count as keyed search success, so that the creation gate honestly reflects my configured keyed provider.
10. As a learner, I want unread, discovered, or failed links to remain research candidates only and never be added, published, or cited as draft sources, so that candidates cannot masquerade as grounded material.
11. As a learner, when one source page rejects access with HTTP 403 or 401, I want that treated as source-specific rather than as a search-provider authentication failure, so that my search status stays accurate and other sources can still be used.
12. As a learner, I want source retries prioritized for currently cited or unread sources within the existing bounded fetch budget, so that the citations that matter most are resolved before unrelated candidates.
13. As a learner, I want still-valid read provenance preserved across a research refresh, including a successful refresh, so that new research does not erase sources I already read and can still rely on.
14. As a learner, when every research candidate fails or remains unread, I want my draft to stay editable and let me retry research or use approved material, so that I am not trapped or shown false grounding.
15. As a learner, I want unread citations caught before I accept a proposal, with the system either actually reading them or proposing a specific supporting replacement for my explicit review, so that proposal acceptance never depends on an ungrounded citation.
16. As a learner, I want no silent citation substitution, so that I can see and approve any specific replacement rather than discovering later that a source changed.
17. As a learner, I want validation to check only citations that still support my current draft, including active accepted recommendations, and not superseded historical proposal metadata, so that obsolete records neither block me nor count as active grounding.
18. As a learner, I want unreferenced unread legacy links in an existing draft not to block creation, while stored historical records stay intact, so that old draft leftovers do not prevent me from finishing.
19. As a learner, I want an active legacy citation that remains unread to be actually read or explicitly corrected, with removal considered only when the content no longer depends on it or alongside review of a specific read replacement, so that existing drafts are handled as honestly as new ones.
20. As a learner, I want prior proposals, decisions, and superseded citation metadata preserved as audit history when citations or links change, so that I can still understand how the draft evolved.
21. As a learner, I want no access bypass and no fabricated read to satisfy a citation or creation requirement, so that grounding always reflects material obtained through permitted acquisition.
22. As a maintainer, I want these policies verified through the existing Subject Draft HTTP/SSE flow against real temporary SQLite with only external boundaries faked, so that behavior is testable without live databases, credentials, or network services.

## Implementation Decisions

### Subject scope and keyed-search proof

- Define the current Subject scope strictly as the draft's title, description, goal purpose, and target depth. Changing any of these is an actual scope change. Fixing sources or citations is not a scope change.
- A successful keyed search is proof for the exact Subject scope for which it succeeded. A keyed-search success persists for that same scope through later keyed-provider outages and through same-scope source or citation corrections.
- An actual scope change invalidates prior keyed-search proof for creation and requires a fresh successful keyed search for the new scope. Previously read evidence may carry to the new scope only when it remains relevant to that new scope.
- DuckDuckGo fallback and approved local material never satisfy the keyed-search requirement. If keyed search has never succeeded for the current scope, creation remains blocked even when relevant sources have been read, and the draft stays editable for retry.
- Source and citation fixes preserve same-scope keyed proof and must not be treated as a reason to demand fresh keyed search.

### Read Source eligibility, acquisition, and refresh

- Only relevant, usable material that was successfully read becomes a Read Source, with provenance of the successful read. Unread, discovered, and failed links are research candidates only; they are not Read Sources, must not become an "Offered Link" draft source type or equivalent, and must never be published, added to the draft as sources, or cited as grounding.
- Approved local material can become a Read Source when it is relevant and usable, but cannot substitute for keyed search. No status upgrade is implied by a link's existence, approval, or discovery metadata; acquisition must actually succeed.
- Do not perform or record fake reads and do not bypass access restrictions. A failed fetch or extraction remains a failure.
- A source page returning HTTP 401 or 403 is a source-specific access failure. It does not change keyed-search status or require a Search Settings fix. Move on to alternatives within the existing fetch budget, giving unresolved active citations priority over unrelated candidates.
- A research refresh must preserve still-valid read provenance, including after a successful refresh. Previously read material that remains relevant and usable stays a Read Source rather than being forgotten.
- If all new candidates fail or remain unread, the draft remains editable and prior valid reads still count. If no valid Read Source remains, the learner can retry research or provide approved material; creation stays blocked until its requirements are met.

### Active citation validation and pre-acceptance repair

- Validate only citations that still support the current draft, including citations in active accepted recommendations. Superseded or otherwise historical proposal and link metadata is not active for validation or creation gates, while remaining stored and visible as audit history.
- Before accepting a proposal, identify any active citation that is not backed by a Read Source. Attempt to actually read it, or propose a specific supporting replacement for explicit learner review. Never silently substitute a different source and never accept a proposal as if an unread citation were grounded.
- Removal of an active citation through review is permitted only when the content no longer depends on it, or together with review of a specific read replacement that supports the content. Any replacement must itself satisfy Read Source eligibility before it supports accepted content.
- Preserve audit and provenance when citations, sources, or proposals are accepted, repaired, corrected, or superseded. A repair that succeeds for the same Subject scope does not invalidate keyed-search proof.
- For existing drafts, unreferenced unread legacy links do not block creation, and historically stored records stay intact. If a legacy citation is still active and unread, it must be read or explicitly corrected under the same rules above.

### Creation gate and implementation boundaries

- AI creation requires a successful keyed search for the current Subject scope, at least one relevant Read Source, and no unresolved active citations. When grounding blocks creation, the draft remains editable and the unmet requirements are distinguishable: retry keyed search, read relevant material, or correct an active citation.
- Evaluate these rules within the existing Subject Draft research, proposal validation, resolution, and creation flow. Preserve durable provenance and audit records without rewriting historical entries.
- Leave schema, API payload, migration, and helper choices to implementation; this spec defines observable policy and recovery behavior rather than a specific data model or internal structure.

## Testing Decisions

- Test through the existing highest seam: Subject Draft HTTP/SSE covering research, streamed chat proposals, resolve/accept, and create, against real temporary SQLite for each test. Fake only external LLM, search, and page-fetch boundaries. Never use live workbench databases, environment credentials, or real external services.
- Assert persisted draft, proposal, citation, provenance, and audit outcomes through public responses and subsequent draft reads after reload/reconnect. Verify blocked creation leaves the draft intact and editable.
- Extend the existing Subject Draft integration tests for blocked creation and research retry, local-only research, scope changes, and atomic creation.

| Acceptance case | Expected behavior |
|---|---|
| One research candidate returns HTTP 403 and another relevant source reads successfully | Research continues, keyed-search status is unaffected, and only the successfully read source enters the draft. With current-scope keyed success and no unresolved active citation, the page denial does not block creation. A 401 behaves the same way. |
| Zero Read Sources plus successful keyed search | Creation is blocked even though keyed search succeeded. Discovered, unread, and failed links are not draft sources or citations; the draft remains editable and can be completed after a real read or approved material. |
| Read source plus first-ever keyed-search outage | Even with an approved local Read Source or previously read web source, creation is blocked without prior keyed success for the current scope. DuckDuckGo fallback success does not count; the draft remains editable for retry. |
| Prior same-scope keyed success through an outage | After a successful keyed search for the current scope, a later outage still allows creation when a relevant Read Source exists. Same-scope source or citation repair also keeps the proof. |
| Superseded historical citation | An unread citation found only in superseded proposal metadata does not block acceptance or creation, does not count as active, and remains preserved in audit history. Active accepted citations are still validated. |
| Citation repair without fresh keyed search | An active unread citation blocks acceptance until it is read or a specific read replacement is proposed for explicit review. Rejecting the proposal leaves state unchanged; approving an explicitly reviewed, successfully read replacement makes it a Read Source and creation still uses the existing same-scope keyed proof. No silent substitution occurs. |
| Scope change | Changing title, description, goal purpose, or target depth invalidates prior keyed proof and blocks creation until fresh keyed success. Prior reads carry only if still relevant; irrelevant reads do not satisfy the read requirement for the new scope. |
| Refresh preserves read provenance | A refresh, including a successful refresh, retains a still-valid Read Source and its provenance instead of forgetting it. New candidates do not overwrite read status, and no fake read is recorded. |
| All candidates fail or stay unread | No candidate becomes a Read Source or draft citation. Existing valid reads still count. If none exist, creation stays blocked and the draft stays editable for research retry or approved material. |
| Legacy draft with an unreferenced unread link | The unreferenced unread legacy link does not block creation and prior stored records remain intact. |
| Legacy draft with an active unread citation | Acceptance/creation requires an actual read or explicit correction. Removing the citation is only offered when content no longer depends on it or when paired with explicit review of a specific read replacement. |
| Bounded retry prioritization and no bypass | A limited fetch budget prioritizes unresolved active citations over unrelated candidates. A source-level 401/403 never triggers an access bypass or fabricated read. |

## Out of Scope

- UI layout, copy, presentation, settings, debug-mode, or diagnostics redesign.
- Existing-Subject AI editing, direct Subject edits, or JSON Import behavior.
- Knowledge Pack activation gates, Research pack workflows, and legacy onboarding redesign.
- New access-bypass mechanisms, alternate credential injection, proxy workarounds, or changes to provider authentication protocols.
- Prescribed database schema, migration design, API topology, or internal helper structure.

## Further Notes

- `#44` and `#45` are closed predecessors; this spec records follow-up responsibilities rather than reopening or rewriting their historical decisions.
- Read Source is a policy role defined here: relevant, usable material with a successful read provenance. Research candidates are never interchangeable with Read Sources.
- Preserve provenance and audit history even when a source or citation is superseded, rejected, or corrected; historical records stay intact and are not treated as active validation inputs.

## Implementation Tickets

| GitHub issue number | Issue name | What it tackles | Considered done when |
|---|---|---|---|
| [#58](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/58) | Subject Builder: preserve scope-bound keyed-search success | Define the four-field Subject scope, reuse keyed-search success for the same scope, require fresh keyed search after a scope change, and carry forward only relevant reads. | Same-scope success survives an outage and citation repair; scope changes require fresh keyed success; DuckDuckGo and approved local material never count as keyed success. |
| [#57](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/57) | Subject Builder: add only read sources and retain provenance | Keep unread links as candidates, distinguish page access failures from keyed-search failures, prioritize active citations on retry, and preserve valid read evidence. | Only relevant material that was successfully read enters the draft; a page denial doesn't prevent reading an alternative; refresh retains valid reads; the draft remains editable if every candidate fails. |
| [#59](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/59) | Subject Builder: validate active citations before proposal acceptance | Validate current citations, repair unread ones through an actual read or explicit review, and preserve superseded records in history. | Unread active citations cannot be accepted without repair; citations are never silently swapped; historical citations don't block creation; same-scope keyed success survives a citation repair. |
| [#60](https://github.com/Anand-ReddyK/Core-Agent-Study/issues/60) | Subject Builder: enforce creation grounding and recover legacy drafts | Enforce the creation gate, distinguish unmet requirements, preserve editable drafts, and handle old unread links and citations. | Creation requires current-scope keyed success, a relevant Read Source, and no unresolved active citations. Unreferenced legacy links don't block; an active unread legacy citation requires a successful read or explicit correction. |
