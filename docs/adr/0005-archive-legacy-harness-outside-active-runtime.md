# Archive Legacy Harness Outside Active Runtime

The web workbench has replaced the external-agent CLI/static-HTML harness. We preserve the complete legacy harness under `archive/legacy/` while removing every active runtime, test, and agent-instruction dependency on it, because core-data migration succeeded but full historical/artifact parity did not.

## Considered Options

- **Delete legacy files after core migration**: Rejected because raw assessment questions, event/audit history, content trust records, verification/transaction records, and authored static lessons were not all present in the web store.
- **Keep the legacy harness active beside the web app**: Rejected because two guidance and storage models caused stale instructions and operational ambiguity.
- **Complete every historical and artifact migration before retirement**: Deferred in favor of a lossless archive; any future restoration must use a deliberately reviewed merge rather than the retired upsert migrator.

## Consequences

- `backend/` and `frontend/` are the only active application. Current runtime state remains in git-ignored `backend/data/`; archived state is never a runtime fallback.
- The retired migration module and its real-data tests live only in the archive. It is unsafe to rerun that migrator against an evolving workbench database because it can overwrite newer edits.
- The archive retains unique historical material and old workflows without making them supported product interfaces. Recovery requires explicit work on copies.
- Local document acquisition no longer trusts the retired root `knowledge_packs/` directory; default roots are active `docs/` and `backend/data/uploads/`.
