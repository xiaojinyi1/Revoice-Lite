from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import execute_and_get, make_media_file, make_wav_bytes
from revoice_lite.ai import AIClient, ProviderSpec


class MatchStub:
    """Drop-in stub for match_service.AIClient."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.mode = "ok"
        self.error: Exception | None = None
        self.summary = "Stub match review"

    def __call__(self, spec, *args, **kwargs):
        return self

    def complete_text(self, system: str, user: str, *, task: str, evidence=None) -> str:
        payload = json.loads(user)
        self.calls.append(
            {
                "system": system,
                "user": payload,
                "task": task,
                "evidence": evidence,
            }
        )
        if self.error is not None:
            raise self.error
        if self.mode == "garbage":
            return "not-json"
        dimensions = {}
        for name in payload["required_dimensions"]:
            if name == "semantic":
                dimensions[name] = {"score": 0.9, "confidence": 0.8, "reason": "semantic reason"}
            elif name == "timing":
                dimensions[name] = {"score": 0.8, "confidence": 0.7, "reason": "timing reason"}
            elif name == "visual":
                dimensions[name] = {"score": 0.6, "confidence": 0.6, "reason": "visual reason"}
            else:
                dimensions[name] = {"score": 0.7, "confidence": 0.5, "reason": "audio reason"}
        segments = []
        for segment in payload["segments"]:
            if segment["idx"] == 0:
                segments.append(
                    {
                        "id": segment["id"],
                        "match_score": 0.2,
                        "confidence": 0.7,
                        "verdict": "mismatch",
                        "category": "content",
                        "reason": "spoken content does not describe the picture",
                        "visual_summary": "A blue frame",
                    }
                )
            else:
                segments.append(
                    {
                        "id": segment["id"],
                        "match_score": 0.95,
                        "confidence": 0.9,
                        "verdict": "match",
                        "category": "none",
                        "reason": "fits the picture and timing",
                    }
                )
        return json.dumps(
            {
                "summary": self.summary,
                "dimensions": dimensions,
                "segments": segments,
            }
        )


@pytest.fixture
def match_ai(monkeypatch):
    from revoice_lite.services import match as match_service

    stub = MatchStub()
    monkeypatch.setattr(match_service, "AIClient", stub)
    return stub


def _make_project(client, name="Match workflow"):
    response = client.post(
        "/api/projects",
        json={
            "name": name,
            "description": "match test",
            "source_language": "en",
            "target_language": "zh-CN",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, project_id, tmp_path, *, video=True, name=None):
    name = name or ("clip.mp4" if video else "clip.wav")
    path = tmp_path / name
    make_media_file(path, video=video, duration_s=3.0)
    with path.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/media",
            files={"file": (name, handle, "video/mp4" if video else "audio/wav")},
            data={"kind": "auto"},
        )
    assert response.status_code == 201, response.text
    return response.json()


def _create_voice(client, *, name="Narrator", language="en"):
    files = {"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")}
    data = {
        "name": name,
        "language": language,
        "reference_text": "hello world",
        "consent_confirmed": "true",
    }
    response = client.post("/api/voices", data=data, files=files)
    assert response.status_code == 201, response.text
    return response.json()


def _provider(client, *, capabilities=None, name="Match gateway"):
    response = client.post(
        "/api/providers",
        json={
            "name": name,
            "protocol": "custom_http",
            "base_url": "https://example.invalid/match",
            "model": "",
            "timeout_s": 15,
            "max_retries": 0,
            "capabilities": capabilities or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _bind_match(client, provider_id):
    response = client.put(
        "/api/providers/bindings/match", json={"provider_id": provider_id}
    )
    assert response.status_code == 200, response.text
    assert response.json()["match"]["valid"] is True
    return response.json()


def _transcribe(client, ctx, project_id, media_id):
    task = client.post(
        f"/api/projects/{project_id}/transcribe", json={"media_id": media_id}
    ).json()["task"]
    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "succeeded", done
    return client.get(f"/api/projects/{project_id}/transcriptions/current").json()


def _match_task(client, ctx, project_id, body):
    response = client.post(f"/api/projects/{project_id}/match-reports", json=body)
    assert response.status_code == 202, response.text
    task = response.json()["task"]
    assert task["type"] == "match"
    return execute_and_get(ctx, task["id"])


def _match_report(client, ctx, project_id, body):
    done = _match_task(client, ctx, project_id, body)
    assert done["status"] == "succeeded", done
    assert done["result"]["id"]
    report = client.get(
        f"/api/projects/{project_id}/match-reports/{done['result']['id']}"
    )
    assert report.status_code == 200, report.text
    return report.json()


def _report_dir(ctx, project_id, report_id):
    return Path(ctx.settings.data_dir) / "projects" / project_id / "match" / report_id


def test_match_text_voice_success_clear_evidence_and_audio(client, ctx, tmp_path, match_ai):
    project = _make_project(client)
    pid = project["id"]
    _upload(client, pid, tmp_path)
    voice = _create_voice(client)
    provider = _provider(client, capabilities={"vision": True, "audio": True})
    _bind_match(client, provider["id"])

    report = _match_report(
        client,
        ctx,
        pid,
        {
            "source": "text",
            "text": "First sentence. Second sentence!",
            "voice_id": voice["id"],
            "language": "en",
            "use_vision": True,
            "use_audio": True,
            "qa_focus": "Check spoken content against the visual action",
            "ui_language": "en",
        },
    )
    assert report["source"] == "text"
    assert report["timeline_mode"] == "tts"
    assert report["voice_id"] == voice["id"]
    assert report["status"] == "complete"
    assert report["verdict"] == "match"
    assert report["match_score"] == 0.785
    assert report["confidence"] == 0.69
    assert report["weights"] == {
        "semantic": 0.4,
        "timing": 0.25,
        "visual": 0.2,
        "audio": 0.15,
    }
    assert report["thresholds"] == {"match": 0.75, "mismatch": 0.45}
    assert set(report["dimensions"]) == {"semantic", "timing", "visual", "audio"}
    assert report["dimensions"]["semantic"]["score"] == 0.9
    assert report["summary"] == "Stub match review"
    assert report["ai_status"] == "succeeded"
    assert report["ai"]["provider"]["name"] == "Match gateway"
    assert report["ai"]["modalities_sent"]["vision"] is True
    assert report["ai"]["modalities_sent"]["audio"] is True

    assert [segment["id"] for segment in report["segments"]] == ["text-0", "text-1"]
    assert [segment["idx"] for segment in report["segments"]] == [0, 1]
    assert report["segments"][0]["verdict"] == "mismatch"
    assert report["segments"][0]["match_score"] == 0.2
    assert report["segments"][1]["verdict"] == "match"
    assert len(report["mismatches"]) == 1
    mismatch = report["mismatches"][0]
    assert mismatch["segment_id"] == "text-0"
    assert mismatch["severity"] == "fail"
    assert mismatch["category"] == "content"
    assert mismatch["reason"] == "spoken content does not describe the picture"
    assert mismatch["visual_summary"] == "A blue frame"
    assert mismatch["start_ms"] == 0
    assert mismatch["end_ms"] > 0

    local_codes = {item["code"] for item in report["local_checks"]}
    assert "SPEECH_ENDS_EARLY" in local_codes
    assert all(item["message"] for item in report["local_checks"])

    evidence = report["evidence"]
    assert evidence["cleared"] is False
    assert len(evidence["images"]) == 6
    assert len(evidence["audio_clips"]) == 2
    assert len(evidence["speech"]) == 2
    assert evidence["modalities"]["requested"]["vision"] is True
    assert evidence["modalities"]["requested"]["audio"] is True
    assert evidence["modalities"]["vision"] is True
    assert evidence["modalities"]["audio"] is True
    assert evidence["privacy"]["images_sent"] is True
    assert evidence["privacy"]["audio_sent"] is True
    assert evidence["provider"]["name"] == "Match gateway"
    assert evidence["degradations"] == []

    report_dir = _report_dir(ctx, pid, report["id"])
    frame_path = report_dir / evidence["images"][0]["filename"]
    speech_path = report_dir / evidence["speech"][0]["filename"]
    clip_path = report_dir / evidence["audio_clips"][0]["filename"]
    assert frame_path.read_bytes()[:2] == b"\xff\xd8"
    assert speech_path.read_bytes()[:4] == b"RIFF"
    assert clip_path.read_bytes()[:4] == b"RIFF"

    artifacts = {item["kind"]: item for item in report["artifacts"]}
    assert set(artifacts) == {"match_report_json", "match_report_md"}
    for artifact in artifacts.values():
        assert artifact["meta"]["match_report_id"] == report["id"]
        assert artifact["meta"]["media_id"] == report["media_id"]
        assert artifact["meta"]["source"] == "text"
    downloaded_json = client.get(
        f"/api/projects/{pid}/artifacts/{artifacts['match_report_json']['id']}/download"
    )
    assert downloaded_json.status_code == 200, downloaded_json.text
    assert downloaded_json.json()["id"] == report["id"]
    downloaded_md = client.get(
        f"/api/projects/{pid}/artifacts/{artifacts['match_report_md']['id']}/download"
    )
    assert downloaded_md.status_code == 200
    assert "Match" in downloaded_md.text

    listed = client.get(f"/api/projects/{pid}/match-reports").json()
    assert [item["id"] for item in listed] == [report["id"]]
    latest = client.get(f"/api/projects/{pid}/match-reports/latest").json()
    assert latest["id"] == report["id"]

    # The evidence must survive orphan cleanup because it is still referenced.
    cleanup = client.post("/api/maintenance/cleanup_orphans", json={"confirm": True})
    assert cleanup.status_code == 200, cleanup.text
    assert frame_path.exists() and speech_path.exists() and clip_path.exists()

    audio = client.get(f"/api/projects/{pid}/match-reports/{report['id']}/segments/0/audio")
    assert audio.status_code == 200, audio.text
    assert audio.headers["content-type"].startswith("audio/")
    assert audio.content[:4] == b"RIFF"
    missing_audio = client.get(
        f"/api/projects/{pid}/match-reports/{report['id']}/segments/99/audio"
    )
    assert missing_audio.status_code == 404
    assert missing_audio.json()["error"]["code"] == "MATCH_AUDIO_NOT_FOUND"

    cleared = client.post(
        f"/api/projects/{pid}/match-reports/{report['id']}/clear-evidence"
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["report"]["evidence_cleared"] is True
    refreshed = client.get(f"/api/projects/{pid}/match-reports/{report['id']}").json()
    assert refreshed["verdict"] == "match"
    assert refreshed["match_score"] == 0.785
    assert refreshed["confidence"] == 0.69
    assert refreshed["summary"] == "Stub match review"
    assert refreshed["evidence_cleared"] is True
    assert refreshed["evidence"]["cleared"] is True
    assert refreshed["evidence"]["images"] == []
    assert refreshed["evidence"]["audio_clips"] == []
    assert refreshed["evidence"]["speech"] == []
    assert not (report_dir / "evidence").exists()
    assert not frame_path.exists()
    cleared_audio = client.get(
        f"/api/projects/{pid}/match-reports/{report['id']}/segments/0/audio"
    )
    assert cleared_audio.status_code == 404
    assert cleared_audio.json()["error"]["code"] == "MATCH_AUDIO_NOT_FOUND"
    refreshed_artifacts = {item["kind"]: item for item in refreshed["artifacts"]}
    for artifact in refreshed_artifacts.values():
        assert artifact["size_bytes"] > 0
        assert artifact["sha256"]
    assert refreshed_artifacts["match_report_json"]["size_bytes"] != artifacts[
        "match_report_json"
    ]["size_bytes"]


def test_match_transcription_without_provider_and_validation(client, ctx, tmp_path, match_ai):
    project = _make_project(client, "No provider")
    pid = project["id"]
    media = _upload(client, pid, tmp_path)
    transcription = _transcribe(client, ctx, pid, media["id"])

    bindings = client.get("/api/providers/bindings").json()
    assert set(bindings) == {"translation", "quality", "match"}
    assert bindings["match"] is None

    report = _match_report(
        client,
        ctx,
        pid,
        {"source": "transcription", "media_id": media["id"]},
    )
    assert report["source"] == "transcription"
    assert report["timeline_mode"] == "transcription"
    assert report["transcription_version_id"] == transcription["id"]
    assert report["ai_status"] == "unconfigured"
    assert report["status"] == "degraded"
    assert report["verdict"] is None
    assert report["match_score"] is None
    assert report["confidence"] == 0
    assert report["dimensions"] == {}
    assert report["ai"] is None
    assert report["mismatches"] == []
    assert [item["code"] for item in report["degradations"]] == ["NO_MATCH_PROVIDER"]
    assert any(
        item["code"] == "NO_MATCH_PROVIDER" for item in report["evidence"]["degradations"]
    )
    assert report["segments"]
    for segment in report["segments"]:
        assert segment["verdict"] is None
        assert segment["match_score"] is None
        assert segment["confidence"] == 0
        assert segment["start_ms"] >= 0
        assert segment["end_ms"] > segment["start_ms"]
    assert "TIMELINE_ESTIMATED" not in {
        item["code"] for item in report["local_checks"]
    }
    assert report["evidence"]["speech"] == []

    empty = client.post(
        f"/api/projects/{pid}/match-reports",
        json={"source": "text", "text": "   \n  "},
    )
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "MATCH_TEXT_REQUIRED"

    too_long = client.post(
        f"/api/projects/{pid}/match-reports",
        json={"source": "text", "text": "x" * 20001},
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "MATCH_TEXT_TOO_LONG"

    too_many = client.post(
        f"/api/projects/{pid}/match-reports",
        json={"source": "text", "text": " ".join("Sentence." for _ in range(101))},
    )
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "MATCH_TEXT_TOO_LONG"

    invalid_source = client.post(
        f"/api/projects/{pid}/match-reports",
        json={"source": "audio", "text": "Something."},
    )
    assert invalid_source.status_code == 422

    audio_media = _upload(client, pid, tmp_path, video=False)
    failed = _match_task(
        client,
        ctx,
        pid,
        {"source": "text", "text": "No video here.", "media_id": audio_media["id"]},
    )
    assert failed["status"] == "failed"
    assert failed["error_code"] == "NOT_VIDEO_MEDIA"

    missing = client.get(f"/api/projects/{pid}/match-reports/missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "MATCH_REPORT_NOT_FOUND"
    assert client.get(f"/api/projects/{pid}/match-reports/latest").json()["id"] == report["id"]


def test_match_ai_failure_and_capability_degradation(client, ctx, tmp_path, match_ai):
    project = _make_project(client, "AI failures")
    pid = project["id"]
    _upload(client, pid, tmp_path)
    voice = _create_voice(client)
    provider = _provider(client, capabilities={"vision": True, "audio": True})
    _bind_match(client, provider["id"])
    body = {
        "source": "text",
        "text": "First sentence. Second sentence!",
        "voice_id": voice["id"],
        "language": "en",
        "use_vision": True,
        "use_audio": True,
    }

    match_ai.mode = "garbage"
    invalid = _match_report(client, ctx, pid, body)
    assert invalid["ai_status"] == "failed"
    assert invalid["status"] == "degraded"
    assert invalid["verdict"] is None
    assert invalid["match_score"] is None
    assert invalid["confidence"] == 0
    assert invalid["dimensions"] == {}
    assert invalid["ai"]["error_code"] == "AI_RESPONSE_INVALID"
    assert "AI_FAILED" in {item["code"] for item in invalid["degradations"]}
    assert all(segment["verdict"] is None for segment in invalid["segments"])
    assert all(segment["match_score"] is None for segment in invalid["segments"])
    assert all(segment["confidence"] == 0 for segment in invalid["segments"])

    match_ai.mode = "ok"
    match_ai.error = RuntimeError("provider unavailable")
    failed = _match_report(client, ctx, pid, body)
    assert failed["ai_status"] == "failed"
    assert failed["status"] == "degraded"
    assert failed["ai"]["error_code"] == "AI_REQUEST_FAILED"
    assert failed["match_score"] is None
    match_ai.error = None

    patched = client.patch(
        f"/api/providers/{provider['id']}",
        json={"capabilities": {"vision": False, "audio": False}},
    )
    assert patched.status_code == 200, patched.text
    limited = _match_report(client, ctx, pid, body)
    assert limited["ai_status"] == "succeeded"
    assert limited["status"] == "degraded"
    assert set(limited["dimensions"]) == {"semantic", "timing"}
    assert limited["match_score"] == 0.862
    assert limited["confidence"] == 0.267
    assert limited["evidence"]["images"] == []
    assert limited["evidence"]["audio_clips"] == []
    assert len(limited["evidence"]["speech"]) == 2
    codes = {item["code"] for item in limited["degradations"]}
    assert "CAPABILITY_DISABLED" in codes
    assert {item["modality"] for item in limited["degradations"] if item["code"] == "CAPABILITY_DISABLED"} == {
        "vision",
        "audio",
    }
    assert match_ai.calls[-1]["evidence"] is None
    assert match_ai.calls[-1]["user"]["modalities"]["image"] is False
    assert match_ai.calls[-1]["user"]["modalities"]["audio"] is False


def test_match_custom_http_protocol():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"text": "ok"})

    spec = ProviderSpec(
        protocol="custom_http",
        base_url="https://example.invalid/match",
        model="",
    )
    client = AIClient(spec, transport=httpx.MockTransport(handler))
    evidence = {
        "images": [{"mime_type": "image/jpeg", "data_base64": "aW1n"}],
        "audio": [{"mime_type": "audio/wav", "data_base64": "YXVk"}],
    }
    assert (
        client.complete_text("system", "user", task="match", evidence=evidence) == "ok"
    )
    body = seen[0]
    assert body["task"] == "match"
    assert body["system"] == "system"
    assert body["user"] == "user"
    assert body["model"] == ""
    assert body["protocol"] == "revoice-match-v1"
    assert body["modalities"] == ["text", "image", "audio"]
    assert body["evidence"] == evidence

    assert client.complete_text("system", "user", task="match") == "ok"
    plain = seen[1]
    assert "protocol" not in plain
    assert "modalities" not in plain
    assert "evidence" not in plain


def test_match_binding_lifecycle_and_media_cleanup(client, ctx, tmp_path, match_ai):
    project = _make_project(client, "Cleanup")
    pid = project["id"]
    media = _upload(client, pid, tmp_path)
    first = _provider(client, capabilities={"vision": True, "audio": False})
    _bind_match(client, first["id"])
    deleted = client.delete(f"/api/providers/{first['id']}")
    assert deleted.status_code == 200
    bindings = client.get("/api/providers/bindings").json()
    assert bindings["match"]["provider_id"] == first["id"]
    assert bindings["match"]["valid"] is False

    second = _provider(
        client, capabilities={"vision": True, "audio": False}, name="Replacement"
    )
    _bind_match(client, second["id"])

    report = _match_report(
        client,
        ctx,
        pid,
        {"source": "text", "text": "One clip checks the illustration.", "use_vision": True},
    )
    report_dir = _report_dir(ctx, pid, report["id"])
    assert report_dir.exists()
    assert report["evidence"]["images"]
    frame = report_dir / report["evidence"]["images"][0]["filename"]
    assert frame.exists()

    # Unbinding the provider removes only the binding, not existing reports.
    unbound = client.delete("/api/providers/bindings/match")
    assert unbound.status_code == 200
    assert unbound.json()["match"] is None
    assert (
        client.get(f"/api/projects/{pid}/match-reports/{report['id']}").status_code
        == 200
    )

    task = client.delete(f"/api/projects/{pid}/media/{media['id']}?confirm=true")
    assert task.status_code == 202, task.text
    done = execute_and_get(ctx, task.json()["task"]["id"])
    assert done["status"] == "succeeded", done
    assert not report_dir.exists()
    assert (
        client.get(f"/api/projects/{pid}/match-reports/{report['id']}").status_code
        == 404
    )
