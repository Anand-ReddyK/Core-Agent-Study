"""HTTP tests for Subject-scoped Resources, Resource Gaps, and Read Excerpts (#88)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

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
