"""HTTP seam tests for Lesson Page generation, storage, refresh, and static export."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import connect_db, dump_json
from app.main import create_app


def _seed_subject_context(client: TestClient, db_path: Path) -> None:
    for sid, title in (("sub-a", "Networks"), ("sub-b", "Other")):
        resp = client.post("/api/subjects", json={"id": sid, "title": title})
        assert resp.status_code == 201, resp.text
    for sid, tid in (("sub-a", "sub-a.t1"), ("sub-b", "sub-b.t1")):
        resp = client.post(
            "/api/curriculum/topics",
            json={"id": tid, "subject_id": sid, "title": f"Topic {tid}"},
        )
        assert resp.status_code == 201, resp.text
    for sid, tid, subid, title in (
        ("sub-a", "sub-a.t1", "sub-a.t1.s1", "TCP Reliability"),
        ("sub-a", "sub-a.t1", "sub-a.t1.s2", "UDP Datagrams"),
        ("sub-b", "sub-b.t1", "sub-b.t1.s1", "Other Subtopic"),
    ):
        resp = client.post(
            "/api/curriculum/subtopics",
            json={
                "id": subid,
                "subject_id": sid,
                "topic_id": tid,
                "title": title,
            },
        )
        assert resp.status_code == 201, resp.text

    now = "2026-12-20T10:00:00Z"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                VALUES ('sess-prev', 'sub-a', 'learn', json_array('sub-a.t1.s1'), 'closed', ?, ?, ?)
                """,
                (now, now, now),
            )
            con.execute(
                """
                INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at)
                VALUES ('note-1', 'sub-a', 'sub-a.t1.s1', 'TCP Notes', 'ACK means next expected byte.', ?, ?)
                """,
                (now, now),
            )
            con.execute(
                """
                INSERT INTO session_summaries (
                    id, session_id, subject_id, subtopic_id,
                    covered_json, understood_json, struggled_json, summary_text, created_at
                ) VALUES ('sum-1', 'sess-prev', 'sub-a', 'sub-a.t1.s1', ?, ?, ?, ?, ?)
                """,
                (
                    dump_json(["cumulative ACKs"]),
                    dump_json(["sequence numbers"]),
                    dump_json(["delayed ACK timers"]),
                    "Covered cumulative ACKs and delayed ACK timers.",
                    "2026-12-21T10:00:00Z",
                ),
            )
            con.execute(
                """
                INSERT INTO misconceptions (id, subject_id, subtopic_id, session_id, text, status, remediation, created_at, updated_at)
                VALUES ('misc-1', 'sub-a', 'sub-a.t1.s1', 'sess-prev', 'ACK is the last received byte', 'open', 'Use next-expected-byte rule', ?, ?)
                """,
                (now, now),
            )
    anchor = client.post(
        "/api/subjects/sub-a/teaching-anchors",
        json={
            "subtopic_id": "sub-a.t1.s1",
            "title": "Receipt Tape Analogy",
            "scenario": "Shipping warehouse",
            "explanation_hook": "Numbered boxes + highest contiguous receipt",
            "mental_model": "Cumulative ACK watermark",
        },
    )
    assert anchor.status_code == 201, anchor.text
    artifact = client.post(
        "/api/subjects/sub-a/visual-artifacts",
        json={
            "title": "ACK State Trace",
            "description": "Step through cumulative acknowledgments.",
            "subtopic_id": "sub-a.t1.s1",
            "html_content": "<div id='stage'><button id='next'>Next</button></div>",
            "css_content": "#stage { padding: 8px; }",
            "js_content": "document.getElementById('next').onclick = () => {};",
        },
    )
    assert artifact.status_code == 201, artifact.text


def test_get_missing_lesson_page_is_read_only(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)

        missing = client.get("/api/lessons/sub-a.t1.s1")
        assert missing.status_code == 404, missing.text
        assert missing.json()["error"]["code"] == "LESSON_PAGE_NOT_FOUND"
        with closing(connect_db(db_path)) as con:
            assert con.execute("SELECT COUNT(*) FROM lesson_pages").fetchone()[0] == 0


def test_subject_lesson_list_returns_only_persisted_pages(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)

        assert client.get("/api/subjects/sub-a/lessons").json() == []
        created = client.post("/api/lessons/sub-a.t1.s1/refresh")
        assert created.status_code == 200, created.text
        other_subject = client.post("/api/lessons/sub-b.t1.s1/refresh")
        assert other_subject.status_code == 200, other_subject.text

        listed = client.get("/api/subjects/sub-a/lessons")
        assert listed.status_code == 200, listed.text
        assert listed.json() == [
            {
                "subtopic_id": "sub-a.t1.s1",
                "subject_id": "sub-a",
                "subtopic_title": "TCP Reliability",
                "generated_reason": "manual_refresh",
                "updated_at": created.json()["updated_at"],
            }
        ]
        assert client.get("/api/subjects/sub-a/lessons").json() == listed.json()
        assert client.get("/api/subjects/unknown/lessons").status_code == 404
        with closing(connect_db(db_path)) as con:
            assert con.execute("SELECT COUNT(*) FROM lesson_pages").fetchone()[0] == 2


def test_manual_refresh_creates_rich_compact_page_and_resolves_ids(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)

        resp = client.post("/api/lessons/sub-a.t1.s1/refresh")
        assert resp.status_code == 200, resp.text
        page = resp.json()
        assert page["subtopic_id"] == "sub-a.t1.s1"
        assert page["subject_id"] == "sub-a"
        assert page["generated_reason"] == "manual_refresh"
        assert page["updated_at"]
        assert page["summary_markdown"].startswith("# TCP Reliability")
        assert "ACK means next expected byte." in page["summary_markdown"]
        assert "Recent Session Takeaways" not in page["summary_markdown"]
        assert "Covered cumulative ACKs and delayed ACK timers." not in page["summary_markdown"]
        assert "delayed ACK timers" not in page["summary_markdown"]
        assert "ACK is the last received byte" in page["summary_markdown"]
        assert "Use next-expected-byte rule" in page["summary_markdown"]

        anchor_id = client.get("/api/subjects/sub-a/teaching-anchors").json()[0]["id"]
        artifact_id = client.get("/api/subjects/sub-a/visual-artifacts").json()[0]["artifact_id"]
        assert page["anchor_ids"] == [anchor_id]
        assert page["embedded_artifact_ids"] == [artifact_id]
        assert [a["id"] for a in page["anchors"]] == [anchor_id]
        assert page["anchors"][0]["title"] == "Receipt Tape Analogy"
        assert page["anchors"][0]["mental_model"] == "Cumulative ACK watermark"
        assert [a["artifact_id"] for a in page["embedded_artifacts"]] == [artifact_id]
        artifact = page["embedded_artifacts"][0]
        assert artifact["title"] == "ACK State Trace"
        assert artifact["html_content"] == "<div id='stage'><button id='next'>Next</button></div>"
        assert artifact["css_content"] == "#stage { padding: 8px; }"
        assert "onclick" in artifact["js_content"]

        # Storage uses the existing lesson_pages schema and persists IDs/reason.
        with closing(connect_db(db_path)) as con:
            row = con.execute(
                "SELECT * FROM lesson_pages WHERE subtopic_id = 'sub-a.t1.s1'"
            ).fetchone()
            assert row is not None
            assert row["subject_id"] == "sub-a"
            assert row["generated_reason"] == "manual_refresh"
            assert row["summary_markdown"] == page["summary_markdown"]
            assert artifact_id in row["embedded_artifact_ids_json"]
            assert anchor_id in row["anchor_ids_json"]

        # GET returns the stored page without generating a new revision.
        again = client.get("/api/lessons/sub-a.t1.s1").json()
        assert again == page


def test_manual_refresh_regenerates_lesson_page_and_updates_embedded_ids(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        first = client.post("/api/lessons/sub-a.t1.s1/refresh").json()
        assert first["generated_reason"] == "manual_refresh"

        # Update note and add a second artifact; refresh must build a new snapshot.
        client.put(
            "/api/subjects/sub-a/notes/sub-a.t1.s1",
            json={"title": "TCP Notes", "content_markdown": "Fresh refreshed note body."},
        )
        second_artifact = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "Window Scaling",
                "description": "Window sizing demo.",
                "subtopic_id": "sub-a.t1.s1",
                "html_content": "<div>window</div>",
            },
        )
        assert second_artifact.status_code == 201, second_artifact.text

        # Set an older stored timestamp so refresh visibly updates updated_at.
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    "UPDATE lesson_pages SET updated_at = '2026-01-01T00:00:00Z' WHERE subtopic_id = 'sub-a.t1.s1'"
                )

        refreshed = client.post("/api/lessons/sub-a.t1.s1/refresh")
        assert refreshed.status_code == 200, refreshed.text
        page = refreshed.json()
        assert page["generated_reason"] == "manual_refresh"
        assert page["updated_at"] != "2026-01-01T00:00:00Z"
        assert "Fresh refreshed note body." in page["summary_markdown"]
        assert {a["title"] for a in page["embedded_artifacts"]} == {
            "ACK State Trace",
            "Window Scaling",
        }
        assert set(page["embedded_artifact_ids"]) == {
            a["artifact_id"] for a in page["embedded_artifacts"]
        }

        # Refreshed page is now the stored page returned by GET.
        fetched = client.get("/api/lessons/sub-a.t1.s1").json()
        assert fetched["generated_reason"] == "manual_refresh"
        assert fetched["summary_markdown"] == page["summary_markdown"]


def test_lesson_page_errors_and_subject_isolation(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)

        assert client.get("/api/lessons/unknown-subtopic").status_code == 404
        assert client.post("/api/lessons/unknown-subtopic/refresh").status_code == 404
        assert client.get("/api/lessons/unknown-subtopic/export").status_code == 404

        # A subject B artifact without a subtopic must not leak into subject A's lesson.
        client.post(
            "/api/subjects/sub-b/visual-artifacts",
            json={"title": "Subject B Artifact", "html_content": "<div>b</div>"},
        )
        page = client.post("/api/lessons/sub-a.t1.s1/refresh").json()
        assert {a["title"] for a in page["embedded_artifacts"]} == {"ACK State Trace"}
        assert all(a["subject_id"] == "sub-a" for a in page["embedded_artifacts"])

        # Subtopic with no artifacts/anchors/notes/pack still builds a valid page.
        sparse = client.post("/api/lessons/sub-a.t1.s2/refresh")
        assert sparse.status_code == 200, sparse.text
        sparse_page = sparse.json()
        assert sparse_page["summary_markdown"].startswith("# UDP Datagrams")
        assert sparse_page["embedded_artifact_ids"] == []
        assert sparse_page["embedded_artifacts"] == []
        assert sparse_page["anchor_ids"] == []
        assert sparse_page["anchors"] == []


def test_lesson_page_export_is_self_contained_static_html(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)

        # Exporting a missing Lesson Page returns 404 and does not generate one.
        absent = client.get("/api/lessons/sub-a.t1.s1/export")
        assert absent.status_code == 404, absent.text
        with closing(connect_db(db_path)) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM lesson_pages WHERE subtopic_id = 'sub-a.t1.s1'"
                ).fetchone()
                is None
            )
        refreshed = client.post("/api/lessons/sub-a.t1.s1/refresh")
        assert refreshed.status_code == 200, refreshed.text

        exported = client.get("/api/lessons/sub-a.t1.s1/export")
        assert exported.status_code == 200, exported.text
        assert exported.headers["content-type"].startswith("text/html")
        assert "attachment" in exported.headers.get("content-disposition", "")
        html = exported.text
        assert html.startswith("<!DOCTYPE html>")
        assert "<title>" in html
        assert "TCP Reliability" in html
        assert "ACK means next expected byte." in html
        assert "Receipt Tape Analogy" in html
        assert "data-anchor-id=" in html
        assert "Related Anchors" in html
        assert "Cumulative ACK watermark" not in html
        assert "Shipping warehouse" not in html
        assert "ACK State Trace" in html
        assert "sandbox=\"allow-scripts\"" in html
        assert "srcdoc=" in html
        assert "data-artifact-id=\"art-" in html
        assert 'style="height: 180px;"' in html
        assert "scrolling=\"no\"" not in html
        assert "visual-artifact-resize" in html
        assert "frame.contentWindow !== event.source" in html
        assert "MAX_HEIGHT = 4000" in html
        assert "MIN_HEIGHT = 80" in html
        assert "&lt;div id=&#x27;stage&#x27;&gt;" in html or "&lt;div id='stage'&gt;" in html
        assert "document.getElementById" in html
        # Self-contained: no external stylesheets or scripts.
        assert "<link" not in html.lower()
        assert "<script src" not in html.lower()
        assert "http://" not in html
        assert "https://" not in html


def _insert_session(
    db_path: Path,
    *,
    session_id: str,
    targets: list[str],
    turns: list[tuple[str, str]],
    mode: str = "learn",
) -> None:
    now = "2026-12-22T10:00:00Z"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sessions (
                    id, subject_id, mode, targets_json, status,
                    started_at, created_at, updated_at
                ) VALUES (?, 'sub-a', ?, ?, 'active', ?, ?, ?)
                """,
                (session_id, mode, dump_json(targets), now, now, now),
            )
            for idx, (role, content) in enumerate(turns):
                con.execute(
                    """
                    INSERT INTO session_turns (
                        id, session_id, role, content, tool_calls_json,
                        metadata_json, position, created_at
                    ) VALUES (?, ?, ?, ?, '[]', '{}', ?, ?)
                    """,
                    (f"{session_id}-t{idx}", session_id, role, content, idx, now),
                )


def _set_progress(
    db_path: Path,
    subtopic_id: str,
    *,
    mastery: float,
    last_score: float | None,
) -> None:
    now = "2026-12-22T10:00:00Z"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO progress_subtopics (
                    subtopic_id, subject_id, mastery, confidence, last_score,
                    last_assessed_at, updated_at
                ) VALUES (?, 'sub-a', ?, 0.5, ?, ?, ?)
                ON CONFLICT(subtopic_id) DO UPDATE SET
                    mastery = excluded.mastery,
                    last_score = excluded.last_score,
                    updated_at = excluded.updated_at
                """,
                (subtopic_id, mastery, last_score, now, now),
            )


def test_close_low_score_session_auto_generates_lesson_page(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        _set_progress(db_path, "sub-a.t1.s1", mastery=1.2, last_score=1.0)
        _insert_session(
            db_path,
            session_id="sess-low",
            targets=["sub-a.t1.s1"],
            turns=[
                ("user", "Explain delayed ACKs"),
                ("assistant", "Delayed ACKs reduce overhead; watch timers."),
            ],
        )

        closed = client.post("/api/sessions/sess-low/close")
        assert closed.status_code == 200, closed.text
        body = closed.json()
        assert body["status"] == "closed"
        assert body["session_summary"] is not None
        assert len(body["lesson_pages"]) == 1
        page = body["lesson_pages"][0]
        assert page["subtopic_id"] == "sub-a.t1.s1"
        assert page["generated_reason"] == "low_score_auto"
        assert "ACK means next expected byte." in page["summary_markdown"]
        assert "Recent Session Takeaways" not in page["summary_markdown"]
        assert "Delayed ACKs reduce overhead" not in page["summary_markdown"]
        assert "delayed ACKs" not in page["summary_markdown"].lower()
        assert page["embedded_artifact_ids"]
        assert [a["title"] for a in page["embedded_artifacts"]] == ["ACK State Trace"]
        assert page["anchors"][0]["title"] == "Receipt Tape Analogy"

        # The auto-created page is stored and served by GET without regeneration.
        fetched = client.get("/api/lessons/sub-a.t1.s1").json()
        assert fetched["generated_reason"] == "low_score_auto"
        assert fetched["updated_at"] == page["updated_at"]
        assert fetched["summary_markdown"] == page["summary_markdown"]


def test_close_high_score_session_skips_auto_generation_but_manual_refresh_works(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        _set_progress(db_path, "sub-a.t1.s1", mastery=3.4, last_score=3.0)
        _insert_session(
            db_path,
            session_id="sess-high",
            targets=["sub-a.t1.s1"],
            turns=[
                ("user", "Review ACK math"),
                ("assistant", "Cumulative ACK acknowledges all prior bytes."),
            ],
        )
        closed = client.post("/api/sessions/sess-high/close")
        assert closed.status_code == 200, closed.text
        assert closed.json()["lesson_pages"] == []
        with closing(connect_db(db_path)) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM lesson_pages WHERE subtopic_id = 'sub-a.t1.s1'"
                ).fetchone()
                is None
            )

        # Session with a low latest score but high mastery still auto-generates.
        _set_progress(db_path, "sub-a.t1.s1", mastery=3.2, last_score=1.25)
        _insert_session(
            db_path,
            session_id="sess-low-score",
            targets=["sub-a.t1.s1"],
            turns=[
                ("user", "Quick check"),
                ("assistant", "You missed delayed ACK behavior."),
            ],
        )
        closed_low = client.post("/api/sessions/sess-low-score/close")
        assert closed_low.status_code == 200, closed_low.text
        assert [p["subtopic_id"] for p in closed_low.json()["lesson_pages"]] == [
            "sub-a.t1.s1"
        ]
        assert closed_low.json()["lesson_pages"][0]["generated_reason"] == "low_score_auto"

        # Manual refresh still regenerates any subtopic regardless of score.
        refreshed = client.post("/api/lessons/sub-a.t1.s2/refresh")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["generated_reason"] == "manual_refresh"


def test_close_threshold_is_configurable_via_env_and_policy(
    temp_db_paths: dict[str, Path],
    monkeypatch,
) -> None:
    db_path = temp_db_paths["workbench_db"]
    monkeypatch.setenv("LESSON_PAGE_MASTERY_THRESHOLD", "3.0")
    app = create_app()
    with TestClient(app) as client:
        _seed_subject_context(client, db_path)
        _set_progress(db_path, "sub-a.t1.s1", mastery=2.8, last_score=2.8)
        _insert_session(
            db_path,
            session_id="sess-env-threshold",
            targets=["sub-a.t1.s1"],
            turns=[("user", "Go"), ("assistant", "Covered TCP windows.")],
        )
        closed = client.post("/api/sessions/sess-env-threshold/close")
        assert closed.status_code == 200, closed.text
        assert len(closed.json()["lesson_pages"]) == 1

        # Policy config overrides the settings default for subsequent closes.
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO policy_config (key, value_json, updated_at)
                    VALUES ('lesson_page', ?, '2026-12-22T11:00:00Z')
                    ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                    """,
                    ('{"threshold": 1.0}',),
                )
        _set_progress(db_path, "sub-a.t1.s1", mastery=2.8, last_score=2.8)
        _insert_session(
            db_path,
            session_id="sess-policy-high",
            targets=["sub-a.t1.s1"],
            turns=[("user", "Go"), ("assistant", "Covered TCP windows.")],
        )
        closed_high = client.post("/api/sessions/sess-policy-high/close")
        assert closed_high.status_code == 200, closed_high.text
        assert closed_high.json()["lesson_pages"] == []


def test_close_with_multiple_targets_generates_only_below_threshold_and_no_empty_session(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        _set_progress(db_path, "sub-a.t1.s1", mastery=1.0, last_score=1.5)
        _set_progress(db_path, "sub-a.t1.s2", mastery=3.5, last_score=3.5)
        _insert_session(
            db_path,
            session_id="sess-multi",
            targets=["sub-a.t1.s1", "sub-a.t1.s2", "unknown-subtopic"],
            turns=[
                ("user", "Compare TCP and UDP"),
                ("assistant", "TCP is reliable; UDP is datagram-based."),
            ],
        )
        closed = client.post("/api/sessions/sess-multi/close")
        assert closed.status_code == 200, closed.text
        assert [p["subtopic_id"] for p in closed.json()["lesson_pages"]] == [
            "sub-a.t1.s1"
        ]

        _insert_session(
            db_path,
            session_id="sess-empty",
            targets=["sub-a.t1.s1"],
            turns=[],
        )
        empty_closed = client.post("/api/sessions/sess-empty/close")
        assert empty_closed.status_code == 200, empty_closed.text
        assert empty_closed.json()["lesson_pages"] == []
        with closing(connect_db(db_path)) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM lesson_pages WHERE subtopic_id = 'sub-a.t1.s2'"
                ).fetchone()
                is None
            )




def test_export_get_requires_stored_page_and_escapes_artifact_content(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        artifact = client.post(
            "/api/subjects/sub-a/visual-artifacts",
            json={
                "title": "Uppercase Close Tags",
                "description": "Exercises case-insensitive HTML end tags.",
                "subtopic_id": "sub-a.t1.s2",
                "html_content": "<div>Case tags</div>",
                "css_content": "/* </STYLE> still css */",
                "js_content": "const closing = '</SCRIPT>'; console.log(closing);",
            },
        )
        assert artifact.status_code == 201, artifact.text

        absent = client.get("/api/lessons/sub-a.t1.s2/export")
        assert absent.status_code == 404, absent.text
        with closing(connect_db(db_path)) as con:
            assert (
                con.execute(
                    "SELECT 1 FROM lesson_pages WHERE subtopic_id = 'sub-a.t1.s2'"
                ).fetchone()
                is None
            )

        refreshed = client.post("/api/lessons/sub-a.t1.s2/refresh")
        assert refreshed.status_code == 200, refreshed.text
        exported = client.get("/api/lessons/sub-a.t1.s2/export")
        assert exported.status_code == 200, exported.text
        html = exported.text
        assert "\\/style" in html
        assert "\\/script" in html
        assert "</STYLE" not in html
        assert "</SCRIPT" not in html

        stored = client.get("/api/lessons/sub-a.t1.s2")
        assert stored.status_code == 200, stored.text
        assert client.post("/api/lessons/sub-a.t1.s2/generate").status_code == 404

def test_deleted_embedded_artifact_is_pruned_from_lesson_page(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        generated = client.post("/api/lessons/sub-a.t1.s1/refresh").json()
        artifact_id = generated["embedded_artifact_ids"][0]
        assert generated["embedded_artifacts"][0]["artifact_id"] == artifact_id

        deleted = client.delete(
            f"/api/subjects/sub-a/visual-artifacts/{artifact_id}"
        )
        assert deleted.status_code == 204

        after = client.get("/api/lessons/sub-a.t1.s1")
        assert after.status_code == 200, after.text
        page = after.json()
        assert artifact_id not in page["embedded_artifact_ids"]
        assert page["embedded_artifacts"] == []


def test_close_visualize_session_still_auto_generates_low_score_lesson_page(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    with TestClient(create_app()) as client:
        _seed_subject_context(client, db_path)
        _set_progress(db_path, "sub-a.t1.s1", mastery=1.1, last_score=1.0)
        _insert_session(
            db_path,
            session_id="sess-visualize-close",
            targets=["sub-a.t1.s1"],
            turns=[
                ("user", "Show me TCP reliability"),
                ("assistant", "Here is the cumulative ACK trace."),
            ],
            mode="visualize",
        )
        closed = client.post("/api/sessions/sess-visualize-close/close")
        assert closed.status_code == 200, closed.text
        body = closed.json()
        assert body["session_summary"] is None
        assert [p["subtopic_id"] for p in body["lesson_pages"]] == ["sub-a.t1.s1"]
        assert body["lesson_pages"][0]["generated_reason"] == "low_score_auto"
