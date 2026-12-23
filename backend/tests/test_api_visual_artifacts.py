"""REST seam tests for Visual Artifact CRUD, validation, and isolation."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _seed_subject_curriculum(client: TestClient) -> None:
    for sid, title in (("sub-a", "Subject A"), ("sub-b", "Subject B")):
        resp = client.post("/api/subjects", json={"id": sid, "title": title})
        assert resp.status_code == 201, resp.text
    for sid, tid in (("sub-a", "sub-a.t1"), ("sub-b", "sub-b.t1")):
        resp = client.post(
            "/api/curriculum/topics",
            json={"id": tid, "subject_id": sid, "title": f"Topic {tid}"},
        )
        assert resp.status_code == 201, resp.text
    for sid, tid, subid in (
        ("sub-a", "sub-a.t1", "sub-a.t1.s1"),
        ("sub-a", "sub-a.t1", "sub-a.t1.s2"),
        ("sub-b", "sub-b.t1", "sub-b.t1.s1"),
    ):
        resp = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subid,
                "subject_id": sid,
                "topic_id": tid,
                "title": f"Subtopic {subid}",
            },
        )
        assert resp.status_code == 201, resp.text


def test_visual_artifact_create_get_and_global_embed_lookup(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)

        created = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "BFS Queue Multi-State Trace",
                "description": "Step through queue front and visited set states.",
                "subtopic_id": "sub-a.t1.s1",
                "html_content": "<div id='root'><button id='next'>Next</button></div>",
                "css_content": "#root { font-family: sans-serif; }",
                "js_content": "document.getElementById('next').onclick = () => {};",
                "shared_css_tokens_enabled": False,
            },
        )
        assert created.status_code == 201, created.text
        artifact = created.json()
        artifact_id = artifact["artifact_id"]
        assert artifact_id.startswith("art-")
        assert artifact["subject_id"] == "sub-a"
        assert artifact["subtopic_id"] == "sub-a.t1.s1"
        assert artifact["title"] == "BFS Queue Multi-State Trace"
        assert artifact["description"] == "Step through queue front and visited set states."
        assert artifact["html_content"] == (
            "<div id='root'><button id='next'>Next</button></div>"
        )
        assert artifact["css_content"] == "#root { font-family: sans-serif; }"
        assert artifact["js_content"] == (
            "document.getElementById('next').onclick = () => {};"
        )
        assert artifact["shared_css_tokens_enabled"] is False
        assert artifact["created_at"]
        assert artifact["updated_at"]

        fetched = client.get(f"/api/subjects/sub-a/visual-artifacts/{artifact_id}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json() == artifact

        embedded = client.get(f"/api/visual-artifacts/{artifact_id}")
        assert embedded.status_code == 200, embedded.text
        assert embedded.json() == artifact


def test_visual_artifact_list_filters_subject_subtopic_and_defaults(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)

        first = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "First",
                "subtopic_id": "sub-a.t1.s1",
                "html_content": "<div>first</div>",
            },
        )
        second = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "Second",
                "subtopic_id": "sub-a.t1.s2",
                "html_content": "<div>second</div>",
            },
        )
        other_subject = client.post(
            "/api/subjects/sub-b/visual-artifacts",
            json={"title": "Other Subject", "html_content": "<div>other</div>"},
        )
        assert first.status_code == second.status_code == other_subject.status_code == 201

        first_body = first.json()
        assert first_body["shared_css_tokens_enabled"] is True
        assert first_body["description"] == ""
        assert first_body["css_content"] == ""
        assert first_body["js_content"] == ""
        assert first_body["artifact_id"] != second.json()["artifact_id"]

        listed = client.get("/api/subjects/sub-a/visual-artifacts")
        assert listed.status_code == 200, listed.text
        assert {item["artifact_id"] for item in listed.json()} == {
            first_body["artifact_id"],
            second.json()["artifact_id"],
        }

        filtered = client.get(
            "/api/subjects/sub-a/visual-artifacts",
            params={"subtopic_id": "sub-a.t1.s1"},
        )
        assert filtered.status_code == 200
        assert [item["artifact_id"] for item in filtered.json()] == [first_body["artifact_id"]]

        # Subject B only sees its own artifact.
        other_list = client.get("/api/subjects/sub-b/visual-artifacts").json()
        assert [item["artifact_id"] for item in other_list] == [
            other_subject.json()["artifact_id"]
        ]


def test_visual_artifact_patch_updates_fields_clears_subtopic_and_keeps_created_at(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)
        created = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "Initial",
                "description": "Initial description",
                "subtopic_id": "sub-a.t1.s1",
                "html_content": "<div>initial</div>",
                "css_content": "body { color: black; }",
                "js_content": "console.log('initial');",
            },
        ).json()
        artifact_id = created["artifact_id"]

        patched = client.patch(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}",
            json={
                "title": "Updated",
                "description": "Updated description",
                "html_content": "<div>updated</div>",
                "css_content": "",
                "js_content": "console.log('updated');",
                "shared_css_tokens_enabled": False,
                "subtopic_id": None,
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["artifact_id"] == artifact_id
        assert body["created_at"] == created["created_at"]
        assert body["title"] == "Updated"
        assert body["description"] == "Updated description"
        assert body["html_content"] == "<div>updated</div>"
        assert body["css_content"] == ""
        assert body["js_content"] == "console.log('updated');"
        assert body["shared_css_tokens_enabled"] is False
        assert body["subtopic_id"] is None

        # Explicit null for non-nullable fields is rejected.
        assert client.patch(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}",
            json={"title": None},
        ).status_code == 422
        assert client.patch(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}",
            json={"html_content": None},
        ).status_code == 422
        assert client.patch(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}",
            json={"html_content": "   "},
        ).status_code == 422


def test_visual_artifact_delete_and_subject_isolation(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)
        artifact_id = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={"title": "Delete Me", "html_content": "<div>delete</div>"},
        ).json()["artifact_id"]

        # Subject B cannot read, update, delete, or embed-list Subject A's artifact.
        assert (
            client.get(f"/api/subjects/sub-b/visual-artifacts/{artifact_id}").status_code
            == 404
        )
        assert (
            client.patch(
                f"/api/subjects/sub-b/visual-artifacts/{artifact_id}",
                json={"title": "Hijacked"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/subjects/sub-b/visual-artifacts/{artifact_id}"
            ).status_code
            == 404
        )
        assert client.get(f"/api/subjects/sub-a/visual-artifacts").json()[0]["title"] == "Delete Me"

        deleted = client.delete(f"/api/subjects/sub-a/visual-artifacts/{artifact_id}")
        assert deleted.status_code == 204
        assert deleted.text == ""
        assert (
            client.get(f"/api/subjects/sub-a/visual-artifacts/{artifact_id}").status_code
            == 404
        )
        assert client.get(f"/api/visual-artifacts/{artifact_id}").status_code == 404
        assert (
            client.delete(f"/api/subjects/sub-a/visual-artifacts/{artifact_id}").status_code
            == 404
        )


def test_visual_artifact_validation_and_lookup_errors(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)

        # Missing subject.
        assert (
            client.post(
                "/api/subjects/missing/visual-artifacts",
                json={"title": "Nope", "html_content": "<div/>"},
            ).status_code
            == 404
        )
        assert client.get("/api/subjects/missing/visual-artifacts").status_code == 404

        # Invalid payloads.
        assert (
            client.post(
                "/api/subjects/sub-a/visual-artifacts",
                json={"title": "", "html_content": "<div/>"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/subjects/sub-a/visual-artifacts",
                json={"title": "Missing HTML"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/subjects/sub-a/visual-artifacts",
                json={"title": "Blank HTML", "html_content": "  "},
            ).status_code
            == 422
        )

        # Invalid subtopic ownership on create and update.
        wrong_subtopic = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "Wrong subtopic",
                "subtopic_id": "sub-b.t1.s1",
                "html_content": "<div/>",
            },
        )
        assert wrong_subtopic.status_code == 400
        assert "not found in subject" in wrong_subtopic.json()["detail"]

        created = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={"title": "Valid", "subtopic_id": "sub-a.t1.s1", "html_content": "<div/>"},
        )
        assert created.status_code == 201
        artifact_id = created.json()["artifact_id"]
        bad_patch = client.patch(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}",
            json={"subtopic_id": "missing-subtopic"},
        )
        assert bad_patch.status_code == 400

        assert client.get("/api/visual-artifacts/art-does-not-exist").status_code == 404
        assert (
            client.get(f"/api/subjects/sub-a/visual-artifacts/art-missing").status_code
            == 404
        )



def test_visual_artifact_list_search_matches_title_and_description_case_insensitively(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_curriculum(client)
        first = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "BFS Queue Multi-State Trace",
                "description": "Step through frontier states.",
                "subtopic_id": "sub-a.t1.s1",
                "html_content": "<div>bfs</div>",
            },
        ).json()
        second = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "DFS Stack Trace",
                "description": "Queue vs stack contrast walkthrough.",
                "subtopic_id": "sub-a.t1.s2",
                "html_content": "<div>dfs</div>",
            },
        ).json()
        client.post(
            "/api/subjects/sub-b/visual-artifacts",
            json={
                "title": "Queue in another subject",
                "description": "Should stay isolated.",
                "html_content": "<div>other</div>",
            },
        )

        by_title = client.get(
            "/api/subjects/sub-a/visual-artifacts", params={"q": "QUEUE"}
        )
        assert by_title.status_code == 200, by_title.text
        assert {item["artifact_id"] for item in by_title.json()} == {
            first["artifact_id"],
            second["artifact_id"],
        }

        by_description = client.get(
            "/api/subjects/sub-a/visual-artifacts", params={"q": "frontier"}
        )
        assert by_description.status_code == 200
        assert [item["artifact_id"] for item in by_description.json()] == [
            first["artifact_id"]
        ]

        combined = client.get(
            "/api/subjects/sub-a/visual-artifacts",
            params={"q": "queue", "subtopic_id": "sub-a.t1.s2"},
        )
        assert combined.status_code == 200
        assert [item["artifact_id"] for item in combined.json()] == [
            second["artifact_id"]
        ]
        assert (
            client.get(
                "/api/subjects/sub-a/visual-artifacts", params={"q": "nothing"}
            ).json()
            == []
        )
