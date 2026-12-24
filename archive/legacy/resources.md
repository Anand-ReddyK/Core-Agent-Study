# Resources and provenance

**Read this file before creating or modifying learning content.** Cite entries by their stable source IDs. This file is generated from the authoritative source registry in `state/study.db`; manage sources with `python3 scripts/study.py source ...` and regenerate with `python3 scripts/study.py source render`. Do not hand-edit it.

Accessed dates are recorded per source below.

## Evidence rules

- **Primary:** official documentation, standards, curricula, peer-reviewed research, or authoritative textbooks. Use for technical claims.
- **Company guidance:** official hiring guidance. Use for stated evaluation criteria, not to infer a guaranteed interview format.
- **Anecdote:** an individual candidate report. Use to discover possible topics and follow-up styles; never generalize it into company policy or a frequency percentage.
- **Aggregator:** editorial question bank. Use for coverage ideas; verify technical claims against primary references.
- No source found supports universal “60% Interview Ready / 80% Prepared” company cutoffs. This project's levels are observable assessment rubrics, not employer-published thresholds.
- **Structured capabilities:** each entry's authority type, capabilities, scope, licence, dates, and conflicts live in `state/study.db` and are exported to `resources.json`; query them with `python3 scripts/study.py source list --json`. Source-ID existence is not proof: quantitative, default-value, exclusivity, and performance claims require appropriately scoped primary evidence with the matching capability.

## Curriculum and interview expectations

### [AMAZON-SDE-TOPICS]
- **URL:** https://amazon.jobs/content/en/how-we-hire/interview-prep/software-development-topics
- **Type:** Company guidance
- **Authority type:** company_guidance
- **Evidence quality:** company-guidance
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os, cn
- **APIs:** none
- **Topics:** interview topics, applied knowledge, object-oriented design, databases, operating systems, internet topics
- **Implementation:** Amazon
- **Implementation scope:** Amazon published SDE interview preparation topics
- **Version scope:** Company guidance current at access date; not a question bank or guarantee
- **Versions:** none
- **Capabilities:** company_guidance, coverage
- **Suitable uses:** official stated evaluation criteria; coverage
- **Unsuitable uses:** technical semantics or implementation behavior; guaranteed interview format or frequency statistics; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Amazon lists object-oriented design, databases, operating systems, and internet topics, and explicitly emphasizes applying knowledge rather than memorizing details.
- **Caution:** Broad guidance, not a fresher question bank or promise that every loop covers every topic.

### [GOOGLE-TECHNICAL-PREP]
- **URL:** https://services.google.com/fh/files/misc/preparing_for_google_technical_internship_interviews.pdf
- **Type:** Company guidance
- **Authority type:** company_guidance
- **Evidence quality:** company-guidance
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os, cn
- **APIs:** none
- **Topics:** interview behaviour, clarifying questions, reasoning, testing code, practice without IDE
- **Implementation:** Google
- **Implementation scope:** Google technical internship preparation material
- **Version scope:** Dated company guidance; use for interview behaviour, not current process details
- **Versions:** none
- **Capabilities:** company_guidance, coverage
- **Suitable uses:** official stated evaluation criteria; coverage
- **Unsuitable uses:** technical semantics or implementation behavior; guaranteed interview format or frequency statistics; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Clarifying questions, explaining reasoning, testing code, and practising without an IDE.
- **Caution:** Dated material centered mainly on coding interviews; use for interview behaviour rather than current process details.

### [TCS-PRIME-2024]
- **URL:** https://www.geeksforgeeks.org/interview-experiences/tcs-prime-interview-experience-2024-campus-placement
- **Type:** Anecdote hosted by an aggregator
- **Authority type:** anecdote
- **Evidence quality:** anecdote
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop
- **APIs:** none
- **Topics:** joins, ACID, aggregates, OOP pillars, programming, projects
- **Implementation:** TCS
- **Implementation scope:** Single 2024 campus-placement candidate report
- **Version scope:** 2024 campus report only; not official requirements
- **Versions:** 2024
- **Capabilities:** coverage, question_style, interview_experience
- **Suitable uses:** coverage discovery; interview question style; candidate-reported topics
- **Unsuitable uses:** technical truth; implementation semantics; company requirements or frequency percentages; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** One 2024 campus report mentions joins, ACID, aggregates, OOP pillars with examples, programming, and projects.
- **Caution:** One candidate and panel; not official TCS requirements.

### [INFOSYS-DSE-2022]
- **URL:** https://www.geeksforgeeks.org/interview-experiences/infosys-interview-experience-for-digital-specialist-engineer-2022
- **Type:** Anecdote hosted by an aggregator
- **Authority type:** anecdote
- **Evidence quality:** anecdote
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os, cn
- **APIs:** none
- **Topics:** SQL updates, joins, overriding, inheritance, scheduling, Round Robin, OSI, network devices
- **Implementation:** Infosys
- **Implementation scope:** Single 2022 Digital Specialist Engineer candidate report
- **Version scope:** 2022 individual report only; not current company guidance
- **Versions:** 2022
- **Capabilities:** coverage, question_style, interview_experience
- **Suitable uses:** coverage discovery; interview question style; candidate-reported topics
- **Unsuitable uses:** technical truth; implementation semantics; company requirements or frequency percentages; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** One report mentions SQL updates/joins, overriding code, inheritance, scheduling/Round Robin, OSI, and network devices.
- **Caution:** An older individual account; do not infer current Infosys frequency or difficulty.

### [MICROSOFT-CORE-2025]
- **URL:** https://leetcode.com/discuss/post/7400064/microsoft-sde-intern-interview-experienc-y5ap
- **Type:** Anecdote
- **Authority type:** anecdote
- **Evidence quality:** anecdote
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os
- **APIs:** none
- **Topics:** OOP case study, data modelling, virtual memory, coding
- **Implementation:** Microsoft
- **Implementation scope:** Single self-reported internship report
- **Version scope:** 2025 individual report only; not official Microsoft guidance
- **Versions:** 2025
- **Capabilities:** coverage, question_style, interview_experience
- **Suitable uses:** coverage discovery; interview question style; candidate-reported topics
- **Unsuitable uses:** technical truth; implementation semantics; company requirements or frequency percentages; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** One internship report describes an OOP case study, data-modelling reasoning, virtual memory questions, and coding.
- **Caution:** Self-reported internship experience; not official Microsoft guidance.

### [AMAZON-SDE1-2025]
- **URL:** https://leetcode.com/discuss/post/6361672/Amazon-or-SDE-1-Fresher-or-India-or-Interview-Experience/
- **Type:** Anecdote
- **Authority type:** anecdote
- **Evidence quality:** anecdote
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** oop
- **APIs:** none
- **Topics:** machine coding, class design, corner cases, follow-ups
- **Implementation:** Amazon
- **Implementation scope:** Single fresher SDE-1 report in India
- **Version scope:** 2025 single loop report; not a universal fresher requirement
- **Versions:** 2025
- **Capabilities:** coverage, question_style, interview_experience
- **Suitable uses:** coverage discovery; interview question style; candidate-reported topics
- **Unsuitable uses:** technical truth; implementation semantics; company requirements or frequency percentages; quantitative, default-value, exclusivity, or performance claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** One fresher report includes class-based Snake and Ladder machine coding, corner cases, and follow-ups.
- **Caution:** A single loop with prior internship experience; small design is a Safe Target hedge, not a universal fresher requirement.

### [ACM-CS2023]
- **URL:** https://csed.acm.org/ and https://dl.acm.org/doi/book/10.1145/3664191
- **Type:** Primary curriculum reference
- **Authority type:** curriculum_reference
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os, cn
- **APIs:** none
- **Topics:** data management, networking and communication, operating systems, software development fundamentals, curriculum outcomes
- **Implementation:** ACM
- **Implementation scope:** ACM CS2023 curriculum knowledge areas
- **Version scope:** ACM CS2023 curriculum; not an interview checklist
- **Versions:** CS2023
- **Capabilities:** curriculum_mapping, coverage
- **Suitable uses:** curriculum coverage and learning outcomes
- **Unsuitable uses:** detailed implementation semantics without a technical source; employer requirements or frequency statistics; quantitative, performance, default-value, or exclusivity claims
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Knowledge-area coverage and learning outcomes for Data Management, Networking and Communication, Operating Systems, and Software Development Fundamentals.
- **Caution:** A broad degree curriculum is not an interview checklist; this project selects and sequences an interview-focused subset.

### [GFG-CS-CORE]
- **URL:** https://www.geeksforgeeks.org/computer-science-fundamentals/computer-science-subjects-interview-questions
- **Type:** Aggregator
- **Authority type:** aggregator
- **Evidence quality:** aggregator
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db, oop, os, cn
- **APIs:** none
- **Topics:** OOP interview coverage, OS interview coverage, DBMS interview coverage, CN interview coverage
- **Implementation:** GeeksforGeeks
- **Implementation scope:** Editorial interview-question coverage
- **Version scope:** Editorial coverage page; not employer statistics
- **Versions:** none
- **Capabilities:** coverage, question_style
- **Suitable uses:** coverage discovery; question prompt ideas
- **Unsuitable uses:** technical semantics; implementation behavior; quantitative, default-value, exclusivity, or performance claims; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Cross-check broad OOP, OS, DBMS, and CN interview coverage.
- **Caution:** Editorial coverage claims are not employer statistics.

### [GFG-DBMS-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/dbms/commonly-asked-dbms-interview-questions
- **Type:** Aggregator
- **Authority type:** aggregator
- **Evidence quality:** aggregator
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db
- **APIs:** none
- **Topics:** relational concepts, SQL, normalization, indexing, transactions
- **Implementation:** GeeksforGeeks
- **Implementation scope:** Editorial DBMS interview-question coverage
- **Version scope:** Editorial page; verify vendor-specific claims against PostgreSQL documentation
- **Versions:** none
- **Capabilities:** coverage, question_style
- **Suitable uses:** coverage discovery; question prompt ideas
- **Unsuitable uses:** technical semantics; implementation behavior; quantitative, default-value, exclusivity, or performance claims; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Candidate question prompts for relational concepts, SQL, normalization, indexing, and transactions.
- **Caution:** Verify examples and vendor-specific claims against PostgreSQL documentation or a textbook.

### [GFG-OOP-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/interview-prep/oops-interview-questions
- **Type:** Aggregator
- **Authority type:** aggregator
- **Evidence quality:** aggregator
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** oop
- **APIs:** none
- **Topics:** OOP coverage, comparison prompts, inheritance, polymorphism
- **Implementation:** GeeksforGeeks
- **Implementation scope:** Editorial OOP interview-question coverage
- **Version scope:** Editorial page mixing languages; use Java/Oracle references for semantics
- **Versions:** none
- **Capabilities:** coverage, question_style
- **Suitable uses:** coverage discovery; question prompt ideas
- **Unsuitable uses:** technical semantics; implementation behavior; quantitative, default-value, exclusivity, or performance claims; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** OOP question coverage and comparison prompts.
- **Caution:** Examples mix languages; this project uses Java consistently and Oracle/Dev.java terminology.

### [GFG-OS-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/operating-systems/operating-systems-interview-questions
- **Type:** Aggregator
- **Authority type:** aggregator
- **Evidence quality:** aggregator
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** os
- **APIs:** none
- **Topics:** processes, scheduling, synchronization, deadlock, memory
- **Implementation:** GeeksforGeeks
- **Implementation scope:** Editorial OS interview-question coverage
- **Version scope:** Editorial page; use OSTEP and OS documentation for explanations
- **Versions:** none
- **Capabilities:** coverage, question_style
- **Suitable uses:** coverage discovery; question prompt ideas
- **Unsuitable uses:** technical semantics; implementation behavior; quantitative, default-value, exclusivity, or performance claims; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Common process, scheduling, synchronization, deadlock, and memory prompts.
- **Caution:** Use OSTEP and official OS documentation for explanations.

### [GFG-CN-QUESTIONS]
- **URL:** https://www.geeksforgeeks.org/computer-networks/commonly-asked-computer-networks-interview-questions-set-1
- **Type:** Aggregator
- **Authority type:** aggregator
- **Evidence quality:** aggregator
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** cn
- **APIs:** none
- **Topics:** models, addressing, transport, routing, application protocols
- **Implementation:** GeeksforGeeks
- **Implementation scope:** Editorial computer-networks interview-question coverage
- **Version scope:** Editorial page; validate protocol behaviour against CNP3, MDN, and RFCs
- **Versions:** none
- **Capabilities:** coverage, question_style
- **Suitable uses:** coverage discovery; question prompt ideas
- **Unsuitable uses:** technical semantics; implementation behavior; quantitative, default-value, exclusivity, or performance claims; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Common models, addressing, transport, routing, and application-protocol prompts.
- **Caution:** Validate protocol behaviour against CNP3, MDN, and RFCs.

## Technical learning references

### [POSTGRES-TUTORIAL]
- **URL:** https://www.postgresql.org/docs/current/tutorial.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** relational concepts, SQL queries, joins, aggregates, advanced SQL, transactions
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL implementation; not universal SQL behaviour
- **Version scope:** PostgreSQL current documentation; verify version-specific behaviour against the target major version
- **Versions:** current
- **Capabilities:** technical_semantics, implementation_behavior, default_value, exclusivity, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; exclusivity statements with explicit implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Relational concepts, SQL queries, joins, aggregates, advanced SQL, and transactions.
- **Caution:** Mark PostgreSQL-specific behaviour rather than presenting it as universal SQL.

### [POSTGRES-INDEXES]
- **URL:** https://www.postgresql.org/docs/current/indexes-intro.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** indexing, planner behaviour, index maintenance, performance trade-offs
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL planner and index implementation; not every DBMS
- **Version scope:** PostgreSQL current documentation; verify version-specific planner behaviour
- **Versions:** current
- **Capabilities:** technical_semantics, implementation_behavior, default_value, exclusivity, performance, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; exclusivity statements with explicit implementation/version scope; performance statements with explicit implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; quantitative claims not explicitly supported by primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Index purpose, planner behaviour, and maintenance trade-offs.
- **Caution:** PostgreSQL implementation details do not describe every DBMS.

### [ORACLE-JAVA-OOP]
- **URL:** https://docs.oracle.com/javase/tutorial/java/concepts/ and https://docs.oracle.com/javase/tutorial/java/IandI/
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** oop
- **APIs:** Java, Java SE
- **Topics:** objects, classes, inheritance, interfaces, packages, overriding, Java examples
- **Implementation:** Java SE
- **Implementation scope:** Java language and Oracle Java tutorials; not other OOP languages
- **Version scope:** Oracle Java tutorial pages may be conservative about newer Java features; consult Dev.java for newer syntax
- **Versions:** Java SE tutorials
- **Capabilities:** technical_semantics, implementation_behavior, default_value, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Objects, classes, inheritance, interfaces, packages, overriding, and Java examples.
- **Caution:** Some tutorial pages are conservative about newer Java features; consult Dev.java when using newer syntax.

### [OSTEP]
- **URL:** https://pages.cs.wisc.edu/~remzi/OSTEP/
- **Type:** Authoritative free textbook
- **Authority type:** authoritative_textbook
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** os
- **APIs:** none
- **Topics:** virtualization, concurrency, persistence, scheduling, paging, memory, locks, semaphores, file systems
- **Implementation:** general
- **Implementation scope:** General operating-systems principles; illustrative examples are not an OS-specific implementation reference
- **Version scope:** Complete textbook beyond the default interview target; link chapters rather than copying them
- **Versions:** none
- **Capabilities:** technical_semantics, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Virtualization, concurrency, persistence, scheduling, paging, memory, locks, semaphores, and file systems.
- **Caution:** The complete book goes beyond the default interview target; link chapters rather than copying them, as the authors request.

### [CNP3]
- **URL:** https://www.computer-networking.info/ and https://4ed.computer-networking.info/syllabus/default/index.html and https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html and https://beta.computer-networking.info/syllabus/default/principles/transport.html and https://beta.computer-networking.info/syllabus/default/protocols/http.html and https://beta.computer-networking.info/syllabus/default/protocols/lan.html
- **Type:** Open textbook (CC BY)
- **Authority type:** authoritative_textbook
- **Evidence quality:** reference
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** cn
- **APIs:** none
- **Topics:** networking principles, protocols, exercises, HTTP, DNS, TLS, TCP, UDP, IP, routing, Ethernet, Wi-Fi
- **Implementation:** general
- **Implementation scope:** General networking principles textbook; use RFCs and MDN for specific protocol/implementation semantics
- **Version scope:** Fourth edition is a draft; use the stable third edition for settled explanations and preserve CC BY attribution
- **Versions:** 3rd edition, 4th edition draft
- **Capabilities:** technical_semantics, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** CC BY (https://creativecommons.org/licenses/by/4.0/) — Preserve attribution to the authors; the fourth edition is a draft—use the stable third edition for settled explanations.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Networking principles, protocols, exercises, HTTP, DNS, TLS, TCP, UDP, IP, routing, Ethernet, and Wi-Fi.
- **Caution:** The fourth edition is marked as a draft; use the stable third edition for settled explanations and preserve attribution.

### [MDN-HTTP]
- **URL:** https://developer.mozilla.org/en-US/docs/Web/HTTP
- **Type:** Primary technical documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** cn
- **APIs:** HTTP
- **Topics:** HTTP messages, methods, status codes, headers, caching, cookies, HTTPS
- **Implementation:** HTTP (web platform)
- **Implementation scope:** Web-platform HTTP documentation; not a generic networking textbook
- **Version scope:** Web documentation evolves; cite the specific guide used for a lesson
- **Versions:** HTTP/1.1, HTTP/2, HTTP/3
- **Capabilities:** technical_semantics, implementation_behavior, default_value, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** HTTP messages, methods, status codes, headers, caching, cookies, and HTTPS context.
- **Caution:** Web-platform documentation may evolve; cite the specific guide used for a lesson.

### [RFC-TCP]
- **URL:** https://www.rfc-editor.org/rfc/rfc9293.html
- **Type:** Primary standard
- **Authority type:** primary_standard
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** cn
- **APIs:** TCP
- **Topics:** sequence numbers, acknowledgements, connections, reliability, flow control
- **Implementation:** TCP
- **Implementation scope:** TCP protocol semantics as specified by RFC 9293
- **Version scope:** RFC 9293 (TCP standard); use for verification and deeper reference
- **Versions:** RFC 9293
- **Capabilities:** technical_semantics, implementation_behavior, quantitative, default_value, exclusivity, performance, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; exclusivity statements with explicit implementation/version scope; performance statements with explicit implementation/version scope; quantitative statements within the cited primary source scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** TCP sequence numbers, acknowledgements, connections, reliability, and flow-control semantics.
- **Caution:** Use as verification and deeper reference, not as the first ground-zero explanation.

### [RFC-HTTP]
- **URL:** https://www.rfc-editor.org/rfc/rfc9110.html
- **Type:** Primary standard
- **Authority type:** primary_standard
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** cn
- **APIs:** HTTP
- **Topics:** HTTP semantics, methods, status codes, message meaning, headers
- **Implementation:** HTTP
- **Implementation scope:** HTTP semantics as specified by RFC 9110
- **Version scope:** RFC 9110 (HTTP semantics); HTTP wire formats and versions are covered separately
- **Versions:** RFC 9110
- **Capabilities:** technical_semantics, implementation_behavior, quantitative, default_value, exclusivity, performance, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; default-value statements with explicit implementation/version scope; exclusivity statements with explicit implementation/version scope; performance statements with explicit implementation/version scope; quantitative statements within the cited primary source scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** HTTP semantics, methods, status codes, and message meaning.
- **Caution:** HTTP wire formats and versions are covered separately; avoid conflating semantics with encoding.

## Learning science

### [DUNLOSKY-2013]
- **URL:** https://journals.sagepub.com/doi/10.1177/1529100612453266
- **Type:** Peer-reviewed review
- **Authority type:** peer_reviewed
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** none
- **Topics:** learning science, practice testing, distributed practice, retrieval practice, spaced practice
- **Implementation:** general
- **Implementation scope:** Peer-reviewed review of effective learning techniques
- **Version scope:** 2013 review; does not prescribe this project's exact intervals or interview weights
- **Versions:** 2013 review
- **Capabilities:** learning_science, quantitative, coverage
- **Suitable uses:** learning-science evidence within the review scope; practice design rationale
- **Unsuitable uses:** technical CS implementation behavior; employer-specific cutoffs or exact project intervals unless supported; claims beyond the reviewed study scope
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Practice testing and distributed practice receive high utility ratings; supports retrieval-based revision and spacing.
- **Caution:** Evidence does not prescribe this project's exact intervals or interview weights.

### [APA-RELEARNING-2015]
- **URL:** https://www.apa.org/pubs/journals/features/stl-0000024.pdf
- **Type:** Peer-reviewed practical review
- **Authority type:** peer_reviewed
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** none
- **Topics:** learning science, practice tests, spaced practice, successive relearning
- **Implementation:** general
- **Implementation scope:** Peer-reviewed practical review of successive relearning
- **Version scope:** 2015 review; project intervals are editable heuristics informed by the principle
- **Versions:** 2015 review
- **Capabilities:** learning_science, quantitative, coverage
- **Suitable uses:** learning-science evidence within the review scope; practice design rationale
- **Unsuitable uses:** technical CS implementation behavior; employer-specific cutoffs or exact project intervals unless supported; claims beyond the reviewed study scope
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Combining practice tests, spaced practice, and successive relearning.
- **Caution:** Intervals here are editable heuristics informed by the principle, not claimed optimal schedules.

## Agent compatibility

### [OPENCODE-SKILLS]
- **URL:** https://opencode.ai/docs/en/skills
- **Type:** Primary product documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** OpenCode skills, .agents/skills, .claude/skills
- **Topics:** agent compatibility, skills discovery, skill metadata
- **Implementation:** OpenCode
- **Implementation scope:** OpenCode project skill discovery and permissions
- **Version scope:** Product documentation current at access date
- **Versions:** current
- **Capabilities:** tooling, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** OpenCode discovers project `.agents/skills` and `.claude/skills`, with model invocation controlled by skill metadata and permissions.

### [CLAUDE-SKILLS]
- **URL:** https://code.claude.com/docs/en/skills and https://code.claude.com/docs/en/claude-directory
- **Type:** Primary product documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Claude Code skills, .claude/skills
- **Topics:** agent compatibility, skills discovery, skill descriptions
- **Implementation:** Claude Code
- **Implementation scope:** Claude Code project skill discovery
- **Version scope:** Product documentation current at access date
- **Versions:** current
- **Capabilities:** tooling, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Claude Code discovers project `.claude/skills/<name>/SKILL.md`; descriptions support automatic invocation.

### [CODEX-SKILLS]
- **URL:** https://developers.openai.com/codex/build-skills and https://developers.openai.com/codex/agent-configuration/agents-md
- **Type:** Primary product documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Codex skills, .agents/skills, AGENTS.md
- **Topics:** agent compatibility, skills discovery, AGENTS.md guidance
- **Implementation:** Codex
- **Implementation scope:** Codex repository skill and AGENTS.md discovery
- **Version scope:** Product documentation current at access date
- **Versions:** current
- **Capabilities:** tooling, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Codex discovers repository `.agents/skills`, supports implicit invocation, and reads `AGENTS.md` project guidance.

### [ANTIGRAVITY-SKILLS]
- **URL:** https://antigravity.google/docs/skills and https://antigravity.google/docs/customization-discovery
- **Type:** Primary product documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Antigravity skills, .agents/skills, .agents/AGENTS.md
- **Topics:** agent compatibility, skills discovery, workspace guidance
- **Implementation:** Antigravity
- **Implementation scope:** Antigravity workspace skill and guidance discovery
- **Version scope:** Product documentation current at access date
- **Versions:** current
- **Capabilities:** tooling, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** unspecified — Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Antigravity discovers workspace `.agents/skills`, supports autonomous invocation, and reads `.agents/AGENTS.md` or root guidance according to its discovery rules.

## Visual libraries and attribution

### [MERMAID-DOCS]
- **URL:** https://mermaid.js.org/intro/ and https://github.com/mermaid-js/mermaid
- **Type:** Primary library documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Mermaid
- **Topics:** visual libraries, diagrams, ER diagrams, UML class diagrams, sequence diagrams, state diagrams, flow diagrams
- **Implementation:** Mermaid
- **Implementation scope:** Mermaid diagram syntax and rendering
- **Version scope:** Mermaid documentation and repository at access date; retain MIT notice
- **Versions:** current
- **Capabilities:** tooling, licence
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; licence and attribution metadata
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** MIT (https://github.com/mermaid-js/mermaid/blob/develop/LICENSE) — MIT licence; retain the vendored notice for reused assets.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Text-defined ER, UML class, sequence, state, and flow diagrams. MIT licence; retain the vendored notice.

### [HIGHLIGHTJS-DOCS]
- **URL:** https://highlightjs.org/ and https://github.com/highlightjs/highlight.js
- **Type:** Primary library documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Highlight.js
- **Topics:** visual libraries, syntax highlighting, Java, SQL, pseudocode
- **Implementation:** Highlight.js
- **Implementation scope:** Highlight.js syntax highlighting library
- **Version scope:** Highlight.js documentation and repository at access date; retain BSD-3-Clause notice
- **Versions:** current
- **Capabilities:** tooling, licence
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; tooling and configuration behavior within product scope; licence and attribution metadata
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; OS/implementation-specific behavior without a scoped implementation source; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** BSD-3-Clause (https://github.com/highlightjs/highlight.js/blob/main/LICENSE) — BSD-3-Clause licence; retain the vendored notice for reused assets.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Selective Java, SQL, and pseudocode syntax highlighting. BSD-3-Clause licence; retain the vendored notice.

### [LUCIDE-LICENSE]
- **URL:** https://lucide.dev/license
- **Type:** Primary licence documentation
- **Authority type:** licence_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** yes
- **Provenance:** resources.md
- **Subjects:** none
- **APIs:** Lucide
- **Topics:** visual libraries, SVG icons, licence, attribution
- **Implementation:** Lucide
- **Implementation scope:** Lucide icon licence terms, including Feather-derived icons
- **Version scope:** Licence page current at access date
- **Versions:** current
- **Capabilities:** licence, tooling
- **Suitable uses:** licence terms and attribution requirements
- **Unsuitable uses:** technical behavior or semantics; unrelated product capabilities
- **Licence:** ISC (https://lucide.dev/license) — Selectively copied SVG icons. Lucide uses ISC; specified Feather-derived icons also fall under MIT; preserve the complete applicable notice.
- **Access/review:** accessed 2026-12-08; reviewed legacy migration (not separately dated); review by none
- **Use:** Selectively copied SVG icons. Lucide uses ISC, with specified Feather-derived icons also under MIT; preserve the complete applicable notice.

## Custom sources

### [POSTGRES19-TRANSACTIONS]
- **URL:** https://www.postgresql.org/docs/19/tutorial-transactions.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** no
- **Provenance:** source add
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** transactions, atomicity, durability, isolation, savepoints
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL 19 server transaction behavior and SQL transaction commands
- **Version scope:** PostgreSQL 19 documentation (19.0, accessed 2026-12-17); re-verify before relying on other major versions
- **Versions:** 19
- **Capabilities:** technical_semantics, implementation_behavior, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** PostgreSQL License (https://www.postgresql.org/about/licence/) — PostgreSQL 19 Documentation, PostgreSQL Global Development Group; PostgreSQL License (BSD/MIT-like); retain the copyright notice for any excerpt.
- **Access/review:** accessed 2026-12-17; reviewed 2026-12-17; review by none
- **Review identity:** independent-reviewer:glm-5.3-flash
- **Review reason:** Verified PostgreSQL 19 primary documentation page (section 3.4 Transactions), URL, version scope, capabilities, and PostgreSQL License attribution.
- **Use:** PostgreSQL 19 primary documentation for transactions: atomicity, durability, isolation, and transaction blocks.
- **Caution:** Applies to PostgreSQL 19 transaction behavior; verify against the target major version.

### [POSTGRES19-WAL]
- **URL:** https://www.postgresql.org/docs/19/wal-intro.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** no
- **Provenance:** source add
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** write-ahead log, WAL, crash recovery, durability, point-in-time recovery
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL 19 write-ahead logging and recovery behavior
- **Version scope:** PostgreSQL 19 documentation (19.0, accessed 2026-12-17); re-verify before relying on other major versions
- **Versions:** 19
- **Capabilities:** technical_semantics, implementation_behavior, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** PostgreSQL License (https://www.postgresql.org/about/licence/) — PostgreSQL 19 Documentation, PostgreSQL Global Development Group; PostgreSQL License (BSD/MIT-like); retain the copyright notice for any excerpt.
- **Access/review:** accessed 2026-12-17; reviewed 2026-12-17; review by none
- **Review identity:** independent-reviewer:glm-5.3-flash
- **Review reason:** Verified PostgreSQL 19 primary documentation page (section 28.3 Write-Ahead Logging), URL, version scope, capabilities, and PostgreSQL License attribution.
- **Use:** PostgreSQL 19 primary documentation for write-ahead logging: WAL records, write-ahead ordering, REDO crash recovery, and point-in-time recovery.
- **Caution:** Applies to PostgreSQL 19 WAL behavior; not a general SQL standard or an audit-log specification.

### [POSTGRES19-WAL-RELIABILITY]
- **URL:** https://www.postgresql.org/docs/19/wal-reliability.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** no
- **Provenance:** source add
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** reliability, nonvolatile storage, full page writes, checksums
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL 19 reliability mechanisms and WAL full-page writes
- **Version scope:** PostgreSQL 19 documentation (19.0, accessed 2026-12-17); re-verify before relying on other major versions
- **Versions:** 19
- **Capabilities:** technical_semantics, implementation_behavior, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** PostgreSQL License (https://www.postgresql.org/about/licence/) — PostgreSQL 19 Documentation, PostgreSQL Global Development Group; PostgreSQL License (BSD/MIT-like); retain the copyright notice for any excerpt.
- **Access/review:** accessed 2026-12-17; reviewed 2026-12-17; review by none
- **Review identity:** independent-reviewer:glm-5.3-flash
- **Review reason:** Verified PostgreSQL 19 primary documentation page (section 28.1 Reliability), URL, version scope, capabilities, and PostgreSQL License attribution.
- **Use:** PostgreSQL 19 primary documentation for reliability: nonvolatile storage of committed data, full-page WAL images, and storage/corruption protections.
- **Caution:** Applies to PostgreSQL 19 reliability behavior; hardware/filesystem configuration caveats are version and environment specific.

### [POSTGRES-LICENCE]
- **URL:** https://www.postgresql.org/about/licence/
- **Type:** Primary licence documentation
- **Authority type:** licence_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** no
- **Provenance:** source add
- **Subjects:** none
- **APIs:** PostgreSQL
- **Topics:** licence, attribution, PostgreSQL License
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL project licence terms
- **Version scope:** PostgreSQL licence page current at access date 2026-12-17
- **Versions:** current
- **Capabilities:** licence, tooling
- **Suitable uses:** licence terms and attribution requirements
- **Unsuitable uses:** technical behavior or semantics; unrelated product capabilities
- **Licence:** PostgreSQL License (https://www.postgresql.org/about/licence/) — PostgreSQL License is a liberal Open Source licence similar to BSD or MIT; retain copyright and permission notice for copies/substantial portions.
- **Access/review:** accessed 2026-12-17; reviewed 2026-12-17; review by none
- **Review identity:** independent-reviewer:glm-5.3-flash
- **Review reason:** Verified PostgreSQL licence page (accessed 2026-12-17) and attribution obligations.
- **Use:** PostgreSQL project licence terms and attribution requirements for referencing or excerpting PostgreSQL documentation.
- **Caution:** Licence terms are not technical-behavior evidence; consult the source page for full terms.

### [POSTGRES19-PRIVILEGES]
- **URL:** https://www.postgresql.org/docs/19/ddl-priv.html
- **Type:** Primary documentation
- **Authority type:** primary_documentation
- **Evidence quality:** primary
- **Status:** active
- **Legacy:** no
- **Provenance:** source add
- **Subjects:** db
- **APIs:** PostgreSQL, SQL
- **Topics:** privileges, access control, roles, GRANT, REVOKE
- **Implementation:** PostgreSQL
- **Implementation scope:** PostgreSQL 19 object ownership and privilege granting
- **Version scope:** PostgreSQL 19 documentation (19.0, accessed 2026-12-17); re-verify before relying on other major versions
- **Versions:** 19
- **Capabilities:** technical_semantics, implementation_behavior, coverage
- **Suitable uses:** technical explanations within declared subject/API/implementation/version scope; implementation-specific behavior only when implementation and version scope match; coverage mapping
- **Unsuitable uses:** claims outside declared subjects/APIs/implementation/version scope; employer requirements or frequency statistics; performance claims not explicitly scoped to a capable primary source; quantitative claims not explicitly supported by primary evidence; default-value claims without scoped primary evidence; exclusivity claims without scoped primary evidence
- **Licence:** PostgreSQL License (https://www.postgresql.org/about/licence/) — PostgreSQL 19 Documentation, PostgreSQL Global Development Group; PostgreSQL License (BSD/MIT-like); retain the copyright notice for any excerpt.
- **Access/review:** accessed 2026-12-17; reviewed 2026-12-17; review by none
- **Review identity:** independent-reviewer:glm-5.3-flash
- **Review reason:** Verified PostgreSQL 19 primary documentation page (section 5.9 Privileges), URL, version scope, capabilities, and PostgreSQL License attribution.
- **Use:** PostgreSQL 19 primary documentation for privileges: object ownership, GRANT/REVOKE, object privileges, and grant options.
- **Caution:** Applies to PostgreSQL 19 privilege mechanics; application-level access policies and row security are separate topics.

## Maintaining this registry

Sources are authoritative in `state/study.db`. Add or update records with `python3 scripts/study.py source add|update`, review status changes with `source set-status`, validate claims with `source check-claim`, and regenerate `resources.json` and this Markdown view with `source render` (also refreshed by `study.py dashboard`). When a lesson relies on a source, add the source ID to the lesson's Sources section and validate scoped claims against its declared capabilities. Do not copy large excerpts; summarize and attribute. Retain historical citations in old sessions.
