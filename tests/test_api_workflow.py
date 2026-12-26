from __future__ import annotations

from pathlib import Path

from conftest import execute_and_get, make_media_file, make_wav_bytes


def _make_project(client, name="Workflow"):
    response = client.post(
        "/api/projects",
        json={
            "name": name,
            "description": "end-to-end",
            "source_language": "en",
            "target_language": "zh-CN",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload_media(client, project_id, tmp_path, *, video=True, name="clip.mp4"):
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


def test_full_pipeline_and_history(client, ctx, tmp_path):
    project = _make_project(client)
    pid = project["id"]

    media = _upload_media(client, pid, tmp_path)
    assert media["has_video"] and media["has_audio"]
    assert media["duration_ms"] >= 2500
    assert media["sha256"]

    # Deduplicate identical upload.
    path = tmp_path / "clip.mp4"
    with path.open("rb") as handle:
        duplicate = client.post(
            f"/api/projects/{pid}/media",
            files={"file": ("clip-again.mp4", handle, "video/mp4")},
        )
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == media["id"]
    assert duplicate.json().get("duplicate") is True

    # Transcribe (manual worker execution in disabled-worker mode).
    task = client.post(f"/api/projects/{pid}/transcribe", json={"media_id": media["id"]}).json()["task"]
    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "succeeded", done
    current = client.get(f"/api/projects/{pid}/transcriptions/current").json()
    assert current["version_no"] == 1
    assert len(current["segments"]) >= 1
    current_version = current["id"]
    segment = current["segments"][0]

    # Edit current segment and verify revision history.
    updated = client.patch(
        f"/api/projects/{pid}/segments/{segment['id']}",
        json={"text": "Edited source line", "expected_revision": segment["revision"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["text"] == "Edited source line"
    revisions = client.get(f"/api/projects/{pid}/segments/{segment['id']}/revisions").json()
    assert len(revisions) == 1
    assert revisions[0]["old_text"] == segment["text"]
    assert revisions[0]["new_text"] == "Edited source line"

    # Re-transcribe -> old version remains readable and read-only.
    task = client.post(f"/api/projects/{pid}/transcribe", json={"media_id": media["id"]}).json()["task"]
    assert execute_and_get(ctx, task["id"])["status"] == "succeeded"
    versions = client.get(f"/api/projects/{pid}/transcriptions").json()
    assert len(versions) == 2
    old = client.get(f"/api/projects/{pid}/transcriptions/{current_version}").json()
    assert old["is_current"] is False
    assert all(seg["readonly"] for seg in old["segments"])
    blocked = client.patch(
        f"/api/projects/{pid}/segments/{old['segments'][0]['id']}",
        json={"text": "should fail"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "HISTORY_READONLY"
    latest = client.get(f"/api/projects/{pid}/transcriptions/current").json()
    latest_segment = latest["segments"][0]

    # Subtitle export for an old version is read-only and exact.
    exported = client.post(
        f"/api/projects/{pid}/subtitles/export",
        json={"format": "srt", "content": "source", "version_id": current_version},
    )
    assert exported.status_code == 201, exported.text
    artifact = exported.json()["artifact"]
    assert artifact["meta"]["readonly_source"] is True
    assert "Edited source line" in exported.json()["text"]
    download = client.get(f"/api/projects/{pid}/artifacts/{artifact['id']}/download")
    assert download.status_code == 200
    assert not download.content.startswith(b"\xef\xbb\xbf")
    assert b"Edited source line" in download.content
    for fmt in ("vtt", "txt"):
        r = client.post(
            f"/api/projects/{pid}/subtitles/export",
            json={"format": fmt, "content": "source"},
        )
        assert r.status_code == 201, r.text

    # Voice consent is enforced server-side.
    bad_voice = client.post(
        "/api/voices",
        data={
            "name": "bad",
            "language": "en",
            "reference_text": "hello",
            "consent_confirmed": "false",
        },
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert bad_voice.status_code == 400
    assert bad_voice.json()["error"]["code"] == "CONSENT_REQUIRED"
    voice = _create_voice(client)
    assert (tmp_path / "data" / voice["relative_path"]).is_file()
    preview = client.get(f"/api/voices/{voice['id']}/preview")
    assert preview.status_code == 200 and preview.content[:4] == b"RIFF"

    # Segment TTS cache hit and force regeneration both create history rows.
    first = client.post(
        f"/api/projects/{pid}/segments/{latest_segment['id']}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "use_reference_text": False},
    )
    assert first.status_code == 200, first.text
    first = first.json()
    assert first["cache_hit"] is False
    second = client.post(
        f"/api/projects/{pid}/segments/{latest_segment['id']}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "use_reference_text": False},
    ).json()
    assert second["cache_hit"] is True
    assert second["cache_key"] == first["cache_key"]
    forced = client.post(
        f"/api/projects/{pid}/segments/{latest_segment['id']}/tts",
        json={"voice_id": voice["id"], "use_translation": False, "use_reference_text": False, "force": True},
    ).json()
    assert forced["cache_hit"] is False
    assert forced["cache_key"] == first["cache_key"]
    assert forced["id"] != first["id"]
    history = client.get(f"/api/projects/{pid}/tts/history").json()
    assert len(history) == 3
    audio = client.get(f"/api/projects/{pid}/segments/{latest_segment['id']}/audio?voice_id={voice['id']}")
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"

    # Dubbing produces a replaced-audio MP4 and a durable snapshot.
    dub_task = client.post(
        f"/api/projects/{pid}/dub",
        json={
            "voice_id": voice["id"],
            "use_translation": False,
            "use_reference_text": False,
            "auto_quality": False,
        },
    ).json()["task"]
    dub_done = execute_and_get(ctx, dub_task["id"])
    assert dub_done["status"] == "succeeded", dub_done
    result = dub_done["result"]
    assert result["snapshot_id"]
    assert result["snapshot"]["segments"][0]["voice_id"] == voice["id"]
    assert len(result["snapshot"]["segments"]) == len(latest["segments"])
    video = result["artifacts"]["video"]
    video_path = tmp_path / "data" / video["relative_path"]
    assert video_path.is_file()
    assert video["mime_type"] == "video/mp4"

    # Quality run without a provider: rules + ASR check stay, AI is explicitly skipped/unconfigured.
    quality_task = client.post(
        f"/api/projects/{pid}/quality-reports",
        json={"use_vision": False, "use_audio": False, "ui_language": "en"},
    ).json()["task"]
    quality_done = execute_and_get(ctx, quality_task["id"])
    assert quality_done["status"] == "succeeded", quality_done
    report = quality_done["result"]
    assert report["snapshot_id"] == result["snapshot_id"]
    assert report["status"] == "degraded"
    assert report["ai_status"] == "unconfigured"
    assert report["evidence"]["modalities"]["vision"] is False
    assert report["evidence"]["modalities"]["audio"] is False
    assert report["rules"]["counts"]["total"] >= 0
    assert report["artifacts"]
    listed = client.get(f"/api/projects/{pid}/quality-reports").json()
    assert [r["id"] for r in listed] == [report["id"]]
    latest = client.get(f"/api/projects/{pid}/quality-reports/latest").json()
    assert latest["id"] == report["id"]

    report_dir = tmp_path / "data" / "quality" / report["id"]
    assert report_dir.is_dir()
    json_artifact = next(a for a in report["artifacts"] if a["kind"] == "quality_report_json")
    assert (tmp_path / "data" / json_artifact["relative_path"]).is_file()
    cleared = client.post(f"/api/projects/{pid}/quality-reports/{report['id']}/clear-evidence")
    assert cleared.status_code == 200, cleared.text
    body = client.get(f"/api/projects/{pid}/quality-reports/{report['id']}").json()
    assert body["evidence_cleared"] is True
    assert body["evidence"]["images"] == [] and body["evidence"]["audio_clips"] == []
    assert not (report_dir / "evidence").exists()

    dl = client.get(f"/api/projects/{pid}/artifacts/{json_artifact['id']}/download")
    assert dl.status_code == 200
    assert dl.json()["evidence_cleared"] is True

    used_task = client.delete(f"/api/projects/{pid}/media/{media['id']}?confirm=true").json()["task"]
    used_done = execute_and_get(ctx, used_task["id"])
    assert used_done["status"] == "failed"
    assert used_done["error_code"] == "MEDIA_IN_USE"

    deleted_voice = client.delete(f"/api/voices/{voice['id']}")
    assert deleted_voice.status_code == 200
    assert deleted_voice.json()["deleted_at"]
    blocked_tts = client.post(
        f"/api/projects/{pid}/segments/{latest_segment['id']}/tts",
        json={"voice_id": voice["id"]},
    )
    assert blocked_tts.status_code == 409
    assert blocked_tts.json()["error"]["code"] == "VOICE_DELETED"
    old_audio = client.get(
        f"/api/projects/{pid}/segments/{latest_segment['id']}/audio?generation_id={first['id']}"
    )
    assert old_audio.status_code == 200
    assert (tmp_path / "data" / voice["relative_path"]).is_file()

    no_confirm = client.delete(f"/api/projects/{pid}")
    assert no_confirm.status_code == 400
    deleted = client.delete(f"/api/projects/{pid}", params={"confirm": project["name"]})
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert not (tmp_path / "data" / "projects" / pid).exists()


def test_audio_project_rejects_dubbing_and_bad_upload(client, ctx, tmp_path):
    project = _make_project(client, "AudioOnly")
    pid = project["id"]
    media = _upload_media(client, pid, tmp_path, video=False, name="voice.wav")
    assert media["has_video"] is False
    task = client.post(f"/api/projects/{pid}/transcribe", json={"media_id": media["id"]}).json()["task"]
    assert execute_and_get(ctx, task["id"])["status"] == "succeeded"
    voice = _create_voice(client)
    bad = client.post(
        f"/api/projects/{pid}/dub",
        json={"voice_id": voice["id"], "auto_quality": False},
    )
    assert bad.status_code == 202
    done = execute_and_get(ctx, bad.json()["task"]["id"])
    assert done["status"] == "failed"
    assert done["error_code"] == "NOT_VIDEO_MEDIA"

    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"this is not a media file")
    with broken.open("rb") as handle:
        response = client.post(
            f"/api/projects/{pid}/media",
            files={"file": ("broken.mp4", handle, "video/mp4")},
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] in {"MEDIA_INVALID", "NO_AUDIO"}


def test_import_task_and_cleanup(client, ctx, tmp_path):
    media_path = tmp_path / "import.mp4"
    make_media_file(media_path, video=True, duration_s=2.0)
    with media_path.open("rb") as handle:
        response = client.post(
            "/api/projects/import",
            files={"file": ("import.mp4", handle, "video/mp4")},
            data={
                "name": "Imported",
                "source_language": "ja",
                "target_language": "en",
                "kind": "auto",
            },
        )
    assert response.status_code == 202, response.text
    payload = response.json()
    pid = payload["project"]["id"]
    done = execute_and_get(ctx, payload["task"]["id"])
    assert done["status"] == "succeeded", done
    assert done["result"]["project_id"] == pid
    assert not list((tmp_path / "data" / "tmp" / "project_imports").glob("*"))
    media = client.get(f"/api/projects/{pid}/media").json()
    assert len(media) == 1
    second = client.post(f"/api/projects/{pid}/transcribe", json={"media_id": media[0]["id"]}).json()["task"]
    assert execute_and_get(ctx, second["id"])["status"] == "succeeded"
    empty = client.post(
        f"/api/projects/{pid}/media",
        files={"file": ("empty.wav", b"", "audio/wav")},
    )
    assert empty.status_code in {400, 422}
    assert "MEDIA" in empty.json()["error"]["code"]
