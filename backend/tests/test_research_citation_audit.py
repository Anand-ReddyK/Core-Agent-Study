"""Knowledge Pack citation regressions through Research HTTP/SSE."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage

from app.main import create_app
from test_research_gate_and_graph import (
    _FakeResearchChatModel,
    _parse_sse,
    _sample_pack,
    _seed_provider_and_search,
    _seed_source,
    _seed_subject_with_topic,
)

TARGET = "cn.foundations.models"
PRIMARY = "https://docs.example.test/models"
WISDOM = "https://docs.example.test/advice"
FACT = "The reference model has five layers."


def _research(client: TestClient) -> list[tuple[str, dict]]:
    session = client.post("/api/sessions", json={
        "subject_id": "cn", "mode": "research", "targets": [TARGET],
        "provider_id": "openai", "model_id": "gpt-4o-mini",
    })
    assert session.status_code == 201, session.text
    response = client.post("/api/chat/stream", json={
        "session_id": session.json()["id"], "message": "Research reference models.",
    })
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    assert [name for name, _ in events][-2:] == ["final", "done"]
    return events


def _audits(events: list[tuple[str, dict]]) -> list[dict]:
    return [
        data["details"] for name, data in events
        if name == "stage" and data["stage"] == "audit_evidence" and data["status"] == "done"
    ]


@pytest.mark.parametrize("citation", ["claim", "pack", "correction", "shared_read", "alias"])
def test_research_repairs_wisdom_citations_before_activation(
    temp_db_paths: dict[str, Path], citation: str,
) -> None:
    wisdom_url = PRIMARY if citation == "shared_read" else WISDOM
    clean = _sample_pack(TARGET)
    clean["claims"][0]["statement"] = FACT
    clean["claims"][0]["locators"][0]["url"] = PRIMARY
    clean["misconceptions"] = []
    draft = json.loads(json.dumps(clean))
    claim_id = clean["claims"][0]["claim_id"]
    if citation in {"claim", "shared_read", "alias"}:
        cited_id = "advice-alias" if citation == "alias" else "wisdom"
        draft["claims"][0]["source_ids"].append(cited_id)
        draft["claims"][0]["locators"].append({"source_id": cited_id, "url": wisdom_url})
    elif citation == "pack":
        draft["sources"].append("wisdom")
        claim_id = None
    else:
        draft["misconceptions"] = [{
            "misconception": "All models are identical.",
            "correction": FACT,
            "source_ids": ["CNP3", "wisdom"],
        }]
        claim_id = "misconceptions[1]"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, text=FACT if str(request.url) == PRIMARY else "Practitioners use mnemonics.")

    def script(messages: list[BaseMessage]) -> str:
        if str(messages[0].content).startswith("Repair the affected"):
            return json.dumps({"packs": [clean]})
        if str(messages[0].content).startswith("Independently audit"):
            return _FakeResearchChatModel()._response(messages)
        sources = [{"id": "advice-alias", "url": wisdom_url}] if citation == "alias" else []
        return json.dumps({"packs": [draft], "sources": sources})

    model = _FakeResearchChatModel(script=script)
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: model
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Five layer reference models")])
        _seed_source(client, url=PRIMARY)
        _seed_source(client, source_id="wisdom", title="Practitioner advice", url=wisdom_url)
        wisdom = client.post("/api/subjects/cn/resources", json={
            "source_id": "wisdom", "kind": "wisdom", "annotation": "Context only.",
        })
        assert wisdom.status_code == 201, wisdom.text
        _seed_provider_and_search(client)
        if citation == "claim":
            manual = client.put(f"/api/subjects/cn/knowledge-packs/{TARGET}", json=draft)
            assert manual.status_code == 400
            assert "Wisdom resources cannot ground factual pack claims" in manual.text

        audits = _audits(_research(client))
        assert (claim_id, "wisdom_citation") in {
            (item["claim_id"], item["code"]) for item in audits[0]["defects"]
        }
        assert audits[-1]["defects"] == []
        saved = client.get(f"/api/subjects/cn/knowledge-packs/{TARGET}").json()
        assert saved["active_revision"] == 1
        assert saved["pack"]["sources"] == ["CNP3"]
        assert saved["claims"][0]["source_ids"] == ["CNP3"]
        assert saved["pack"]["misconceptions"] == []
        if citation in {"claim", "shared_read", "alias"}:
            assert [str(messages[0].content).split(" ", 1)[0] for messages in model.recorded_messages] == [
                "You", "Repair", "Independently",
            ]


def test_research_checks_explicit_locator_fields_and_accepts_generic_locators(
    temp_db_paths: dict[str, Path],
) -> None:
    capture_url = "https://docs.example.test/reference"
    version = '"third-edition"'
    passage_id = hashlib.sha256(FACT.encode()).hexdigest()
    valid = {
        "section-text": "Layers",
        "section-object": {"section": "Layers"},
        "url-text": capture_url,
        "observed-url": {"url": PRIMARY},
        "bound-id": {"source_id": " CNP3 ", "url": capture_url, "version": version, "passage_id": passage_id},
        "bound-passage": {"passage_id": passage_id, "version": version},
    }
    invalid = {
        "wrong-url-text": f"{capture_url}/",
        "unobserved-url": {"url": f"{PRIMARY}/"},
        "wrong-version": {"url": capture_url, "version": '"second-edition"'},
        "wrong-passage": {"passage_id": "different-passage"},
        "wrong-id": {"source_id": "not-cited", "url": PRIMARY},
    }
    draft = _sample_pack(TARGET)
    draft["misconceptions"] = []
    draft["claims"] = [
        {**draft["claims"][0], "claim_id": key, "statement": FACT, "locators": [locator, "Layers"]}
        for key, locator in (valid | invalid).items()
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": []})
        if str(request.url) == PRIMARY:
            return httpx.Response(302, headers={"location": capture_url})
        assert str(request.url) == capture_url
        return httpx.Response(200, text=FACT, headers={"etag": version})

    def script(messages: list[BaseMessage]) -> str:
        if str(messages[0].content).startswith("Repair the affected"):
            return json.dumps({"packs": [{**draft, "claims": []}]})
        if str(messages[0].content).startswith("Independently audit"):
            return _FakeResearchChatModel()._response(messages)
        return json.dumps({"packs": [draft]})

    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: _FakeResearchChatModel(script=script)
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Reference model")])
        _seed_source(client, url=PRIMARY)
        _seed_provider_and_search(client)
        audits = _audits(_research(client))
        assert {(item["claim_id"], item["code"]) for item in audits[0]["defects"]} == {
            (key, "locator_mismatch") for key in invalid
        }
        assert audits[-1]["defects"] == []
        saved = client.get(f"/api/subjects/cn/knowledge-packs/{TARGET}").json()
        assert {item["claim_id"]: item["locators"][0] for item in saved["claims"]} == valid


@pytest.mark.parametrize("has_contradiction", [False, True])
def test_research_checks_uncited_reads_even_with_supplementary_community_citations(
    temp_db_paths: dict[str, Path], has_contradiction: bool,
) -> None:
    conflict_url = "https://docs.example.test/errata"
    conflicting_fact = "In the third edition the reference model has six layers."
    draft = _sample_pack(TARGET)
    draft["misconceptions"] = []
    draft["claims"][0].update(
        statement=FACT, source_ids=["CNP3", "community"],
        locators=[{"source_id": "CNP3", "url": PRIMARY}, {"source_id": "community", "url": WISDOM}],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json={"results": []})
        excerpts = {PRIMARY: FACT, WISDOM: f"Practitioner discussion: {FACT}", conflict_url: conflicting_fact}
        return httpx.Response(200, text=excerpts[str(request.url)])

    def script(messages: list[BaseMessage]) -> str:
        if not str(messages[0].content).startswith("Independently audit"):
            return json.dumps({"packs": [draft]})
        payload = json.loads(str(messages[-1].content))
        key, claim = next(iter(payload["claims"].items()))
        uncited = {value["excerpt"] for ref, value in payload["passages"].items() if ref not in claim["citations"]}
        if conflicting_fact in uncited:
            return json.dumps({"verdicts": {key: {"verdict": "contradicted", "covers": [], "quotes": {}}}})
        return _FakeResearchChatModel()._response(messages)

    model = _FakeResearchChatModel(script=script)
    app = create_app()
    app.state.model_factory = lambda *args, **kwargs: model
    app.state.http_transport = httpx.MockTransport(handler)
    with TestClient(app) as client:
        _seed_subject_with_topic(client, subtopics=[(TARGET, "Network reference models")])
        _seed_source(client, url=PRIMARY)
        if has_contradiction:
            _seed_source(client, source_id="errata", url=conflict_url)
        community = client.post("/api/subjects/cn/sources", json={
            "id": "community", "title": "Discussion", "url": WISDOM,
            "evidence_quality": "anecdote", "authority_type": "anecdote",
        })
        assert community.status_code == 201, community.text
        _seed_provider_and_search(client)

        audits = _audits(_research(client))
        saved = client.get(f"/api/subjects/cn/knowledge-packs/{TARGET}")
        if has_contradiction:
            assert any(item["code"] == "contradicted" for item in audits[0]["defects"])
            assert audits[-1]["stop_reason"] == "no_progress"
            assert saved.status_code == 404
        else:
            assert audits[0]["defects"] == []
            assert saved.status_code == 200, saved.text
            assert set(saved.json()["pack"]["sources"]) == {"CNP3", "community"}
