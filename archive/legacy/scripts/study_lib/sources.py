"""Structured source registry: authority, capabilities, lifecycle, claims, and views."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

from .common import atomic_text, load_json, now_utc, parse_aware_time, write_json
from .store import StoreError, canonical_json, data_checksum

SOURCE_SCHEMA_VERSION = 1
AUTHORITY_TYPES = (
    "primary_documentation",
    "primary_standard",
    "authoritative_textbook",
    "peer_reviewed",
    "company_guidance",
    "anecdote",
    "aggregator",
    "curriculum_reference",
    "licence_documentation",
    "reference",
)
EVIDENCE_QUALITIES = ("primary", "company-guidance", "anecdote", "aggregator", "reference")
SOURCE_STATUSES = ("draft", "active", "quarantined", "deprecated", "superseded")
CLAIM_TYPES = (
    "technical_semantics",
    "implementation_behavior",
    "quantitative",
    "default_value",
    "exclusivity",
    "performance",
    "coverage",
    "question_style",
    "company_guidance",
    "interview_experience",
    "learning_science",
    "tooling",
    "licence",
    "curriculum_mapping",
)
GENERIC_IMPLEMENTATIONS = {
    "", "general", "generic", "universal", "all", "platform", "cross-platform",
    "general principles", "unspecified",
}
PRIMARY_AUTHORITY_TYPES = {
    "primary_documentation",
    "primary_standard",
    "authoritative_textbook",
    "peer_reviewed",
    "curriculum_reference",
    "licence_documentation",
}
QUANTITATIVE_AUTHORITIES = {
    "primary_documentation",
    "primary_standard",
    "authoritative_textbook",
    "peer_reviewed",
}
DEFAULT_STALE_AFTER_DAYS = 365

ALLOWED_CAPABILITIES = {
    "aggregator": {"coverage", "question_style"},
    "anecdote": {"coverage", "question_style", "interview_experience"},
    "company_guidance": {"coverage", "question_style", "company_guidance"},
    "curriculum_reference": {"coverage", "curriculum_mapping"},
    "licence_documentation": {"licence", "tooling"},
    "reference": {"coverage"},
    "primary_documentation": {
        "technical_semantics", "implementation_behavior", "quantitative",
        "default_value", "exclusivity", "performance", "coverage", "tooling", "licence",
    },
    "primary_standard": {
        "technical_semantics", "implementation_behavior", "quantitative",
        "default_value", "exclusivity", "performance", "coverage",
    },
    "authoritative_textbook": {
        "technical_semantics", "implementation_behavior", "quantitative",
        "default_value", "exclusivity", "performance", "coverage",
    },
    "peer_reviewed": {
        "technical_semantics", "quantitative", "coverage", "learning_science",
        "default_value", "exclusivity",
    },
}

EVIDENCE_QUALITY_BY_AUTHORITY = {
    "primary_documentation": "primary",
    "primary_standard": "primary",
    "authoritative_textbook": "primary",
    "peer_reviewed": "primary",
    "curriculum_reference": "primary",
    "licence_documentation": "primary",
    "company_guidance": "company-guidance",
    "anecdote": "anecdote",
    "aggregator": "aggregator",
    "reference": "reference",
}

AUTHORITY_LABELS = {
    "primary_documentation": "Primary documentation",
    "primary_standard": "Primary standard",
    "authoritative_textbook": "Authoritative textbook",
    "peer_reviewed": "Peer-reviewed research",
    "company_guidance": "Company guidance",
    "anecdote": "Anecdote",
    "aggregator": "Aggregator",
    "curriculum_reference": "Primary curriculum reference",
    "licence_documentation": "Primary licence documentation",
    "reference": "Reference",
}

DEFAULT_ATTRIBUTION = (
    "Cite the source and author; do not copy large excerpts; consult the source's "
    "own terms before reuse."
)

_DEFAULT_CAPABILITY_BY_AUTHORITY = {
    "primary_documentation": ["technical_semantics", "coverage"],
    "primary_standard": ["technical_semantics", "coverage"],
    "authoritative_textbook": ["technical_semantics", "coverage"],
    "peer_reviewed": ["learning_science", "quantitative", "coverage"],
    "company_guidance": ["company_guidance", "coverage"],
    "anecdote": ["coverage", "question_style", "interview_experience"],
    "aggregator": ["coverage", "question_style"],
    "curriculum_reference": ["curriculum_mapping", "coverage"],
    "licence_documentation": ["licence"],
    "reference": ["coverage"],
}

# Curated migration metadata for every source that existed in the original
# resources.md registry. Original URLs, labels, uses, and cautions are parsed
# directly from the markdown and preserved verbatim.
LEGACY_SOURCE_METADATA = {
    "AMAZON-SDE-TOPICS": {
        "authority_type": "company_guidance",
        "subjects": ["db", "oop", "os", "cn"],
        "apis": [],
        "topics": ["interview topics", "applied knowledge", "object-oriented design", "databases", "operating systems", "internet topics"],
        "implementation": "Amazon",
        "implementation_scope": "Amazon published SDE interview preparation topics",
        "version_scope": "Company guidance current at access date; not a question bank or guarantee",
        "versions": [],
    },
    "GOOGLE-TECHNICAL-PREP": {
        "authority_type": "company_guidance",
        "subjects": ["db", "oop", "os", "cn"],
        "apis": [],
        "topics": ["interview behaviour", "clarifying questions", "reasoning", "testing code", "practice without IDE"],
        "implementation": "Google",
        "implementation_scope": "Google technical internship preparation material",
        "version_scope": "Dated company guidance; use for interview behaviour, not current process details",
        "versions": [],
    },
    "TCS-PRIME-2024": {
        "authority_type": "anecdote",
        "subjects": ["db", "oop"],
        "apis": [],
        "topics": ["joins", "ACID", "aggregates", "OOP pillars", "programming", "projects"],
        "implementation": "TCS",
        "implementation_scope": "Single 2024 campus-placement candidate report",
        "version_scope": "2024 campus report only; not official requirements",
        "versions": ["2024"],
    },
    "INFOSYS-DSE-2022": {
        "authority_type": "anecdote",
        "subjects": ["db", "oop", "os", "cn"],
        "apis": [],
        "topics": ["SQL updates", "joins", "overriding", "inheritance", "scheduling", "Round Robin", "OSI", "network devices"],
        "implementation": "Infosys",
        "implementation_scope": "Single 2022 Digital Specialist Engineer candidate report",
        "version_scope": "2022 individual report only; not current company guidance",
        "versions": ["2022"],
    },
    "MICROSOFT-CORE-2025": {
        "authority_type": "anecdote",
        "subjects": ["db", "oop", "os"],
        "apis": [],
        "topics": ["OOP case study", "data modelling", "virtual memory", "coding"],
        "implementation": "Microsoft",
        "implementation_scope": "Single self-reported internship report",
        "version_scope": "2025 individual report only; not official Microsoft guidance",
        "versions": ["2025"],
    },
    "AMAZON-SDE1-2025": {
        "authority_type": "anecdote",
        "subjects": ["oop"],
        "apis": [],
        "topics": ["machine coding", "class design", "corner cases", "follow-ups"],
        "implementation": "Amazon",
        "implementation_scope": "Single fresher SDE-1 report in India",
        "version_scope": "2025 single loop report; not a universal fresher requirement",
        "versions": ["2025"],
    },
    "ACM-CS2023": {
        "authority_type": "curriculum_reference",
        "subjects": ["db", "oop", "os", "cn"],
        "apis": [],
        "topics": ["data management", "networking and communication", "operating systems", "software development fundamentals", "curriculum outcomes"],
        "implementation": "ACM",
        "implementation_scope": "ACM CS2023 curriculum knowledge areas",
        "version_scope": "ACM CS2023 curriculum; not an interview checklist",
        "versions": ["CS2023"],
    },
    "GFG-CS-CORE": {
        "authority_type": "aggregator",
        "subjects": ["db", "oop", "os", "cn"],
        "apis": [],
        "topics": ["OOP interview coverage", "OS interview coverage", "DBMS interview coverage", "CN interview coverage"],
        "implementation": "GeeksforGeeks",
        "implementation_scope": "Editorial interview-question coverage",
        "version_scope": "Editorial coverage page; not employer statistics",
        "versions": [],
    },
    "GFG-DBMS-QUESTIONS": {
        "authority_type": "aggregator",
        "subjects": ["db"],
        "apis": [],
        "topics": ["relational concepts", "SQL", "normalization", "indexing", "transactions"],
        "implementation": "GeeksforGeeks",
        "implementation_scope": "Editorial DBMS interview-question coverage",
        "version_scope": "Editorial page; verify vendor-specific claims against PostgreSQL documentation",
        "versions": [],
    },
    "GFG-OOP-QUESTIONS": {
        "authority_type": "aggregator",
        "subjects": ["oop"],
        "apis": [],
        "topics": ["OOP coverage", "comparison prompts", "inheritance", "polymorphism"],
        "implementation": "GeeksforGeeks",
        "implementation_scope": "Editorial OOP interview-question coverage",
        "version_scope": "Editorial page mixing languages; use Java/Oracle references for semantics",
        "versions": [],
    },
    "GFG-OS-QUESTIONS": {
        "authority_type": "aggregator",
        "subjects": ["os"],
        "apis": [],
        "topics": ["processes", "scheduling", "synchronization", "deadlock", "memory"],
        "implementation": "GeeksforGeeks",
        "implementation_scope": "Editorial OS interview-question coverage",
        "version_scope": "Editorial page; use OSTEP and OS documentation for explanations",
        "versions": [],
    },
    "GFG-CN-QUESTIONS": {
        "authority_type": "aggregator",
        "subjects": ["cn"],
        "apis": [],
        "topics": ["models", "addressing", "transport", "routing", "application protocols"],
        "implementation": "GeeksforGeeks",
        "implementation_scope": "Editorial computer-networks interview-question coverage",
        "version_scope": "Editorial page; validate protocol behaviour against CNP3, MDN, and RFCs",
        "versions": [],
    },
    "POSTGRES-TUTORIAL": {
        "authority_type": "primary_documentation",
        "subjects": ["db"],
        "apis": ["PostgreSQL", "SQL"],
        "topics": ["relational concepts", "SQL queries", "joins", "aggregates", "advanced SQL", "transactions"],
        "implementation": "PostgreSQL",
        "implementation_scope": "PostgreSQL implementation; not universal SQL behaviour",
        "version_scope": "PostgreSQL current documentation; verify version-specific behaviour against the target major version",
        "versions": ["current"],
        "capabilities": ["technical_semantics", "implementation_behavior", "default_value", "exclusivity", "coverage"],
    },
    "POSTGRES-INDEXES": {
        "authority_type": "primary_documentation",
        "subjects": ["db"],
        "apis": ["PostgreSQL", "SQL"],
        "topics": ["indexing", "planner behaviour", "index maintenance", "performance trade-offs"],
        "implementation": "PostgreSQL",
        "implementation_scope": "PostgreSQL planner and index implementation; not every DBMS",
        "version_scope": "PostgreSQL current documentation; verify version-specific planner behaviour",
        "versions": ["current"],
        "capabilities": ["technical_semantics", "implementation_behavior", "default_value", "exclusivity", "performance", "coverage"],
    },
    "ORACLE-JAVA-OOP": {
        "authority_type": "primary_documentation",
        "subjects": ["oop"],
        "apis": ["Java", "Java SE"],
        "topics": ["objects", "classes", "inheritance", "interfaces", "packages", "overriding", "Java examples"],
        "implementation": "Java SE",
        "implementation_scope": "Java language and Oracle Java tutorials; not other OOP languages",
        "version_scope": "Oracle Java tutorial pages may be conservative about newer Java features; consult Dev.java for newer syntax",
        "versions": ["Java SE tutorials"],
        "capabilities": ["technical_semantics", "implementation_behavior", "default_value", "coverage"],
    },
    "OSTEP": {
        "authority_type": "authoritative_textbook",
        "subjects": ["os"],
        "apis": [],
        "topics": ["virtualization", "concurrency", "persistence", "scheduling", "paging", "memory", "locks", "semaphores", "file systems"],
        "implementation": "general",
        "implementation_scope": "General operating-systems principles; illustrative examples are not an OS-specific implementation reference",
        "version_scope": "Complete textbook beyond the default interview target; link chapters rather than copying them",
        "versions": [],
        "capabilities": ["technical_semantics", "coverage"],
    },
    "CNP3": {
        "authority_type": "authoritative_textbook",
        "subjects": ["cn"],
        "apis": [],
        "topics": ["networking principles", "protocols", "exercises", "HTTP", "DNS", "TLS", "TCP", "UDP", "IP", "routing", "Ethernet", "Wi-Fi"],
        "implementation": "general",
        "implementation_scope": "General networking principles textbook; use RFCs and MDN for specific protocol/implementation semantics",
        "version_scope": "Fourth edition is a draft; use the stable third edition for settled explanations and preserve CC BY attribution",
        "versions": ["3rd edition", "4th edition draft"],
        "capabilities": ["technical_semantics", "coverage"],
        # Preserve the legacy evidence-quality classification for the exact
        # original Type label "Open textbook (CC BY)".
        "evidence_quality": "reference",
    },
    "MDN-HTTP": {
        "authority_type": "primary_documentation",
        "subjects": ["cn"],
        "apis": ["HTTP"],
        "topics": ["HTTP messages", "methods", "status codes", "headers", "caching", "cookies", "HTTPS"],
        "implementation": "HTTP (web platform)",
        "implementation_scope": "Web-platform HTTP documentation; not a generic networking textbook",
        "version_scope": "Web documentation evolves; cite the specific guide used for a lesson",
        "versions": ["HTTP/1.1", "HTTP/2", "HTTP/3"],
        "capabilities": ["technical_semantics", "implementation_behavior", "default_value", "coverage"],
    },
    "RFC-TCP": {
        "authority_type": "primary_standard",
        "subjects": ["cn"],
        "apis": ["TCP"],
        "topics": ["sequence numbers", "acknowledgements", "connections", "reliability", "flow control"],
        "implementation": "TCP",
        "implementation_scope": "TCP protocol semantics as specified by RFC 9293",
        "version_scope": "RFC 9293 (TCP standard); use for verification and deeper reference",
        "versions": ["RFC 9293"],
        "capabilities": ["technical_semantics", "implementation_behavior", "quantitative", "default_value", "exclusivity", "performance", "coverage"],
    },
    "RFC-HTTP": {
        "authority_type": "primary_standard",
        "subjects": ["cn"],
        "apis": ["HTTP"],
        "topics": ["HTTP semantics", "methods", "status codes", "message meaning", "headers"],
        "implementation": "HTTP",
        "implementation_scope": "HTTP semantics as specified by RFC 9110",
        "version_scope": "RFC 9110 (HTTP semantics); HTTP wire formats and versions are covered separately",
        "versions": ["RFC 9110"],
        "capabilities": ["technical_semantics", "implementation_behavior", "quantitative", "default_value", "exclusivity", "performance", "coverage"],
    },
    "DUNLOSKY-2013": {
        "authority_type": "peer_reviewed",
        "subjects": [],
        "apis": [],
        "topics": ["learning science", "practice testing", "distributed practice", "retrieval practice", "spaced practice"],
        "implementation": "general",
        "implementation_scope": "Peer-reviewed review of effective learning techniques",
        "version_scope": "2013 review; does not prescribe this project's exact intervals or interview weights",
        "versions": ["2013 review"],
        "capabilities": ["learning_science", "quantitative", "coverage"],
    },
    "APA-RELEARNING-2015": {
        "authority_type": "peer_reviewed",
        "subjects": [],
        "apis": [],
        "topics": ["learning science", "practice tests", "spaced practice", "successive relearning"],
        "implementation": "general",
        "implementation_scope": "Peer-reviewed practical review of successive relearning",
        "version_scope": "2015 review; project intervals are editable heuristics informed by the principle",
        "versions": ["2015 review"],
        "capabilities": ["learning_science", "quantitative", "coverage"],
    },
    "OPENCODE-SKILLS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["OpenCode skills", ".agents/skills", ".claude/skills"],
        "topics": ["agent compatibility", "skills discovery", "skill metadata"],
        "implementation": "OpenCode",
        "implementation_scope": "OpenCode project skill discovery and permissions",
        "version_scope": "Product documentation current at access date",
        "versions": ["current"],
        "capabilities": ["tooling", "coverage"],
    },
    "CLAUDE-SKILLS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["Claude Code skills", ".claude/skills"],
        "topics": ["agent compatibility", "skills discovery", "skill descriptions"],
        "implementation": "Claude Code",
        "implementation_scope": "Claude Code project skill discovery",
        "version_scope": "Product documentation current at access date",
        "versions": ["current"],
        "capabilities": ["tooling", "coverage"],
    },
    "CODEX-SKILLS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["Codex skills", ".agents/skills", "AGENTS.md"],
        "topics": ["agent compatibility", "skills discovery", "AGENTS.md guidance"],
        "implementation": "Codex",
        "implementation_scope": "Codex repository skill and AGENTS.md discovery",
        "version_scope": "Product documentation current at access date",
        "versions": ["current"],
        "capabilities": ["tooling", "coverage"],
    },
    "ANTIGRAVITY-SKILLS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["Antigravity skills", ".agents/skills", ".agents/AGENTS.md"],
        "topics": ["agent compatibility", "skills discovery", "workspace guidance"],
        "implementation": "Antigravity",
        "implementation_scope": "Antigravity workspace skill and guidance discovery",
        "version_scope": "Product documentation current at access date",
        "versions": ["current"],
        "capabilities": ["tooling", "coverage"],
    },
    "MERMAID-DOCS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["Mermaid"],
        "topics": ["visual libraries", "diagrams", "ER diagrams", "UML class diagrams", "sequence diagrams", "state diagrams", "flow diagrams"],
        "implementation": "Mermaid",
        "implementation_scope": "Mermaid diagram syntax and rendering",
        "version_scope": "Mermaid documentation and repository at access date; retain MIT notice",
        "versions": ["current"],
        "capabilities": ["tooling", "licence"],
    },
    "HIGHLIGHTJS-DOCS": {
        "authority_type": "primary_documentation",
        "subjects": [],
        "apis": ["Highlight.js"],
        "topics": ["visual libraries", "syntax highlighting", "Java", "SQL", "pseudocode"],
        "implementation": "Highlight.js",
        "implementation_scope": "Highlight.js syntax highlighting library",
        "version_scope": "Highlight.js documentation and repository at access date; retain BSD-3-Clause notice",
        "versions": ["current"],
        "capabilities": ["tooling", "licence"],
    },
    "LUCIDE-LICENSE": {
        "authority_type": "licence_documentation",
        "subjects": [],
        "apis": ["Lucide"],
        "topics": ["visual libraries", "SVG icons", "licence", "attribution"],
        "implementation": "Lucide",
        "implementation_scope": "Lucide icon licence terms, including Feather-derived icons",
        "version_scope": "Licence page current at access date",
        "versions": ["current"],
        "capabilities": ["licence", "tooling"],
    },
}

LEGACY_LICENCES = {
    "CNP3": {
        "name": "CC BY",
        "url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution_notes": "Preserve attribution to the authors; the fourth edition is a draft—use the stable third edition for settled explanations.",
    },
    "MERMAID-DOCS": {
        "name": "MIT",
        "url": "https://github.com/mermaid-js/mermaid/blob/develop/LICENSE",
        "attribution_notes": "MIT licence; retain the vendored notice for reused assets.",
    },
    "HIGHLIGHTJS-DOCS": {
        "name": "BSD-3-Clause",
        "url": "https://github.com/highlightjs/highlight.js/blob/main/LICENSE",
        "attribution_notes": "BSD-3-Clause licence; retain the vendored notice for reused assets.",
    },
    "LUCIDE-LICENSE": {
        "name": "ISC",
        "url": "https://lucide.dev/license",
        "attribution_notes": "Selectively copied SVG icons. Lucide uses ISC; specified Feather-derived icons also fall under MIT; preserve the complete applicable notice.",
    },
}


def source_policy(policy: dict | None) -> dict:
    config = (policy or {}).get("sources")
    if not isinstance(config, dict):
        config = {}
    return {
        "schema_version": int(config.get("schema_version", 1) or 1),
        "stale_after_days": int(config.get("stale_after_days", DEFAULT_STALE_AFTER_DAYS)),
        "require_active_for_claim": bool(config.get("require_active_for_claim", True)),
        "require_primary_for_quantitative": bool(config.get("require_primary_for_quantitative", True)),
    }


def evidence_quality_for_authority(authority_type: str) -> str:
    return EVIDENCE_QUALITY_BY_AUTHORITY.get(authority_type, "reference")


def authority_from_legacy_label(label: str) -> str:
    value = (label or "").lower()
    if "anecdote" in value:
        return "anecdote"
    if "company" in value:
        return "company_guidance"
    if "aggregator" in value:
        return "aggregator"
    if "peer-reviewed" in value or "peer reviewed" in value:
        return "peer_reviewed"
    if "curriculum" in value:
        return "curriculum_reference"
    if "licence" in value or "license" in value:
        return "licence_documentation"
    if "standard" in value:
        return "primary_standard"
    if "textbook" in value:
        return "authoritative_textbook"
    if "primary" in value or "documentation" in value or "product" in value or "library" in value:
        return "primary_documentation"
    return "reference"


def _parse_date(value: str | None) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            return date.fromisoformat(raw)
        parsed = parse_aware_time(raw)
        if parsed is None:
            return None
        return parsed.date()
    except ValueError:
        return None


def _valid_date(value: str | None) -> bool:
    return _parse_date(value) is not None


def source_freshness(record: dict, *, as_of: datetime | None = None,
                     policy: dict | None = None) -> dict:
    cfg = source_policy(policy)
    at = as_of or now_utc()
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    today = at.astimezone(timezone.utc).date()
    status = record.get("status")
    reasons: list[str] = []
    if status != "active":
        reasons.append(f"status:{status}")
    reference = record.get("reviewed_at") or record.get("accessed_at")
    reference_date = _parse_date(reference)
    review_by = _parse_date(record.get("review_by"))
    age_days = (today - reference_date).days if reference_date else None
    if review_by is not None and today > review_by:
        reasons.append("review_by_passed")
    if age_days is not None and age_days > cfg["stale_after_days"]:
        reasons.append(f"age_exceeds_{cfg['stale_after_days']}_days")
    if reference_date is None:
        reasons.append("missing_date")
    return {
        "fresh": not reasons,
        "stale": bool(reasons),
        "reasons": reasons,
        "age_days": age_days,
        "reference_date": reference,
        "review_by": record.get("review_by"),
        "status_usable": status == "active",
    }


def _unique_strings(value, field: str, errors: list[str], *, allow_empty: bool = True) -> list[str]:
    if value is None:
        value = []
    if not isinstance(value, list):
        errors.append(f"{field} must be a list of strings")
        return []
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{field} entries must be non-empty strings")
            continue
        cleaned = item.strip()
        if cleaned not in result:
            result.append(cleaned)
    if not allow_empty and not result:
        errors.append(f"{field} must be a non-empty list")
    return result


def _nonempty_text(record: dict, field: str, errors: list[str]) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field} must be a non-empty string")
        return ""
    return value


def validate_source_record(record: object, *, known_ids: set[str] | None = None,
                           subject_ids: set[str] | None = None,
                           as_of: datetime | None = None,
                           policy: dict | None = None,
                           check_freshness: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["source record must be an object"]
    source_id = record.get("id")
    if not isinstance(source_id, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", source_id):
        errors.append("id must be an uppercase stable source ID (letters, digits, hyphens)")
        label = str(source_id or "<source>")
    else:
        label = source_id
    if record.get("schema_version") != SOURCE_SCHEMA_VERSION:
        errors.append(f"{label}: schema_version must be {SOURCE_SCHEMA_VERSION}")
    authority_type = record.get("authority_type")
    if authority_type not in AUTHORITY_TYPES:
        errors.append(f"{label}: invalid authority_type {authority_type!r}")
    else:
        expected_quality = evidence_quality_for_authority(authority_type)
        allowed_qualities = {expected_quality}
        if authority_type == "authoritative_textbook":
            # Legacy registries classified "Open textbook (CC BY)" as a
            # general reference; preserve that label during migration.
            allowed_qualities.add("reference")
        if record.get("evidence_quality") not in allowed_qualities:
            allowed_text = expected_quality if len(allowed_qualities) == 1 else f"{expected_quality!r} or 'reference'"
            errors.append(
                f"{label}: evidence_quality must be {allowed_text} for {authority_type}"
            )
    _nonempty_text(record, "authority_label", errors)
    status = record.get("status")
    if status not in SOURCE_STATUSES:
        errors.append(f"{label}: invalid status {status!r}")

    urls = record.get("urls")
    if not isinstance(urls, list) or not urls:
        errors.append(f"{label}: urls must be a non-empty list")
        urls = []
    else:
        for url in urls:
            if not isinstance(url, str) or not re.match(r"^https?://", url.strip()):
                errors.append(f"{label}: invalid URL {url!r}")
    if not isinstance(record.get("use"), str) or not str(record.get("use")).strip():
        errors.append(f"{label}: use must be a non-empty string")
    if not isinstance(record.get("caution"), str):
        errors.append(f"{label}: caution must be a string")
    for field in ("implementation", "implementation_scope", "version_scope"):
        _nonempty_text(record, field, errors)
    topics = _unique_strings(record.get("topics"), f"{label}: topics", errors, allow_empty=False)
    _unique_strings(record.get("apis"), f"{label}: apis", errors)
    subjects = _unique_strings(record.get("subjects"), f"{label}: subjects", errors)
    if subject_ids is not None:
        unknown_subjects = [subject for subject in subjects if subject not in subject_ids]
        if unknown_subjects:
            errors.append(f"{label}: unknown subject(s): {', '.join(unknown_subjects)}")
    _unique_strings(record.get("versions"), f"{label}: versions", errors)
    capabilities = _unique_strings(
        record.get("capabilities"), f"{label}: capabilities", errors, allow_empty=False
    )
    _unique_strings(record.get("suitable_uses"), f"{label}: suitable_uses", errors, allow_empty=False)
    _unique_strings(record.get("unsuitable_uses"), f"{label}: unsuitable_uses", errors, allow_empty=False)

    if authority_type in ALLOWED_CAPABILITIES:
        forbidden = sorted(set(capabilities) - ALLOWED_CAPABILITIES[authority_type])
        if forbidden:
            errors.append(
                f"{label}: {authority_type} cannot declare capability(ies): {', '.join(forbidden)}"
            )
    unknown_capabilities = sorted(set(capabilities) - set(CLAIM_TYPES))
    if unknown_capabilities:
        errors.append(f"{label}: unknown capability(ies): {', '.join(unknown_capabilities)}")

    implementation = str(record.get("implementation") or "").strip()
    concrete_implementation = implementation.casefold() not in GENERIC_IMPLEMENTATIONS
    versions = record.get("versions") if isinstance(record.get("versions"), list) else []
    evidence_quality = record.get("evidence_quality")
    if "implementation_behavior" in capabilities and not concrete_implementation:
        errors.append(
            f"{label}: implementation_behavior requires a concrete implementation scope, not {implementation!r}"
        )
    if "quantitative" in capabilities:
        if evidence_quality != "primary" or authority_type not in QUANTITATIVE_AUTHORITIES:
            errors.append(
                f"{label}: quantitative capability requires primary evidence (standard/documentation/textbook/peer review)"
            )
    for capability in ("default_value", "exclusivity"):
        if capability in capabilities:
            if evidence_quality != "primary" or authority_type not in QUANTITATIVE_AUTHORITIES:
                errors.append(f"{label}: {capability} capability requires appropriately scoped primary evidence")
            if not concrete_implementation or not versions:
                errors.append(
                    f"{label}: {capability} requires concrete implementation and version scope metadata"
                )
    if "performance" in capabilities:
        if evidence_quality != "primary" or authority_type not in {
            "primary_documentation", "primary_standard", "peer_reviewed",
        }:
            errors.append(f"{label}: performance capability requires primary evidence")
        if not concrete_implementation or not versions:
            errors.append(
                f"{label}: performance capability requires a concrete implementation and version scope"
            )

    licence = record.get("licence")
    if not isinstance(licence, dict):
        errors.append(f"{label}: licence must be an object")
    else:
        if not isinstance(licence.get("name"), str) or not licence["name"].strip():
            errors.append(f"{label}: licence.name must be a non-empty string")
        if licence.get("url") is not None:
            if not isinstance(licence.get("url"), str) or not re.match(r"^https?://", licence["url"]):
                errors.append(f"{label}: licence.url must be an http(s) URL or null")
        if not isinstance(licence.get("attribution_notes"), str) or not licence["attribution_notes"].strip():
            errors.append(f"{label}: licence.attribution_notes must be a non-empty string")
    if not _valid_date(record.get("accessed_at")):
        errors.append(f"{label}: accessed_at must be YYYY-MM-DD or an aware ISO timestamp")
    for field in ("reviewed_at", "review_by"):
        value = record.get(field)
        if value is not None and not _valid_date(value):
            errors.append(f"{label}: {field} must be YYYY-MM-DD or an aware ISO timestamp or null")
    reviewed = _parse_date(record.get("reviewed_at"))
    review_by = _parse_date(record.get("review_by"))
    if reviewed and review_by and review_by < reviewed:
        errors.append(f"{label}: review_by must not be before reviewed_at")
    if status == "active" and not record.get("legacy"):
        for field in ("review_identity", "review_reason", "reviewed_at"):
            if not record.get(field):
                errors.append(f"{label}: non-legacy active source requires {field}")
    if status == "superseded":
        target = record.get("superseded_by")
        if not isinstance(target, str) or not target.strip():
            errors.append(f"{label}: superseded source requires superseded_by")
        elif target == source_id:
            errors.append(f"{label}: superseded_by cannot reference itself")
        elif known_ids is not None and target not in known_ids:
            errors.append(f"{label}: superseded_by references unknown source {target}")
    elif record.get("superseded_by") is not None:
        target = record.get("superseded_by")
        if isinstance(target, str) and target.strip():
            if target == source_id:
                errors.append(f"{label}: superseded_by cannot reference itself")
            elif known_ids is not None and target not in known_ids:
                errors.append(f"{label}: superseded_by references unknown source {target}")
        else:
            errors.append(f"{label}: superseded_by must be a source ID string or null")

    conflicts = record.get("conflicts")
    if not isinstance(conflicts, list):
        errors.append(f"{label}: conflicts must be a list")
    else:
        seen_conflicts = set()
        for item in conflicts:
            if not isinstance(item, dict):
                errors.append(f"{label}: conflict entry must be an object")
                continue
            target = item.get("source_id")
            if not isinstance(target, str) or not target.strip():
                errors.append(f"{label}: conflict source_id is required")
                continue
            if target == source_id:
                errors.append(f"{label}: source cannot conflict with itself")
            if known_ids is not None and target not in known_ids:
                errors.append(f"{label}: conflict references unknown source {target}")
            if target in seen_conflicts:
                errors.append(f"{label}: duplicate conflict with {target}")
            seen_conflicts.add(target)
            if not isinstance(item.get("scope"), str) or not item["scope"].strip():
                errors.append(f"{label}: conflict with {target} requires a scope")
            if not isinstance(item.get("resolution"), str) or not item["resolution"].strip():
                errors.append(f"{label}: conflict with {target} requires a resolution")
            preferred = item.get("preferred")
            if preferred is not None and preferred not in {source_id, target}:
                errors.append(f"{label}: conflict preferred must be {source_id} or {target}")

    provenance = record.get("provenance")
    if not isinstance(provenance, dict) or not provenance:
        errors.append(f"{label}: provenance must be a non-empty object")
    legacy = record.get("legacy")
    if not isinstance(legacy, bool):
        errors.append(f"{label}: legacy must be a boolean")

    if check_freshness and status == "active" and not errors:
        freshness = source_freshness(record, as_of=as_of, policy=policy)
        if freshness["stale"]:
            errors.append(
                f"{label}: source is stale ({', '.join(freshness['reasons'])}); "
                "refresh accessed/reviewed dates or review_by with source update"
            )
    return errors


def validate_source_registry(records: list[dict], *, subject_ids: set[str] | None = None,
                             as_of: datetime | None = None,
                             policy: dict | None = None,
                             check_freshness: bool = False) -> list[str]:
    errors: list[str] = []
    ids = [record.get("id") for record in records if isinstance(record, dict)]
    duplicates = sorted({item for item in ids if ids.count(item) > 1})
    for duplicate in duplicates:
        errors.append(f"duplicate source id: {duplicate}")
    known = {item for item in ids if isinstance(item, str)}
    for record in records:
        errors.extend(validate_source_record(
            record, known_ids=known, subject_ids=subject_ids,
            as_of=as_of, policy=policy, check_freshness=check_freshness,
        ))
    # Evaluate at least one mutual conflict category per pair.
    return errors


def _is_generic_implementation(value: str | None) -> bool:
    return str(value or "").strip().casefold() in GENERIC_IMPLEMENTATIONS


def _claim_source_errors(source: dict, requirements: dict, *, as_of: datetime,
                         policy: dict) -> list[str]:
    errors: list[str] = []
    source_id = source.get("id")
    claim_type = requirements.get("claim_type")
    authority_type = source.get("authority_type")
    capabilities = set(source.get("capabilities") or [])
    if claim_type not in CLAIM_TYPES:
        return [f"claim_type must be one of: {', '.join(CLAIM_TYPES)}"]
    if source.get("status") != "active":
        errors.append(f"{source_id}: source status is {source.get('status')!r}, not active")
    allowed_for_authority = ALLOWED_CAPABILITIES.get(authority_type, set())
    if claim_type not in capabilities:
        errors.append(
            f"{source_id}: {authority_type} source does not declare capability {claim_type!r}; "
            f"declared capabilities: {', '.join(sorted(capabilities)) or 'none'}"
        )
    elif claim_type not in allowed_for_authority:
        errors.append(
            f"{source_id}: authority type {authority_type!r} cannot support capability {claim_type!r}"
        )
    freshness = source_freshness(source, as_of=as_of, policy=policy)
    if not freshness["fresh"]:
        errors.append(
            f"{source_id}: source is stale ({', '.join(freshness['reasons'])})"
        )
    subject = requirements.get("subject")
    if subject:
        subjects = [str(item).casefold() for item in (source.get("subjects") or [])]
        if subject.casefold() not in subjects:
            errors.append(
                f"{source_id}: subject scope does not cover {subject!r} "
                f"(covered: {', '.join(source.get('subjects') or []) or 'none'})"
            )
    topic = requirements.get("topic")
    if topic:
        topics = [str(item).casefold() for item in (source.get("topics") or [])]
        topic_key = str(topic).casefold()
        if not any(topic_key == item or topic_key in item or item in topic_key for item in topics):
            errors.append(
                f"{source_id}: topic scope does not cover {topic!r}"
            )
    api = requirements.get("api")
    api_version = requirements.get("api_version")
    apis = [str(item).casefold() for item in (source.get("apis") or [])]
    if api:
        api_key = str(api).casefold()
        if not any(api_key == item or api_key in item or item in api_key for item in apis):
            errors.append(f"{source_id}: API scope does not cover {api!r}")
    implementation = requirements.get("implementation")
    implementation_version = requirements.get("implementation_version")
    source_impl = str(source.get("implementation") or "")
    if implementation:
        impl_key = str(implementation).casefold()
        source_key = source_impl.casefold()
        if _is_generic_implementation(source_impl):
            errors.append(
                f"{source_id}: generic source ({source_impl!r}) cannot prove "
                f"implementation-specific claim for {implementation!r}"
            )
        elif not (
            impl_key == source_key
            or impl_key in source_key
            or source_key in impl_key
        ):
            errors.append(
                f"{source_id}: implementation scope {source_impl!r} does not cover {implementation!r}"
            )
    versions = [str(item).casefold() for item in (source.get("versions") or [])]
    for version_field, version_value, label in (
        ("api_version", api_version, "API version"),
        ("implementation_version", implementation_version, "implementation version"),
    ):
        if version_value:
            key = str(version_value).casefold()
            if not any(key == item or key in item for item in versions):
                errors.append(
                    f"{source_id}: {label} scope does not include {version_value!r} "
                    f"(declared: {', '.join(source.get('versions') or []) or 'none'})"
                )
    if claim_type == "quantitative":
        if source.get("evidence_quality") != "primary":
            errors.append(f"{source_id}: quantitative claims require primary evidence")
    if claim_type == "performance":
        if source.get("evidence_quality") != "primary":
            errors.append(f"{source_id}: performance claims require primary evidence")
        if not any(requirements.get(key) for key in (
            "api", "api_version", "implementation", "implementation_version",
        )):
            errors.append(
                f"{source_id}: performance claims require explicit API/implementation/version scope"
            )
    if claim_type == "default_value":
        if source.get("evidence_quality") != "primary":
            errors.append(f"{source_id}: default-value claims require primary evidence")
        if not versions and _is_generic_implementation(source_impl):
            errors.append(f"{source_id}: default-value claims require implementation/version scope")
    if claim_type == "exclusivity":
        if source.get("evidence_quality") != "primary":
            errors.append(f"{source_id}: exclusivity claims require primary evidence")
        if not versions and _is_generic_implementation(source_impl):
            errors.append(f"{source_id}: exclusivity claims require implementation/version scope")
    return errors


def evaluate_claim_support(sources_by_id: dict[str, dict], requirements: dict,
                           source_ids: list[str], *, as_of: datetime | None = None,
                           policy: dict | None = None) -> dict:
    """Evaluate whether cited registered sources support a scoped claim.

    Source-ID existence alone is never evidence: each cited source must be
    active, fresh, declare the claim capability, and match the claimed
    subject/API/implementation/version/topic scope. Declared conflicts cannot
    both support one claim.
    """

    at = as_of or now_utc()
    errors: list[str] = []
    source_results: list[dict] = []
    if not isinstance(requirements, dict):
        requirements = {}
    claim_type = requirements.get("claim_type")
    if claim_type not in CLAIM_TYPES:
        errors.append(f"claim_type must be one of: {', '.join(CLAIM_TYPES)}")
    if isinstance(source_ids, str):
        source_ids = [source_ids]
    ids = []
    for item in source_ids or []:
        if isinstance(item, str) and item.strip() and item.strip() not in ids:
            ids.append(item.strip())
    if not ids:
        errors.append("claim requires at least one source id")
    missing = [source_id for source_id in ids if source_id not in sources_by_id]
    for source_id in missing:
        errors.append(f"unknown source {source_id}")
    for source_id in ids:
        source = sources_by_id.get(source_id)
        if source is None:
            continue
        source_errors = _claim_source_errors(
            source, requirements, as_of=at, policy=policy or {}
        )
        freshness = source_freshness(source, as_of=at, policy=policy or {})
        source_results.append({
            "id": source_id,
            "supported": not source_errors,
            "errors": source_errors,
            "authority_type": source.get("authority_type"),
            "evidence_quality": source.get("evidence_quality"),
            "capabilities": list(source.get("capabilities") or []),
            "freshness": freshness,
        })
        errors.extend(source_errors)
    # Conflicting active sources cannot jointly prove one claim.
    for index, first_id in enumerate(ids):
        first = sources_by_id.get(first_id)
        if not isinstance(first, dict):
            continue
        for second_id in ids[index + 1:]:
            second = sources_by_id.get(second_id)
            if not isinstance(second, dict):
                continue
            conflict = next((
                item for item in (first.get("conflicts") or [])
                if isinstance(item, dict) and item.get("source_id") == second_id
            ), None)
            if conflict is None:
                conflict = next((
                    item for item in (second.get("conflicts") or [])
                    if isinstance(item, dict) and item.get("source_id") == first_id
                ), None)
            if conflict is not None:
                errors.append(
                    f"conflicting sources {first_id} and {second_id} cited for one claim "
                    f"(scope: {conflict.get('scope')!r}; resolution: {conflict.get('resolution')!r})"
                )
    return {
        "schema_version": 1,
        "supported": not errors,
        "claim": dict(requirements),
        "source_ids": ids,
        "missing_sources": missing,
        "sources": source_results,
        "errors": errors,
        "conflict_checked": True,
    }


def _default_suitable_uses(authority_type: str, capabilities: list[str]) -> list[str]:
    if authority_type == "aggregator":
        return ["coverage discovery", "question prompt ideas"]
    if authority_type == "anecdote":
        return ["coverage discovery", "interview question style", "candidate-reported topics"]
    if authority_type == "company_guidance":
        return ["official stated evaluation criteria", "coverage"]
    if authority_type == "curriculum_reference":
        return ["curriculum coverage and learning outcomes"]
    if authority_type == "peer_reviewed":
        return ["learning-science evidence within the review scope", "practice design rationale"]
    if authority_type == "licence_documentation":
        return ["licence terms and attribution requirements"]
    if authority_type == "reference":
        return ["coverage pointers only"]
    result = ["technical explanations within declared subject/API/implementation/version scope"]
    if "implementation_behavior" in capabilities:
        result.append("implementation-specific behavior only when implementation and version scope match")
    if "default_value" in capabilities:
        result.append("default-value statements with explicit implementation/version scope")
    if "exclusivity" in capabilities:
        result.append("exclusivity statements with explicit implementation/version scope")
    if "performance" in capabilities:
        result.append("performance statements with explicit implementation/version scope")
    if "quantitative" in capabilities:
        result.append("quantitative statements within the cited primary source scope")
    if "tooling" in capabilities:
        result.append("tooling and configuration behavior within product scope")
    if "licence" in capabilities:
        result.append("licence and attribution metadata")
    if "coverage" in capabilities:
        result.append("coverage mapping")
    return result


def _default_unsuitable_uses(authority_type: str, capabilities: list[str]) -> list[str]:
    if authority_type == "aggregator":
        return [
            "technical semantics", "implementation behavior",
            "quantitative, default-value, exclusivity, or performance claims",
            "employer requirements or frequency statistics",
        ]
    if authority_type == "anecdote":
        return [
            "technical truth", "implementation semantics",
            "company requirements or frequency percentages",
            "quantitative, default-value, exclusivity, or performance claims",
        ]
    if authority_type == "company_guidance":
        return [
            "technical semantics or implementation behavior",
            "guaranteed interview format or frequency statistics",
            "quantitative, default-value, exclusivity, or performance claims",
        ]
    if authority_type == "curriculum_reference":
        return [
            "detailed implementation semantics without a technical source",
            "employer requirements or frequency statistics",
            "quantitative, performance, default-value, or exclusivity claims",
        ]
    if authority_type == "peer_reviewed":
        return [
            "technical CS implementation behavior",
            "employer-specific cutoffs or exact project intervals unless supported",
            "claims beyond the reviewed study scope",
        ]
    if authority_type == "licence_documentation":
        return ["technical behavior or semantics", "unrelated product capabilities"]
    if authority_type == "reference":
        return ["technical truth or implementation behavior", "quantitative claims"]
    result = [
        "claims outside declared subjects/APIs/implementation/version scope",
        "employer requirements or frequency statistics",
    ]
    if "implementation_behavior" not in capabilities:
        result.append("OS/implementation-specific behavior without a scoped implementation source")
    if "performance" not in capabilities:
        result.append("performance claims not explicitly scoped to a capable primary source")
    if "quantitative" not in capabilities:
        result.append("quantitative claims not explicitly supported by primary evidence")
    if "default_value" not in capabilities:
        result.append("default-value claims without scoped primary evidence")
    if "exclusivity" not in capabilities:
        result.append("exclusivity claims without scoped primary evidence")
    return result


def _extract_legacy_access_date(text: str) -> str:
    match = re.search(r"Accessed\s+\*\*(\d{4}-\d{2}-\d{2})\*\*", text)
    return match.group(1) if match else now_utc().date().isoformat()


def parse_resource_markdown(text: str) -> list[dict]:
    """Parse legacy or generated resources.md into raw entry dictionaries."""

    entries: list[dict] = []
    headers = list(re.finditer(r"(?m)^### \[([A-Z0-9-]+)\]\s*$", text))
    sections = list(re.finditer(r"(?m)^## (.+?)\s*$", text))
    for index, match in enumerate(headers):
        source_id = match.group(1)
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[match.end():end]
        next_section = re.search(r"(?m)^## ", block)
        if next_section:
            block = block[: next_section.start()]
        section_name = ""
        for heading in sections:
            if heading.start() < match.start():
                section_name = heading.group(1).strip()
            else:
                break
        fields: dict[str, str] = {}
        field_values: dict[str, list[str]] = {}
        for field in re.finditer(r"(?m)^- \*\*([^*]+):\*\*\s*(.*)$", block):
            label = field.group(1).strip()
            value = field.group(2).strip()
            fields[label] = value
            field_values.setdefault(label, []).append(value)
        entries.append({
            "id": source_id,
            "section": section_name,
            "fields": fields,
            "field_values": field_values,
            "raw": block,
        })
    return entries


def _split_urls(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s+and\s+", value or "") if part.strip()]


def _legacy_licence(source_id: str, authority_label: str) -> dict:
    if source_id in LEGACY_LICENCES:
        return dict(LEGACY_LICENCES[source_id])
    match = re.search(r"\(([^)]+)\)", authority_label or "")
    name = "unspecified"
    url = None
    notes = DEFAULT_ATTRIBUTION
    if match:
        candidate = match.group(1).strip()
        if any(token in candidate.lower() for token in ("cc", "mit", "bsd", "isc", "apache", "gpl", "licen", "licen")):
            name = candidate
    return {"name": name, "url": url, "attribution_notes": notes}


def _legacy_fallback_subjects(use: str, caution: str, section: str) -> list[str]:
    text = f"{use} {caution} {section}".lower()
    subjects: list[str] = []
    if any(token in text for token in ("database", "dbms", "sql", "relational", "transaction", "acid", "normal")):
        subjects.append("db")
    if any(token in text for token in ("oop", "object", "java", "class", "inheritance", "interface", "overrid")):
        subjects.append("oop")
    if any(token in text for token in ("operating system", "process", "scheduling", "memory", "page", "deadlock", "file system")):
        subjects.append("os")
    if any(token in text for token in ("network", "tcp", "http", "dns", "tls", "protocol", "osi", "routing", "packet")):
        subjects.append("cn")
    return subjects


def _split_md_list(value: str) -> list[str]:
    if not isinstance(value, str):
        return []
    cleaned = value.strip()
    if not cleaned or cleaned.casefold() == "none":
        return []
    return [part.strip() for part in cleaned.split(",") if part.strip()]


def _parse_rendered_licence(value: str) -> dict:
    match = re.match(r"^(.*?)(?: \((https?://[^)]+)\))? — (.*)$", value or "")
    if match:
        name = match.group(1).strip() or "unspecified"
        url = match.group(2)
        notes = match.group(3).strip()
    else:
        name = (value or "").strip() or "unspecified"
        url = None
        notes = DEFAULT_ATTRIBUTION
    return {"name": name, "url": url, "attribution_notes": notes or DEFAULT_ATTRIBUTION}


def _parse_rendered_access(value: str, accessed_default: str):
    match = re.match(r"^accessed (.*?); reviewed (.*?); review by (.*)$", value or "")
    if not match:
        return accessed_default, None, None
    accessed = match.group(1).strip() or accessed_default
    reviewed_raw = match.group(2).strip()
    review_by_raw = match.group(3).strip()
    reviewed = None if reviewed_raw in {"none", ""} or reviewed_raw.startswith("legacy migration") else reviewed_raw
    review_by = None if review_by_raw in {"none", ""} else review_by_raw
    return accessed, reviewed, review_by


def _parse_rendered_conflict(value: str) -> dict | None:
    raw = value or ""
    preferred = None
    pref_match = re.search(r"\s*\[preferred: ([A-Z0-9-]+)\]\s*$", raw)
    if pref_match:
        preferred = pref_match.group(1)
        raw = raw[:pref_match.start()]
    match = re.match(r"^(.*?) \((.*)\) — (.*)$", raw)
    if not match:
        return None
    item = {
        "source_id": match.group(1).strip(),
        "scope": match.group(2).strip(),
        "resolution": match.group(3).strip(),
    }
    if preferred:
        item["preferred"] = preferred
    return item


def record_from_legacy_entry(entry: dict, *, access_date: str) -> dict:
    source_id = entry["id"]
    fields = entry["fields"]
    field_values = entry.get("field_values") or {key: [value] for key, value in fields.items()}
    if "Authority type" in fields:
        # Parse the generated structured Markdown view back into a record so the
        # human-readable view is also a lossless round-trip representation.
        accessed, reviewed, review_by = _parse_rendered_access(
            fields.get("Access/review", ""), fields.get("Accessed") or access_date
        )
        conflicts = []
        for raw_conflict in field_values.get("Conflict", []):
            parsed_conflict = _parse_rendered_conflict(raw_conflict)
            if parsed_conflict is not None:
                conflicts.append(parsed_conflict)
        legacy_value = fields.get("Legacy", "no").strip().casefold() in {"yes", "true", "1"}
        superseded_by = fields.get("Superseded by")
        if isinstance(superseded_by, str) and not superseded_by.strip():
            superseded_by = None
        return {
            "schema_version": SOURCE_SCHEMA_VERSION,
            "id": source_id,
            "title": fields.get("Title", ""),
            "section": entry.get("section") or "Technical learning references",
            "authority_type": fields.get("Authority type", ""),
            "authority_label": fields.get("Type", ""),
            "evidence_quality": fields.get("Evidence quality", ""),
            "urls": _split_urls(fields.get("URL", "")),
            "use": fields.get("Use", ""),
            "caution": fields.get("Caution", ""),
            "accessed_at": accessed,
            "reviewed_at": reviewed,
            "review_by": review_by,
            "review_identity": fields.get("Review identity") or None,
            "review_reason": fields.get("Review reason") or None,
            "status": fields.get("Status") or "active",
            "legacy": legacy_value,
            "subjects": _split_md_list(fields.get("Subjects", "")),
            "apis": _split_md_list(fields.get("APIs", "")),
            "topics": _split_md_list(fields.get("Topics", "")),
            "implementation": fields.get("Implementation", "general"),
            "implementation_scope": fields.get("Implementation scope", ""),
            "version_scope": fields.get("Version scope", ""),
            "versions": _split_md_list(fields.get("Versions", "")),
            "capabilities": _split_md_list(fields.get("Capabilities", "")),
            "suitable_uses": [
                part.strip() for part in fields.get("Suitable uses", "").split(";") if part.strip()
            ],
            "unsuitable_uses": [
                part.strip() for part in fields.get("Unsuitable uses", "").split(";") if part.strip()
            ],
            "licence": _parse_rendered_licence(fields.get("Licence", "")),
            "conflicts": conflicts,
            "superseded_by": superseded_by,
            "provenance": {
                "origin": fields.get("Provenance") or "resources.md",
                "section": entry.get("section") or "",
            },
        }
    authority_label = fields.get("Type", "") or fields.get("Authority type", "")
    metadata = dict(LEGACY_SOURCE_METADATA.get(source_id, {}))
    authority_type = metadata.get("authority_type") or fields.get("Authority type") or authority_from_legacy_label(authority_label)
    if authority_type not in AUTHORITY_TYPES:
        authority_type = "reference"
    use = fields.get("Use", "")
    caution = fields.get("Caution", "")
    topics = metadata.get("topics")
    if not topics:
        tokens = [
            token.strip().lower()
            for token in re.split(r"[,;]", use)
            if token.strip()
        ]
        topics = tokens[:8] or ["general reference"]
    licence = metadata.get("licence") or _legacy_licence(source_id, authority_label)
    if metadata.get("licence"):
        licence = dict(metadata["licence"])
    capabilities = list(metadata.get("capabilities") or _DEFAULT_CAPABILITY_BY_AUTHORITY.get(authority_type, ["coverage"]))
    record = {
        "schema_version": SOURCE_SCHEMA_VERSION,
        "id": source_id,
        "title": metadata.get("title", ""),
        "section": entry.get("section") or "Technical learning references",
        "authority_type": authority_type,
        "authority_label": authority_label or AUTHORITY_LABELS.get(authority_type, authority_type),
        "evidence_quality": fields.get("Evidence quality") or metadata.get("evidence_quality") or evidence_quality_for_authority(authority_type),
        "urls": _split_urls(fields.get("URL", "")),
        "use": use,
        "caution": caution,
        "accessed_at": fields.get("Accessed") or access_date,
        "reviewed_at": fields.get("Reviewed") or None,
        "review_by": fields.get("Review by") or None,
        "review_identity": None,
        "review_reason": None,
        "status": fields.get("Status") or "active",
        "legacy": True,
        "subjects": list(metadata.get("subjects", _legacy_fallback_subjects(use, caution, entry.get("section") or ""))),
        "apis": list(metadata.get("apis", [])),
        "topics": list(topics),
        "implementation": metadata.get("implementation", "general"),
        "implementation_scope": metadata.get(
            "implementation_scope",
            "General reference scope; implementation-specific behavior requires a scoped primary source",
        ),
        "version_scope": metadata.get("version_scope", "Unspecified edition; verify against current primary documentation"),
        "versions": list(metadata.get("versions", [])),
        "capabilities": capabilities,
        "suitable_uses": list(metadata.get("suitable_uses") or _default_suitable_uses(authority_type, capabilities)),
        "unsuitable_uses": list(metadata.get("unsuitable_uses") or _default_unsuitable_uses(authority_type, capabilities)),
        "licence": licence,
        "conflicts": list(metadata.get("conflicts", [])),
        "superseded_by": metadata.get("superseded_by"),
        "provenance": {
            "origin": metadata.get("provenance_origin", "resources.md"),
            "section": entry.get("section") or "",
        },
    }
    return record


def parse_resources_markdown_records(text: str) -> list[dict]:
    access_date = _extract_legacy_access_date(text)
    entries = parse_resource_markdown(text)
    return [record_from_legacy_entry(entry, access_date=access_date) for entry in entries]


def parse_resources_json_document(document: object) -> list[dict]:
    if not isinstance(document, dict):
        raise ValueError("resources.json must contain a JSON object")
    if document.get("schema_version") != SOURCE_SCHEMA_VERSION:
        raise ValueError(f"resources.json schema_version must be {SOURCE_SCHEMA_VERSION}")
    records = document.get("sources")
    if not isinstance(records, list):
        raise ValueError("resources.json sources must be a list")
    normalized = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("resources.json source entry must be an object")
        normalized.append(json.loads(json.dumps(record)))
    return normalized


def load_legacy_source_records(root: Path) -> tuple[list[dict], str]:
    root = Path(root)
    json_path = root / "resources.json"
    if json_path.exists():
        records = parse_resources_json_document(load_json(json_path))
        return records, "resources.json"
    md_path = root / "resources.md"
    if md_path.exists():
        records = parse_resources_markdown_records(md_path.read_text(encoding="utf-8"))
        return records, "resources.md"
    return [], "missing"


def export_sources_document(records: list[dict]) -> dict:
    return {"schema_version": SOURCE_SCHEMA_VERSION, "sources": records}


def _render_list(values: list[str]) -> str:
    return ", ".join(values) if values else "none"


EVIDENCE_RULES_TEXT = """- **Primary:** official documentation, standards, curricula, peer-reviewed research, or authoritative textbooks. Use for technical claims.
- **Company guidance:** official hiring guidance. Use for stated evaluation criteria, not to infer a guaranteed interview format.
- **Anecdote:** an individual candidate report. Use to discover possible topics and follow-up styles; never generalize it into company policy or a frequency percentage.
- **Aggregator:** editorial question bank. Use for coverage ideas; verify technical claims against primary references.
- No source found supports universal “60% Interview Ready / 80% Prepared” company cutoffs. This project's levels are observable assessment rubrics, not employer-published thresholds.
- **Structured capabilities:** each entry's authority type, capabilities, scope, licence, dates, and conflicts live in `state/study.db` and are exported to `resources.json`; query them with `python3 scripts/study.py source list --json`. Source-ID existence is not proof: quantitative, default-value, exclusivity, and performance claims require appropriately scoped primary evidence with the matching capability."""


def render_resources_markdown(records: list[dict]) -> str:
    lines = [
        "# Resources and provenance",
        "",
        "**Read this file before creating or modifying learning content.** Cite entries by their stable source IDs. This file is generated from the authoritative source registry in `state/study.db`; manage sources with `python3 scripts/study.py source ...` and regenerate with `python3 scripts/study.py source render`. Do not hand-edit it.",
        "",
    ]
    access_dates = sorted({
        str(record.get("accessed_at")) for record in records if record.get("accessed_at")
    })
    if len(access_dates) == 1:
        lines.append(f"Accessed **{access_dates[0]}** unless noted otherwise.")
    else:
        lines.append("Accessed dates are recorded per source below.")
    lines.extend(["", "## Evidence rules", "", EVIDENCE_RULES_TEXT, ""])
    sections: list[str] = []
    by_section: dict[str, list[dict]] = {}
    for record in records:
        section = record.get("section") or "Technical learning references"
        if section not in by_section:
            by_section[section] = []
            sections.append(section)
        by_section[section].append(record)
    for section in sections:
        lines.extend([f"## {section}", ""])
        for record in by_section[section]:
            lines.append(f"### [{record['id']}]")
            if record.get("title"):
                lines.append(f"- **Title:** {record.get('title')}")
            lines.append(f"- **URL:** {' and '.join(record.get('urls') or [])}")
            lines.append(f"- **Type:** {record.get('authority_label') or record.get('authority_type')}")
            lines.append(f"- **Authority type:** {record.get('authority_type')}")
            lines.append(f"- **Evidence quality:** {record.get('evidence_quality')}")
            lines.append(f"- **Status:** {record.get('status')}")
            lines.append(f"- **Legacy:** {'yes' if record.get('legacy') else 'no'}")
            lines.append(f"- **Provenance:** {(record.get('provenance') or {}).get('origin') or 'resources.md'}")
            lines.append(f"- **Subjects:** {_render_list(record.get('subjects') or [])}")
            lines.append(f"- **APIs:** {_render_list(record.get('apis') or [])}")
            lines.append(f"- **Topics:** {_render_list(record.get('topics') or [])}")
            lines.append(f"- **Implementation:** {record.get('implementation')}")
            lines.append(f"- **Implementation scope:** {record.get('implementation_scope')}")
            lines.append(f"- **Version scope:** {record.get('version_scope')}")
            lines.append(f"- **Versions:** {_render_list(record.get('versions') or [])}")
            lines.append(f"- **Capabilities:** {_render_list(record.get('capabilities') or [])}")
            lines.append(f"- **Suitable uses:** {'; '.join(record.get('suitable_uses') or [])}")
            lines.append(f"- **Unsuitable uses:** {'; '.join(record.get('unsuitable_uses') or [])}")
            licence = record.get("licence") or {}
            licence_url = f" ({licence.get('url')})" if licence.get("url") else ""
            lines.append(
                f"- **Licence:** {licence.get('name') or 'unspecified'}{licence_url} — "
                f"{licence.get('attribution_notes') or DEFAULT_ATTRIBUTION}"
            )
            review = record.get("reviewed_at") or ("legacy migration (not separately dated)" if record.get("legacy") else "none")
            lines.append(
                f"- **Access/review:** accessed {record.get('accessed_at')}; reviewed {review}; "
                f"review by {record.get('review_by') or 'none'}"
            )
            if record.get("review_identity"):
                lines.append(f"- **Review identity:** {record['review_identity']}")
            if record.get("review_reason"):
                lines.append(f"- **Review reason:** {record['review_reason']}")
            for conflict in record.get("conflicts") or []:
                preferred = (
                    f" [preferred: {conflict['preferred']}]" if conflict.get("preferred") else ""
                )
                lines.append(
                    f"- **Conflict:** {conflict.get('source_id')} ({conflict.get('scope')}) — "
                    f"{conflict.get('resolution')}{preferred}"
                )
            if record.get("superseded_by"):
                lines.append(f"- **Superseded by:** {record['superseded_by']}")
            lines.append(f"- **Use:** {record.get('use')}")
            if record.get("caution"):
                lines.append(f"- **Caution:** {record.get('caution')}")
            lines.append("")
    lines.extend([
        "## Maintaining this registry",
        "",
        "Sources are authoritative in `state/study.db`. Add or update records with `python3 scripts/study.py source add|update`, review status changes with `source set-status`, validate claims with `source check-claim`, and regenerate `resources.json` and this Markdown view with `source render` (also refreshed by `study.py dashboard`). When a lesson relies on a source, add the source ID to the lesson's Sources section and validate scoped claims against its declared capabilities. Do not copy large excerpts; summarize and attribute. Retain historical citations in old sessions.",
        "",
    ])
    return "\n".join(lines)


def build_source_record(*, source_id: str, authority_type: str, urls: list[str],
                        use: str, caution: str = "", authority_label: str | None = None,
                        section: str = "Custom sources", subjects: list[str] | None = None,
                        apis: list[str] | None = None, topics: list[str] | None = None,
                        implementation: str = "general",
                        implementation_scope: str = "",
                        version_scope: str = "unspecified",
                        versions: list[str] | None = None,
                        capabilities: list[str] | None = None,
                        suitable_uses: list[str] | None = None,
                        unsuitable_uses: list[str] | None = None,
                        licence: dict | None = None,
                        accessed_at: str | None = None, reviewed_at: str | None = None,
                        review_by: str | None = None, status: str = "draft",
                        review_identity: str | None = None, review_reason: str | None = None,
                        conflicts: list[dict] | None = None,
                        superseded_by: str | None = None,
                        provenance_origin: str = "source add") -> dict:
    if authority_type not in AUTHORITY_TYPES:
        raise ValueError(f"authority_type must be one of: {', '.join(AUTHORITY_TYPES)}")
    caps = list(capabilities) if capabilities else list(_DEFAULT_CAPABILITY_BY_AUTHORITY.get(authority_type, ["coverage"]))
    impl = implementation or "general"
    if not implementation_scope:
        if impl.casefold() in GENERIC_IMPLEMENTATIONS:
            implementation_scope = "General scope; implementation-specific behavior requires a scoped primary source"
        else:
            implementation_scope = f"{impl} implementation scope; do not generalize outside it"
    licence_record = dict(licence) if isinstance(licence, dict) else {}
    licence_record.setdefault("name", "unspecified")
    licence_record.setdefault("url", None)
    licence_record.setdefault("attribution_notes", DEFAULT_ATTRIBUTION)
    record = {
        "schema_version": SOURCE_SCHEMA_VERSION,
        "id": source_id.strip(),
        "title": "",
        "section": section or "Custom sources",
        "authority_type": authority_type,
        "authority_label": authority_label or AUTHORITY_LABELS.get(authority_type, authority_type),
        "evidence_quality": evidence_quality_for_authority(authority_type),
        "urls": [str(url).strip() for url in urls or [] if str(url).strip()],
        "use": use,
        "caution": caution,
        "accessed_at": accessed_at or now_utc().date().isoformat(),
        "reviewed_at": reviewed_at,
        "review_by": review_by,
        "review_identity": review_identity,
        "review_reason": review_reason,
        "status": status,
        "legacy": False,
        "subjects": list(subjects or []),
        "apis": list(apis or []),
        "topics": list(topics or ["general reference"]),
        "implementation": impl,
        "implementation_scope": implementation_scope,
        "version_scope": version_scope or "unspecified",
        "versions": list(versions or []),
        "capabilities": list(dict.fromkeys(caps)),
        "suitable_uses": list(suitable_uses or _default_suitable_uses(authority_type, caps)),
        "unsuitable_uses": list(unsuitable_uses or _default_unsuitable_uses(authority_type, caps)),
        "licence": licence_record,
        "conflicts": list(conflicts or []),
        "superseded_by": superseded_by,
        "provenance": {"origin": provenance_origin, "section": section or "Custom sources"},
    }
    return record


def append_source_to_store_conn(conn, record: dict, position: int | None = None) -> None:
    """Insert or update one source row using raw SQL on an open transaction connection."""

    timestamp = now_utc().isoformat(timespec="seconds").replace("+00:00", "Z")
    existing = conn.execute(
        "SELECT position, created_at FROM sources WHERE source_id = ?", (record["id"],)
    ).fetchone()
    if existing is not None:
        position = existing["position"] if not isinstance(existing, tuple) else existing[0]
        created_at = existing["created_at"] if not isinstance(existing, tuple) else existing[1]
    else:
        if position is None:
            row = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 AS next FROM sources").fetchone()
            position = int(row[0] if isinstance(row, tuple) else row["next"])
        created_at = timestamp
    payload = canonical_json(record)
    conn.execute(
        "INSERT INTO sources(source_id, position, authority_type, evidence_quality, status, accessed_at, "
        "reviewed_at, review_by, implementation, license_name, legacy, data, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source_id) DO UPDATE SET position=excluded.position, authority_type=excluded.authority_type, "
        "evidence_quality=excluded.evidence_quality, status=excluded.status, accessed_at=excluded.accessed_at, "
        "reviewed_at=excluded.reviewed_at, review_by=excluded.review_by, "
        "implementation=excluded.implementation, license_name=excluded.license_name, legacy=excluded.legacy, "
        "data=excluded.data, updated_at=excluded.updated_at",
        (
            record["id"], position, record.get("authority_type"), record.get("evidence_quality"),
            record.get("status"), record.get("accessed_at"), record.get("reviewed_at"),
            record.get("review_by"), record.get("implementation"),
            (record.get("licence") or {}).get("name"), 1 if record.get("legacy") else 0,
            payload, created_at, timestamp,
        ),
    )
    for table, column, values in (
        ("source_subjects", "subject_id", record.get("subjects") or []),
        ("source_apis", "api", record.get("apis") or []),
        ("source_topics", "topic", record.get("topics") or []),
        ("source_capabilities", "capability", record.get("capabilities") or []),
    ):
        conn.execute(f"DELETE FROM {table} WHERE source_id = ?", (record["id"],))
        for index, value in enumerate(values):
            conn.execute(
                f"INSERT INTO {table}(source_id, position, {column}) VALUES (?, ?, ?)",
                (record["id"], index, str(value)),
            )


def backfill_sources_conn(conn, root: Path) -> int:
    """Populate the v6 sources table from legacy resources.json/resources.md."""

    existing = conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()
    count = int(existing[0] if isinstance(existing, tuple) else existing["n"])
    if count > 0:
        return 0
    records, _kind = load_legacy_source_records(Path(root))
    if not records:
        return 0
    ids = {record.get("id") for record in records if isinstance(record, dict)}
    subject_ids = None
    try:
        doc_row = conn.execute("SELECT data FROM documents WHERE name = 'curriculum'").fetchone()
        if doc_row is not None:
            curriculum = json.loads(doc_row[0] if isinstance(doc_row, tuple) else doc_row["data"])
            subject_ids = {subject.get("id") for subject in curriculum.get("subjects", [])}
    except Exception:
        subject_ids = None
    errors = validate_source_registry(records, subject_ids=subject_ids)
    if errors:
        raise StoreError("source registry migration failed: " + "; ".join(errors[:10]))
    for position, record in enumerate(records):
        append_source_to_store_conn(conn, record, position=position)
    return len(records)


def import_missing_sources_tx(tx, root: Path) -> dict:
    """Ensure legacy sources exist in an import transaction, returning counts/differences."""

    records, kind = load_legacy_source_records(Path(root))
    curriculum_doc = tx.get_document("curriculum")
    subject_ids = (
        {subject.get("id") for subject in curriculum_doc.get("subjects", [])}
        if isinstance(curriculum_doc, dict) else None
    )
    known_ids = {record.get("id") for record in records if isinstance(record, dict)}
    validation_errors = []
    for record in records:
        validation_errors.extend(validate_source_record(
            record, known_ids=known_ids, subject_ids=subject_ids,
        ))
    if validation_errors:
        raise StoreError("source registry import failed: " + "; ".join(validation_errors[:10]))
    existing = {record["id"]: record for record in tx.list_sources()}
    inserted = 0
    skipped = 0
    differences: list[dict] = []
    for position, record in enumerate(records):
        existing_record = existing.get(record["id"])
        if existing_record is None:
            tx.save_source(record, position=position)
            inserted += 1
            existing[record["id"]] = record
        elif existing_record != record:
            differences.append({
                "area": "source",
                "id": record["id"],
                "kind": "changed",
                "detail": "legacy source differs from database; retained database version",
            })
        else:
            skipped += 1
    for source_id in existing:
        if source_id not in {record["id"] for record in records}:
            differences.append({
                "area": "source",
                "id": source_id,
                "kind": "db_only",
                "detail": "database contains a source absent from the legacy input",
            })
    return {
        "inserted": inserted,
        "skipped": skipped,
        "differences": differences,
        "source_input": kind,
    }


class SourceMixin:
    # -- repository helpers ---------------------------------------------
    def _source_repo(self):
        return self._active_tx if self._active_tx is not None else self.store

    def _source_records(self) -> list[dict]:
        repo = self._source_repo()
        if hasattr(repo, "list_sources"):
            return repo.list_sources()
        return []

    def _source_map(self) -> dict[str, dict]:
        return {record["id"]: record for record in self._source_records()}

    def _subject_ids(self) -> set[str]:
        subjects = set()
        for subject in self.curriculum.get("subjects", []):
            if isinstance(subject.get("id"), str):
                subjects.add(subject["id"])
        return subjects or {"db", "oop", "os", "cn"}

    def list_sources(self, *, subject: str | None = None, topic: str | None = None,
                     api: str | None = None, capability: str | None = None,
                     authority_type: str | None = None, status: str | None = None,
                     stale: bool | None = None, as_of: datetime | None = None) -> list[dict]:
        if authority_type is not None and authority_type not in AUTHORITY_TYPES:
            raise ValueError(f"authority type must be one of: {', '.join(AUTHORITY_TYPES)}")
        if status is not None and status not in SOURCE_STATUSES:
            raise ValueError(f"source status must be one of: {', '.join(SOURCE_STATUSES)}")
        if capability is not None and capability not in CLAIM_TYPES:
            raise ValueError(f"capability must be one of: {', '.join(CLAIM_TYPES)}")
        at = as_of or now_utc()
        result = []
        for record in self._source_records():
            freshness = source_freshness(record, as_of=at, policy=self.policy)
            if subject and subject not in (record.get("subjects") or []):
                continue
            if authority_type and record.get("authority_type") != authority_type:
                continue
            if status and record.get("status") != status:
                continue
            if capability and capability not in (record.get("capabilities") or []):
                continue
            if topic:
                needle = topic.casefold()
                haystack = " ".join(str(item) for item in (record.get("topics") or [])).casefold()
                if needle not in haystack:
                    continue
            if api:
                needle = api.casefold()
                apis = " ".join(str(item) for item in (record.get("apis") or [])).casefold()
                impl = str(record.get("implementation") or "").casefold()
                if needle not in apis and needle not in impl:
                    continue
            if stale is not None and bool(freshness["stale"]) != stale:
                continue
            result.append({**record, "freshness": freshness, "stale": freshness["stale"]})
        return result

    def get_source(self, source_id: str) -> dict | None:
        repo = self._source_repo()
        record = repo.get_source(source_id)
        if record is None:
            return None
        return record

    def show_source(self, source_id: str) -> dict:
        record = self.get_source(source_id)
        if record is None:
            raise ValueError(f"unknown source {source_id}")
        return {**record, "freshness": source_freshness(record, policy=self.policy)}

    def source_links(self) -> dict[str, str]:
        return {
            record["id"]: (record.get("urls") or [""])[0]
            for record in self._source_records()
        }

    def source_ids(self) -> set[str]:
        return set(self._source_map())

    def active_source_ids(self) -> set[str]:
        return {
            record["id"] for record in self._source_records()
            if record.get("status") == "active"
        }

    def _next_source_position(self) -> int:
        records = self._source_records()
        return len(records)

    def _validate_registry_with(self, records: list[dict], *, check_freshness: bool = False) -> None:
        errors = validate_source_registry(
            records, subject_ids=self._subject_ids(), as_of=now_utc(),
            policy=self.policy, check_freshness=check_freshness,
        )
        if errors:
            raise ValueError("; ".join(errors[:20]))

    def add_source(self, record: dict, *, request_id: str | None = None) -> dict:
        if not isinstance(record, dict):
            raise ValueError("source record must be an object")
        source_id = record.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("source id is required")
        record = json.loads(json.dumps(record))
        record.setdefault("schema_version", SOURCE_SCHEMA_VERSION)
        record.setdefault("legacy", False)
        record.setdefault("provenance", {"origin": "source add", "section": record.get("section") or "Custom sources"})
        record.setdefault("conflicts", [])
        if isinstance(record.get("conflicts"), list):
            for conflict in record["conflicts"]:
                if isinstance(conflict, dict):
                    target = conflict.get("source_id")
                    known = self._source_map()
                    if isinstance(target, str) and target in known:
                        target_record = json.loads(json.dumps(known[target]))
                        reverse = [
                            item for item in (target_record.get("conflicts") or [])
                            if isinstance(item, dict) and item.get("source_id") == source_id
                        ]
                        if not reverse:
                            target_record.setdefault("conflicts", []).append({
                                "source_id": source_id,
                                "scope": conflict.get("scope"),
                                "resolution": conflict.get("resolution"),
                            })
                            record.setdefault("_reverse_conflict_updates", {})[target] = target_record

        def operation():
            existing = self._active_tx.get_source(source_id)
            if existing is not None:
                raise ValueError(f"source {source_id} already exists; use source update")
            reverse_updates = record.pop("_reverse_conflict_updates", {})
            records = self._source_records() + [record]
            for target_id, target_record in reverse_updates.items():
                records = [target_record if item.get("id") == target_id else item for item in records]
            # Validate combined registry including symmetric conflict updates.
            known_ids = {item.get("id") for item in records}
            errors = []
            for item in records:
                errors.extend(validate_source_record(
                    item, known_ids=known_ids, subject_ids=self._subject_ids(),
                    as_of=now_utc(), policy=self.policy,
                ))
            if errors:
                raise ValueError("; ".join(errors[:20]))
            saved = self._active_tx.save_source(record, position=len(records) - 1)
            for target_id, target_record in reverse_updates.items():
                self._active_tx.save_source(target_record)
            self.log_activity(
                None, "source_add", f"Source added: {source_id} ({record.get('status')})", [],
                {"source_id": source_id, "status": record.get("status"),
                 "authority_type": record.get("authority_type"),
                 "capabilities": record.get("capabilities") or []},
            )
            if hasattr(self, "_invalidate_knowledge_packs_after_source_change"):
                self._invalidate_knowledge_packs_after_source_change()
            self._mark_dirty("sources")
            return saved

        return self._mutate("source_add", operation, request_id=request_id)

    def update_source(self, source_id: str, changes: dict, *, request_id: str | None = None) -> dict:
        if not isinstance(changes, dict):
            raise ValueError("source changes must be an object")
        if "id" in changes and changes["id"] != source_id:
            raise ValueError("source id cannot be changed")
        allowed = {
            "title", "section", "authority_type", "authority_label", "urls", "use",
            "caution", "accessed_at", "reviewed_at", "review_by", "status",
            "subjects", "apis", "topics", "implementation", "implementation_scope",
            "version_scope", "versions", "capabilities", "suitable_uses",
            "unsuitable_uses", "licence", "conflicts", "superseded_by",
            "review_identity", "review_reason",
        }
        unknown_fields = sorted(set(changes) - allowed)
        if unknown_fields:
            raise ValueError(f"unknown source field(s): {', '.join(unknown_fields)}")

        def operation():
            existing = self._active_tx.get_source(source_id)
            if existing is None:
                raise ValueError(f"unknown source {source_id}")
            record = json.loads(json.dumps(existing))
            for key, value in changes.items():
                if key in {"subjects", "apis", "topics", "versions", "capabilities",
                           "suitable_uses", "unsuitable_uses", "urls"} and isinstance(value, list):
                    record[key] = list(value)
                else:
                    record[key] = value
            if "authority_type" in changes:
                record["evidence_quality"] = evidence_quality_for_authority(record["authority_type"])
                if "authority_label" not in changes:
                    record["authority_label"] = AUTHORITY_LABELS.get(record["authority_type"], record["authority_type"])
            reverse_updates = {}
            if "conflicts" in changes and isinstance(record.get("conflicts"), list):
                known = self._source_map()
                new_targets = {
                    conflict.get("source_id")
                    for conflict in record["conflicts"]
                    if isinstance(conflict, dict) and isinstance(conflict.get("source_id"), str)
                }
                for existing_id, existing_record in known.items():
                    if existing_id == source_id:
                        continue
                    target_record = json.loads(json.dumps(existing_record))
                    conflicts = target_record.get("conflicts")
                    if not isinstance(conflicts, list):
                        continue
                    filtered = [
                        item for item in conflicts
                        if not (isinstance(item, dict) and item.get("source_id") == source_id)
                    ]
                    changed = filtered != conflicts
                    target_record["conflicts"] = filtered
                    if existing_id in new_targets:
                        target_record.setdefault("conflicts", []).append({
                            "source_id": source_id,
                            "scope": next(
                                (c.get("scope") for c in record["conflicts"]
                                 if isinstance(c, dict) and c.get("source_id") == existing_id),
                                "",
                            ),
                            "resolution": next(
                                (c.get("resolution") for c in record["conflicts"]
                                 if isinstance(c, dict) and c.get("source_id") == existing_id),
                                "",
                            ),
                        })
                        changed = True
                    if changed:
                        reverse_updates[existing_id] = target_record
            records = [record if item.get("id") == source_id else item for item in self._source_records()]
            for target_id, target_record in reverse_updates.items():
                records = [target_record if item.get("id") == target_id else item for item in records]
            known_ids = {item.get("id") for item in records}
            errors = []
            for item in records:
                errors.extend(validate_source_record(
                    item, known_ids=known_ids, subject_ids=self._subject_ids(),
                    as_of=now_utc(), policy=self.policy,
                ))
            if errors:
                raise ValueError("; ".join(errors[:20]))
            saved = self._active_tx.save_source(record)
            for target_id, target_record in reverse_updates.items():
                self._active_tx.save_source(target_record)
            self.log_activity(
                None, "source_update", f"Source updated: {source_id}", [],
                {"source_id": source_id, "changed_fields": sorted(changes),
                 "status": record.get("status")},
            )
            if hasattr(self, "_invalidate_knowledge_packs_after_source_change"):
                self._invalidate_knowledge_packs_after_source_change()
            self._mark_dirty("sources")
            return saved

        return self._mutate("source_update", operation, request_id=request_id)

    def set_source_status(self, source_id: str, status: str, reviewer: str, reason: str,
                          *, superseded_by: str | None = None,
                          request_id: str | None = None) -> dict:
        if status not in SOURCE_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(SOURCE_STATUSES)}")
        if not isinstance(reviewer, str) or not reviewer.strip():
            raise ValueError("reviewer identity is required")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason is required")

        def operation():
            existing = self._active_tx.get_source(source_id)
            if existing is None:
                raise ValueError(f"unknown source {source_id}")
            record = json.loads(json.dumps(existing))
            previous = record.get("status")
            record["status"] = status
            record["review_identity"] = reviewer.strip()
            record["review_reason"] = reason.strip()
            record["reviewed_at"] = now_utc().date().isoformat()
            if status == "superseded":
                if not isinstance(superseded_by, str) or not superseded_by.strip():
                    raise ValueError("superseded status requires superseded_by source id")
                if superseded_by == source_id:
                    raise ValueError("source cannot supersede itself")
                if self._active_tx.get_source(superseded_by) is None:
                    raise ValueError(f"unknown superseded_by source {superseded_by}")
                record["superseded_by"] = superseded_by
            elif superseded_by is not None:
                record["superseded_by"] = superseded_by
            records = [record if item.get("id") == source_id else item for item in self._source_records()]
            known_ids = {item.get("id") for item in records}
            errors = []
            for item in records:
                errors.extend(validate_source_record(
                    item, known_ids=known_ids, subject_ids=self._subject_ids(),
                    as_of=now_utc(), policy=self.policy,
                ))
            if errors:
                raise ValueError("; ".join(errors[:20]))
            saved = self._active_tx.save_source(record)
            self.log_activity(
                None, "source_status",
                f"Source {source_id} status {previous} -> {status}",
                [], {"source_id": source_id, "previous_status": previous,
                     "status": status, "reviewer": reviewer.strip(), "reason": reason.strip()},
            )
            if hasattr(self, "_invalidate_knowledge_packs_after_source_change"):
                self._invalidate_knowledge_packs_after_source_change()
            self._mark_dirty("sources")
            return saved

        return self._mutate("source_status", operation, request_id=request_id)

    def import_sources(self, document: dict, *, merge: bool = False,
                       request_id: str | None = None) -> dict:
        records = parse_resources_json_document(document)

        def operation():
            existing = {record["id"]: record for record in self._source_records()}
            merged: list[dict] = list(existing.values()) if merge else []
            by_id = {record["id"]: record for record in merged}
            for record in records:
                record = json.loads(json.dumps(record))
                record.setdefault("schema_version", SOURCE_SCHEMA_VERSION)
                if "provenance" not in record:
                    record["provenance"] = {"origin": "resources.json", "section": record.get("section") or "Custom sources"}
                by_id[record["id"]] = record
            merged = list(by_id.values())
            if not merge:
                # Preserve legacy-file order when replacing with resources.json.
                merged = records
            known = {record["id"] for record in merged}
            errors = []
            for record in merged:
                errors.extend(validate_source_record(
                    record, known_ids=known, subject_ids=self._subject_ids(),
                    as_of=now_utc(), policy=self.policy,
                ))
            if errors:
                raise ValueError("; ".join(errors[:20]))
            if not merge:
                new_ids = {record["id"] for record in merged}
                for existing_id in list(existing):
                    if existing_id not in new_ids:
                        self._active_tx.delete_source(existing_id)
            for position, record in enumerate(merged):
                self._active_tx.save_source(record, position=position)
            self.log_activity(
                None, "source_import",
                f"Imported {len(records)} source record(s) from resources.json",
                [], {"count": len(records), "merge": bool(merge)},
            )
            if hasattr(self, "_invalidate_knowledge_packs_after_source_change"):
                self._invalidate_knowledge_packs_after_source_change()
            self._mark_dirty("sources")
            return export_sources_document(merged)

        return self._mutate("source_import", operation, request_id=request_id)

    def check_claim(self, requirements: dict, source_ids: list[str], *,
                    as_of: datetime | None = None) -> dict:
        if not isinstance(requirements, dict):
            raise ValueError("claim requirements must be an object")
        if isinstance(source_ids, str):
            source_ids = [source_ids]
        result = evaluate_claim_support(
            self._source_map(), requirements, list(source_ids or []),
            as_of=as_of or now_utc(), policy=self.policy,
        )
        return result

    def validate_sources(self, *, check_freshness: bool = True) -> list[str]:
        records = self._source_records()
        errors = validate_source_registry(
            records, subject_ids=self._subject_ids(), as_of=now_utc(),
            policy=self.policy, check_freshness=check_freshness,
        )
        by_id = {record.get("id"): record for record in records if isinstance(record, dict)}
        # Curriculum references must be active, subject-scoped, and capable of coverage.
        for subject in self.curriculum.get("subjects", []):
            subject_id = subject.get("id")
            for topic in subject.get("topics", []):
                for subtopic in topic.get("subtopics", []):
                    for source_id in subtopic.get("source_ids", []):
                        source = by_id.get(source_id)
                        if source is None:
                            continue  # curriculum.validate reports unknown IDs
                        if source.get("status") != "active":
                            errors.append(
                                f"{subtopic.get('id')}: source {source_id} is {source.get('status')!r}, not active"
                            )
                        else:
                            support = evaluate_claim_support(
                                by_id, {"claim_type": "coverage", "subject": subject_id},
                                [source_id], as_of=now_utc(), policy=self.policy,
                            )
                            if not support["supported"]:
                                errors.append(
                                    f"{subtopic.get('id')}: source {source_id} is not coverage-scoped "
                                    f"for subject {subject_id}: {'; '.join(support['errors'])}"
                                )
        # Generated structured view freshness/parity when files are present.
        json_path = self.root / "resources.json"
        md_path = self.root / "resources.md"
        expected_doc = export_sources_document(records)
        if json_path.exists():
            try:
                current = load_json(json_path)
            except Exception as error:
                errors.append(f"resources.json is unreadable: {error}")
            else:
                if current != expected_doc:
                    errors.append(
                        "resources.json is stale or differs from state/study.db; "
                        "run: python3 scripts/study.py source render"
                    )
            if md_path.exists():
                current_md = md_path.read_text(encoding="utf-8")
                generated_md = "generated from the authoritative source registry" in current_md
                if json_path.exists() or generated_md:
                    expected_md = render_resources_markdown(records)
                    if current_md != expected_md:
                        errors.append(
                            "resources.md is stale or differs from state/study.db; "
                            "run: python3 scripts/study.py source render"
                        )
            elif json_path.exists():
                errors.append(
                    "resources.md is missing while resources.json exists; "
                    "run: python3 scripts/study.py source render"
                )
        return errors

    def check_source_views(self, *, as_of: datetime | None = None) -> dict:
        records = self._source_records()
        expected_doc = export_sources_document(records)
        expected_md = render_resources_markdown(records)
        json_path = self.root / "resources.json"
        md_path = self.root / "resources.md"
        json_ok = json_path.is_file() and load_json(json_path) == expected_doc
        md_ok = md_path.is_file() and md_path.read_text(encoding="utf-8") == expected_md
        registry_errors = validate_source_registry(
            records, subject_ids=self._subject_ids(), as_of=as_of or now_utc(),
            policy=self.policy, check_freshness=False,
        )
        stale_sources = [
            {"id": record["id"], "freshness": source_freshness(record, as_of=as_of or now_utc(), policy=self.policy)}
            for record in records
            if source_freshness(record, as_of=as_of or now_utc(), policy=self.policy)["stale"]
        ]
        return {
            "ok": json_ok and md_ok and not registry_errors,
            "resources_json": {"path": "resources.json", "fresh": json_ok},
            "resources_md": {"path": "resources.md", "fresh": md_ok},
            "registry_errors": registry_errors,
            "stale_sources": stale_sources,
            "count": len(records),
        }

    def render_sources(self, *, write_json_file: bool = True) -> list[Path]:
        records = self._source_records()
        document = export_sources_document(records)
        markdown = render_resources_markdown(records)
        written: list[Path] = []
        if write_json_file:
            json_path = self.root / "resources.json"
            write_json(json_path, document)
            written.append(json_path)
        md_path = self.root / "resources.md"
        atomic_text(md_path, markdown)
        written.append(md_path)
        return written
