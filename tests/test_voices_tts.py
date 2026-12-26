from __future__ import annotations

import wave
from pathlib import Path

import pytest

from conftest import make_wav_bytes
from revoice_lite.errors import AppError
from revoice_lite.services import projects as projects_service
from revoice_lite.services import transcription as transcription_service
from revoice_lite.services import tts as tts_service
from revoice_lite.services import voices as voices_service
from revoice_lite.engines.base import TranscriptionResult, TranscriptSegment


def create_voice_via_api(client, *, language="zh-CN", duration=4.0, silent=False, consent=True, reference_text="这是我的参考录音文本。"):
    response = client.post(
        "/api/voices",
        data={
            "name": "测试声音",
            "language": language,
            "reference_text": reference_text,
            "description": "用于自动化测试",
            "consent_confirmed": str(consent).lower(),
            "consent_version": "v1",
        },
        files={"file": ("reference.wav", make_wav_bytes(duration, silent=silent), "audio/wav")},
    )
    return response


def setup_project_with_transcript(ctx, client):
    response = client.post(
        "/api/projects",
        json={"name": "演示项目", "source_language": "zh-CN", "target_language": "zh-CN"},
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["id"]
    upload = client.post(
        f"/api/projects/{project_id}/media",
        files={"file": ("source.wav", make_wav_bytes(8.0), "audio/wav")},
    )
    assert upload.status_code == 201, upload.text
    media = upload.json()
    conn = ctx.connect()
    try:
        version = transcription_service.create_transcription_version(
            conn,
            project_id,
            media["id"],
            TranscriptionResult(
                segments=[
                    TranscriptSegment(start_ms=0, end_ms=4000, text="第一段原始文本"),
                    TranscriptSegment(start_ms=4000, end_ms=8000, text="第二段原始文本"),
                ],
                language="zh-CN",
                provider_info={"engine": "test"},
            ),
        )
    finally:
        conn.close()
    voice_response = create_voice_via_api(client)
    assert voice_response.status_code == 201, voice_response.text
    return project_id, media, version, voice_response.json()


def test_voice_validation_and_soft_delete(client, ctx):
    # explicit consent required
    r = create_voice_via_api(client, consent=False)
    assert r.status_code == 400 and r.json()["error"]["code"] == "CONSENT_REQUIRED"
    # reference text required
    r = client.post(
        "/api/voices",
        data={
            "name": "无文本",
            "language": "zh-CN",
            "reference_text": "   ",
            "consent_confirmed": "true",
        },
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "VOICE_TEXT_REQUIRED"
    # too short
    r = create_voice_via_api(client, duration=1.5)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VOICE_TOO_SHORT"
    # silent
    r = create_voice_via_api(client, duration=4.0, silent=True)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VOICE_SILENT"
    # missing consent field
    r = client.post(
        "/api/voices",
        data={"name": "x", "language": "zh-CN", "reference_text": "文本"},
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    # valid (44.1 kHz stereo normalises to 24 kHz mono)
    r = client.post(
        "/api/voices",
        data={
            "name": "标准声音",
            "language": "zh-CN",
            "reference_text": "标准参考文本",
            "consent_confirmed": "true",
        },
        files={"file": ("stereo.wav", make_wav_bytes(4.0, rate=44100, channels=2), "audio/wav")},
    )
    assert r.status_code == 201, r.text
    voice = r.json()
    assert voice["duration_ms"] >= 3900
    assert voice["sample_rate"] == 24000 and voice["channels"] == 1
    assert voice["consent_version"] == "v1" and voice["consent_text"]
    assert voice["reference_text"] == "标准参考文本"
    stored = ctx.settings.data_dir / voice["relative_path"]
    with wave.open(str(stored), "rb") as handle:
        assert handle.getframerate() == 24000
        assert handle.getnchannels() == 1
    # preview works before and after soft deletion; new tasks reject the deleted voice
    assert client.get(f"/api/voices/{voice['id']}/preview").status_code == 200
    delete = client.delete(f"/api/voices/{voice['id']}")
    assert delete.status_code == 200 and delete.json()["deleted"] is True
    assert client.get(f"/api/voices/{voice['id']}/preview").status_code == 200
    assert client.get("/api/voices").json() == []
    assert len(client.get("/api/voices?include_deleted=true").json()) == 1
    conn = ctx.connect()
    try:
        with pytest.raises(AppError) as exc:
            voices_service.require_active_voice(conn, voice["id"])
        assert exc.value.code == "VOICE_DELETED"
    finally:
        conn.close()


def test_tts_cache_history_force_and_track(client, ctx):
    project_id, media, version, voice = setup_project_with_transcript(ctx, client)
    segments = version["segments"]
    # translate first segment through API, revision must record old/new values
    updated = client.patch(
        f"/api/projects/{project_id}/segments/{segments[0]['id']}",
        json={"translated_text": "第一段译文", "expected_revision": 0},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 1
    revisions = client.get(
        f"/api/projects/{project_id}/segments/{segments[0]['id']}/revisions"
    ).json()
    assert len(revisions) == 1
    assert revisions[0]["old_text"] == "第一段原始文本"
    assert revisions[0]["new_text"] == "第一段原始文本"
    assert revisions[0]["old_translated_text"] == "" and revisions[0]["new_translated_text"] == "第一段译文"
    # history readonly after creating a new version
    conn = ctx.connect()
    try:
        v2 = transcription_service.create_transcription_version(
            conn,
            project_id,
            media["id"],
            TranscriptionResult(
                segments=[
                    TranscriptSegment(start_ms=0, end_ms=4000, text="新版第一段"),
                    TranscriptSegment(start_ms=4000, end_ms=8000, text="新版第二段"),
                ],
                language="zh-CN",
            ),
        )
        old_segment = segments[0]["id"]
        with pytest.raises(AppError) as exc:
            transcription_service.update_segment(
                conn, project_id, old_segment, text="禁止修改", source="manual"
            )
        assert exc.value.code == "HISTORY_READONLY"
    finally:
        conn.close()
    assert v2["version_no"] == 2

    # Synthesize segments of the current version
    current = client.get(f"/api/projects/{project_id}/transcriptions/current").json()
    seg_ids = [s["id"] for s in current["segments"]]
    r1 = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN"},
    )
    assert r1.status_code == 200, r1.text
    g1 = r1.json()
    assert g1["cache_hit"] is False and g1["force"] is False
    r2 = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN"},
    )
    assert r2.status_code == 200, r2.text
    g2 = r2.json()
    assert g2["cache_hit"] is True and g2["relative_path"] == g1["relative_path"]
    # reference-text toggle is part of the cache key, so this is a new generation
    r3 = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/tts",
        json={
            "voice_id": voice["id"],
            "use_translation": False,
            "language": "zh-CN",
            "use_reference_text": False,
        },
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["cache_hit"] is False
    assert r3.json()["relative_path"] != g1["relative_path"]
    # force bypasses the cache and preserves the previous audio file for history
    r4 = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN", "force": True},
    )
    assert r4.status_code == 200, r4.text
    g4 = r4.json()
    assert g4["cache_hit"] is False and g4["force"] is True
    assert g4["relative_path"] != g1["relative_path"]
    assert (ctx.settings.data_dir / g1["relative_path"]).exists()
    assert (ctx.settings.data_dir / g4["relative_path"]).exists()
    history = client.get(f"/api/projects/{project_id}/tts/history").json()
    assert len(history) == 4
    assert sum(1 for item in history if item["cache_hit"]) == 1
    assert sum(1 for item in history if item["force"]) == 1
    # segment audio endpoint returns canonical WAV and verifies checksum
    audio = client.get(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/audio",
        params={"voice_id": voice["id"]},
    )
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/wav")
    assert audio.content[:4] == b"RIFF"
    # missing generation for second segment blocks assembly
    assemble_missing = client.post(
        f"/api/projects/{project_id}/tts/assemble",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN"},
    )
    assert assemble_missing.status_code == 409
    assert assemble_missing.json()["error"]["code"] == "TTS_NOT_GENERATED"
    assert assemble_missing.json()["error"]["details"]["missing_segment_indices"] == [1]
    # generate second segment and assemble full track
    r5 = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[1]}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN"},
    )
    assert r5.status_code == 200, r5.text
    assembled = client.post(
        f"/api/projects/{project_id}/tts/assemble",
        json={"voice_id": voice["id"], "use_translation": False, "language": "zh-CN"},
    )
    assert assembled.status_code == 201, assembled.text
    body = assembled.json()
    assert body["segment_count"] == 2 and body["artifact"]["kind"] == "tts_track"
    track_path = ctx.settings.data_dir / body["artifact"]["relative_path"]
    with wave.open(str(track_path), "rb") as handle:
        assert handle.getframerate() == 24000
        duration_s = handle.getnframes() / handle.getframerate()
    assert 7.9 <= duration_s <= 8.1
    download = client.get(
        f"/api/projects/{project_id}/artifacts/{body['artifact']['id']}/download"
    )
    assert download.status_code == 200 and download.content[:4] == b"RIFF"
    # corruption detection
    corrupt = ctx.settings.data_dir / r5.json()["relative_path"]
    data = bytearray(corrupt.read_bytes())
    data[-10] = (data[-10] + 1) % 256
    corrupt.write_bytes(bytes(data))
    bad = client.get(
        f"/api/projects/{project_id}/segments/{seg_ids[1]}/audio",
        params={"voice_id": voice["id"]},
    )
    assert bad.status_code == 409
    assert bad.json()["error"]["code"] == "ARTIFACT_CORRUPT"
    # deleted voice may still preview but cannot synthesize
    client.delete(f"/api/voices/{voice['id']}")
    blocked = client.post(
        f"/api/projects/{project_id}/segments/{seg_ids[0]}/tts",
        json={"voice_id": voice["id"], "language": "zh-CN"},
    )
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "VOICE_DELETED"


def test_media_dedup_and_subtitle_export(client, ctx):
    project = client.post("/api/projects", json={"name": "去重"}).json()
    project_id = project["id"]
    payload = make_wav_bytes(3.0)
    first = client.post(
        f"/api/projects/{project_id}/media",
        files={"file": ("a.wav", payload, "audio/wav")},
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/api/projects/{project_id}/media",
        files={"file": ("b.wav", payload, "audio/wav")},
    )
    assert second.status_code == 201, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]
    assert len(client.get(f"/api/projects/{project_id}/media").json()) == 1
    # subtitle export requires a transcription
    r = client.post(
        f"/api/projects/{project_id}/subtitles/export",
        json={"format": "srt", "content": "source"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "TRANSCRIPTION_NOT_FOUND"
    # project deletion requires exact confirmation, then removes directory
    bad = client.delete(f"/api/projects/{project_id}", params={"confirm": "wrong"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    good = client.delete(f"/api/projects/{project_id}", params={"confirm": "去重"})
    assert good.status_code == 200
    assert not (ctx.settings.projects_dir / project_id).exists()
    assert client.get(f"/api/projects/{project_id}").status_code == 404


def test_corrupted_cache_is_invalidated_and_regenerated(client, ctx):
    project_id, _, version, voice = setup_project_with_transcript(ctx, client)
    segment_id = version["segments"][0]["id"]
    first = client.post(
        f"/api/projects/{project_id}/segments/{segment_id}/tts",
        json={"voice_id": voice["id"], "language": "zh-CN", "use_translation": False},
    )
    assert first.status_code == 200
    path = ctx.settings.data_dir / first.json()["relative_path"]
    data = bytearray(path.read_bytes())
    data[-2] ^= 0x55
    path.write_bytes(bytes(data))
    second = client.post(
        f"/api/projects/{project_id}/segments/{segment_id}/tts",
        json={"voice_id": voice["id"], "language": "zh-CN", "use_translation": False},
    )
    assert second.status_code == 200, second.text
    assert second.json()["cache_hit"] is False
    assert second.json()["relative_path"] != first.json()["relative_path"]
    conn = ctx.connect()
    try:
        rows = conn.execute(
            "SELECT status FROM cache_entries WHERE status = 'invalid'"
        ).fetchall()
        assert len(rows) == 1
        history = conn.execute(
            "SELECT COUNT(*) AS n FROM tts_generations WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        assert history["n"] == 2
    finally:
        conn.close()
