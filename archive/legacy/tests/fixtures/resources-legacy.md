# Resources and provenance

**Read this file before creating or modifying any learning content.** Cite entries by their stable source IDs. Add new sources here before using them in `curriculum.json`, notes, interviews, or HTML artifacts.

Accessed **2026-12-08** unless noted otherwise. Publication dates and candidate accounts can change; re-check current role-specific guidance when targeting a particular company.

## Evidence rules

- **Primary:** official documentation, standards, curricula, peer-reviewed research, or authoritative textbooks. Use for technical claims.
- **Company guidance:** official hiring guidance. Use for stated evaluation criteria, not to infer a guaranteed interview format.
- **Anecdote:** an individual candidate report. Use to discover possible topics and follow-up styles; never generalize it into company policy or a frequency percentage.
- **Aggregator:** editorial question bank. Use for coverage ideas; verify technical claims against primary references.
- No source found supports universal “60% Interview Ready / 80% Prepared” company cutoffs. This project's levels are observable assessment rubrics, not employer-published thresholds.

## Curriculum and interview expectations

### [AMAZON-SDE-TOPICS]
- **URL:** https://amazon.jobs/content/en/how-we-hire/interview-prep/software-development-topics
- **Type:** Company guidance
- **Use:** Amazon lists object-oriented design, databases, operating systems, and internet topics, and explicitly emphasizes applying knowledge rather than memorizing details.
- **Caution:** Broad guidance, not a fresher question bank or promise that every loop covers every topic.

### [GOOGLE-TECHNICAL-PREP]
- **URL:** https://services.google.com/fh/files/misc/preparing_for_google_technical_internship_interviews.pdf
- **Type:** Company guidance
- **Use:** Clarifying questions, explaining reasoning, testing code, and practising without an IDE.
- **Caution:** Dated material centered mainly on coding interviews; use for interview behaviour rather than current process details.

### [TCS-PRIME-2024]
- **URL:** https://www.geeksforgeeks.org/interview-experiences/tcs-prime-interview-experience-2024-campus-placement
- **Type:** Anecdote hosted by an aggregator
- **Use:** One 2024 campus report mentions joins, ACID, aggregates, OOP pillars with examples, programming, and projects.
- **Caution:** One candidate and panel; not official TCS requirements.

### [INFOSYS-DSE-2022]
- **URL:** https://www.geeksforgeeks.org/interview-experiences/infosys-interview-experience-for-digital-specialist-engineer-2022
- **Type:** Anecdote hosted by an aggregator
- **Use:** One report mentions SQL updates/joins, overriding code, inheritance, scheduling/Round Robin, OSI, and network devices.
- **Caution:** An older individual account; do not infer current Infosys frequency or difficulty.

### [MICROSOFT-CORE-2025]
- **URL:** https://leetcode.com/discuss/post/7400064/microsoft-sde-intern-interview-experienc-y5ap
- **Type:** Anecdote
- **Use:** One internship report describes an OOP case study, data-modelling reasoning, virtual memory questions, and coding.
- **Caution:** Self-reported internship experience; not official Microsoft guidance.

### [AMAZON-SDE1-2025]
- **URL:** https://leetcode.com/discuss/post/6361672/Amazon-or-SDE-1-Fresher-or-India-or-Interview-Experience/
- **Type:** Anecdote
- **Use:** One fresher report includes class-based Snake and Ladder machine coding, corner cases, and follow-ups.
- **Caution:** A single loop with prior internship experience; small design is a Safe Target hedge, not a universal fresher requirement.

### [ACM-CS2023]
- **URL:** https://csed.acm.org/ and https://dl.acm.org/doi/book/10.1145/3664191
- **Type:** Primary curriculum reference
- **Use:** Knowledge-area coverage and learning outcomes for Data Management, Networking and Communication, Operating Systems, and Software Development Fundamentals.
- **Caution:** A broad degree curriculum is not an interview checklist; this project selects and sequences an interview-focused subset.

### [GFG-CS-CORE]
- **URL:** https://www.geeksforgeeks.org/computer-science-fundamentals/computer-science-subjects-interview-questions
- **Type:** Aggregator
- **Use:** Cross-check broad OOP, OS, DBMS, and CN interview coverage.
- **Caution:** Editorial coverage claims are not employer statistics.

### [GFG-DBMS-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/dbms/commonly-asked-dbms-interview-questions
- **Type:** Aggregator
- **Use:** Candidate question prompts for relational concepts, SQL, normalization, indexing, and transactions.
- **Caution:** Verify examples and vendor-specific claims against PostgreSQL documentation or a textbook.

### [GFG-OOP-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/interview-prep/oops-interview-questions
- **Type:** Aggregator
- **Use:** OOP question coverage and comparison prompts.
- **Caution:** Examples mix languages; this project uses Java consistently and Oracle/Dev.java terminology.

### [GFG-OS-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/operating-systems/operating-systems-interview-questions
- **Type:** Aggregator
- **Use:** Common process, scheduling, synchronization, deadlock, and memory prompts.
- **Caution:** Use OSTEP and official OS documentation for explanations.

### [GFG-CN-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/computer-networks/commonly-asked-computer-networks-interview-questions-set-1
- **Type:** Aggregator
- **Use:** Common models, addressing, transport, routing, and application-protocol prompts.
- **Caution:** Validate protocol behaviour against CNP3, MDN, and RFCs.

## Technical learning references

### [POSTGRES-TUTORIAL]
- **URL:** https://www.postgresql.org/docs/current/tutorial.html
- **Type:** Primary documentation
- **Use:** Relational concepts, SQL queries, joins, aggregates, advanced SQL, and transactions.
- **Caution:** Mark PostgreSQL-specific behaviour rather than presenting it as universal SQL.

### [POSTGRES-INDEXES]
- **URL:** https://www.postgresql.org/docs/current/indexes-intro.html
- **Type:** Primary documentation
- **Use:** Index purpose, planner behaviour, and maintenance trade-offs.
- **Caution:** PostgreSQL implementation details do not describe every DBMS.

### [ORACLE-JAVA-OOP]
- **URL:** https://docs.oracle.com/javase/tutorial/java/concepts/ and https://docs.oracle.com/javase/tutorial/java/IandI/
- **Type:** Primary documentation
- **Use:** Objects, classes, inheritance, interfaces, packages, overriding, and Java examples.
- **Caution:** Some tutorial pages are conservative about newer Java features; consult Dev.java when using newer syntax.

### [OSTEP]
- **URL:** https://pages.cs.wisc.edu/~remzi/OSTEP/
- **Type:** Authoritative free textbook
- **Use:** Virtualization, concurrency, persistence, scheduling, paging, memory, locks, semaphores, and file systems.
- **Caution:** The complete book goes beyond the default interview target; link chapters rather than copying them, as the authors request.

### [CNP3]
- **URL:** https://www.computer-networking.info/ and https://4ed.computer-networking.info/syllabus/default/index.html
- **Type:** Open textbook (CC BY)
- **Use:** Networking principles, protocols, exercises, HTTP, DNS, TLS, TCP, UDP, IP, routing, Ethernet, and Wi-Fi.
- **Caution:** The fourth edition is marked as a draft; use the stable third edition for settled explanations and preserve attribution.

### [MDN-HTTP]
- **URL:** https://developer.mozilla.org/en-US/docs/Web/HTTP
- **Type:** Primary technical documentation
- **Use:** HTTP messages, methods, status codes, headers, caching, cookies, and HTTPS context.
- **Caution:** Web-platform documentation may evolve; cite the specific guide used for a lesson.

### [RFC-TCP]
- **URL:** https://www.rfc-editor.org/rfc/rfc9293.html
- **Type:** Primary standard
- **Use:** TCP sequence numbers, acknowledgements, connections, reliability, and flow-control semantics.
- **Caution:** Use as verification and deeper reference, not as the first ground-zero explanation.

### [RFC-HTTP]
- **URL:** https://www.rfc-editor.org/rfc/rfc9110.html
- **Type:** Primary standard
- **Use:** HTTP semantics, methods, status codes, and message meaning.
- **Caution:** HTTP wire formats and versions are covered separately; avoid conflating semantics with encoding.

## Learning science

### [DUNLOSKY-2013]
- **URL:** https://journals.sagepub.com/doi/10.1177/1529100612453266
- **Type:** Peer-reviewed review
- **Use:** Practice testing and distributed practice receive high utility ratings; supports retrieval-based revision and spacing.
- **Caution:** Evidence does not prescribe this project's exact intervals or interview weights.

### [APA-RELEARNING-2015]
- **URL:** https://www.apa.org/pubs/journals/features/stl-0000024.pdf
- **Type:** Peer-reviewed practical review
- **Use:** Combining practice tests, spaced practice, and successive relearning.
- **Caution:** Intervals here are editable heuristics informed by the principle, not claimed optimal schedules.

## Agent compatibility

### [OPENCODE-SKILLS]
- **URL:** https://opencode.ai/docs/en/skills
- **Type:** Primary product documentation
- **Use:** OpenCode discovers project `.agents/skills` and `.claude/skills`, with model invocation controlled by skill metadata and permissions.

### [CLAUDE-SKILLS]
- **URL:** https://code.claude.com/docs/en/skills and https://code.claude.com/docs/en/claude-directory
- **Type:** Primary product documentation
- **Use:** Claude Code discovers project `.claude/skills/<name>/SKILL.md`; descriptions support automatic invocation.

### [CODEX-SKILLS]
- **URL:** https://developers.openai.com/codex/build-skills and https://developers.openai.com/codex/agent-configuration/agents-md
- **Type:** Primary product documentation
- **Use:** Codex discovers repository `.agents/skills`, supports implicit invocation, and reads `AGENTS.md` project guidance.

### [ANTIGRAVITY-SKILLS]
- **URL:** https://antigravity.google/docs/skills and https://antigravity.google/docs/customization-discovery
- **Type:** Primary product documentation
- **Use:** Antigravity discovers workspace `.agents/skills`, supports autonomous invocation, and reads `.agents/AGENTS.md` or root guidance according to its discovery rules.

## Visual libraries and attribution

### [MERMAID-DOCS]
- **URL:** https://mermaid.js.org/intro/ and https://github.com/mermaid-js/mermaid
- **Type:** Primary library documentation
- **Use:** Text-defined ER, UML class, sequence, state, and flow diagrams. MIT licence; retain the vendored notice.

### [HIGHLIGHTJS-DOCS]
- **URL:** https://highlightjs.org/ and https://github.com/highlightjs/highlight.js
- **Type:** Primary library documentation
- **Use:** Selective Java, SQL, and pseudocode syntax highlighting. BSD-3-Clause licence; retain the vendored notice.

### [LUCIDE-LICENSE]
- **URL:** https://lucide.dev/license
- **Type:** Primary licence documentation
- **Use:** Selectively copied SVG icons. Lucide uses ISC, with specified Feather-derived icons also under MIT; preserve the complete applicable notice.

## Maintaining this registry

When adding a source, record its URL, type, intended use, caveat, and access date. When a lesson relies on it, add the source ID to the lesson's Sources section. Do not copy large excerpts; summarize and attribute. Remove a source from active curriculum use only after checking references, while retaining historical citations in old sessions.
