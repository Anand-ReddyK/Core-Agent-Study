"""HTTP/SSE + Resume tests for the Knowledge Pack gate, pack REST API, and research batch graph."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import closing
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.checkpointer import open_checkpointer
from app.db import connect_db
from app.main import create_app
from app.runtime.research_graph import build_research_graph
from test_stream_reconnect import _frames, _serve


def _seed_subject_with_topic(
    client: TestClient,
    *,
    subject_id: str = "cn",
    topic_id: str = "cn.foundations",
    topic_title: str = "Foundations",
    subtopics: list[tuple[str, str]] | None = None,
) -> None:
    if client.get(f"/api/subjects/{subject_id}").status_code == 404:
        assert (
            client.post(
                "/api/subjects",
                json={"id": subject_id, "title": subject_id.upper()},
            ).status_code
            == 201
        )
    assert (
        client.post(
            "/api/curriculum/topics",
            json={"id": topic_id, "subject_id": subject_id, "title": topic_title},
        ).status_code
        == 201
    )
    items = subtopics or [
        (f"{topic_id}.models", "OSI & TCP/IP Models"),
        (f"{topic_id}.switching", "Circuit vs Packet Switching"),
    ]
    for idx, (sid, title) in enumerate(items):
        assert (
            client.post(
                "/api/curriculum/subtopics",
                json={
                    "id": sid,
                    "subject_id": subject_id,
                    "topic_id": topic_id,
                    "title": title,
                    "order_index": idx,
                },
            ).status_code
            == 201
        )


def _seed_source(
    client: TestClient,
    *,
    subject_id: str = "cn",
    source_id: str = "CNP3",
    title: str = "Computer Networking: Principles, Protocols and Practice",
    url: str = "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
) -> None:
    resp = client.post(
        f"/api/subjects/{subject_id}/sources",
        json={
            "id": source_id,
            "authority_type": "authoritative_textbook",
            "evidence_quality": "primary",
            "title": title,
            "url": url,
        },
    )
    assert resp.status_code == 201, resp.text


def _sample_pack(
    subtopic_id: str,
    *,
    source_id: str = "CNP3",
    title: str = "OSI and TCP/IP models",
) -> dict[str, Any]:
    pack = {
        "subtopic_id": subtopic_id,
        "title": title,
        "version_scope": "Conceptual reference models from CNP3 third edition.",
        "valid_until": "2027-12-18",
        "outcomes": {
            "interview_ready": "Name layers and responsibilities.",
        },
        "sources": [source_id],
        "claims": [
            {
                "claim_id": "C-FIVE-LAYERS",
                "claim_type": "technical_semantics",
                "statement": "CNP3 uses a five-layer reference model.",
                "scope": {"subject": "cn"},
                "source_ids": [source_id],
                "locators": [
                    {
                        "source_id": source_id,
                        "section": "The reference models",
                        "url": "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
                    }
                ],
            }
        ],
        "misconceptions": [
            {
                "misconception_id": "M-1",
                "misconception": "TCP/IP strictly mandates 7 layers.",
                "correction": "The 7-layer stack is the OSI reference model.",
                "claim_ids": ["C-FIVE-LAYERS"],
                "source_ids": [source_id],
            }
        ],
    }
    if source_id.startswith("local-"):
        pack["claims"][0]["locators"][0].pop("url")
    return pack


def test_learn_gate_blocks_unpacked_subtopic_and_readiness_mirrors(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_with_topic(client)

        readiness = client.get(
            "/api/subjects/cn/readiness",
            params=[("mode", "learn"), ("target", "cn.foundations.models")],
        )
        assert readiness.status_code == 200, readiness.text
        r_body = readiness.json()
        assert r_body["ready"] is False
        assert r_body["code"] == "pack_missing"
        assert r_body["subject_id"] == "cn"
        assert r_body["subtopic_id"] == "cn.foundations.models"
        assert r_body["topic_id"] == "cn.foundations"
        assert r_body["topic_title"] == "Foundations"
        assert [m["id"] for m in r_body["missing_subtopics"]] == ["cn.foundations.models"]
        assert [s["id"] for s in r_body["sibling_unpacked"]] == [
            "cn.foundations.models",
            "cn.foundations.switching",
        ]

        blocked = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "learn",
                "targets": ["cn.foundations.models"],
            },
        )
        assert blocked.status_code == 409, blocked.text
        payload = blocked.json()
        assert payload["error"]["code"] == "pack_missing"
        assert payload["readiness"]["topic_id"] == "cn.foundations"
        assert payload["readiness"]["topic_title"] == "Foundations"
        assert [s["id"] for s in payload["readiness"]["sibling_unpacked"]] == [
            "cn.foundations.models",
            "cn.foundations.switching",
        ]

        # Empty targets stay allowed (Spec 2 chat streaming compatibility)
        open_sess = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "learn", "targets": []},
        )
        assert open_sess.status_code == 201, open_sess.text


def test_knowledge_packs_get_put_validation_and_subject_isolation(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as client:
        _seed_subject_with_topic(client, subject_id="cn", topic_id="cn.foundations")
        _seed_subject_with_topic(
            client,
            subject_id="os",
            topic_id="os.procs",
            topic_title="Processes",
            subtopics=[("os.procs.threads", "Threads")],
        )
        _seed_source(client, subject_id="cn", source_id="CNP3")

        # Initial status list shows both missing
        listing = client.get("/api/subjects/cn/knowledge-packs")
        assert listing.status_code == 200, listing.text
        summary = listing.json()
        assert summary["total_subtopics"] == 2
        assert summary["packed_count"] == 0
        assert summary["missing_count"] == 2
        assert all(item["has_active_pack"] is False for item in summary["items"])

        # Missing pack returns 404 PACK_NOT_FOUND
        missing = client.get("/api/subjects/cn/knowledge-packs/cn.foundations.models")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "PACK_NOT_FOUND"

        # Invalid draft rejected with 400 and structured validation_errors
        bad_draft = _sample_pack("cn.foundations.models", source_id="UNKNOWN_SRC")
        bad_draft["claims"][0]["locators"] = []
        bad_resp = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=bad_draft,
        )
        assert bad_resp.status_code == 400, bad_resp.text
        assert len(bad_resp.json()["validation_errors"]) >= 1

        # Cross-subject subtopic lookup rejected
        cross = client.get("/api/subjects/cn/knowledge-packs/os.procs.threads")
        assert cross.status_code == 404

        # Valid PUT creates active revision 1 and unblocks learn
        good_draft = _sample_pack("cn.foundations.models", source_id="CNP3")
        put1 = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=good_draft,
        )
        assert put1.status_code == 200, put1.text
        detail1 = put1.json()
        assert detail1["status"] == "active"
        assert detail1["active_revision"] == 1
        assert len(detail1["claims"]) == 1
        assert detail1["revisions"][0]["revision"] == 1

        # Readiness now ready for packed target, still blocked for unpacked sibling
        r_ready = client.get(
            "/api/subjects/cn/readiness",
            params=[("mode", "learn"), ("target", "cn.foundations.models")],
        )
        assert r_ready.status_code == 200
        assert r_ready.json()["ready"] is True

        sess_ok = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "learn", "targets": ["cn.foundations.models"]},
        )
        assert sess_ok.status_code == 201, sess_ok.text

        # Second PUT bumps revision to 2 and marks rev 1 superseded
        good_draft["title"] = "OSI and TCP/IP models (edited)"
        put2 = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=good_draft,
        )
        assert put2.status_code == 200
        detail2 = put2.json()
        assert detail2["active_revision"] == 2
        assert detail2["pack"]["title"] == "OSI and TCP/IP models (edited)"
        rev_statuses = {r["revision"]: r["status"] for r in detail2["revisions"]}
        assert rev_statuses == {1: "superseded", 2: "active"}

        # Status summary reflects 1 packed, 1 missing; os stays isolated (0 packed)
        cn_summary = client.get("/api/subjects/cn/knowledge-packs").json()
        assert cn_summary["packed_count"] == 1
        assert cn_summary["missing_count"] == 1
        os_summary = client.get("/api/subjects/os/knowledge-packs").json()
        assert os_summary["total_subtopics"] == 1
        assert os_summary["packed_count"] == 0


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class _FakeResearchChatModel(BaseChatModel):
    response_text: str = ""
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    script: Callable[[list[BaseMessage]], str] | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-research"

    def _response(self, messages: list[BaseMessage]) -> str:
        if self.script:
            return self.script(messages)
        if str(messages[0].content).startswith("Independently audit"):
            payload = json.loads(str(messages[-1].content))
            return json.dumps({"verdicts": {
                key: {
                    "verdict": "supported", "covers": list(claim["required_outcomes"]),
                    "quotes": {ref: payload["passages"][ref]["excerpt"] for ref in claim["citations"]},
                }
                for key, claim in payload["claims"].items()
            }})
        return self.response_text

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        response = self._response(messages)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=response))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        response = self._response(messages)
        chunk = AIMessageChunk(content=response)
        if run_manager:
            await run_manager.on_llm_new_token(response, chunk=ChatGenerationChunk(message=chunk))
        yield ChatGenerationChunk(message=chunk)


def _seed_provider_and_search(
    client: TestClient,
    *,
    search_api_key: str = "tvly-test-key",
    fallback_enabled: bool = False,
) -> None:
    resp = client.post(
        "/api/providers",
        json={
            "id": "openai",
            "name": "OpenAI",
            "kind": "openai",
            "api_key": "sk-test-1234",
            "default_model": "gpt-4o-mini",
            "is_enabled": True,
        },
    )
    assert resp.status_code == 201, resp.text
    s_resp = client.put(
        "/api/settings/search",
        json={
            "provider": "tavily",
            "api_key": search_api_key,
            "is_enabled": True,
            "fallback_enabled": fallback_enabled,
        },
    )
    assert s_resp.status_code == 200, s_resp.text


def _make_research_transport(
    *,
    search_status: int = 200,
    search_body: dict[str, Any] | None = None,
    page_html: str = "<html><head><title>CNP3 Ref Models</title></head><body><h1>Reference Models</h1><p>Five layers: Physical, Datalink, Network, Transport, Application.</p></body></html>",
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            if search_status != 200:
                return httpx.Response(
                    search_status,
                    json={"detail": f"Upstream error {search_status}"},
                )
            body = search_body or {
                "results": [
                    {
                        "title": "CNP3 Reference Models",
                        "url": "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
                        "content": "Five-layer reference model derived from OSI.",
                    }
                ]
            }
            return httpx.Response(200, json=body)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=page_html,
        )

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("repair_succeeds", [False, True])
def test_research_audits_and_repairs_three_targets(
    temp_db_paths: dict[str, Path], repair_succeeds: bool,
) -> None:
    models, switching, routing = [f"cn.foundations.{name}" for name in ("models", "switching", "routing")]
    base = "https://docs.example.test"
    passages = {
        "models": "Reference Models separate responsibilities by layer.",
        "switching": "Packet Switching forwards packets independently.",
        "routing": "Shortest Path Routing uses link weights, not the alphabetical order of routers.",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [
                {"title": name, "url": f"{base}/{name}"}
                for name in ("dead", "models", "switching", "routing", "unneeded")
            ]})
        if request.url.path == "/dead":
            return httpx.Response(404)
        return httpx.Response(200, text=passages[request.url.path.removeprefix("/")])

    def pack(target: str, claim_id: str, statement: str, source: str) -> dict[str, Any]:
        result = _sample_pack(target, source_id=f"web-{source}")
        result["title"] = target.rsplit(".", 1)[-1]
        result["version_scope"] = "Conceptual"
        result["misconceptions"] = []
        claim = result["claims"][0]
        claim.update(claim_id=claim_id, statement=statement)
        claim["locators"][0]["url"] = f"{base}/{source}"
        return result

    good = pack(models, "valid", passages["models"], "models")
    irrelevant = pack(switching, "irrelevant", "Packet Switching sorts packets by source address.", "models")
    unread = pack(switching, "unread", "Packets must all use the same path.", "dead")
    irrelevant["claims"] += unread["claims"]
    irrelevant["claims"] += pack(switching, "invented-quote", "Packet headers specify a 12-hop limit.", "switching")["claims"]
    irrelevant["claims"] += pack(switching, "keep", "Packets are forwarded independently.", "switching")["claims"]
    contradicted = pack(routing, "contradiction", "Shortest Path Routing uses alphabetical order.", "routing")
    repair_requests = []
    critic_requests = []

    def script(messages: list[BaseMessage]) -> str:
        system = str(messages[0].content)
        if system.startswith("Independently audit"):
            payload = json.loads(str(messages[-1].content))
            critic_requests.append(payload)
            verdicts = {}
            for key, claim in payload["claims"].items():
                statement = claim["statement"]
                verdicts[key] = {
                    "verdict": "contradicted" if statement.endswith("uses alphabetical order.")
                    else "unsupported" if "sorts packets" in statement else "supported",
                    "covers": ["order"] if statement == passages["switching"] else [],
                    "quotes": {
                        ref: "The critic invented this supporting span." if "12-hop" in statement
                        else payload["passages"][ref]["excerpt"]
                        for ref in claim["citations"]
                    },
                }
            return json.dumps({"verdicts": verdicts})
        if system.startswith("Repair the affected"):
            repair_requests.append(json.loads(str(messages[-1].content)))
            if repair_succeeds and len(repair_requests) == 1:
                fixed = pack(switching, "fixed", passages["switching"], "switching")
                fixed["outcomes"]["order"] = "Explain how packets are independently forwarded."
                forged = {**good, "title": "Replacement was not requested"}
                return json.dumps({"packs": [forged, fixed]})
            if repair_succeeds:
                fixed = pack(routing, "fixed", passages["routing"], "routing")
                return json.dumps({"packs": [fixed]})
            replacements = json.loads(json.dumps([irrelevant, contradicted]))
            for replacement in replacements:
                for claim in replacement["claims"]:
                    claim["claim_id"] += "-renamed"
                    source_id = claim["source_ids"][0]
                    alias = f"{source_id}-alias"
                    claim["source_ids"] = [alias]
                    claim["locators"][0]["source_id"] = alias
            return json.dumps({"packs": replacements})
        return json.dumps({
            "packs": [good, irrelevant, contradicted],
            "sources": [{"id": f"web-{source}-alias", "url": f"{base}/{source}"} for source in ("dead", *passages)],
        })

    model = _FakeResearchChatModel(script=script)
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: model
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[
            (models, "Reference Models"), (switching, "Packet Switching"), (routing, "Shortest Path Routing"),
        ])
        intended_outcome = client.patch(f"/api/curriculum/subtopics/{switching}", json={
            "outcomes": {"order": "Explain how packets are independently forwarded."},
        })
        assert intended_outcome.status_code == 200, intended_outcome.text
        _seed_provider_and_search(client)
        pack_url = f"/api/subjects/cn/knowledge-packs/{models}"
        if not repair_succeeds:
            _seed_source(client, source_id="web-models", title="Reference Models", url=f"{base}/models")
            previous = client.put(pack_url, json=good)
            assert previous.status_code == 200, previous.text
        session_id = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [models, switching, routing],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Research all three."})
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        expected_tail = ["interrupt", "done"] if repair_succeeds else ["final", "done"]
        assert [name for name, _ in events][-2:] == expected_tail
        repair = repair_requests[0]
        assert [item["subtopic_id"] for item in repair["packs"]] == [switching, routing]
        assert {"unread_source", "unsupported", "contradicted", "uncertain"} <= {item["code"] for item in repair["defects"]}
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == (0 if repair_succeeds else 1)
        if repair_succeeds:
            assert len(repair_requests) == len(critic_requests) - 1 == 2
            assert [item["subtopic_id"] for item in repair_requests[1]["packs"]] == [routing]
            audits = [
                data["details"]["defects"] for name, data in events
                if name == "stage" and data["stage"] == "audit_evidence" and data["status"] == "done"
            ]
            assert len(audits[0]) > len(audits[1]) > len(audits[2]) == 0
            review = next(data["payload"] for name, data in events if name == "interrupt")
            assert review["packs"][0] == good
            assert [claim["claim_id"] for claim in review["packs"][1]["claims"]] == ["keep", "fixed"]
            response = client.post("/api/chat/resume", json={
                "session_id": session_id, "expected_progress": review["expected_progress"],
                "value": {"decision": "approve"},
            })
            assert response.status_code == 200 and "Approved and saved 3" in response.text
            assert len(critic_requests) == 3  # Unchanged approval reuses the verified evidence.
            saved = client.get(f"/api/subjects/cn/knowledge-packs/{switching}").json()
            assert [claim["claim_id"] for claim in saved["claims"]] == ["keep", "fixed"]
            return

        assert not any(name == "interrupt" for name, _ in events), events
        assert events[-1][1]["interrupted"] is False
        assert len(repair_requests) == len(critic_requests) == 1
        status = client.get(f"/api/sessions/{session_id}/turns").json()
        assert status["has_pending_interrupt"] is False
        assert status["progress"]["tasks"][-1]["status"] == "blocked"
        assert "No Knowledge Packs were saved" in response.text
        persisted = client.get(pack_url).json()
        assert persisted["active_revision"] == 1
        assert persisted["content_digest"] == previous.json()["content_digest"]


def test_research_backfills_reads_and_reports_missing_coverage_without_alias_inflation(
    temp_db_paths: dict[str, Path],
) -> None:
    base = "https://docs.example.test"
    candidates = ["dead", "blocked", "old", "mirror", "replacement"]
    target_ids = ["cn.foundations.models", "cn.foundations.switching", "cn.foundations.routing"]
    fetched: list[str] = []
    passage = "Reference Models distinguish service interfaces from implementations."

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": [
                {"title": name, "url": f"{base}/{name}"} for name in candidates
            ]})
        fetched.append(str(request.url))
        assert request.url.host == "docs.example.test"
        match request.url.path:
            case "/dead":
                return httpx.Response(404)
            case "/blocked":
                return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
            case "/old":
                return httpx.Response(301, headers={"location": "/new/"})
            case "/new/" | "/mirror":
                return httpx.Response(200, text=passage, headers={"etag": '"v2"'})
            case "/replacement":
                return httpx.Response(200, text="Packet Switching forwards packets independently.")
            case _:
                raise AssertionError(f"Unexpected fetch: {request.url}")

    proposed_sources = [
        {"id": "OBSERVED", "title": "Observed", "url": f"{base}/new/"},
        {"id": "GUESSED", "title": "Guessed", "url": f"{base}/new"},
    ]
    pack = _sample_pack(target_ids[0], source_id="REGISTERED")
    pack["claims"][0]["locators"][0]["url"] = f"{base}/old"
    fake_model = _FakeResearchChatModel(response_text=json.dumps({"sources": proposed_sources, "packs": [pack]}))
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: fake_model
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=list(zip(
            target_ids, ["Reference Models", "Packet Switching", "Shortest Path Routing"],
        )))
        _seed_source(client, source_id="REGISTERED", title="Old reference", url=f"{base}/old")
        _seed_provider_and_search(client)
        session_id = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": ["cn.foundations"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        started = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Research Foundations."})
        assert started.status_code == 200, started.text
        events = _parse_sse(started.text)
        assert not any(name == "interrupt" for name, _ in events)
        acquisition = next(data["details"] for name, data in events if name == "stage" and "details" in data)
        assert fetched == [f"{base}/{name}" for name in ["old", "new/", "dead", "blocked", "mirror", "replacement"]]
        repair = next(messages for messages in fake_model.recorded_messages if str(messages[0].content).startswith("Repair the affected"))
        reads = {record["source_id"]: record for record in json.loads(str(repair[-1].content))["read_sources"]}
        assert reads["OBSERVED"]["passage_id"] == reads["REGISTERED"]["passage_id"]
        assert reads["OBSERVED"]["excerpt"] == reads["REGISTERED"]["excerpt"] == passage
        assert reads["OBSERVED"]["version"] == reads["REGISTERED"]["version"] == '"v2"'
        assert reads["REGISTERED"]["url"] == f"{base}/new/"
        assert reads["REGISTERED"]["observed_urls"] == [f"{base}/old", f"{base}/new/"]
        assert "GUESSED" not in reads
        assert "web-blocked" not in reads
        assert "web-dead" not in reads
        assert {error["status_code"] for error in acquisition["search_errors"]} == {404, None}
        coverage = acquisition["evidence_coverage"]
        assert coverage["stop_reason"] == "candidate_exhausted"
        assert coverage["missing_target_ids"] == [target_ids[2]]
        assert len(coverage["passages_by_target"][target_ids[0]]) == 1
        assert len(coverage["passages_by_target"][target_ids[1]]) == 1
        prompt = "\n".join(str(message.content) for message in fake_model.recorded_messages[0])
        assert f"{base}/dead" not in prompt and f"{base}/blocked" not in prompt
        turns = client.get(f"/api/sessions/{session_id}/turns").json()
        last_progress = [data for name, data in events if name == "progress"][-1]
        assert turns["progress"] == last_progress
        assert "Shortest Path Routing" in next(
            task["reason"] for task in last_progress["tasks"] if task["id"] == "read"
        )
        session_id = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [target_ids[0]],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        verified = client.post("/api/chat/stream", json={"session_id": session_id, "message": "Research the reference model."})
        review = next((data["payload"] for name, data in _parse_sse(verified.text) if name == "interrupt"), None)
        assert review is not None, verified.text
        changed = client.patch("/api/subjects/cn/sources/REGISTERED", json={"url": f"{base}/new"})
        assert changed.status_code == 200, changed.text
        resumed = client.post("/api/chat/resume", json={
            "session_id": session_id, "expected_progress": review["expected_progress"],
            "value": {"decision": "approve"},
        })
        retry = next(data["payload"] for name, data in _parse_sse(resumed.text) if name == "interrupt")
        assert any("registered source changed" in error for error in retry["validation_errors"])
        edited_sources = [
            {**source, "url": f"{base}/new"} if source["id"] == "REGISTERED" else source
            for source in review["sources"]
        ]
        resumed = client.post("/api/chat/resume", json={
            "session_id": session_id, "expected_progress": retry["expected_progress"],
            "value": {"decision": "approve", "sources": edited_sources},
        })
        retry = next(data["payload"] for name, data in _parse_sse(resumed.text) if name == "interrupt")
        assert any("REGISTERED" in error and "read" in error for error in retry["validation_errors"])
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0


def test_research_reads_local_first_then_targets_only_missing_material(
    temp_db_paths: dict[str, Path],
) -> None:
    local = temp_db_paths["tmp_path"] / "local.txt"
    local.write_text("Reference Models separate responsibilities by layer.", encoding="utf-8")
    primary = "https://docs.example.test/primary"
    expert = "https://docs.example.test/expert"
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            query = json.loads(request.content)["query"]
            requested.append(query)
            return httpx.Response(200, json={"results": [] if not query.endswith("primary documentation") else [
                {"title": "Packet Switching Annex", "url": "https://docs.example.test/annex"},
            ]})
        requested.append(str(request.url))
        if str(request.url) == primary:
            return httpx.Response(200, text="The introduction covers circuit switching.")
        if str(request.url) == expert:
            return httpx.Response(200, text="This chapter covers congestion control.")
        assert request.url.path == "/annex", request.url
        return httpx.Response(200, text="Packet Switching forwards packets independently.")

    app = create_app()
    app.state.http_transport = httpx.MockTransport(handler)
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(response_text="{}")
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[
            ("cn.foundations.models", "Reference Models"), ("cn.foundations.switching", "Packet Switching"),
        ])
        for source_id, url, authority, quality in (
            ("a-expert", expert, "authoritative_textbook", "reference"),
            ("z-primary", primary, "primary_standard", "primary"),
        ):
            assert client.post("/api/subjects/cn/sources", json={
                "id": source_id, "url": url, "authority_type": authority,
                "evidence_quality": quality, "title": "Packet Switching",
            }).status_code == 201
        _seed_provider_and_search(client)
        session_id = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": ["cn.foundations"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        response = client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Research Foundations.", "local_paths": [str(local)],
        })
        events = _parse_sse(response.text)
        tool_names = [data["name"] for name, data in events if name == "tool:start"]
        assert tool_names == ["read_local_doc", "search_web", "fetch_url", "fetch_url", "search_web", "fetch_url"]
        assert requested == [
            "CN Foundations Packet Switching", primary, expert, "CN Foundations Packet Switching primary documentation",
            "https://docs.example.test/annex",
        ]
        acquisition = next(data["details"] for name, data in events if name == "stage" and "details" in data)
        assert acquisition["evidence_coverage"]["stop_reason"] == "sufficient"
        assert acquisition["evidence_coverage"]["missing_target_ids"] == []


@pytest.mark.asyncio
async def test_research_stream_publishes_committed_progress_before_work_and_restores_after_restart(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as seed:
        _seed_subject_with_topic(seed)
        _seed_provider_and_search(seed)
        session_id = seed.post(
            "/api/sessions",
            json={
                "subject_id": "cn", "mode": "research", "targets": ["cn.foundations"],
                "provider_id": "openai", "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

    search_started, release_search = asyncio.Event(), asyncio.Event()
    draft_started, release_draft = asyncio.Event(), asyncio.Event()
    transport = _make_research_transport()

    async def scripted_http(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            search_started.set()
            await asyncio.wait_for(release_search.wait(), 10)
        return await transport.handle_async_request(request)

    class BlockingDraft(_FakeResearchChatModel):
        async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
            draft_started.set()
            await asyncio.wait_for(release_draft.wait(), 10)
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: BlockingDraft(
        response_text=json.dumps({"packs": [
            _sample_pack("cn.foundations.models", source_id="web-cnp3-reference-models"),
            _sample_pack("cn.foundations.switching", source_id="web-cnp3-reference-models"),
        ]})
    )
    app.state.http_transport = httpx.MockTransport(scripted_http)
    path = f"/api/sessions/{session_id}"
    async with _serve(app) as client:
        async with client.stream("POST", "/api/chat/stream", json={
            "session_id": session_id, "message": "Research Foundations.",
        }) as stream:
            assert stream.status_code == 200
            await asyncio.wait_for(search_started.wait(), 5)
            try:
                discovery = (await client.get(f"{path}/turns")).json()["progress"]
                assert discovery["owner"]["session_id"] == session_id
                assert discovery["objective"] == "Research Foundations."
                assert {task["id"]: task["status"] for task in discovery["tasks"]} == {
                    "discover": "in_progress",
                    "read": "not_started",
                    "draft": "not_started",
                    "validate": "not_started",
                }
                frames = _frames(stream)
                async for frame in frames:
                    if frame["event"] == "progress" and json.loads(frame["data"])["revision"] == discovery["revision"]:
                        assert json.loads(frame["data"]) == discovery
                        break
            finally:
                release_search.set()

            await asyncio.wait_for(draft_started.wait(), 5)
            try:
                drafting = (await client.get(f"{path}/turns")).json()["progress"]
                assert drafting["revision"] > discovery["revision"]
                assert {task["id"]: task["status"] for task in drafting["tasks"]} == {
                    "discover": "completed",
                    "read": "completed",
                    "draft": "in_progress",
                    "validate": "not_started",
                }
                async for frame in frames:
                    if frame["event"] == "progress" and json.loads(frame["data"])["revision"] == drafting["revision"]:
                        assert json.loads(frame["data"]) == drafting
                        break
            finally:
                release_draft.set()
            tail = [frame async for frame in frames]
        progress_frame = next(frame for frame in reversed(tail) if frame["event"] == "progress")
        reviewed = json.loads(progress_frame["data"])
        assert reviewed["schema_version"] == 1
        assert [task["status"] for task in reviewed["tasks"][:4]] == ["completed"] * 4
        assert next(i for i, f in enumerate(tail) if f["event"] == "interrupt") > tail.index(progress_frame)
        review_revision = {"run_id": reviewed["owner"]["run_id"], "revision": reviewed["revision"]}
        review_frame = next(frame for frame in tail if frame["event"] == "interrupt")
        assert json.loads(review_frame["data"])["payload"]["expected_progress"] == review_revision
        assert (await client.get(f"{path}/turns")).json()["progress"] == reviewed
        replay = await client.get(f"{path}/run/stream", headers={"Last-Event-ID": progress_frame["id"]})
        assert [frame async for frame in _frames(replay)] == tail[tail.index(progress_frame) + 1 :]

    restarted = create_app()
    restarted.state.model_factory = app.state.model_factory
    restarted.state.http_transport = _make_research_transport()
    async with _serve(restarted) as client:
        restored = await client.get(f"{path}/turns")
        assert restored.json()["progress"] == reviewed
        assert restored.json()["has_pending_interrupt"] is True
        assert restored.json()["pending_interrupt"]["payload"]["expected_progress"] == review_revision
        expired = await client.get(f"{path}/run/stream", headers={"Last-Event-ID": progress_frame["id"]})
        assert expired.status_code == 409
        assert expired.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"
        stopped = await client.post(f"{path}/stop")
        assert stopped.json()["run_status"] == "cancelled"
        next_run = await client.post("/api/chat/stream", json={
            "session_id": session_id, "message": "Research Foundations again.",
        })
        assert next_run.status_code == 200, next_run.text
        history = (await client.get(f"{path}/turns")).json()
        assert history["progress"]["owner"]["run_id"] != reviewed["owner"]["run_id"]
        assert history["progress_history"] == [reviewed]


def test_research_pending_versioned_review_restart_checks_claim_and_precondition(
    temp_db_paths: dict[str, Path],
) -> None:
    target = "cn.foundations.models"
    pack = _sample_pack(target, source_id="web-cnp3-reference-models")
    first = create_app()
    first.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [pack]}),
    )
    first.state.http_transport = _make_research_transport()
    with TestClient(first) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [target],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        path = f"/api/sessions/{sid}/turns"
        started = client.post("/api/chat/stream", json={
            "session_id": sid, "message": "Research model layers.",
        })
        assert started.status_code == 200, started.text
        event = next(data for name, data in _parse_sse(started.text) if name == "interrupt")
        intr = event["payload"]
        proposal = event["interaction"]
        assert intr["kind"] == "research_pack_review"
        expected = intr["expected_progress"]
        assert proposal["kind"] == "proposal" and proposal["blocking"] is True
        assert proposal["subject_id"] == "cn" and proposal["session_id"] == sid
        assert (proposal["run_id"], proposal["revision"]) == (expected["run_id"], expected["revision"])
        assert proposal["objective"] == "Research model layers."
        committed = client.get(path).json()["progress"]
        assert expected == {
            "run_id": committed["owner"]["run_id"], "revision": committed["revision"],
        }
        original_cursor = started.headers["X-Stream-Cursor"]

    restarted = create_app()
    restarted.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [pack]}),
    )
    restarted.state.http_transport = _make_research_transport()
    replay_path = f"/api/sessions/{sid}/run/stream"
    with TestClient(restarted) as client:
        before = client.get(path).json()
        assert before["progress"] == committed
        assert before["has_pending_interrupt"] is True
        assert before["pending_interrupt"]["payload"]["expected_progress"] == expected
        assert before["pending_interrupt"]["interaction"] == proposal
        assert before["active_run"] is None
        expired = client.get(replay_path, headers={"Last-Event-ID": original_cursor})
        assert expired.status_code == 409
        assert expired.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"

        decision = {
            "session_id": sid, "value": {"decision": "approve", "packs": [pack]},
            "interaction": {key: proposal[key] for key in ("id", "version", "revision")},
        }
        for precondition in (
            {},
            {"expected_progress": {"run_id": "another-run", "revision": expected["revision"]}},
            {"expected_progress": {"run_id": expected["run_id"], "revision": expected["revision"] - 1}},
        ):
            stale = client.post("/api/chat/resume", json={**decision, **precondition})
            assert stale.status_code == 409, stale.text
            assert stale.json()["error"]["code"] == "STALE_PROGRESS"
            assert client.get(path).json() == before
            assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
            replay = client.get(replay_path, headers={"Last-Event-ID": original_cursor})
            assert replay.status_code == 409
            assert replay.json()["error"]["code"] == "STREAM_CURSOR_EXPIRED"

        approved = client.post("/api/chat/resume", json={
            **decision, "expected_progress": expected,
        })
        assert approved.status_code == 200, approved.text
        events = _parse_sse(approved.text)
        assert [name for name, _ in events][-2:] == ["final", "done"]
        final_progress = next(
            data for name, data in reversed(events) if name == "progress"
        )
        saved = client.get(path).json()
        assert saved["has_pending_interrupt"] is False
        assert saved["progress"] == final_progress
        assert next(
            task for task in saved["progress"]["tasks"] if task["id"] == f"review:{target}"
        )["status"] == "completed"
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1
        replay = client.get(
            replay_path, headers={"Last-Event-ID": approved.headers["X-Stream-Cursor"]},
        )
        assert replay.status_code == 200 and replay.text == approved.text


@pytest.mark.parametrize("matching_claim", [True, False])
def test_research_checkpoint_recovery_preserves_progress_and_checks_run_identity(
    temp_db_paths: dict[str, Path], matching_claim: bool,
) -> None:
    transport = _make_research_transport()

    def interrupt_fetch(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.tavily.com":
            raise RuntimeError("Simulated failure during acquisition")
        return transport.handle_request(request)

    target = "cn.foundations.models"
    pack = _sample_pack(target, source_id="web-cnp3-reference-models")
    app = create_app()
    app.state.http_transport = httpx.MockTransport(interrupt_fetch)
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [pack]})
    )
    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [target],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        path = f"/api/sessions/{sid}/turns"
        started = client.post("/api/chat/stream", json={"session_id": sid, "message": "Research model layers."})
        assert started.status_code == 200
        events = _parse_sse(started.text)
        initial, reading = [data for event, data in events if event == "progress"]
        assert (initial["revision"], reading["revision"]) == (1, 2)
        assert initial["tasks"][1]["status"] == "not_started"
        assert reading["tasks"][1]["status"] == "in_progress"
        read_index = events.index(("progress", reading))
        assert read_index < next(
            index for index, (event, data) in enumerate(events)
            if event == "tool:start" and data["name"] == "fetch_url"
        )
        assert any(event == "error" for event, _ in events)
        snapshot = client.get(path).json()
        assert snapshot["progress"] == reading
        assert snapshot["stalled_at"] == ["gather_sources"]
        assert not snapshot["has_pending_interrupt"]

    if not matching_claim:
        # Simulate independently restored stores whose latest execution claim and checkpoint disagree.
        with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
            con.execute("UPDATE session_run_attempts SET run_id = 'run-restored' WHERE session_id = ?", (sid,))

    restarted = create_app()
    restarted.state.model_factory = app.state.model_factory
    restarted.state.http_transport = transport
    with TestClient(restarted) as client:
        before_resume = client.get(path).json()
        assert before_resume["progress"] == reading
        assert before_resume["stalled_at"] == ["gather_sources"]
        recovered = client.post("/api/chat/stream", json={
            "session_id": sid, "message": "Resume stalled Research.", "resume_checkpoint": True,
        })
        if not matching_claim:
            assert recovered.status_code == 409, recovered.text
            assert recovered.json()["error"]["code"] == "RUN_RECOVERY_PAUSED"
            assert client.get(path).json() == before_resume
            return

        assert recovered.status_code == 200, recovered.text
        run_id, old_attempt, _ = started.headers["X-Stream-Cursor"].split(":")
        recovered_id, new_attempt, _ = recovered.headers["X-Stream-Cursor"].split(":")
        assert recovered_id == run_id == initial["owner"]["run_id"]
        assert new_attempt != old_attempt
        events = _parse_sse(recovered.text)
        progress = [data for event, data in events if event == "progress"]
        assert [frame["revision"] for frame in progress] == [3, 4, 5]
        assert all(frame["owner"] == initial["owner"] for frame in progress)
        review = next(data["payload"] for event, data in events if event == "interrupt")
        assert review["expected_progress"] == {"run_id": run_id, "revision": 5}
        restored = client.get(path).json()
        assert restored["progress"] == progress[-1]
        assert restored["progress_history"] == []
        assert [turn["content"] for turn in restored["turns"] if turn["role"] == "user"] == [
            "Research model layers.",
        ]
        resumed_review = client.post("/api/chat/resume", json={
            "session_id": sid, "expected_progress": review["expected_progress"], "value": {"decision": "approve"},
        })
        assert resumed_review.status_code == 200, resumed_review.text
        assert resumed_review.headers["X-Stream-Cursor"].split(":")[0] == run_id
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1


@pytest.mark.asyncio
async def test_legacy_research_review_resumes_without_fabricating_progress(
    temp_db_paths: dict[str, Path],
) -> None:
    with TestClient(create_app()) as seed:
        _seed_subject_with_topic(seed)
        _seed_provider_and_search(seed)
        session = seed.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": ["cn.foundations"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()

    # Populate a pre-progress review checkpoint with its original fields.
    async with open_checkpointer(temp_db_paths["checkpoints_db"]) as saver:
        graph = build_research_graph(
            saver, db_path=temp_db_paths["workbench_db"],
            model_resolver=lambda *args: _FakeResearchChatModel(response_text='{"packs": []}'),
            http_transport=_make_research_transport(),
        )
        config = await graph.aupdate_state(
            {"configurable": {"thread_id": session["thread_id"]}},
            {
                "session_id": session["id"], "subject_id": "cn",
                "provider_id": "openai", "model_id": "gpt-4o-mini",
                "instructions": "Legacy research batch.", "packs": [],
            },
            as_node="validate_drafts",
        )
        await graph.ainvoke(None, config=config, durability="sync")

    path = f"/api/sessions/{session['id']}/turns"
    async with _serve(create_app()) as client:
        old = (await client.get(path)).json()
        assert old["has_pending_interrupt"] is True
        assert old["progress"] is None and old["progress_history"] == []
        response = await client.post("/api/chat/resume", json={
            "session_id": session["id"], "value": {"decision": "reject"},
        })
        assert response.status_code == 200, response.text
        events = _parse_sse(response.text)
        assert [name for name, _ in events][-2:] == ["final", "done"]
        assert all(name != "progress" for name, _ in events)
        rest = (await client.get(path)).json()
        assert rest["has_pending_interrupt"] is False
        assert rest["progress"] is None and rest["progress_history"] == []


def test_research_review_reorders_only_remaining_milestones_and_rejects_stale_edits(
    temp_db_paths: dict[str, Path],
) -> None:
    models, switching = "cn.foundations.models", "cn.foundations.switching"
    source_id = "web-cnp3-reference-models"
    packs = [_sample_pack(target, source_id=source_id) for target in (models, switching)]
    fake_model = _FakeResearchChatModel(response_text=json.dumps({"packs": packs}))
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": ["cn.foundations"],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        path = f"/api/sessions/{sid}/turns"
        assert client.get(path).json()["progress"] is None
        started = client.post("/api/chat/stream", json={"session_id": sid, "message": "Research Foundations."})
        assert started.status_code == 200
        before = client.get(path).json()["progress"]
        assert [task["id"] for task in before["tasks"][4:]] == [f"review:{models}", f"review:{switching}"]
        expected = {"run_id": before["owner"]["run_id"], "revision": before["revision"]}

        # An invalid replacement can change the pending draft without changing any tasks.
        empty_review = client.post("/api/chat/resume", json={
            "session_id": sid, "expected_progress": expected, "value": {"decision": "approve", "packs": []},
        })
        assert empty_review.status_code == 200, empty_review.text
        empty_events = _parse_sse(empty_review.text)
        empty_draft = next(data["payload"] for event, data in empty_events if event == "interrupt")
        assert empty_draft["packs"] == []
        revised = client.get(path).json()["progress"]
        assert revised["tasks"] == before["tasks"]
        assert revised["revision"] > before["revision"]
        stale_draft = client.post("/api/chat/resume", json={
            "session_id": sid, "expected_progress": expected, "value": {"decision": "reject"},
        })
        assert stale_draft.status_code == 409 and stale_draft.json()["error"]["code"] == "STALE_PROGRESS"
        expected = empty_draft["expected_progress"]

        invalid_switching = _sample_pack(switching, source_id=source_id)
        invalid_switching["claims"][0]["locators"] = []
        requested = {
            "session_id": sid, "expected_progress": expected,
            "value": {"decision": "approve", "packs": [invalid_switching, packs[0]]},
        }
        review = client.post("/api/chat/resume", json=requested)
        assert review.status_code == 200, review.text
        review_events = _parse_sse(review.text)
        next_review = next(payload for event, payload in review_events if event == "interrupt")
        frames = [data for event, data in review_events if event == "progress"]
        assert [task["id"] for task in frames[0]["tasks"][4:]] == [f"review:{switching}", f"review:{models}"]
        assert [task["status"] for task in frames[0]["tasks"][4:]] == ["in_progress", "in_progress"]
        before_rejection = client.get(path).json()
        blocked = before_rejection["progress"]
        assert blocked == frames[-1]
        assert blocked["owner"] == before["owner"]
        assert blocked["revision"] > before["revision"]
        assert next_review["payload"]["expected_progress"] == {
            "run_id": blocked["owner"]["run_id"], "revision": blocked["revision"],
        }
        assert blocked["tasks"][:4] == before["tasks"][:4]
        assert [task["status"] for task in blocked["tasks"][4:]] == ["blocked", "blocked"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0

        decision = {"session_id": sid, "value": {"decision": "approve", "packs": packs}}
        for precondition in (
            {},
            {"expected_progress": None},
            {"expected_progress": expected},
            {"expected_progress": {"run_id": "another-run", "revision": blocked["revision"]}},
        ):
            stale = client.post("/api/chat/resume", json={**decision, **precondition})
            assert stale.status_code == 409, stale.text
            assert stale.json()["error"]["code"] == "STALE_PROGRESS"
            assert client.get(path).json() == before_rejection
            assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
            replay = client.get(
                f"/api/sessions/{sid}/run/stream",
                headers={"Last-Event-ID": review.headers["X-Stream-Cursor"]},
            )
            assert replay.status_code == 200 and replay.text == review.text

        requested["expected_progress"]["revision"] = blocked["revision"]
        requested["value"]["packs"] = [packs[1]]
        incomplete = client.post("/api/chat/resume", json=requested)
        incomplete_review = next(data["payload"] for name, data in _parse_sse(incomplete.text) if name == "interrupt")
        assert any(models in error and "required target" in error for error in incomplete_review["validation_errors"])
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
        requested["expected_progress"] = incomplete_review["expected_progress"]
        requested["value"]["packs"] = [packs[1], packs[0]]
        approved = client.post("/api/chat/resume", json=requested)
        assert approved.status_code == 200, approved.text
        saved = client.get(path).json()
        assert saved["has_pending_interrupt"] is False
        assert saved["progress"]["tasks"][:4] == before["tasks"][:4]
        assert [task["status"] for task in saved["progress"]["tasks"][4:]] == ["completed", "completed"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 2

    with TestClient(create_app()) as restarted:
        historical = restarted.get(path).json()
        assert historical["session_status"] == "closed"
        assert historical["progress"] == saved["progress"]


def test_research_batch_stream_interrupt_approve_commits_and_unblocks_learn(
    temp_db_paths: dict[str, Path],
) -> None:
    draft_payload = {
        "sources": [
            {
                "id": "CNP3-WEB",
                "title": "CNP3 Reference Models",
                "url": "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
                "authority_type": "authoritative_textbook",
                "evidence_quality": "primary",
            }
        ],
        "packs": [
            _sample_pack(
                "cn.foundations.models",
                source_id="CNP3-WEB",
                title="OSI & TCP/IP Models",
            ),
            _sample_pack(
                "cn.foundations.switching",
                source_id="CNP3-WEB",
                title="Circuit vs Packet Switching",
            ),
        ],
    }
    fake_model = _FakeResearchChatModel(
        response_text=f"Here is the draft:\n```json\n{json.dumps(draft_payload)}\n```"
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)

        sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert sess.status_code == 201, sess.text
        sid = sess.json()["id"]

        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research the Foundations topic."},
        )
        assert stream_resp.status_code == 200, stream_resp.text
        events = _parse_sse(stream_resp.text)
        intr_events = [data for name, data in events if name == "interrupt"]
        assert len(intr_events) == 1
        intr = intr_events[0]["payload"]
        assert intr["kind"] == "research_pack_review"
        assert intr["subject_id"] == "cn"
        assert intr["topic_id"] == "cn.foundations"
        assert intr["target_subtopic_ids"] == [
            "cn.foundations.models",
            "cn.foundations.switching",
        ]
        assert len(intr["packs"]) == 2
        assert intr["search_errors"] == []
        assert intr["validation_errors"] == []
        assert any(s["id"] == "CNP3-WEB" for s in intr["sources"])

        # Turns endpoint surfaces pending interrupt cleanly
        turns_resp = client.get(f"/api/sessions/{sid}/turns")
        assert turns_resp.status_code == 200
        turns_body = turns_resp.json()
        assert turns_body["has_pending_interrupt"] is True
        assert turns_body["pending_interrupt"]["payload"]["kind"] == "research_pack_review"

        # Approve with an inline title edit
        edited_packs = json.loads(json.dumps(intr["packs"]))
        edited_packs[0]["title"] = "OSI & TCP/IP Models (Approved)"
        resume_resp = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid,
                "expected_progress": intr["expected_progress"],
                "value": {
                    "decision": "approve",
                    "packs": edited_packs,
                    "sources": intr["sources"],
                },
            },
        )
        assert resume_resp.status_code == 200, resume_resp.text
        res_events = _parse_sse(resume_resp.text)
        assert [name for name, _ in res_events][-2:] == ["final", "done"]
        done_ev = next(data for name, data in res_events if name == "done")
        assert done_ev["interrupted"] is False

        # Verify persisted packs and candidate source
        pack_summary = client.get("/api/subjects/cn/knowledge-packs").json()
        assert pack_summary["packed_count"] == 2
        assert pack_summary["missing_count"] == 0
        models_detail = client.get("/api/subjects/cn/knowledge-packs/cn.foundations.models").json()
        assert models_detail["pack"]["title"] == "OSI & TCP/IP Models (Approved)"
        assert models_detail["active_revision"] == 1
        src_ids = {s["id"] for s in client.get("/api/subjects/cn/sources").json()}
        assert "CNP3-WEB" in src_ids

        # Learn is now unblocked for both subtopics
        learn_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "learn",
                "targets": ["cn.foundations.models", "cn.foundations.switching"],
            },
        )
        assert learn_sess.status_code == 201, learn_sess.text


def test_research_review_cannot_complete_over_skipped_required_read(
    temp_db_paths: dict[str, Path],
) -> None:
    target = "cn.foundations.models"
    source_id = "web-cnp3-reference-models"
    draft = _sample_pack(target, source_id=source_id)
    app = create_app()
    app.state.http_transport = _make_research_transport()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(
        response_text=json.dumps({"packs": [draft]}),
    )
    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post("/api/sessions", json={
            "subject_id": "cn", "mode": "research", "targets": [target],
            "provider_id": "openai", "model_id": "gpt-4o-mini",
        }).json()["id"]
        started = client.post("/api/chat/stream", json={"session_id": sid, "message": "Research models."})
        intr = next(data["payload"] for name, data in _parse_sse(started.text) if name == "interrupt")
        assert intr["validation_errors"] == []
        assert intr["grounding_ready"]

        # Defensive stored/legacy state: no public transition can skip a required
        # prerequisite after read completed, and the progress API is read-only.
        # Stage it directly without a revision bump; the guard must still fail closed.
        with closing(connect_db(temp_db_paths["workbench_db"])) as con, con:
            con.execute(
                """UPDATE research_batch_progress SET milestones_json = json_set(
                       milestones_json, '$[1].status', 'skipped', '$[1].reason', 'Source reading was skipped.',
                       '$[3].status', 'blocked', '$[3].reason', 'Required reading was skipped.'
                   ) WHERE run_id = ?""",
                (intr["expected_progress"]["run_id"],),
            )
        blocked = client.post("/api/chat/resume", json={
            "session_id": sid, "expected_progress": intr["expected_progress"],
            "value": {"decision": "approve", "packs": [_sample_pack(target, source_id=source_id)]},
        })
        assert blocked.status_code == 200, blocked.text
        events = _parse_sse(blocked.text)
        pending = next((data["payload"] for name, data in events if name == "interrupt"), None)
        assert pending is not None, blocked.text
        assert any("unfulfilled dependencies" in error for error in pending["validation_errors"])
        assert all(
            task["status"] != "completed"
            for name, data in events if name == "progress"
            for task in data["tasks"] if task["id"] == f"review:{target}"
        )
        restored = client.get(f"/api/sessions/{sid}/turns").json()
        tasks = {task["id"]: task for task in restored["progress"]["tasks"]}
        assert tasks["read"]["required"] and tasks["read"]["status"] == "skipped"
        assert tasks[f"review:{target}"]["status"] == "blocked"
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0


def test_research_search_errors_propagate_without_crashing(
    temp_db_paths: dict[str, Path],
) -> None:
    for status_code, expected_code in ((401, "auth_error"), (429, "quota_exceeded")):
        fake_model = _FakeResearchChatModel(
            response_text=json.dumps(
                {
                    "packs": [_sample_pack("cn.foundations.models", source_id="CNP3")],
                }
            )
        )
        app = create_app()
        app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
        app.state.http_transport = _make_research_transport(search_status=status_code)

        with TestClient(app) as client:
            if client.get("/api/subjects/cn").status_code == 404:
                _seed_subject_with_topic(client)
                _seed_source(client, subject_id="cn", source_id="CNP3")
                _seed_provider_and_search(client)
            sess = client.post(
                "/api/sessions",
                json={
                    "subject_id": "cn",
                    "mode": "research",
                    "targets": ["cn.foundations.models"],
                    "provider_id": "openai",
                    "model_id": "gpt-4o-mini",
                },
            )
            assert sess.status_code == 201
            resp = client.post(
                "/api/chat/stream",
                json={"session_id": sess.json()["id"], "message": "Research models."},
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            intr = next(data for name, data in events if name == "interrupt")["payload"]
            assert intr["kind"] == "research_pack_review"
            assert any(err["code"] == expected_code for err in intr["search_errors"])
            assert all(err["settings_url"] == "#/settings/search" for err in intr["search_errors"])


def test_research_reject_does_not_persist_and_learn_stays_blocked(
    temp_db_paths: dict[str, Path],
) -> None:
    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "packs": [_sample_pack("cn.foundations.models", source_id="CNP3")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client, subject_id="cn", source_id="CNP3")
        _seed_provider_and_search(client)

        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        intr = next(data["payload"] for name, data in _parse_sse(stream_resp.text) if name == "interrupt")

        missing_revision = client.post("/api/chat/resume", json={
            "session_id": sid, "value": {"decision": "reject"},
        })
        assert missing_revision.status_code == 409
        assert missing_revision.json()["error"]["code"] == "STALE_PROGRESS"
        res_resp = client.post(
            "/api/chat/resume",
            json={"session_id": sid, "expected_progress": intr["expected_progress"], "value": {"decision": "reject"}},
        )
        assert res_resp.status_code == 200
        res_events = _parse_sse(res_resp.text)
        assert [name for name, _ in res_events][-2:] == ["final", "done"]
        rejected = next(data for name, data in res_events if name == "progress")
        review = next(task for task in rejected["tasks"] if task["id"].startswith("review:"))
        assert review["status"] == "skipped"
        assert review["required"] is True
        assert review["reason"] == "The learner rejected this batch."
        assert client.get(f"/api/sessions/{sid}/turns").json()["progress"] == rejected
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
        blocked = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "learn", "targets": ["cn.foundations.models"]},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "pack_missing"


def test_research_invalid_approve_reinterrupts_with_validation_errors(
    temp_db_paths: dict[str, Path],
) -> None:
    bad_pack = _sample_pack("cn.foundations.models", source_id="CNP3")
    good_pack = _sample_pack("cn.foundations.models", source_id="CNP3")
    bad_pack["claims"][0]["locators"] = []
    bad_pack["claims"][0]["source_ids"] = ["NONEXISTENT"]

    fake_model = _FakeResearchChatModel(
        response_text=json.dumps({"packs": [good_pack]})
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client, subject_id="cn", source_id="CNP3")
        _seed_provider_and_search(client)

        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        intr1 = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")["payload"]
        assert intr1["validation_errors"] == []

        # Approving still-invalid draft re-interrupts with validation_errors
        res1 = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid, "expected_progress": intr1["expected_progress"],
                "value": {"decision": "approve", "packs": [bad_pack]},
            },
        )
        assert res1.status_code == 200
        events1 = _parse_sse(res1.text)
        intr2 = next(data for name, data in events1 if name == "interrupt")["payload"]
        assert intr2["kind"] == "research_pack_review"
        assert len(intr2["validation_errors"]) >= 1
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0

        # Fixing and re-approving succeeds and unblocks learn
        res2 = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid, "expected_progress": intr2["expected_progress"],
                "value": {"decision": "approve", "packs": [good_pack]},
            },
        )
        assert res2.status_code == 200
        assert [name for name, _ in _parse_sse(res2.text)][-2:] == ["final", "done"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1
        assert (
            client.post(
                "/api/sessions",
                json={"subject_id": "cn", "mode": "learn", "targets": ["cn.foundations.models"]},
            ).status_code
            == 201
        )


def test_research_local_document_source_persists_without_url_error(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "networking-notes.md"
    doc_path.write_text("# Local Notes\n\nFive layers separate concerns cleanly.\n", encoding="utf-8")

    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "packs": [_sample_pack("cn.foundations.models", source_id="local-networking-notes")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport(search_status=429)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)

        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        stream_resp = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Use my local notes.",
                "local_paths": [str(doc_path)],
            },
        )
        assert stream_resp.status_code == 200
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")["payload"]
        assert any(s.get("local_path") == str(doc_path) for s in intr["sources"])
        # Match source id dynamically from the gathered local source
        local_src = next(s for s in intr["sources"] if s.get("local_path") == str(doc_path))
        assert local_src.get("read") is True
        local_read = next(r for r in intr["read_sources"] if r.get("source_id") == local_src["id"])
        assert local_read["kind"] == "local_document"
        assert "Five layers separate concerns" in local_read["excerpt"]
        assert intr["grounding_ready"] is True
        pack = _sample_pack("cn.foundations.models", source_id=local_src["id"])

        res = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid,
                "expected_progress": intr["expected_progress"],
                "value": {"decision": "approve", "packs": [pack], "sources": intr["sources"]},
            },
        )
        assert res.status_code == 200
        assert [name for name, _ in _parse_sse(res.text)][-2:] == ["final", "done"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1
        sources = client.get("/api/subjects/cn/sources").json()
        saved_local = next(s for s in sources if s["id"] == local_src["id"])
        assert saved_local["url"] is None


def test_research_local_document_grounds_and_activates_offline_without_search_key(
    temp_db_paths: dict[str, Path],
) -> None:
    doc_path = temp_db_paths["tmp_path"] / "networking-notes.md"
    doc_path.write_text(
        "# Local Notes\n\nFive layers separate concerns cleanly.\n",
        encoding="utf-8",
    )
    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "packs": [
                    _sample_pack(
                        "cn.foundations.models",
                        source_id="local-networking-notes",
                    )
                ],
            }
        )
    )

    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected network request while offline: {request.url}")

    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = httpx.MockTransport(no_network)
    app.state.allowed_doc_roots = (temp_db_paths["tmp_path"],)

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        assert client.delete("/api/settings/search").status_code == 200
        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        stream_resp = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Research from my local notes.",
                "local_paths": [str(doc_path)],
            },
        )
        intr = next(
            data for name, data in _parse_sse(stream_resp.text) if name == "interrupt"
        )["payload"]
        assert intr["grounding_ready"] is True
        assert intr["search_errors"][0]["code"] == "missing_key"
        local_read = next(
            r
            for r in intr["read_sources"]
            if r.get("source_id") == "local-networking-notes"
        )
        assert local_read["kind"] == "local_document"
        assert "Five layers separate concerns" in local_read["excerpt"]
        local_source = next(
            s for s in intr["sources"] if s["id"] == "local-networking-notes"
        )
        assert local_source["read"] is True

        approved = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid,
                "expected_progress": intr["expected_progress"],
                "value": {
                    "decision": "approve",
                    "packs": [
                        _sample_pack(
                            "cn.foundations.models",
                            source_id="local-networking-notes",
                        )
                    ],
                    "sources": intr["sources"],
                },
            },
        )
        assert approved.status_code == 200, approved.text
        assert [name for name, _ in _parse_sse(approved.text)][-2:] == ["final", "done"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1
        readiness = client.get(
            "/api/subjects/cn/readiness",
            params=[("mode", "learn"), ("target", "cn.foundations.models")],
        )
        assert readiness.status_code == 200
        assert readiness.json()["ready"] is True


def test_spec03_regression_guards(temp_db_paths: dict[str, Path]) -> None:
    allowed_dir = temp_db_paths["tmp_path"] / "allowed_docs"
    allowed_dir.mkdir()
    outside_doc = temp_db_paths["tmp_path"] / "secret-outside.md"
    outside_doc.write_text("# Secret\nDo not read outside allowed roots.", encoding="utf-8")

    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "packs": [_sample_pack("cn.foundations.models", source_id="CNP3")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()
    app.state.allowed_doc_roots = (allowed_dir,)

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        client.post("/api/subjects", json={"id": "os", "title": "Operating Systems"})
        _seed_source(client, subject_id="cn", source_id="CNP3")
        _seed_source(client, subject_id="os", source_id="OS-BOOK")
        _seed_provider_and_search(client)

        # 1. Mixed real + hallucinated source_id rejected by PUT
        mixed_pack = _sample_pack("cn.foundations.models", source_id="CNP3")
        mixed_pack["claims"][0]["source_ids"] = ["CNP3", "FAKE-SRC"]
        bad_mixed = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=mixed_pack,
        )
        assert bad_mixed.status_code == 400
        assert any("FAKE-SRC" in err for err in bad_mixed.json()["validation_errors"])

        # 2. Invalid candidate source URL scheme returns 400 PACK_VALIDATION_ERROR (not 500)
        bad_url_pack = _sample_pack("cn.foundations.models", source_id="BAD-URL-SRC")
        bad_url_pack["candidate_sources"] = [
            {"id": "BAD-URL-SRC", "title": "Bad", "url": "javascript:alert(1)"}
        ]
        bad_url_resp = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=bad_url_pack,
        )
        assert bad_url_resp.status_code == 400
        assert bad_url_resp.json()["error"]["code"] == "PACK_VALIDATION_ERROR"

        # 3. Cross-subject source hijack rejected cleanly
        hijack_pack = _sample_pack("cn.foundations.models", source_id="OS-BOOK")
        hijack_pack["candidate_sources"] = [
            {"id": "OS-BOOK", "title": "Hijack", "url": "https://evil.example.test"}
        ]
        hijack_resp = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=hijack_pack,
        )
        assert hijack_resp.status_code == 400
        assert hijack_resp.json()["error"]["code"] == "CROSS_SUBJECT_SOURCE"

        # 4. topic_id + subtopic_ids precedence + local_paths outside allowed_roots blocked
        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]

        stream_resp = client.post(
            "/api/chat/stream",
            json={
                "session_id": sid,
                "message": "Regenerate single subtopic only.",
                "topic_id": "cn.foundations",
                "subtopic_ids": ["cn.foundations.models"],
                "local_paths": [str(outside_doc)],
            },
        )
        assert stream_resp.status_code == 200
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")["payload"]
        assert intr["target_subtopic_ids"] == ["cn.foundations.models"]
        assert any(err["code"] == "auth_error" for err in intr["search_errors"])
        assert not any("secret-outside" in str(s) for s in intr["sources"])

        # 5. Approve emits non-empty final.turn.content, writes review row, and sets distinct digests
        approve_resp = client.post(
            "/api/chat/resume",
            json={"session_id": sid, "expected_progress": intr["expected_progress"], "value": {"decision": "approve"}},
        )
        assert approve_resp.status_code == 200
        approve_events = _parse_sse(approve_resp.text)
        final_ev = next(data for name, data in approve_events if name == "final")
        assert "Approved and saved" in final_ev["turn"]["content"]

        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            rev = con.execute(
                "SELECT digest, content_digest, author, source_checksums_json FROM knowledge_pack_revisions WHERE subtopic_id = ?",
                ("cn.foundations.models",),
            ).fetchone()
            review = con.execute(
                "SELECT reviewer_identity, content_digest, decision FROM knowledge_pack_reviews WHERE pack_id = ?",
                ("cn.foundations.models",),
            ).fetchone()
            assert rev is not None
            assert review is not None
            assert rev["digest"] != rev["content_digest"]
            assert review["content_digest"] == rev["content_digest"]
            assert review["reviewer_identity"] != rev["author"]
            assert review["decision"] == "approved"
            assert json.loads(rev["source_checksums_json"])

        # 6. pack_id collision with another subtopic rejected cleanly
        collide_pack = _sample_pack("cn.foundations.switching", source_id="CNP3")
        collide_pack["pack_id"] = "cn.foundations.models"
        collide_resp = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.switching",
            json=collide_pack,
        )
        assert collide_resp.status_code == 400
        assert collide_resp.json()["error"]["code"] == "PACK_VALIDATION_ERROR"

        # 7. Reject resume also emits non-empty final.turn.content
        sid_reject = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.switching"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        fake_model.response_text = json.dumps({"packs": [_sample_pack("cn.foundations.switching")]})
        started = client.post("/api/chat/stream", json={"session_id": sid_reject, "message": "Draft switching."})
        reject_review = next(data["payload"] for name, data in _parse_sse(started.text) if name == "interrupt")
        reject_resp = client.post(
            "/api/chat/resume",
            json={
                "session_id": sid_reject, "expected_progress": reject_review["expected_progress"],
                "value": {"decision": "reject"},
            },
        )
        assert reject_resp.status_code == 200
        rej_final = next(data for name, data in _parse_sse(reject_resp.text) if name == "final")
        assert "rejected" in rej_final["turn"]["content"].lower()

        # 8. PATCH /api/sessions/{id} enforces 409 pack_missing when switching to learn
        study_sid = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "study", "targets": ["cn.foundations.switching"]},
        ).json()["id"]
        patch_blocked = client.patch(
            f"/api/sessions/{study_sid}",
            json={"mode": "learn"},
        )
        assert patch_blocked.status_code == 409
        assert patch_blocked.json()["error"]["code"] == "pack_missing"

        # 9. Expired valid_until blocks learn readiness
        expired_pack = _sample_pack("cn.foundations.models", source_id="CNP3")
        expired_pack["valid_until"] = "2020-01-01"
        exp_put = client.put(
            "/api/subjects/cn/knowledge-packs/cn.foundations.models",
            json=expired_pack,
        )
        assert exp_put.status_code == 200
        readiness = client.get(
            "/api/subjects/cn/readiness",
            params=[("mode", "learn"), ("target", "cn.foundations.models")],
        ).json()
        assert readiness["ready"] is False
        assert readiness["code"] == "pack_missing"
        statuses = {
            item["subtopic_id"]: item
            for item in client.get("/api/subjects/cn/knowledge-packs").json()["items"]
        }
        assert statuses["cn.foundations.models"]["has_active_pack"] is False
        assert statuses["cn.foundations.models"]["status"] == "stale"



def test_research_model_only_draft_cannot_activate_without_read_source(
    temp_db_paths: dict[str, Path],
) -> None:
    model_pack = _sample_pack("cn.foundations.models", source_id="MODEL-ONLY")
    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "sources": [
                    {
                        "id": "MODEL-ONLY",
                        "title": "Model-invented source",
                        "url": "https://model-only.example.test/guide",
                        "authority_type": "reference",
                        "evidence_quality": "reference",
                    }
                ],
                "packs": [model_pack],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        # Clear the search key so no primary provider is configured and nothing can be fetched.
        assert client.delete("/api/settings/search").status_code == 200
        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        events = _parse_sse(stream_resp.text)
        assert not fake_model.recorded_messages
        assert not any(name == "interrupt" for name, _ in events)
        acquisition = next(data["details"] for name, data in events if name == "stage" and "details" in data)
        assert acquisition["search_errors"][0]["code"] == "missing_key"
        assert "No Read Sources were available" in stream_resp.text
        assert client.get(f"/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0
        blocked_learn = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "learn", "targets": ["cn.foundations.models"]},
        )
        assert blocked_learn.status_code == 409
        assert blocked_learn.json()["error"]["code"] == "pack_missing"


def test_research_graph_rejects_wisdom_resource_as_factual_pack_grounding(
    temp_db_paths: dict[str, Path],
) -> None:
    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "sources": [
                    {
                        "id": "CNP3",
                        "title": "Registered Reference",
                        "url": "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
                        "authority_type": "authoritative_textbook",
                        "evidence_quality": "primary",
                    }
                ],
                "packs": [_sample_pack("cn.foundations.models", source_id="CNP3")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = _make_research_transport()

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client, subject_id="cn", source_id="CNP3")
        wisdom = client.post(
            "/api/subjects/cn/resources",
            json={"source_id": "CNP3", "kind": "wisdom", "annotation": "Advice only."},
        )
        assert wisdom.status_code == 201, wisdom.text
        _seed_provider_and_search(client)

        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        events = _parse_sse(stream_resp.text)
        assert not any(name == "interrupt" for name, _ in events)
        assert any(
            defect["code"] == "supplementary_only"
            for name, data in events if name == "stage" and data["stage"] == "audit_evidence" and "details" in data
            for defect in data["details"]["defects"]
        )
        assert len(fake_model.recorded_messages) == 2  # Draft and repair, no critic for Wisdom-only claims.
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0


def test_research_offered_links_without_fetched_material_cannot_activate(
    temp_db_paths: dict[str, Path],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Offered IP Guide",
                            "url": "https://offered.example.test/ip",
                            "content": "Offered search snippet only.",
                        }
                    ]
                },
            )
        return httpx.Response(503, text="temporarily unavailable")

    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "sources": [
                    {
                        "id": "OFFERED-IP",
                        "title": "Offered IP Guide",
                        "url": "https://offered.example.test/ip",
                        "authority_type": "reference",
                        "evidence_quality": "reference",
                    }
                ],
                "packs": [_sample_pack("cn.foundations.models", source_id="OFFERED-IP")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = httpx.MockTransport(handler)

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_provider_and_search(client)
        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        events = _parse_sse(stream_resp.text)
        assert not any(name == "interrupt" for name, _ in events)
        assert not fake_model.recorded_messages
        acquisition = next(data["details"] for name, data in events if name == "stage" and "details" in data)
        assert any(err.get("provider") == "fetch" for err in acquisition["search_errors"])
        assert "No Read Sources were available" in stream_resp.text
        progress = client.get(f"/api/sessions/{sid}/turns").json()["progress"]
        assert {task["id"]: task["status"] for task in progress["tasks"]} == {
            "discover": "completed",
            "read": "blocked",
            "draft": "blocked",
            "validate": "blocked",
        }
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 0


def test_research_registered_source_can_activate_when_search_provider_fails_and_pack_stays_usable_offline(
    temp_db_paths: dict[str, Path],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "api.tavily.com" in str(request.url):
            return httpx.Response(401, json={"error": "bad key"})
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Registered Reference</title></head><body>"
                "<p>Five-layer reference model notes fetched from the registered source.</p>"
                "</body></html>"
            ),
        )

    fake_model = _FakeResearchChatModel(
        response_text=json.dumps(
            {
                "sources": [
                    {
                        "id": "CNP3",
                        "title": "Registered Reference",
                        "url": "https://beta.computer-networking.info/syllabus/default/principles/referencemodels.html",
                        "authority_type": "authoritative_textbook",
                        "evidence_quality": "primary",
                    }
                ],
                "packs": [_sample_pack("cn.foundations.models", source_id="CNP3")],
            }
        )
    )
    app = create_app()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake_model
    app.state.http_transport = httpx.MockTransport(handler)

    with TestClient(app) as client:
        _seed_subject_with_topic(client)
        _seed_source(client, subject_id="cn", source_id="CNP3")
        _seed_provider_and_search(client)
        sid = client.post(
            "/api/sessions",
            json={
                "subject_id": "cn",
                "mode": "research",
                "targets": ["cn.foundations.models"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        stream_resp = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Research models."},
        )
        intr = next(data for name, data in _parse_sse(stream_resp.text) if name == "interrupt")["payload"]
        assert intr["grounding_ready"] is True
        assert intr["validation_errors"] == []
        assert any(err["code"] == "auth_error" for err in intr["search_errors"])
        registered = next(s for s in intr["sources"] if s["id"] == "CNP3")
        assert registered["read"] is True
        read_source = next(r for r in intr["read_sources"] if r["source_id"] == "CNP3")
        assert "Five-layer reference model" in read_source["excerpt"]

        approved = client.post(
            "/api/chat/resume",
            json={"session_id": sid, "expected_progress": intr["expected_progress"], "value": {"decision": "approve"}},
        )
        assert [name for name, _ in _parse_sse(approved.text)][-2:] == ["final", "done"]
        assert client.get("/api/subjects/cn/knowledge-packs").json()["packed_count"] == 1

        # Approved Knowledge Pack remains usable offline: no search provider/network calls.
        assert client.delete("/api/settings/search").status_code == 200

        def fail_network(request: httpx.Request) -> httpx.Response:
            raise AssertionError(f"Unexpected network request while offline: {request.url}")

        app.state.http_transport = httpx.MockTransport(fail_network)
        readiness = client.get(
            "/api/subjects/cn/readiness",
            params=[("mode", "learn"), ("target", "cn.foundations.models")],
        )
        assert readiness.status_code == 200
        assert readiness.json()["ready"] is True
        detail = client.get("/api/subjects/cn/knowledge-packs/cn.foundations.models")
        assert detail.status_code == 200
        assert detail.json()["status"] == "active"
        learn_sess = client.post(
            "/api/sessions",
            json={"subject_id": "cn", "mode": "learn", "targets": ["cn.foundations.models"]},
        )
        assert learn_sess.status_code == 201, learn_sess.text
