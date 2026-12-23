window.PROJECT_HEALTH_DATA = {
  "affected": {
    "subjects": {
      "cn": 3
    },
    "targets": {
      "cn.foundations.models": 3
    },
    "topics": {
      "cn.foundations": 3
    }
  },
  "affected_subjects": {
    "cn": 3
  },
  "affected_targets": {
    "cn.foundations.models": 3
  },
  "agent_tool_reliability": {
    "artifact_test_failure_rate": {
      "denominator": 8,
      "numerator": 0,
      "value": 0.0
    },
    "artifact_tests": {
      "denominator": 8,
      "failed": 0,
      "missing": 8,
      "not_run": 0,
      "passed": 0,
      "skipped": 0,
      "total": 8
    },
    "definitions": {
      "artifact_test_failure_rate": "Artifacts with failed test evidence / all recorded artifacts (missing evidence counted in denominator).",
      "tool_failure_events": "Canonical tool_failure health events (failed artifact test evidence or validated operational tool failure writers).",
      "verification_failure_rate": "Verification runs with failed/automated_failed/rejected status / all verification runs."
    },
    "tool_failure_events": 0,
    "verification_failure_events": 3,
    "verification_failure_rate": {
      "denominator": 3,
      "numerator": 3,
      "value": 1.0
    },
    "verification_runs": {
      "failed": 3,
      "passed": 0,
      "total": 3
    }
  },
  "audience": "maintainer",
  "frequency": {
    "by_severity": {
      "high": 3,
      "info": 0,
      "low": 0,
      "medium": 0
    },
    "by_status": {
      "failed": 3
    },
    "by_type": {
      "assessment_override": 0,
      "claim_or_content_rejected": 0,
      "learner_overload": 0,
      "prerequisite_repair": 0,
      "scope_preview": 0,
      "session_overrun": 0,
      "technical_correction": 0,
      "tool_failure": 0,
      "verification_failure": 3
    },
    "total": 3
  },
  "learner_facing": false,
  "links": {
    "artifacts": [],
    "corrections": [],
    "knowledge_packs": [],
    "sessions": [
      {
        "health_event_count": 3,
        "id": "20261218-181245-6dab62",
        "mode": "revise",
        "path": "sessions/2026/12/20261218-181245-6dab62.json",
        "status": "active",
        "targets": [
          "cn.foundations.models"
        ]
      }
    ],
    "sources": [],
    "verification_runs": [
      {
        "created_at": "2026-12-18T18:52:56Z",
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "override": false,
        "session_id": "20261218-181245-6dab62",
        "status": "automated_failed",
        "verification_id": "ver-8342c60fcffa",
        "verified": false
      },
      {
        "created_at": "2026-12-18T18:40:45Z",
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "override": false,
        "session_id": "20261218-181245-6dab62",
        "status": "automated_failed",
        "verification_id": "ver-a27e0293a820",
        "verified": false
      },
      {
        "created_at": "2026-12-18T18:40:13Z",
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "override": false,
        "session_id": "20261218-181245-6dab62",
        "status": "automated_failed",
        "verification_id": "ver-dc23d32d9bec",
        "verified": false
      }
    ]
  },
  "notes": {
    "non_punitive": "Maintainer-facing operational diagnostics only. Health metrics never modify learner mastery, confidence, review scheduling, scores, or assessment counts, and tool/agent failures are never framed as learner weaknesses.",
    "retention": "Operational/project-health event history is retained in authoritative SQLite indefinitely by default with no automatic deletion; records store structured metadata/identifiers/short summaries only (no raw learner answers, transcripts, secrets, or large source excerpts)."
  },
  "quarantined_content": {
    "by_target": {
      "cn.foundations.models": 46,
      "db.foundations.purpose": 24,
      "db.foundations.relational": 25,
      "oop.foundations.abstraction": 26,
      "oop.foundations.encapsulation": 20,
      "oop.foundations.objects": 17,
      "os.foundations.role": 46,
      "os.foundations.system-calls": 17,
      "os.processes.context": 21,
      "os.processes.ipc": 25,
      "os.processes.states": 18,
      "os.processes.threads": 8
    },
    "by_type": {
      "artifact": 8,
      "flashcard": 67,
      "glossary_term": 178,
      "note": 40
    },
    "legacy": 293,
    "non_legacy": 0,
    "total": 293
  },
  "recent_events": [
    {
      "backfilled": true,
      "data": {
        "backfill_source": "verification_runs",
        "backfilled": true,
        "dedupe_key": "verification_failure:ver-dc23d32d9bec",
        "failed_checks": [
          "knowledge_pack_grounding"
        ],
        "health_event": true,
        "links": {
          "artifacts": [],
          "content_ids": [],
          "correction_ids": [],
          "event_ids": [],
          "finding_ids": [],
          "pack_ids": [],
          "sessions": [
            "20261218-181245-6dab62"
          ],
          "source_ids": [],
          "subjects": [],
          "targets": [
            "cn.foundations.models"
          ],
          "verification_ids": [
            "ver-dc23d32d9bec"
          ]
        },
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "origin": "backfill",
        "reviewer_decision": null,
        "schema_version": 1,
        "session_id": "20261218-181245-6dab62",
        "severity": "high",
        "status": "failed",
        "verification_id": "ver-dc23d32d9bec",
        "verification_status": "automated_failed"
      },
      "dedupe_key": "verification_failure:ver-dc23d32d9bec",
      "event_id": "dfa2f81ee6d4",
      "links": {
        "artifacts": [],
        "content_ids": [],
        "correction_ids": [],
        "event_ids": [],
        "finding_ids": [],
        "pack_ids": [],
        "sessions": [
          "20261218-181245-6dab62"
        ],
        "source_ids": [],
        "subjects": [],
        "targets": [
          "cn.foundations.models"
        ],
        "verification_ids": [
          "ver-dc23d32d9bec"
        ]
      },
      "message": "Backfilled verification failure ver-dc23d32d9bec: automated_failed",
      "mode": "standalone",
      "origin": "backfill",
      "session_id": null,
      "severity": "high",
      "status": "failed",
      "subjects": [
        "cn"
      ],
      "targets": [
        "cn.foundations.models"
      ],
      "timestamp": "2026-12-18T18:40:13Z",
      "type": "verification_failure"
    },
    {
      "backfilled": true,
      "data": {
        "backfill_source": "verification_runs",
        "backfilled": true,
        "dedupe_key": "verification_failure:ver-a27e0293a820",
        "failed_checks": [
          "knowledge_pack_grounding"
        ],
        "health_event": true,
        "links": {
          "artifacts": [],
          "content_ids": [],
          "correction_ids": [],
          "event_ids": [],
          "finding_ids": [],
          "pack_ids": [],
          "sessions": [
            "20261218-181245-6dab62"
          ],
          "source_ids": [],
          "subjects": [],
          "targets": [
            "cn.foundations.models"
          ],
          "verification_ids": [
            "ver-a27e0293a820"
          ]
        },
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "origin": "backfill",
        "reviewer_decision": null,
        "schema_version": 1,
        "session_id": "20261218-181245-6dab62",
        "severity": "high",
        "status": "failed",
        "verification_id": "ver-a27e0293a820",
        "verification_status": "automated_failed"
      },
      "dedupe_key": "verification_failure:ver-a27e0293a820",
      "event_id": "fe91c2acde98",
      "links": {
        "artifacts": [],
        "content_ids": [],
        "correction_ids": [],
        "event_ids": [],
        "finding_ids": [],
        "pack_ids": [],
        "sessions": [
          "20261218-181245-6dab62"
        ],
        "source_ids": [],
        "subjects": [],
        "targets": [
          "cn.foundations.models"
        ],
        "verification_ids": [
          "ver-a27e0293a820"
        ]
      },
      "message": "Backfilled verification failure ver-a27e0293a820: automated_failed",
      "mode": "standalone",
      "origin": "backfill",
      "session_id": null,
      "severity": "high",
      "status": "failed",
      "subjects": [
        "cn"
      ],
      "targets": [
        "cn.foundations.models"
      ],
      "timestamp": "2026-12-18T18:40:45Z",
      "type": "verification_failure"
    },
    {
      "backfilled": true,
      "data": {
        "backfill_source": "verification_runs",
        "backfilled": true,
        "dedupe_key": "verification_failure:ver-8342c60fcffa",
        "failed_checks": [
          "knowledge_pack_grounding"
        ],
        "health_event": true,
        "links": {
          "artifacts": [],
          "content_ids": [],
          "correction_ids": [],
          "event_ids": [],
          "finding_ids": [],
          "pack_ids": [],
          "sessions": [
            "20261218-181245-6dab62"
          ],
          "source_ids": [],
          "subjects": [],
          "targets": [
            "cn.foundations.models"
          ],
          "verification_ids": [
            "ver-8342c60fcffa"
          ]
        },
        "open_findings": {
          "high": 0,
          "info": 0,
          "low": 0,
          "medium": 0
        },
        "origin": "backfill",
        "reviewer_decision": null,
        "schema_version": 1,
        "session_id": "20261218-181245-6dab62",
        "severity": "high",
        "status": "failed",
        "verification_id": "ver-8342c60fcffa",
        "verification_status": "automated_failed"
      },
      "dedupe_key": "verification_failure:ver-8342c60fcffa",
      "event_id": "15ef93e24ea7",
      "links": {
        "artifacts": [],
        "content_ids": [],
        "correction_ids": [],
        "event_ids": [],
        "finding_ids": [],
        "pack_ids": [],
        "sessions": [
          "20261218-181245-6dab62"
        ],
        "source_ids": [],
        "subjects": [],
        "targets": [
          "cn.foundations.models"
        ],
        "verification_ids": [
          "ver-8342c60fcffa"
        ]
      },
      "message": "Backfilled verification failure ver-8342c60fcffa: automated_failed",
      "mode": "standalone",
      "origin": "backfill",
      "session_id": null,
      "severity": "high",
      "status": "failed",
      "subjects": [
        "cn"
      ],
      "targets": [
        "cn.foundations.models"
      ],
      "timestamp": "2026-12-18T18:52:56Z",
      "type": "verification_failure"
    }
  ],
  "repeated_corrections": {
    "corrections_total": 0,
    "detected": false,
    "repeated": []
  },
  "retention": {
    "auto_delete": false,
    "mode": "indefinite",
    "policy_retention": "indefinite"
  },
  "schema_version": 1,
  "unresolved_high_findings": {
    "blocking_severities": [
      "high"
    ],
    "count": 0,
    "finding_ids": [],
    "findings": [],
    "prominent": true,
    "session_ids": []
  },
  "verification": {
    "by_status": {
      "automated_failed": 3
    },
    "failed_runs": 3,
    "open_findings_by_severity": {
      "high": 0,
      "info": 0,
      "low": 0,
      "medium": 0
    },
    "open_findings_total": 0,
    "overridden_runs": 0,
    "pending_runs": 0,
    "rejected_runs": 0,
    "total_runs": 3,
    "unresolved_high_finding_count": 0,
    "verification_failure_events": 3,
    "verified_runs": 0
  },
  "view": "project-health"
};
