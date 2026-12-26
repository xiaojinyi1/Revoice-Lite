import json
import io
import wave
import zipfile

import pytest

from conftest import execute_and_get, make_wav_bytes
from revoice_lite.errors import AppError, TaskCancelled
from revoice_lite.media import wav_duration_ms
from revoice_lite.services import backups as backups_service
from revoice_lite.services import speech as speech_service
from revoice_lite.services import tasks as tasks_service
from revoice_lite.utils import sha256_file
from test_voices_tts import create_voice_via_api


def test_validate_speech_text_trims_and_counts_code_points():
    assert speech_service.validate_speech_text("  你好\r\n世界  ") == "你好\n世界"
    assert len(speech_service.validate_speech_text("字" * 10_000)) == 10_000
    with pytest.raises(AppError) as exc:
        speech_service.validate_speech_text("字" * 10_001)
    assert exc.value.code == "SPEECH_TEXT_TOO_LONG"


@pytest.mark.parametrize("bad", ["", "  \n\t ", None, 123])
def test_validate_speech_text_rejects_missing(bad):
    with pytest.raises(AppError) as exc:
        speech_service.validate_speech_text(bad)
    assert exc.value.code == "SPEECH_TEXT_REQUIRED"


def test_split_speech_text_caps_chunks_and_keeps_content():
    text = "第一句话。第二句话！" * 60  # 600 code points
    chunks = speech_service.split_speech_text(text)
    assert all(0 < len(chunk) <= speech_service.MAX_CHUNK_CHARS for chunk in chunks)
    assert len(chunks) == 2
    assert "".join("".join(chunks).split()) == "".join(text.split())

    long_text = "字" * 900
    assert [len(chunk) for chunk in speech_service.split_speech_text(long_text)] == [400, 400, 100]

    decimal = "圆周率近似为 3.14159。" + "后续句子。" * 90
    chunks = speech_service.split_speech_text(decimal)
    assert any("3.14159。" in chunk for chunk in chunks)
    assert "".join("".join(chunks).split()) == "".join(decimal.split())


def test_concat_wav_chunks_inserts_gap(tmp_path):
    first, second, out = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "out.wav"
    first.write_bytes(make_wav_bytes(0.5))
    second.write_bytes(make_wav_bytes(0.5))
    speech_service.concat_wav_chunks([first, second], out)
    with wave.open(str(out), "rb") as handle:
        assert (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) == (24000, 1, 2)
    assert wav_duration_ms(out) == 1150
    # A single chunk has no trailing or leading gap.
    speech_service.concat_wav_chunks([first], tmp_path / "single.wav")
    assert wav_duration_ms(tmp_path / "single.wav") == 500


def test_speech_constants_match_spec():
    assert speech_service.MAX_SPEECH_CHARS == 10_000
    assert speech_service.MAX_CHUNK_CHARS == 400
    assert speech_service.CHUNK_GAP_MS == 150


def test_validate_speech_text_normalizes_line_endings_and_counts_emoji():
    assert speech_service.validate_speech_text("\t你好\r世界\r\n😀  ") == "你好\n世界\n😀"
    assert speech_service.validate_speech_text("😀" * 10_000) == "😀" * 10_000
    with pytest.raises(AppError) as exc:
        speech_service.validate_speech_text("😀" * 10_001)
    assert exc.value.code == "SPEECH_TEXT_TOO_LONG"


def test_validate_speech_text_error_details():
    with pytest.raises(AppError) as exc:
        speech_service.validate_speech_text(" \n ")
    assert exc.value.code == "SPEECH_TEXT_REQUIRED"
    assert exc.value.status == 400
    assert exc.value.message == "Speech text is required"
    with pytest.raises(AppError) as exc:
        speech_service.validate_speech_text("字" * 10_001)
    assert exc.value.code == "SPEECH_TEXT_TOO_LONG"
    assert exc.value.status == 400
    assert exc.value.message == "Speech text must be at most 10000 characters"


def test_split_speech_text_accepts_max_length_without_losing_characters():
    text = "字" * 10_000
    chunks = speech_service.split_speech_text(text)
    assert [len(chunk) for chunk in chunks] == [400] * 25
    assert "".join(chunks) == text


def test_split_speech_text_keeps_emoji_whole():
    text = "😀" * 450
    chunks = speech_service.split_speech_text(text)
    assert [len(chunk) for chunk in chunks] == [400, 50]
    assert "".join(chunks) == text


def test_split_speech_text_soft_breaks_at_punctuation_and_whitespace():
    commas = "一二三四五六七八九十，" * 40  # 440 code points, punctuation every 11
    chunks = speech_service.split_speech_text(commas)
    assert [len(chunk) for chunk in chunks] == [396, 44]
    assert chunks[0].endswith("，")
    assert "".join(chunks) == commas

    spaced = "word " * 100  # 500 code points
    chunks = speech_service.split_speech_text(spaced)
    assert [len(chunk) for chunk in chunks] == [399, 99]
    assert "".join("".join(chunks).split()) == "".join(spaced.split())


def test_split_speech_text_merges_sentences_with_newlines():
    text = "第一句话。第二句话！第三句话？"
    assert speech_service.split_speech_text(text) == ["第一句话。\n第二句话！\n第三句话？"]

    newline_text = "第一行\r\n\r\n第二行\n第三行"
    assert speech_service.split_speech_text(newline_text) == ["第一行\n第二行\n第三行"]


def test_split_speech_text_does_not_split_decimal_points():
    text = "Pi is 3.14 and e is 2.718. " + "More text here. " * 50
    chunks = speech_service.split_speech_text(text)
    assert all(len(chunk) <= speech_service.MAX_CHUNK_CHARS for chunk in chunks)
    assert any("3.14 and e is 2.718." in chunk for chunk in chunks)
    assert "".join("".join(chunks).split()) == "".join(text.split())


def test_split_speech_text_keeps_long_sentences_with_soft_breaks_bounded():
    text = ("一二三四五六七八九十，" * 37) + ("字" * 12) + "。" + "结尾。"
    chunks = speech_service.split_speech_text(text)
    assert all(0 < len(chunk) <= speech_service.MAX_CHUNK_CHARS for chunk in chunks)
    assert all(chunk == chunk.strip() for chunk in chunks)
    assert "".join("".join(chunks).split()) == "".join(text.split())


def test_concat_wav_chunks_writes_silent_gap_frames_only_between_chunks(tmp_path):
    first, second, out = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "out.wav"
    first.write_bytes(make_wav_bytes(0.5))
    second.write_bytes(make_wav_bytes(0.5))
    speech_service.concat_wav_chunks([first, second], out)
    with wave.open(str(first), "rb") as handle:
        first_frames = handle.readframes(handle.getnframes())
    with wave.open(str(second), "rb") as handle:
        second_frames = handle.readframes(handle.getnframes())
    gap_bytes = b"\x00" * (3600 * 2)  # 150 ms at 24 kHz, mono 16-bit
    with wave.open(str(out), "rb") as handle:
        assert handle.getnframes() == 12000 + 3600 + 12000
        raw = handle.readframes(handle.getnframes())
    assert raw == first_frames + gap_bytes + second_frames


def test_concat_wav_chunks_creates_parent_and_supports_custom_gap(tmp_path):
    source = tmp_path / "chunk.wav"
    source.write_bytes(make_wav_bytes(0.25))
    out = tmp_path / "nested" / "dir" / "joined.wav"
    speech_service.concat_wav_chunks([source, source, source], out, gap_ms=100)
    assert wav_duration_ms(out) == 250 * 3 + 100 * 2
    zero_gap = tmp_path / "zero.wav"
    speech_service.concat_wav_chunks([source, source], zero_gap, gap_ms=0)
    assert wav_duration_ms(zero_gap) == 500


def test_concat_wav_chunks_rejects_mismatched_format(tmp_path):
    mono = tmp_path / "mono.wav"
    mono.write_bytes(make_wav_bytes(0.2))
    mismatched = {
        "rate.wav": make_wav_bytes(0.2, rate=16000),
        "stereo.wav": make_wav_bytes(0.2, channels=2),
    }
    for name, payload in mismatched.items():
        other = tmp_path / name
        other.write_bytes(payload)
        out = tmp_path / f"out-{name}"
        with pytest.raises(AppError) as exc:
            speech_service.concat_wav_chunks([mono, other], out)
        assert exc.value.code == "ENGINE_UNAVAILABLE"
        assert exc.value.message == "TTS engine returned audio with mismatched format"
        assert not out.exists()

    narrow = tmp_path / "narrow.wav"
    with wave.open(str(narrow), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(1)
        handle.setframerate(24000)
        handle.writeframes(b"\x80" * 4800)
    out = tmp_path / "out-narrow.wav"
    with pytest.raises(AppError) as exc:
        speech_service.concat_wav_chunks([mono, narrow], out)
    assert exc.value.code == "ENGINE_UNAVAILABLE"
    assert not out.exists()


def test_concat_wav_chunks_rejects_empty_input(tmp_path):
    out = tmp_path / "out.wav"
    with pytest.raises(AppError) as exc:
        speech_service.concat_wav_chunks([], out)
    assert exc.value.code == "ENGINE_UNAVAILABLE"
    assert not out.exists()


def test_full_bundle_includes_and_restores_speech_audio(ctx, tmp_path):
    original_bytes = make_wav_bytes(0.5)
    (ctx.settings.speech_dir / "demo.wav").write_bytes(original_bytes)

    meta = backups_service.create_full_bundle(ctx)
    bundle = ctx.settings.backups_dir / meta["filename"]
    with zipfile.ZipFile(bundle) as archive:
        assert "speech/demo.wav" in archive.namelist()
        assert archive.read("speech/demo.wav") == original_bytes
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    assert "speech/demo.wav" in [entry["path"] for entry in manifest["files"]]

    restored = backups_service.restore_bundle(
        bundle, tmp_path / "restore", confirm=True, active_task_guard=False
    )
    assert restored["restored"] is True
    assert (tmp_path / "restore" / "speech" / "demo.wav").read_bytes() == original_bytes


def _create_voice(client):
    response = create_voice_via_api(client)
    assert response.status_code == 201, response.text
    return response.json()


def _enqueue_speech(ctx, voice_id, text):
    conn = ctx.connect()
    try:
        return tasks_service.create_task(
            ctx,
            conn,
            type="speech",
            payload={"voice_id": voice_id, "text": text},
        )
    finally:
        conn.close()


def test_speech_task_generates_wav_history_and_audio(ctx, client):
    text = "甲" * 300 + "。" + "乙" * 300 + "。"
    voice = _create_voice(client)
    task = _enqueue_speech(ctx, voice["id"], text)
    done = execute_and_get(ctx, task["id"])

    assert done["status"] == "succeeded", done
    result = done["result"]
    generation_id = result["generation_id"]
    assert isinstance(generation_id, str) and generation_id
    assert result["chunk_count"] == 2
    assert result["voice_id"] == voice["id"]
    assert result["size_bytes"] > 0
    assert result["duration_ms"] > 0

    conn = ctx.connect()
    try:
        history = speech_service.list_speech_generations(conn)
        assert len(history) == 1
        item = history[0]
        assert item["id"] == generation_id
        assert item["text"] == text
        assert item["voice_name"] == voice["name"]
        assert item["language"] == "zh-CN"
        assert item["sample_rate"] == 24000
        assert item["channels"] == 1
        assert item["mime_type"] == "audio/wav"
        assert item["chunk_count"] == 2
        assert item["voice_id"] == voice["id"]
        assert item["task_id"] == task["id"]
        assert item["created_at"]
        assert "relative_path" not in item
        assert "text_sha256" not in item
        assert item["download_name"] == f"revoice-speech-{generation_id[:8]}.wav"
        assert set(item) == {
            "id",
            "voice_id",
            "voice_name",
            "language",
            "text",
            "chunk_count",
            "mime_type",
            "size_bytes",
            "sha256",
            "duration_ms",
            "sample_rate",
            "channels",
            "task_id",
            "created_at",
            "download_name",
        }

        audio_info, audio_path = speech_service.speech_generation_audio(
            ctx, conn, generation_id
        )
        assert audio_info == item
        fetched = speech_service.get_speech_generation(conn, generation_id)
        assert fetched == item
        assert done["progress"] == 100
    finally:
        conn.close()

    path = ctx.settings.speech_dir / f"{generation_id}.wav"
    assert audio_path == path
    assert path.is_file()
    assert path.read_bytes()[:4] == b"RIFF"
    assert sha256_file(path) == item["sha256"]
    assert item["size_bytes"] == path.stat().st_size
    assert item["size_bytes"] == result["size_bytes"]
    assert item["duration_ms"] == result["duration_ms"]
    assert wav_duration_ms(path) == item["duration_ms"]
    with wave.open(str(path), "rb") as handle:
        assert (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) == (
            24000,
            1,
            2,
        )
    assert list(ctx.settings.tmp_dir.glob("speech-*")) == []


def test_speech_task_type_is_registered():
    assert "speech" in tasks_service.TASK_TYPES
    assert "speech" in tasks_service.GPU_TYPES


def test_speech_reports_chunk_progress(ctx, client):
    text = "甲" * 300 + "。" + "乙" * 300 + "。"
    voice = _create_voice(client)
    progress_calls = []
    conn = ctx.connect()
    try:
        result = speech_service.generate_speech(
            ctx,
            conn,
            task_id="progress-test",
            voice_id=voice["id"],
            text=text,
            progress=lambda pct, message: progress_calls.append((pct, message)),
            cancel_check=lambda: False,
        )
        assert speech_service.get_speech_generation(conn, result["generation_id"])
    finally:
        conn.close()
    assert progress_calls == [
        (5, "Synthesizing speech"),
        (47, "Synthesizing speech"),
        (90, "Synthesizing speech"),
        (95, "Assembling speech audio"),
    ]


def test_speech_rejects_deleted_voice_but_keeps_old_history(ctx, client):
    voice = _create_voice(client)
    first_task = _enqueue_speech(ctx, voice["id"], "第一段语音。")
    first_done = execute_and_get(ctx, first_task["id"])
    assert first_done["status"] == "succeeded", first_done
    generation_id = first_done["result"]["generation_id"]
    existing_files = {path.name for path in ctx.settings.speech_dir.iterdir()}

    response = client.delete(f"/api/voices/{voice['id']}")
    assert response.status_code == 200, response.text

    conn = ctx.connect()
    try:
        history = speech_service.list_speech_generations(conn)
        assert [item["id"] for item in history] == [generation_id]
        item = history[0]
        assert item["voice_name"] == voice["name"]
        assert item["language"] == "zh-CN"
        audio_info, audio_path = speech_service.speech_generation_audio(
            ctx, conn, generation_id
        )
        assert audio_info == item
        assert audio_path.is_file()
    finally:
        conn.close()

    second_task = _enqueue_speech(ctx, voice["id"], "删除后的语音。")
    second_done = execute_and_get(ctx, second_task["id"])
    assert second_done["status"] == "failed"
    assert second_done["error_code"] == "VOICE_DELETED"

    conn = ctx.connect()
    try:
        history = speech_service.list_speech_generations(conn)
        assert [item["id"] for item in history] == [generation_id]
    finally:
        conn.close()
    assert {path.name for path in ctx.settings.speech_dir.iterdir()} == existing_files
    assert list(ctx.settings.tmp_dir.glob("speech-*")) == []


def test_speech_engine_failure_cleans_up(ctx, client, monkeypatch):
    voice = _create_voice(client)

    class FailingEngine:
        def synthesize(self, text, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(
        "revoice_lite.services.speech.get_tts_engine",
        lambda settings: FailingEngine(),
    )
    task = _enqueue_speech(ctx, voice["id"], "让引擎失败。")
    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "failed"
    assert done["error_code"] == "ENGINE_UNAVAILABLE"
    assert "boom" in done["error_message"]

    conn = ctx.connect()
    try:
        assert speech_service.list_speech_generations(conn) == []
    finally:
        conn.close()
    assert list(ctx.settings.speech_dir.iterdir()) == []
    assert list(ctx.settings.tmp_dir.glob("speech-*")) == []


@pytest.mark.parametrize(
    ("payload", "expected_message"),
    [
        (b"not a wav file", "TTS engine returned invalid audio:"),
        ("empty_wav", "TTS engine returned empty audio"),
    ],
)
def test_speech_invalid_or_empty_engine_output_cleans_up(
    ctx, client, monkeypatch, payload, expected_message
):
    voice = _create_voice(client)

    def empty_wav_bytes():
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"")
        return buffer.getvalue()

    class BadOutputEngine:
        def synthesize(self, text, *, output_path, **kwargs):
            raw = empty_wav_bytes() if payload == "empty_wav" else payload
            output_path.write_bytes(raw)

    monkeypatch.setattr(
        "revoice_lite.services.speech.get_tts_engine",
        lambda settings: BadOutputEngine(),
    )
    task = _enqueue_speech(ctx, voice["id"], "坏输出。")
    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "failed"
    assert done["error_code"] == "ENGINE_UNAVAILABLE"
    assert done["error_message"].startswith(expected_message)
    conn = ctx.connect()
    try:
        assert speech_service.list_speech_generations(conn) == []
    finally:
        conn.close()
    assert list(ctx.settings.speech_dir.iterdir()) == []
    assert list(ctx.settings.tmp_dir.glob("speech-*")) == []


def test_speech_cancel_leaves_no_record_or_files(ctx, client):
    voice = _create_voice(client)
    conn = ctx.connect()
    try:
        with pytest.raises(TaskCancelled):
            speech_service.generate_speech(
                ctx,
                conn,
                task_id="cancel-test",
                voice_id=voice["id"],
                text="你好。",
                progress=lambda *_: None,
                cancel_check=lambda: True,
            )
        assert speech_service.list_speech_generations(conn) == []
    finally:
        conn.close()
    assert list(ctx.settings.speech_dir.iterdir()) == []
    assert not (ctx.settings.tmp_dir / "speech-cancel-test").exists()


def test_speech_history_limit_is_clamped_and_newest_first(ctx, client):
    voice = _create_voice(client)
    conn = ctx.connect()
    try:
        for index, created_at in enumerate(
            ["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z", "2026-01-01T00:00:03Z"]
        ):
            conn.execute(
                """
                INSERT INTO speech_generations(
                    id, voice_id, voice_name, language, text, text_sha256, chunk_count,
                    relative_path, mime_type, size_bytes, sha256, duration_ms,
                    sample_rate, channels, task_id, created_at
                ) VALUES (?, ?, ?, 'zh-CN', ?, 'hash', 1, ?, 'audio/wav', 10, 'sha', 500,
                          24000, 1, ?, ?)
                """,
                (
                    f"gen-{index}",
                    voice["id"],
                    voice["name"],
                    f"文本{index}",
                    f"speech/gen-{index}.wav",
                    f"task-{index}",
                    created_at,
                ),
            )
        assert [item["id"] for item in speech_service.list_speech_generations(conn)] == [
            "gen-2",
            "gen-1",
            "gen-0",
        ]
        assert [
            item["id"] for item in speech_service.list_speech_generations(conn, limit=2)
        ] == ["gen-2", "gen-1"]
        assert [
            item["id"] for item in speech_service.list_speech_generations(conn, limit=0)
        ] == ["gen-2"]
        assert [
            item["id"] for item in speech_service.list_speech_generations(conn, limit=-5)
        ] == ["gen-2"]
        assert len(speech_service.list_speech_generations(conn, limit=10_000)) == 3
    finally:
        conn.close()


def test_speech_generation_audio_rejects_tampered_or_missing_audio(ctx, client):
    voice = _create_voice(client)
    task = _enqueue_speech(ctx, voice["id"], "校验音频。")
    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "succeeded", done
    generation_id = done["result"]["generation_id"]
    path = ctx.settings.speech_dir / f"{generation_id}.wav"
    original = path.read_bytes()

    conn = ctx.connect()
    try:
        # Size / checksum mismatch is treated as missing audio.
        path.write_bytes(original + b"x")
        with pytest.raises(AppError):
            speech_service.speech_generation_audio(ctx, conn, generation_id)
        path.write_bytes(b"\x00" * len(original))
        with pytest.raises(AppError):
            speech_service.speech_generation_audio(ctx, conn, generation_id)
        path.write_bytes(original)
        assert speech_service.speech_generation_audio(ctx, conn, generation_id)[1] == path

        # A stored path outside speech_dir must never be served.
        outside = ctx.settings.tmp_dir / "outside.wav"
        outside.write_bytes(original)
        conn.execute(
            "UPDATE speech_generations SET relative_path = ? WHERE id = ?",
            ("tmp/outside.wav", generation_id),
        )
        with pytest.raises(AppError):
            speech_service.speech_generation_audio(ctx, conn, generation_id)
        conn.execute(
            "UPDATE speech_generations SET relative_path = ? WHERE id = ?",
            (f"speech/{generation_id}.wav", generation_id),
        )

        # A missing file is treated as missing audio.
        path.unlink()
        with pytest.raises(AppError):
            speech_service.speech_generation_audio(ctx, conn, generation_id)

        # Unknown generations raise an AppError.
        with pytest.raises(AppError):
            speech_service.get_speech_generation(conn, "does-not-exist")
        with pytest.raises(AppError):
            speech_service.speech_generation_audio(ctx, conn, "does-not-exist")
    finally:
        conn.close()


def _task_count(ctx):
    conn = ctx.connect()
    try:
        return len(tasks_service.list_tasks(conn, limit=1000))
    finally:
        conn.close()


def test_meta_and_speech_api_queue_and_read(ctx, client):
    voice = _create_voice(client)

    meta_response = client.get("/api/meta")
    assert meta_response.status_code == 200, meta_response.text
    assert meta_response.json()["speech_max_chars"] == 10_000

    response = client.post(
        "/api/speech/generations",
        json={"voice_id": voice["id"], "text": "  你好。世界。  "},
    )
    assert response.status_code == 202, response.text
    task = response.json()["task"]
    assert task["type"] == "speech"
    assert task["project_id"] is None
    assert task["payload"] == {"voice_id": voice["id"], "text": "你好。世界。"}

    done = execute_and_get(ctx, task["id"])
    assert done["status"] == "succeeded", done
    generation_id = done["result"]["generation_id"]

    list_response = client.get("/api/speech/generations?limit=50")
    assert list_response.status_code == 200, list_response.text
    items = list_response.json()
    assert isinstance(items, list)
    assert len(items) == 1
    item = items[0]
    assert item["id"] == generation_id
    assert item["text"] == "你好。世界。"
    assert item["voice_id"] == voice["id"]

    audio_response = client.get(f"/api/speech/generations/{generation_id}/audio")
    assert audio_response.status_code == 200, audio_response.text
    assert audio_response.headers["content-type"].startswith("audio/wav")
    body = audio_response.content
    assert body[:4] == b"RIFF"
    assert len(body) == item["size_bytes"]
    disposition = audio_response.headers["content-disposition"]
    assert "inline" in disposition
    assert item["download_name"] in disposition


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"voice_id": "", "text": "你好。"},
        {"voice_id": 123, "text": "你好。"},
        {"voice_id": None, "text": "你好。"},
    ],
)
def test_speech_api_rejects_missing_or_non_string_voice_id(ctx, client, payload):
    before = _task_count(ctx)
    response = client.post("/api/speech/generations", json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _task_count(ctx) == before
    assert client.get("/api/speech/generations").json() == []


def test_speech_api_validation_errors(ctx, client):
    voice = _create_voice(client)
    deleted_voice = _create_voice(client)
    delete_response = client.delete(f"/api/voices/{deleted_voice['id']}")
    assert delete_response.status_code == 200, delete_response.text

    before = _task_count(ctx)
    text_cases = [
        ({"voice_id": voice["id"], "text": ""}, 400, "SPEECH_TEXT_REQUIRED"),
        ({"voice_id": voice["id"], "text": "   "}, 400, "SPEECH_TEXT_REQUIRED"),
        ({"voice_id": voice["id"]}, 400, "SPEECH_TEXT_REQUIRED"),
        ({"voice_id": voice["id"], "text": 123}, 400, "SPEECH_TEXT_REQUIRED"),
        ({"voice_id": voice["id"], "text": "字" * 10_001}, 400, "SPEECH_TEXT_TOO_LONG"),
        ({"voice_id": "missing-voice", "text": "你好。"}, 404, "VOICE_NOT_FOUND"),
        ({"voice_id": deleted_voice["id"], "text": "你好。"}, 409, "VOICE_DELETED"),
    ]
    for payload, status, code in text_cases:
        response = client.post("/api/speech/generations", json=payload)
        assert response.status_code == status, (payload, response.text)
        assert response.json()["error"]["code"] == code, (payload, response.text)

    assert _task_count(ctx) == before
    tasks = client.get("/api/tasks").json()
    assert [task for task in tasks if task["type"] == "speech"] == []
    assert client.get("/api/speech/generations").json() == []

    missing_audio = client.get("/api/speech/generations/missing/audio")
    assert missing_audio.status_code == 404, missing_audio.text
    assert missing_audio.json()["error"]["code"] == "SPEECH_GENERATION_NOT_FOUND"

    accepted = client.post(
        "/api/speech/generations",
        json={"voice_id": voice["id"], "text": "保留历史。"},
    )
    assert accepted.status_code == 202, accepted.text
    done = execute_and_get(ctx, accepted.json()["task"]["id"])
    assert done["status"] == "succeeded", done
    generation_id = done["result"]["generation_id"]

    wav_path = ctx.settings.speech_dir / f"{generation_id}.wav"
    assert wav_path.is_file()
    wav_path.unlink()

    listed = client.get("/api/speech/generations")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [generation_id]

    missing_file = client.get(f"/api/speech/generations/{generation_id}/audio")
    assert missing_file.status_code == 404, missing_file.text
    assert missing_file.json()["error"]["code"] == "SPEECH_AUDIO_NOT_FOUND"


def test_speech_limits(client):
    for bad_limit in (0, 201):
        response = client.get(f"/api/speech/generations?limit={bad_limit}")
        assert response.status_code == 422, (bad_limit, response.text)
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    for good_limit in (1, 200):
        response = client.get(f"/api/speech/generations?limit={good_limit}")
        assert response.status_code == 200, (good_limit, response.text)
        assert response.json() == []
