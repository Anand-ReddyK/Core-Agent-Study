"""HTTP tests for Subject-scoped Resources, Resource Gaps, and Read Excerpts (#88)."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.db import connect_db
from app.main import create_app
from app.runtime.acquisition import _EXCERPT_CHAR_LIMIT


def _seed(client: TestClient) -> None:
    for sid in ("sub-a", "sub-b"):
        response = client.post("/api/subjects", json={"id": sid, "title": sid})
        assert response.status_code == 201, response.text


def _create_source(
    client: TestClient,
    subject_id: str,
    source_id: str,
    *,
    title: str = "Source",
    url: str | None = None,
    local_path: str | None = None,
) -> None:
    payload: dict[str, object] = {
        "id": source_id,
        "authority_type": "authoritative_textbook",
        "evidence_quality": "primary",
        "title": title,
    }
    if url is not None:
        payload["url"] = url
    if local_path is not None:
        payload["local_path"] = local_path
    response = client.post(f"/api/subjects/{subject_id}/sources", json=payload)
    assert response.status_code == 201, response.text


def test_resource_and_gap_crud_source_identity_and_gap_resolution(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _create_source(client, "sub-a", "BOOK-A", title="Book A")
        _create_source(client, "sub-a", "WISDOM-A", title="Community A")
        # Shared Source linked to both subjects.
        assert client.post(
            "/api/subjects/sub-b/sources",
            json={"id": "BOOK-A", "attach_existing": True},
        ).status_code == 201

        # Annotation is required and kind is validated.
        assert client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "BOOK-A", "kind": "knowledge", "annotation": "   "},
        ).status_code == 422
        assert client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "BOOK-A", "kind": "fact", "annotation": "Covers indexing."},
        ).status_code == 422
        # Source must be linked to the subject.
        assert client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "missing-source",
                "kind": "knowledge",
                "annotation": "Covers indexing.",
            },
        ).status_code == 400

        knowledge = client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "BOOK-A",
                "kind": "knowledge",
                "annotation": "Covers B-tree storage and page splits.",
                "when_to_use": "Before designing an index.",
            },
        )
        assert knowledge.status_code == 201, knowledge.text
        kbody = knowledge.json()
        assert kbody["kind"] == "knowledge"
        assert kbody["annotation"] == "Covers B-tree storage and page splits."
        assert kbody["when_to_use"] == "Before designing an index."
        assert kbody["archived"] is False
        assert kbody["read_excerpt"] is None
        assert kbody["read_excerpt_fetched_at"] is None
        assert kbody["read_excerpt_checksum"] is None
        kid = kbody["id"]

        # Duplicate Resource for same Subject/Source rejected, including on another Subject allowed.
        duplicate = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "BOOK-A", "kind": "wisdom", "annotation": "Duplicate."},
        )
        assert duplicate.status_code == 409, duplicate.text
        other_subject = client.post(
            "/api/subjects/sub-b/resources",
            json={"source_id": "BOOK-A", "kind": "knowledge", "annotation": "B's copy."},
        )
        assert other_subject.status_code == 201, other_subject.text
        other_id = other_subject.json()["id"]

        wisdom = client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "WISDOM-A",
                "kind": "wisdom",
                "annotation": "Practitioner advice on production indexing.",
                "when_to_use": "When weighing operational trade-offs.",
                "community_opt_out_note": "Do not quote as factual authority.",
            },
        )
        assert wisdom.status_code == 201, wisdom.text
        wbody = wisdom.json()
        assert wbody["kind"] == "wisdom"
        assert wbody["community_opt_out_note"] == "Do not quote as factual authority."

        listing = client.get("/api/subjects/sub-a/resources").json()
        assert [item["id"] for item in listing] == [kid, wbody["id"]]
        # Subject isolation: sub-a listing excludes sub-b's resource.
        assert [item["id"] for item in client.get("/api/subjects/sub-b/resources").json()] == [
            other_id
        ]

        # PATCH edits annotation/kind/order and archive toggles default visibility.
        patched = client.patch(
            f"/api/subjects/sub-a/resources/{kid}",
            json={
                "annotation": "Covers B-tree storage, page splits, and bulk loading.",
                "when_to_use": "During index design.",
                "order_index": 5,
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["annotation"].startswith("Covers B-tree storage")
        assert patched.json()["order_index"] == 5
        assert client.patch(
            f"/api/subjects/sub-a/resources/{kid}", json={"annotation": " "}
        ).status_code == 422
        # Cross-subject resource access rejected.
        assert client.patch(
            f"/api/subjects/sub-b/resources/{kid}", json={"annotation": "Nope"}
        ).status_code == 404
        assert client.delete(f"/api/subjects/sub-b/resources/{kid}").status_code == 404
        assert client.get(f"/api/subjects/sub-b/resources/{kid}").status_code == 404

        archived = client.patch(f"/api/subjects/sub-a/resources/{wbody['id']}", json={"archived": True})
        assert archived.status_code == 200
        assert archived.json()["archived"] is True
        assert [item["id"] for item in client.get("/api/subjects/sub-a/resources").json()] == [kid]
        assert {
            item["id"]
            for item in client.get("/api/subjects/sub-a/resources?include_archived=true").json()
        } == {kid, wbody["id"]}
        unarchived = client.patch(
            f"/api/subjects/sub-a/resources/{wbody['id']}", json={"archived": False}
        )
        assert unarchived.status_code == 200
        assert unarchived.json()["archived"] is False
        assert {
            item["id"] for item in client.get("/api/subjects/sub-a/resources").json()
        } == {kid, wbody["id"]}

        # Gaps: open/covered, resolving resource must belong to the same Subject.
        gap = client.post(
            "/api/subjects/sub-a/resource-gaps",
            json={
                "title": "Bulk loading",
                "description": "No trustworthy source yet.",
            },
        )
        assert gap.status_code == 201, gap.text
        gbody = gap.json()
        assert gbody["status"] == "open"
        assert gbody["resolving_resource_id"] is None
        gid = gbody["id"]

        assert client.post(
            "/api/subjects/sub-a/resource-gaps",
            json={"title": " ", "description": "Bad"},
        ).status_code == 422
        assert client.post(
            "/api/subjects/sub-a/resource-gaps",
            json={"title": "Open with resolver", "resolving_resource_id": kid},
        ).status_code == 422
        assert client.post(
            "/api/subjects/sub-a/resource-gaps",
            json={
                "title": "Wrong subject resolver",
                "status": "covered",
                "resolving_resource_id": other_id,
            },
        ).status_code == 400
        assert client.post(
            "/api/subjects/sub-b/resource-gaps",
            json={"title": "B gap"},
        ).status_code == 201

        covered = client.patch(
            f"/api/subjects/sub-a/resource-gaps/{gid}",
            json={
                "status": "covered",
                "resolving_resource_id": kid,
                "description": "Covered by the indexing book.",
            },
        )
        assert covered.status_code == 200, covered.text
        assert covered.json()["status"] == "covered"
        assert covered.json()["resolving_resource_id"] == kid
        # Reopening clears the resolver link.
        reopened = client.patch(
            f"/api/subjects/sub-a/resource-gaps/{gid}", json={"status": "open"}
        )
        assert reopened.status_code == 200
        assert reopened.json()["resolving_resource_id"] is None
        covered_again = client.patch(
            f"/api/subjects/sub-a/resource-gaps/{gid}",
            json={"status": "covered", "resolving_resource_id": kid},
        )
        assert covered_again.status_code == 200
        assert covered_again.json()["resolving_resource_id"] == kid
        # Cross-subject gap access isolated.
        assert client.patch(
            f"/api/subjects/sub-b/resource-gaps/{gid}", json={"title": "No"}
        ).status_code == 404
        assert client.get("/api/subjects/sub-a/resource-gaps").json()[0]["id"] == gid
        assert len(client.get("/api/subjects/sub-b/resource-gaps").json()) == 1

        # Deleting the resolving Resource clears the gap's resolving link.
        assert client.delete(f"/api/subjects/sub-a/resources/{kid}").status_code == 204
        assert client.get(f"/api/subjects/sub-a/resources/{kid}").status_code == 404
        gaps = client.get("/api/subjects/sub-a/resource-gaps").json()
        remaining_gap = next(item for item in gaps if item["id"] == gid)
        assert remaining_gap["status"] == "covered"
        assert remaining_gap["resolving_resource_id"] is None
        # Deleting a gap is scoped.
        assert client.delete(f"/api/subjects/sub-a/resource-gaps/{gid}").status_code == 204
        assert client.get("/api/subjects/sub-a/resource-gaps").json() == []
        assert len(client.get("/api/subjects/sub-b/resource-gaps").json()) == 1

        # Shared Source preservation: removing the sub-a Resource unlinks BOOK-A only
        # from sub-a (no remaining sub-a reference); sub-b keeps the shared Source.
        assert "BOOK-A" not in [s["id"] for s in client.get("/api/subjects/sub-a/sources").json()]
        assert "BOOK-A" in [s["id"] for s in client.get("/api/subjects/sub-b/sources").json()]
        sub_b_source = next(
            s for s in client.get("/api/subjects/sub-b/sources").json() if s["id"] == "BOOK-A"
        )
        assert sub_b_source["subject_ids"] == ["sub-b"]

        # Removing the last Resource using BOOK-A cleans up the orphan Source row so
        # the source id can be recreated later without attach_existing.
        assert client.delete(f"/api/subjects/sub-b/resources/{other_id}").status_code == 204
        assert client.get("/api/subjects/sub-b/sources").json() == []
        _create_source(client, "sub-b", "BOOK-A", title="Fresh copy")

        # Orphan cleanup when the last Resource using a source is removed.
        _create_source(client, "sub-a", "ONLY-RESOURCE", title="Only")
        r = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "ONLY-RESOURCE", "kind": "knowledge", "annotation": "Only one."},
        )
        assert r.status_code == 201
        assert client.delete(f"/api/subjects/sub-a/resources/{r.json()['id']}").status_code == 204
        assert "ONLY-RESOURCE" not in [s["id"] for s in client.get("/api/subjects/sub-a/sources").json()]
        # Re-creating the orphaned source id succeeds without attach_existing.
        _create_source(client, "sub-a", "ONLY-RESOURCE", title="Reborn")

        # Deleting a Source cascades its Resource and clears resolving gaps.
        _create_source(client, "sub-a", "DROP-ME", title="Drop me")
        dr = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "DROP-ME", "kind": "knowledge", "annotation": "Will drop."},
        ).json()
        g2 = client.post(
            "/api/subjects/sub-a/resource-gaps",
            json={"title": "Resolved", "status": "covered", "resolving_resource_id": dr["id"]},
        ).json()
        assert client.delete("/api/subjects/sub-a/sources/DROP-ME").status_code == 204
        assert client.get(f"/api/subjects/sub-a/resources/{dr['id']}").status_code == 404
        gap2 = client.get("/api/subjects/sub-a/resource-gaps").json()
        assert next(g for g in gap2 if g["id"] == g2["id"])["resolving_resource_id"] is None


def _read_transport(status: int = 200, body: str = "<html><head><title>Doc</title></head><body><p>Index pages store sorted keys.</p></body></html>"):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"content-type": "text/html; charset=utf-8"},
            text=body,
        )

    return httpx.MockTransport(handler)


def test_verified_resource_reads_persist_bounded_excerpt_and_failures_do_not(
    temp_db_paths: dict[str, Path],
) -> None:
    long_paragraph = "A" * (_EXCERPT_CHAR_LIMIT + 500)
    body = (
        "<html><head><title>Long Doc</title></head><body><p>Index pages store sorted keys "
        + long_paragraph
        + ".</p></body></html>"
    )
    app = create_app()
    app.state.http_transport = _read_transport(200, body)
    with TestClient(app) as client:
        _seed(client)
        _create_source(client, "sub-a", "WEB-OK", title="Web OK", url="https://example.test/ok")
        resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "WEB-OK", "kind": "knowledge", "annotation": "Index details."},
        )
        assert resource.status_code == 201
        rid = resource.json()["id"]
        # Unread resource begins with no excerpt.
        assert resource.json()["read_excerpt"] is None

        read = client.post(f"/api/subjects/sub-a/resources/{rid}/read")
        assert read.status_code == 200, read.text
        rbody = read.json()
        excerpt = rbody["read_excerpt"]
        assert excerpt
        assert len(excerpt) <= _EXCERPT_CHAR_LIMIT
        assert "Index pages store sorted keys" in excerpt
        assert rbody["read_excerpt_fetched_at"]
        assert rbody["read_excerpt_checksum"] == hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
        # Persisted on subsequent GET.
        fetched = client.get(f"/api/subjects/sub-a/resources/{rid}").json()
        assert fetched["read_excerpt"] == excerpt
        assert fetched["read_excerpt_fetched_at"] == rbody["read_excerpt_fetched_at"]
        assert fetched["read_excerpt_checksum"] == rbody["read_excerpt_checksum"]

        # Failed fetch does not persist excerpt on a fresh Resource and preserves prior on existing?
        app.state.http_transport = _read_transport(500, "boom")
        _create_source(client, "sub-a", "WEB-FAIL", title="Web Fail", url="https://example.test/fail")
        failed_resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "WEB-FAIL", "kind": "knowledge", "annotation": "Broken."},
        ).json()
        before = client.get(f"/api/subjects/sub-a/resources/{failed_resource['id']}").json()
        assert before["read_excerpt"] is None
        failed = client.post(f"/api/subjects/sub-a/resources/{failed_resource['id']}/read")
        assert failed.status_code >= 400
        after = client.get(f"/api/subjects/sub-a/resources/{failed_resource['id']}").json()
        assert after["read_excerpt"] is None
        assert after["read_excerpt_fetched_at"] is None
        assert after["read_excerpt_checksum"] is None

        # Successful read uses only successful provenance; blank pages do not persist.
        app.state.http_transport = _read_transport(200, "<html><body>   </body></html>")
        _create_source(client, "sub-a", "WEB-BLANK", title="Blank", url="https://example.test/blank")
        blank_resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "WEB-BLANK", "kind": "knowledge", "annotation": "Blank page."},
        ).json()
        assert client.post(f"/api/subjects/sub-a/resources/{blank_resource['id']}/read").status_code >= 400
        blank_after = client.get(f"/api/subjects/sub-a/resources/{blank_resource['id']}").json()
        assert blank_after["read_excerpt"] is None

        # Failed source read preserves previously successful excerpt rather than replacing it.
        app.state.http_transport = _read_transport(500, "boom")
        assert client.post(f"/api/subjects/sub-a/resources/{rid}/read").status_code >= 400
        still = client.get(f"/api/subjects/sub-a/resources/{rid}").json()
        assert still["read_excerpt"] == excerpt


def test_local_resource_reads_use_allowed_roots_and_bound_excerpts(
    temp_db_paths: dict[str, Path],
) -> None:
    doc = temp_db_paths["tmp_path"] / "notes.md"
    doc.write_text("# Local Notes\n\n" + ("B" * (_EXCERPT_CHAR_LIMIT + 100)), encoding="utf-8")
    outside = temp_db_paths["tmp_path"].parent / "outside-notes.md"
    outside.write_text("outside secret", encoding="utf-8")
    app = create_app()
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed(client)
        _create_source(
            client,
            "sub-a",
            "LOCAL-OK",
            title="Local Notes",
            local_path=str(doc),
        )
        source = next(
            s for s in client.get("/api/subjects/sub-a/sources").json() if s["id"] == "LOCAL-OK"
        )
        assert source["local_path"] == str(doc.resolve())
        resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "LOCAL-OK", "kind": "knowledge", "annotation": "Local doc."},
        )
        assert resource.status_code == 201, resource.text
        rid = resource.json()["id"]
        read = client.post(f"/api/subjects/sub-a/resources/{rid}/read")
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["read_excerpt"].startswith("# Local Notes")
        assert len(body["read_excerpt"]) <= _EXCERPT_CHAR_LIMIT

        # Local path outside allowed roots fails closed with no excerpt.
        _create_source(
            client,
            "sub-a",
            "LOCAL-OUTSIDE",
            title="Outside",
            local_path=str(outside),
        )
        bad = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "LOCAL-OUTSIDE", "kind": "knowledge", "annotation": "Outside."},
        ).json()
        assert client.post(f"/api/subjects/sub-a/resources/{bad['id']}/read").status_code >= 400
        after = client.get(f"/api/subjects/sub-a/resources/{bad['id']}").json()
        assert after["read_excerpt"] is None


def test_client_supplied_excerpt_fields_are_ignored_and_not_persisted(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _create_source(client, "sub-a", "SRC-X", title="X")
        created = client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "SRC-X",
                "kind": "knowledge",
                "annotation": "Manual.",
                "read_excerpt": "Fake excerpt",
                "read_excerpt_checksum": "abc",
            },
        )
        assert created.status_code == 201
        assert created.json()["read_excerpt"] is None
        rid = created.json()["id"]
        patched = client.patch(
            f"/api/subjects/sub-a/resources/{rid}",
            json={"read_excerpt": "Fake excerpt again"},
        )
        assert patched.status_code == 200
        assert patched.json()["read_excerpt"] is None


def _seed_pack_resources(client: TestClient, subject_id: str, topic_id: str, subtopic_id: str) -> None:
    topic_resp = client.post(
        "/api/curriculum/topics",
        json={"id": topic_id, "subject_id": subject_id, "title": "Topics"},
    )
    assert topic_resp.status_code == 201, topic_resp.text
    sub_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": subtopic_id,
            "subject_id": subject_id,
            "topic_id": topic_id,
            "title": "Subtopic",
        },
    )
    assert sub_resp.status_code == 201, sub_resp.text


def _pack_draft(subtopic_id: str, source_id: str) -> dict[str, object]:
    return {
        "subtopic_id": subtopic_id,
        "title": "Pack Title",
        "version_scope": "Current edition",
        "outcomes": {"core": "Explain the concept."},
        "sources": [source_id],
        "claims": [
            {
                "claim_id": "c1",
                "claim_type": "fact",
                "statement": "A factual claim.",
                "source_ids": [source_id],
                "locators": [{"source_id": source_id, "section": "1"}],
            }
        ],
    }


def test_wisdom_resources_cannot_ground_pack_claims_and_knowledge_and_subject_isolation_hold(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _seed_pack_resources(client, "sub-a", "sub-a.t", "sub-a.t.s")
        _seed_pack_resources(client, "sub-b", "sub-b.t", "sub-b.t.s")
        _create_source(client, "sub-a", "SHARED", title="Shared", url="https://example.test/shared")
        assert client.post(
            "/api/subjects/sub-b/sources",
            json={"id": "SHARED", "attach_existing": True},
        ).status_code == 201
        _create_source(client, "sub-a", "KNOW-A", title="Knowledge A", url="https://example.test/know")

        wisdom = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "SHARED", "kind": "wisdom", "annotation": "Advice only."},
        )
        assert wisdom.status_code == 201, wisdom.text
        knowledge = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "KNOW-A", "kind": "knowledge", "annotation": "Facts."},
        )
        assert knowledge.status_code == 201, knowledge.text
        other_knowledge = client.post(
            "/api/subjects/sub-b/resources",
            json={"source_id": "SHARED", "kind": "knowledge", "annotation": "B facts."},
        )
        assert other_knowledge.status_code == 201, other_knowledge.text

        # Wisdom cannot ground factual pack claims in its Subject.
        blocked = client.put(
            "/api/subjects/sub-a/knowledge-packs/sub-a.t.s",
            json=_pack_draft("sub-a.t.s", "SHARED"),
        )
        assert blocked.status_code == 400, blocked.text
        assert any(
            "wisdom" in error.lower() and "SHARED" in error
            for error in blocked.json()["validation_errors"]
        )
        assert client.get("/api/subjects/sub-a/knowledge-packs/sub-a.t.s").status_code == 404

        # Knowledge resources still ground pack claims.
        allowed = client.put(
            "/api/subjects/sub-a/knowledge-packs/sub-a.t.s",
            json=_pack_draft("sub-a.t.s", "KNOW-A"),
        )
        assert allowed.status_code == 200, allowed.text

        # Subject isolation: the same shared Source is Knowledge in sub-b, so it
        # still grounds sub-b claims even though sub-a classifies it as Wisdom.
        other_allowed = client.put(
            "/api/subjects/sub-b/knowledge-packs/sub-b.t.s",
            json=_pack_draft("sub-b.t.s", "SHARED"),
        )
        assert other_allowed.status_code == 200, other_allowed.text


def test_wisdom_reclassification_of_pack_cited_source_is_rejected_without_data_loss(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _seed_pack_resources(client, "sub-a", "sub-a.t", "sub-a.t.s")
        _create_source(client, "sub-a", "PACK-SRC", title="Pack Source", url="https://example.test/pack")
        _create_source(client, "sub-a", "OTHER-SRC", title="Other", url="https://example.test/other")

        activated = client.put(
            "/api/subjects/sub-a/knowledge-packs/sub-a.t.s",
            json=_pack_draft("sub-a.t.s", "PACK-SRC"),
        )
        assert activated.status_code == 200, activated.text

        # A Source already cited by an active Knowledge Pack cannot be curated as
        # Wisdom in the same Subject.
        blocked_create = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "PACK-SRC", "kind": "wisdom", "annotation": "Advice only."},
        )
        assert blocked_create.status_code == 409, blocked_create.text
        assert "wisdom" in blocked_create.json()["detail"].lower()
        assert "PACK-SRC" in blocked_create.json()["detail"]

        # Knowledge curation for the cited Source remains allowed.
        knowledge = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "PACK-SRC", "kind": "knowledge", "annotation": "Facts."},
        )
        assert knowledge.status_code == 201, knowledge.text
        knowledge_body = knowledge.json()

        blocked_kind_change = client.patch(
            f"/api/subjects/sub-a/resources/{knowledge_body['id']}",
            json={"kind": "wisdom", "annotation": "Try to reclassify."},
        )
        assert blocked_kind_change.status_code == 409, blocked_kind_change.text
        assert "wisdom" in blocked_kind_change.json()["detail"].lower()
        assert "PACK-SRC" in blocked_kind_change.json()["detail"]

        # An unrelated Source may still be Wisdom, and the rejected change left the
        # existing Resource and active Knowledge Pack intact.
        independent = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "OTHER-SRC", "kind": "wisdom", "annotation": "Independent advice."},
        )
        assert independent.status_code == 201, independent.text
        unchanged = client.get(f"/api/subjects/sub-a/resources/{knowledge_body['id']}").json()
        assert unchanged["kind"] == "knowledge"
        assert unchanged["annotation"] == "Facts."
        pack = client.get("/api/subjects/sub-a/knowledge-packs/sub-a.t.s")
        assert pack.status_code == 200, pack.text
        assert pack.json()["claims"][0]["source_ids"] == ["PACK-SRC"]
        assert pack.json()["pack"]["claims"][0]["source_ids"] == ["PACK-SRC"]


def test_wisdom_resource_rejects_community_opt_out_note_for_knowledge_kind(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _create_source(client, "sub-a", "NOTE-SRC", title="Note Source")
        rejected_create = client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "NOTE-SRC",
                "kind": "knowledge",
                "annotation": "Facts.",
                "community_opt_out_note": "Not allowed on Knowledge.",
            },
        )
        assert rejected_create.status_code == 422, rejected_create.text

        created = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "NOTE-SRC", "kind": "knowledge", "annotation": "Facts."},
        )
        assert created.status_code == 201, created.text
        rid = created.json()["id"]
        rejected_update = client.patch(
            f"/api/subjects/sub-a/resources/{rid}",
            json={"community_opt_out_note": "Still not allowed."},
        )
        assert rejected_update.status_code == 422, rejected_update.text

        # Changing a Wisdom Resource to Knowledge clears the Wisdom-only note
        # unless a note is supplied with the Knowledge kind.
        _create_source(client, "sub-a", "WISDOM-NOTE-SRC", title="Wisdom Note Source")
        wisdom = client.post(
            "/api/subjects/sub-a/resources",
            json={
                "source_id": "WISDOM-NOTE-SRC",
                "kind": "wisdom",
                "annotation": "Advice.",
                "community_opt_out_note": "Do not treat as factual authority.",
            },
        )
        assert wisdom.status_code == 201, wisdom.text
        wisdom_id = wisdom.json()["id"]
        rejected_switch = client.patch(
            f"/api/subjects/sub-a/resources/{wisdom_id}",
            json={"kind": "knowledge", "community_opt_out_note": "Still attached."},
        )
        assert rejected_switch.status_code == 422, rejected_switch.text
        switched = client.patch(
            f"/api/subjects/sub-a/resources/{wisdom_id}",
            json={"kind": "knowledge"},
        )
        assert switched.status_code == 200, switched.text
        assert switched.json()["kind"] == "knowledge"
        assert switched.json()["community_opt_out_note"] is None
        # Switching back to Wisdom allows the note again.
        switched_back = client.patch(
            f"/api/subjects/sub-a/resources/{wisdom_id}",
            json={"kind": "wisdom", "community_opt_out_note": "Guidance only."},
        )
        assert switched_back.status_code == 200, switched_back.text
        assert switched_back.json()["community_opt_out_note"] == "Guidance only."


def test_reassigning_resource_source_unlinks_old_source_and_cleans_orphans(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed(client)
        _create_source(client, "sub-a", "OLD-ONLY", title="Old Only")
        _create_source(client, "sub-a", "NEW-ONLY", title="New Only")
        _create_source(client, "sub-a", "SHARED", title="Shared", url="https://example.test/shared")
        assert client.post(
            "/api/subjects/sub-b/sources",
            json={"id": "SHARED", "attach_existing": True},
        ).status_code == 201
        _create_source(client, "sub-a", "SECOND-NEW", title="Second New")

        resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "OLD-ONLY", "kind": "knowledge", "annotation": "Before move."},
        )
        assert resource.status_code == 201, resource.text
        rid = resource.json()["id"]

        moved = client.patch(
            f"/api/subjects/sub-a/resources/{rid}",
            json={"source_id": "NEW-ONLY"},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["source_id"] == "NEW-ONLY"

        subject_sources = [s["id"] for s in client.get("/api/subjects/sub-a/sources").json()]
        assert "NEW-ONLY" in subject_sources
        assert "OLD-ONLY" not in subject_sources
        # The orphan Source row was removed so its ID can be recreated cleanly.
        _create_source(client, "sub-a", "OLD-ONLY", title="Reborn Old")

        # A Source shared with another Subject is retained globally but unlinked
        # from this Subject when its last reference here moves away.
        shared_resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "SHARED", "kind": "knowledge", "annotation": "Shared in A."},
        )
        assert shared_resource.status_code == 201, shared_resource.text
        sub_b_resource = client.post(
            "/api/subjects/sub-b/resources",
            json={"source_id": "SHARED", "kind": "knowledge", "annotation": "Shared in B."},
        )
        assert sub_b_resource.status_code == 201, sub_b_resource.text
        moved_shared = client.patch(
            f"/api/subjects/sub-a/resources/{shared_resource.json()['id']}",
            json={"source_id": "SECOND-NEW"},
        )
        assert moved_shared.status_code == 200, moved_shared.text
        assert "SHARED" not in [
            s["id"] for s in client.get("/api/subjects/sub-a/sources").json()
        ]
        assert "SHARED" in [
            s["id"] for s in client.get("/api/subjects/sub-b/sources").json()
        ]
        assert client.get(f"/api/subjects/sub-a/resources/{rid}").json()["source_id"] == "NEW-ONLY"

        # A failed move to an already-used Source rolls back without unlinking the
        # old Source.
        failed = client.patch(
            f"/api/subjects/sub-a/resources/{rid}",
            json={"source_id": "SECOND-NEW"},
        )
        assert failed.status_code == 409, failed.text
        assert "NEW-ONLY" in [
            s["id"] for s in client.get("/api/subjects/sub-a/sources").json()
        ]
        assert client.get(f"/api/subjects/sub-a/resources/{rid}").json()["source_id"] == "NEW-ONLY"


def test_resource_read_rejects_location_change_during_fetch_without_persisting_stale_excerpt(
    temp_db_paths: dict[str, Path],
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed(client)
        _create_source(
            client,
            "sub-a",
            "WEB-RACE",
            title="Race",
            url="https://example.test/original",
        )
        resource = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "WEB-RACE", "kind": "knowledge", "annotation": "Race check."},
        )
        assert resource.status_code == 201, resource.text
        rid = resource.json()["id"]

        def handler(request: httpx.Request) -> httpx.Response:
            with closing(connect_db(temp_db_paths["workbench_db"])) as con:
                with con:
                    con.execute(
                        "UPDATE sources SET url = ? WHERE id = ?",
                        ("https://example.test/moved-during-read", "WEB-RACE"),
                    )
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><body><p>Original page evidence.</p></body></html>",
            )

        app.state.http_transport = httpx.MockTransport(handler)
        read = client.post(f"/api/subjects/sub-a/resources/{rid}/read")
        assert read.status_code == 409, read.text
        assert read.json()["error"]["code"] == "SOURCE_LOCATION_CHANGED"
        after = client.get(f"/api/subjects/sub-a/resources/{rid}").json()
        assert after["read_excerpt"] is None
        assert after["read_excerpt_fetched_at"] is None
        assert after["read_excerpt_checksum"] is None


def test_linked_resources_reuse_bounded_builder_provenance_and_reject_stale_or_unverified(
    temp_db_paths: dict[str, Path],
) -> None:
    doc = temp_db_paths["tmp_path"] / "builder-notes.md"
    doc.write_text("# Builder Notes\n\nLocal builder evidence.\n", encoding="utf-8")
    old_path = temp_db_paths["tmp_path"] / "old-notes.md"
    old_path.write_text("Old local evidence.", encoding="utf-8")
    new_path = temp_db_paths["tmp_path"] / "new-notes.md"
    new_path.write_text("New local evidence.", encoding="utf-8")
    fetched_at = "2026-12-20T10:00:00Z"
    long_excerpt = "A" * (_EXCERPT_CHAR_LIMIT + 250)

    with TestClient(create_app()) as client:
        _seed(client)
        _create_source(
            client,
            "sub-a",
            "BUILDER-WEB",
            title="Builder Web",
            url="https://builder.example.test/page",
        )
        _create_source(
            client,
            "sub-a",
            "BUILDER-LOCAL",
            title="Builder Local",
            local_path=str(doc),
        )
        _create_source(
            client,
            "sub-a",
            "STALE-LOCAL",
            title="Stale Local",
            local_path=str(new_path),
        )
        _create_source(
            client,
            "sub-a",
            "UNVERIFIED",
            title="Unverified",
            url="https://unverified.example.test/page",
        )

        # Existing successful Builder acquisition read provenance stored on a
        # created Draft row (legacy/current data source).
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subject_drafts (
                        id, thread_id, status, revision, draft_json, research_json,
                        handoff_json, created_subject_id, provider_id, model_id,
                        created_at, updated_at, created_subject_at
                    ) VALUES (?, ?, 'created', 1, ?, ?, NULL, 'sub-a', NULL, NULL, ?, ?, ?)
                    """,
                    (
                        "draft-builder-read",
                        "draft-builder-read",
                        json.dumps(
                            {
                                "subject": {"id": "sub-a"},
                                "sources": [
                                    {"id": "BUILDER-WEB", "url": "https://builder.example.test/page", "read": True},
                                    {"id": "UNVERIFIED", "url": "https://unverified.example.test/page", "read": True},
                                ],
                            }
                        ),
                        json.dumps(
                            {
                                "fetched_at": fetched_at,
                                "read_sources": [
                                    {
                                        "source_id": "BUILDER-WEB",
                                        "id": "BUILDER-WEB",
                                        "title": "Builder Web",
                                        "url": "https://builder.example.test/page",
                                        "kind": "web_page",
                                        "excerpt": long_excerpt,
                                    },
                                    {
                                        "source_id": "BUILDER-LOCAL",
                                        "id": "BUILDER-LOCAL",
                                        "title": "Builder Local",
                                        "local_path": str(doc),
                                        "kind": "local_document",
                                        "excerpt": "Local builder evidence.",
                                    },
                                    {
                                        "source_id": "STALE-LOCAL",
                                        "id": "STALE-LOCAL",
                                        "title": "Stale Local",
                                        "local_path": str(old_path),
                                        "kind": "local_document",
                                        "excerpt": "Old local evidence.",
                                    },
                                ],
                            }
                        ),
                        fetched_at,
                        fetched_at,
                        fetched_at,
                    ),
                )

        web = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "BUILDER-WEB", "kind": "knowledge", "annotation": "Web."},
        )
        assert web.status_code == 201, web.text
        web_body = web.json()
        assert web_body["read_excerpt"]
        assert len(web_body["read_excerpt"]) <= _EXCERPT_CHAR_LIMIT
        assert web_body["read_excerpt"] == long_excerpt[:_EXCERPT_CHAR_LIMIT]
        assert web_body["read_excerpt_fetched_at"] == fetched_at
        assert web_body["read_excerpt_checksum"] == hashlib.sha256(
            web_body["read_excerpt"].encode("utf-8")
        ).hexdigest()

        local = client.post(
            "/api/subjects/sub-a/resources",
            json={"source_id": "BUILDER-LOCAL", "kind": "knowledge", "annotation": "Local."},
        )
        assert local.status_code == 201, local.text
        local_body = local.json()
        assert local_body["read_excerpt"] == "Local builder evidence."
        assert local_body["read_excerpt_fetched_at"] == fetched_at
        assert local_body["read_excerpt_checksum"] == hashlib.sha256(
            b"Local builder evidence."
        ).hexdigest()

        # Location mismatch, candidate-only, and read-flag-without-provenance
        # never receive excerpts.
        for source_id in ("STALE-LOCAL", "UNVERIFIED"):
            resource = client.post(
                "/api/subjects/sub-a/resources",
                json={"source_id": source_id, "kind": "knowledge", "annotation": "Check."},
            )
            assert resource.status_code == 201, resource.text
            body = resource.json()
            assert body["read_excerpt"] is None, (source_id, body)
            assert body["read_excerpt_fetched_at"] is None
            assert body["read_excerpt_checksum"] is None

        # Unchanged Source identity (title edit) preserves the excerpt.
        title_patch = client.patch(
            "/api/subjects/sub-a/sources/BUILDER-WEB",
            json={"title": "Builder Web Renamed"},
        )
        assert title_patch.status_code == 200, title_patch.text
        preserved = client.get(f"/api/subjects/sub-a/resources/{web_body['id']}").json()
        assert preserved["read_excerpt"] == web_body["read_excerpt"]

        # Source location mutations invalidate the stale Resource excerpt.
        url_patch = client.patch(
            "/api/subjects/sub-a/sources/BUILDER-WEB",
            json={"url": "https://builder.example.test/moved"},
        )
        assert url_patch.status_code == 200, url_patch.text
        stale_web = client.get(f"/api/subjects/sub-a/resources/{web_body['id']}").json()
        assert stale_web["read_excerpt"] is None
        assert stale_web["read_excerpt_fetched_at"] is None
        assert stale_web["read_excerpt_checksum"] is None

        local_patch = client.patch(
            "/api/subjects/sub-a/sources/BUILDER-LOCAL",
            json={"local_path": str(new_path)},
        )
        assert local_patch.status_code == 200, local_patch.text
        stale_local = client.get(f"/api/subjects/sub-a/resources/{local_body['id']}").json()
        assert stale_local["read_excerpt"] is None
