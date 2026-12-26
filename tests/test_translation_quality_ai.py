from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import execute_and_get, make_media_file, make_wav_bytes
from revoice_lite.services import quality as quality_service
from revoice_lite.services import translation as translation_service


class TranslationStub:
    calls: list[dict] = []
    mode = "ok"

    def __init__(self, spec, transport=None):
        self.spec = spec
        self.transport = transport

    def complete_text(self, system, user, *, task, evidence=None):
        TranslationStub.calls.append({"task": task, "user": user, "system": system, "evidence": evidence})
        if TranslationStub.mode == "garbage":
            return "this is not json"
        payload = json.loads(user)
        segments = payload["segments"]
        if TranslationStub.mode == "missing":
            segments = segments[:-1]
        return json.dumps(
            {
                "translations": [
                    {"id": segment["id"], "text": f"译文：{segment['text']}"}
                    for segment in segments
                ]
            },
            ensure_ascii=False,
        )


class QualityStub:
    calls: list[dict] = []
    error: Exception | None = None

    def __init__(self, spec, transport=None):
        self.spec = spec
        self.transport = transport

    def complete_text(self, system, user, *, task, evidence=None):
        QualityStub.calls.append({"task": task, "user": user, "evidence": evidence, "system": system})
        if QualityStub.error is not None:
            raise QualityStub.error
        payload = json.loads(user)
        segments = payload.get("segments") or []
        issues = []
        if segments:
            issues.append(
                {
                    "segment_id": segments[0]["id"],
                    "severity": "info",
                    "category": "tone",
                    "message": "Stub reviewer note",
                }
            )
        return json.dumps(
            {
                "verdict": "warn",
                "summary": "Stub quality review",
                "issues": issues,
            },
            ensure_ascii=False,
        )


def _project(client, name="AI QA"):
    response = client.post(
        "/api/projects",
        json={
            "name": name,
            "description": "",
            "source_language": "en",
            "target_language": "zh-CN",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, project_id: str, tmp_path: Path, *, video: bool, duration_s: float):
    name = "clip.mp4" if video else "clip.wav"
    path = tmp_path / name
    make_media_file(path, video=video, duration_s=duration_s)
    with path.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/media",
            files={"file": (name, handle, "video/mp4" if video else "audio/wav")},
            data={"kind": "auto"},
        )
    assert response.status_code == 201, response.text
    return response.json()


def _transcribe(client, ctx, project_id: str, media_id: str):
    response = client.post(
        f"/api/projects/{project_id}/transcribe",
        json={"media_id": media_id},
    )
    assert response.status_code == 202, response.text
    done = execute_and_get(ctx, response.json()["task"]["id"])
    assert done["status"] == "succeeded", done
    return client.get(f"/api/projects/{project_id}/transcriptions/current").json()


def _provider(client, *, protocol: str, capabilities: dict | None = None, name="Stub provider"):
    response = client.post(
        "/api/providers",
        json={
            "name": name,
            "protocol": protocol,
            "base_url": "https://example.invalid/api" if protocol == "custom_http" else "https://example.invalid/v1",
            "model": "" if protocol == "custom_http" else "stub-model",
            "timeout_s": 15,
            "max_retries": 0,
            "capabilities": capabilities or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _voice(client):
    response = client.post(
        "/api/voices",
        data={
            "name": "QA Narrator",
            "language": "en",
            "reference_text": "hello world",
            "consent_confirmed": "true",
        },
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _run_translation(client, ctx, project_id: str, *, override: bool):
    response = client.post(
        f"/api/projects/{project_id}/translate",
        json={"override": override},
    )
    assert response.status_code == 202, response.text
    return execute_and_get(ctx, response.json()["task"]["id"])


@pytest.fixture
def translation_ai(monkeypatch):
    TranslationStub.calls = []
    TranslationStub.mode = "ok"
    monkeypatch.setattr(translation_service, "AIClient", TranslationStub)
    return TranslationStub


@pytest.fixture
def quality_ai(monkeypatch):
    QualityStub.calls = []
    QualityStub.error = None
    monkeypatch.setattr(quality_service, "AIClient", QualityStub)
    return QualityStub


def test_translation_only_missing_then_override(client, ctx, tmp_path, translation_ai):
    project = _project(client, "Translation")
    project_id = project["id"]
    media = _upload(client, project_id, tmp_path, video=False, duration_s=6.0)
    version = _transcribe(client, ctx, project_id, media["id"])
    assert len(version["segments"]) >= 2
    first, second = version["segments"][0], version["segments"][1]

    # Pre-fill one segment manually; only the empty segment may be sent.
    response = client.patch(
        f"/api/projects/{project_id}/segments/{first['id']}",
        json={
            "translated_text": "人工译文",
            "expected_revision": first["revision"],
            "source": "manual",
        },
    )
    assert response.status_code == 200, response.text

    provider = _provider(client, protocol="openai_chat")
    bound = client.put(
        "/api/providers/bindings/translation", json={"provider_id": provider["id"]}
    )
    assert bound.status_code == 200, bound.text

    first_run = _run_translation(client, ctx, project_id, override=False)
    assert first_run["status"] == "succeeded", first_run
    result = first_run["result"]
    assert result["provider"]["name"] == "Stub provider"
    assert result["selected_count"] == 1
    assert result["translated_count"] == 1
    assert len(translation_ai.calls) == 1
    assert translation_ai.calls[0]["task"] == "translation"
    sent = json.loads(translation_ai.calls[0]["user"])["segments"]
    assert [item["id"] for item in sent] == [second["id"]]

    current = client.get(f"/api/projects/{project_id}/transcriptions/current").json()
    by_id = {segment["id"]: segment for segment in current["segments"]}
    assert by_id[first["id"]]["translated_text"] == "人工译文"
    assert by_id[second["id"]]["translated_text"].startswith("译文：")
    assert by_id[second["id"]]["revision"] == second["revision"] + 1

    # override translates all segments and records translation-sourced revisions.
    translation_ai.calls = []
    second_run = _run_translation(client, ctx, project_id, override=True)
    assert second_run["status"] == "succeeded", second_run
    result = second_run["result"]
    assert result["selected_count"] == 2
    assert result["translated_count"] == 2
    sent = json.loads(translation_ai.calls[0]["user"])["segments"]
    assert {item["id"] for item in sent} == {first["id"], second["id"]}
    current = client.get(f"/api/projects/{project_id}/transcriptions/current").json()
    by_id = {segment["id"]: segment for segment in current["segments"]}
    assert by_id[first["id"]]["translated_text"].startswith("译文：")
    assert by_id[first["id"]]["revision"] == first["revision"] + 2
    revisions = client.get(
        f"/api/projects/{project_id}/segments/{first['id']}/revisions"
    ).json()
    assert [item["source"] for item in revisions] == ["manual", "translation"]


def test_invalid_ai_response_does_not_apply_any_translation(
    client, ctx, tmp_path, translation_ai
):
    project = _project(client, "Invalid response")
    project_id = project["id"]
    media = _upload(client, project_id, tmp_path, video=False, duration_s=6.0)
    version = _transcribe(client, ctx, project_id, media["id"])
    segments = version["segments"]
    assert len(segments) >= 2

    # Give the first segment an existing translation that must survive failure.
    existing = "已有译文"
    response = client.patch(
        f"/api/projects/{project_id}/segments/{segments[0]['id']}",
        json={
            "translated_text": existing,
            "expected_revision": segments[0]["revision"],
            "source": "manual",
        },
    )
    assert response.status_code == 200, response.text

    provider = _provider(client, protocol="openai_chat", name="Broken translator")
    assert client.put(
        "/api/providers/bindings/translation", json={"provider_id": provider["id"]}
    ).status_code == 200

    translation_ai.mode = "missing"
    failed = _run_translation(client, ctx, project_id, override=True)
    assert failed["status"] == "failed", failed
    assert failed["error_code"] == "AI_RESPONSE_INVALID"
    current = client.get(f"/api/projects/{project_id}/transcriptions/current").json()
    by_id = {segment["id"]: segment for segment in current["segments"]}
    assert by_id[segments[0]["id"]]["translated_text"] == existing
    assert all(not segment["translated_text"] for segment in segments[1:])
    assert by_id[segments[0]["id"]]["revision"] == segments[0]["revision"] + 1
    translation_baseline_revision = by_id[segments[0]["id"]]["revision"]

    translation_ai.mode = "garbage"
    failed = _run_translation(client, ctx, project_id, override=False)
    assert failed["status"] == "failed"
    assert failed["error_code"] == "AI_RESPONSE_INVALID"
    current = client.get(f"/api/projects/{project_id}/transcriptions/current").json()
    by_id = {segment["id"]: segment for segment in current["segments"]}
    assert by_id[segments[0]["id"]]["translated_text"] == existing
    assert by_id[segments[0]["id"]]["revision"] == translation_baseline_revision


def _prepare_dubbed_snapshot(client, ctx, tmp_path):
    project = _project(client, "Quality AI")
    project_id = project["id"]
    media = _upload(client, project_id, tmp_path, video=True, duration_s=6.0)
    _transcribe(client, ctx, project_id, media["id"])
    voice = _voice(client)
    response = client.post(
        f"/api/projects/{project_id}/dub",
        json={
            "voice_id": voice["id"],
            "use_translation": False,
            "use_reference_text": False,
            "auto_quality": False,
        },
    )
    assert response.status_code == 202, response.text
    done = execute_and_get(ctx, response.json()["task"]["id"])
    assert done["status"] == "succeeded", done
    return project, done["result"]["snapshot_id"]


def _run_quality(client, ctx, project_id: str, snapshot_id: str, **extra):
    payload = {
        "snapshot_id": snapshot_id,
        "qa_focus": "stub focus",
        "ui_language": "en",
        "use_vision": True,
        "use_audio": True,
    }
    payload.update(extra)
    response = client.post(f"/api/projects/{project_id}/quality-reports", json=payload)
    assert response.status_code == 202, response.text
    done = execute_and_get(ctx, response.json()["task"]["id"])
    assert done["status"] == "succeeded", done
    report = done["result"]
    fetched = client.get(f"/api/projects/{project_id}/quality-reports/{report['id']}")
    assert fetched.status_code == 200, fetched.text
    return fetched.json()


def test_quality_multimodal_ai_evidence_clear_and_failures(
    client, ctx, tmp_path, quality_ai
):
    project, snapshot_id = _prepare_dubbed_snapshot(client, ctx, tmp_path)
    project_id = project["id"]
    provider = _provider(
        client,
        protocol="custom_http",
        capabilities={"vision": True, "audio": True},
        name="Quality gateway",
    )
    bound = client.put(
        "/api/providers/bindings/quality", json={"provider_id": provider["id"]}
    )
    assert bound.status_code == 200, bound.text

    report = _run_quality(client, ctx, project_id, snapshot_id)
    assert report["ai_status"] == "succeeded"
    assert report["status"] == "complete"
    assert report["ai"]["verdict"] == "warn"
    assert report["ai"]["summary"] == "Stub quality review"
    assert report["ai"]["issues"][0]["message"] == "Stub reviewer note"
    assert report["ai"]["provider"]["name"] == "Quality gateway"

    modalities = report["evidence"]["modalities"]
    assert modalities["vision"] is True
    assert modalities["audio"] is True
    assert modalities["text_ai"] is True
    assert modalities["requested"] == {"vision": True, "audio": True}
    assert modalities["capabilities"] == {"vision": True, "audio": True}
    assert modalities["counts"]["images"] >= 1
    assert modalities["counts"]["audio_clips"] >= 1
    assert report["evidence"]["images"]
    assert report["evidence"]["audio_clips"]
    assert report["evidence"]["privacy"]["images_sent"] is True
    assert report["evidence"]["privacy"]["audio_sent"] is True

    assert len(quality_ai.calls) == 1
    call = quality_ai.calls[0]
    assert call["task"] == "quality"
    assert call["evidence"] is not None
    assert call["evidence"]["images"] and call["evidence"]["audio"]
    prompt = json.loads(call["user"])
    assert prompt["qa_focus"] == "stub focus"
    assert prompt["ui_language"] == "en"
    assert prompt["modalities"]["vision"] is True
    assert prompt["modalities"]["audio"] is True
    assert prompt["modalities"]["images"] >= 1
    assert prompt["modalities"]["audio_clips"] >= 1
    assert prompt["evidence_manifest"]["images"]
    assert prompt["evidence_manifest"]["audio"]
    assert (Path(ctx.settings.quality_dir) / report["id"] / "evidence").is_dir()

    # Clearing evidence keeps the report and verdict but removes sampled files.
    cleared_response = client.post(
        f"/api/projects/{project_id}/quality-reports/{report['id']}/clear-evidence"
    )
    assert cleared_response.status_code == 200, cleared_response.text
    cleared = client.get(
        f"/api/projects/{project_id}/quality-reports/{report['id']}"
    ).json()
    assert cleared["evidence_cleared"] is True
    assert cleared["evidence"]["images"] == []
    assert cleared["evidence"]["audio_clips"] == []
    assert cleared["evidence"]["modalities"]["images_sent"] is False
    assert cleared["evidence"]["modalities"]["audio_sent"] is False
    assert cleared["evidence"]["modalities"]["cleared"] is True
    assert cleared["final_verdict"] == report["final_verdict"]
    assert not (Path(ctx.settings.quality_dir) / report["id"] / "evidence").exists()

    # AI failure is a degradation, not a failed quality task.
    quality_ai.error = RuntimeError("stub provider is down")
    failed_report = _run_quality(client, ctx, project_id, snapshot_id)
    assert failed_report["ai_status"] == "failed"
    assert failed_report["status"] == "degraded"
    assert any(item["code"] == "AI_FAILED" for item in failed_report["evidence"]["degradations"])
    assert failed_report["ai"]["error_code"] in {"AI_FAILED", "AI_REQUEST_FAILED", "PROVIDER_BINDING_INVALID", "AI_RESPONSE_INVALID"}
    quality_ai.error = None

    # Requested modalities without provider capabilities are skipped explicitly.
    patched = client.patch(
        f"/api/providers/{provider['id']}",
        json={"capabilities": {"vision": False, "audio": False}},
    )
    assert patched.status_code == 200, patched.text
    limited = _run_quality(client, ctx, project_id, snapshot_id)
    codes = [item["code"] for item in limited["evidence"]["degradations"]]
    assert "CAPABILITY_DISABLED" in codes
    assert limited["evidence"]["modalities"]["vision"] is False
    assert limited["evidence"]["modalities"]["audio"] is False
    assert limited["evidence"]["images"] == []
    assert limited["evidence"]["audio_clips"] == []
    assert limited["evidence"]["modalities"]["requested"] == {"vision": True, "audio": True}
    assert limited["evidence"]["modalities"]["capabilities"] == {"vision": False, "audio": False}
    assert limited["ai_status"] == "succeeded"
    assert limited["status"] == "degraded"

    # A provider without a quality binding is reported as unconfigured.
    unbound = client.delete("/api/providers/bindings/quality")
    assert unbound.status_code == 200, unbound.text
    no_provider = _run_quality(client, ctx, project_id, snapshot_id)
    assert no_provider["ai_status"] == "unconfigured"
    assert any(
        item["code"] == "NO_QUALITY_PROVIDER"
        for item in no_provider["evidence"]["degradations"]
    )
