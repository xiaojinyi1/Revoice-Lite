from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from conftest import execute_and_get, make_media_file, make_wav_bytes


def _make_project(client, name="Cleanup"):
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


def _upload(client, project_id: str, tmp_path: Path) -> dict:
    path = tmp_path / "clip.mp4"
    make_media_file(path, video=True, duration_s=2.0)
    with path.open("rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/media",
            files={"file": ("clip.mp4", handle, "video/mp4")},
        )
    assert response.status_code == 201, response.text
    return response.json()


def _voice(client, name="Narrator"):
    response = client.post(
        "/api/voices",
        data={
            "name": name,
            "language": "en",
            "reference_text": "hello world",
            "consent_confirmed": "true",
        },
        files={"file": ("ref.wav", make_wav_bytes(4.0), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def memory_keyring(monkeypatch):
    from revoice_lite.services import providers

    secrets: dict[tuple[str, str], str] = {}

    monkeypatch.setattr(
        providers,
        "_store_secret",
        lambda service, provider_id, key: secrets.__setitem__((service, provider_id), key),
    )
    monkeypatch.setattr(
        providers,
        "_load_secret",
        lambda service, provider_id: secrets.get((service, provider_id)),
    )
    monkeypatch.setattr(
        providers,
        "_delete_secret",
        lambda service, provider_id: secrets.pop((service, provider_id), None),
    )
    return secrets


def test_provider_secrets_are_never_echoed_and_bindings_survive_soft_delete(
    client, ctx, memory_keyring
):
    created = client.post(
        "/api/providers",
        json={
            "name": "Custom gateway",
            "protocol": "custom_http",
            "base_url": "https://example.invalid/api",
            "model": "",
            "timeout_s": 20,
            "max_retries": 1,
            "capabilities": {"vision": True, "audio": False},
            "api_key": "super-secret-key",
            "extra_headers": {"X-Tenant": "tenant-secret"},
        },
    )
    assert created.status_code == 201, created.text
    provider = created.json()
    raw = created.text
    assert "super-secret-key" not in raw
    assert "tenant-secret" not in raw
    assert provider["has_api_key"] is True
    assert provider["has_extra_headers"] is True
    assert provider["extra_header_names"] == ["X-Tenant"]
    assert memory_keyring[(ctx.settings.secret_service_name, provider["id"])] == "super-secret-key"

    # The custom protocol can be bound to quality but not translation.
    denied = client.put(
        "/api/providers/bindings/translation", json={"provider_id": provider["id"]}
    )
    assert denied.status_code == 400, denied.text
    assert denied.json()["error"]["code"] == "PROVIDER_PROTOCOL_INVALID"

    bound = client.put("/api/providers/bindings/quality", json={"provider_id": provider["id"]})
    assert bound.status_code == 200, bound.text
    assert bound.json()["quality"]["valid"] is True
    assert bound.json()["translation"] is None

    # Deletion removes the credential but keeps the binding so the UI can
    # explain that the binding became invalid instead of silently unbinding.
    deleted = client.delete(f"/api/providers/{provider['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert (ctx.settings.secret_service_name, provider["id"]) not in memory_keyring

    bindings = client.get("/api/providers/bindings").json()
    assert bindings["quality"] is not None
    assert bindings["quality"]["provider_id"] == provider["id"]
    assert bindings["quality"]["valid"] is False
    assert bindings["quality"]["provider"]["deleted"] is True

    # An invalid quality binding does not block translation; bind and delete a
    # translation provider to verify the invalid-binding error path.
    translation_provider = client.post(
        "/api/providers",
        json={
            "name": "OpenAI chat",
            "protocol": "openai_chat",
            "base_url": "https://example.invalid/v1",
            "model": "gpt-test",
        },
    ).json()
    assert client.put(
        "/api/providers/bindings/translation",
        json={"provider_id": translation_provider["id"]},
    ).status_code == 200
    assert client.delete(f"/api/providers/{translation_provider['id']}").status_code == 200
    invalid_translation = client.get("/api/providers/bindings").json()["translation"]
    assert invalid_translation["valid"] is False

    # The provider cannot be used while the binding is invalid.
    project = _make_project(client, "Binding")
    upload = _upload(client, project["id"], Path(ctx.settings.data_dir).parent)
    task = client.post(
        f"/api/projects/{project['id']}/transcribe", json={"media_id": upload["id"]}
    ).json()["task"]
    assert execute_and_get(ctx, task["id"])["status"] == "succeeded"
    translate = client.post(f"/api/projects/{project['id']}/translate", json={})
    assert translate.status_code == 202, translate.text
    failed = execute_and_get(ctx, translate.json()["task"]["id"])
    assert failed["status"] == "failed"
    assert failed["error_code"] == "PROVIDER_BINDING_INVALID"
    # Re-binding to an active provider repairs the invalid state.
    other = client.post(
        "/api/providers",
        json={
            "name": "Replacement quality",
            "protocol": "custom_http",
            "base_url": "https://example.invalid/v1",
            "model": "",
        },
    ).json()
    rebound = client.put(
        "/api/providers/bindings/quality", json={"provider_id": other["id"]}
    )
    assert rebound.status_code == 200
    assert rebound.json()["quality"]["valid"] is True


def test_deleting_project_removes_quality_evidence_and_cascades_records(client, ctx, tmp_path):
    project = _make_project(client, "Delete me")
    pid = project["id"]
    media = _upload(client, pid, tmp_path)
    transcribe = client.post(
        f"/api/projects/{pid}/transcribe", json={"media_id": media["id"]}
    ).json()["task"]
    assert execute_and_get(ctx, transcribe["id"])["status"] == "succeeded"
    voice = _voice(client)
    dub = client.post(
        f"/api/projects/{pid}/dub",
        json={"voice_id": voice["id"], "use_translation": False, "auto_quality": False},
    )
    assert dub.status_code == 202, dub.text
    dub_done = execute_and_get(ctx, dub.json()["task"]["id"])
    assert dub_done["status"] == "succeeded", dub_done
    snapshots = client.get(f"/api/projects/{pid}/dubbing-snapshots").json()
    assert len(snapshots) == 1
    quality = client.post(
        f"/api/projects/{pid}/quality-reports",
        json={"snapshot_id": snapshots[0]["id"], "qa_focus": ""},
    )
    assert quality.status_code == 202, quality.text
    quality_done = execute_and_get(ctx, quality.json()["task"]["id"])
    assert quality_done["status"] == "succeeded", quality_done
    report_id = quality_done["result"]["id"]
    quality_dir = ctx.settings.quality_dir / report_id
    assert quality_dir.is_dir()
    assert (quality_dir / "evidence").is_dir()

    wrong = client.delete(f"/api/projects/{pid}", params={"confirm": "wrong"})
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

    deleted = client.delete(f"/api/projects/{pid}", params={"confirm": "Delete me"})
    assert deleted.status_code == 200, deleted.text
    assert not (ctx.settings.projects_dir / pid).exists()
    assert not quality_dir.exists()
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert client.get(f"/api/quality-reports/{report_id}").status_code == 404

    conn = ctx.connect()
    try:
        for table in ("media", "dubbing_snapshots", "artifacts", "tasks"):
            count = conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE project_id = ?", (pid,)
            ).fetchone()["c"]
            assert count == 0, table
        report_count = conn.execute(
            """
            SELECT COUNT(*) AS c FROM quality_reports q
            LEFT JOIN dubbing_snapshots s ON s.id = q.snapshot_id
            WHERE s.project_id = ?
            """,
            (pid,),
        ).fetchone()["c"]
        assert report_count == 0
    finally:
        conn.close()


def test_provider_presets_catalog(client):
    response = client.get("/api/providers/presets")
    assert response.status_code == 200, response.text
    presets = {item["id"]: item for item in response.json()}
    assert set(presets) == {
        "openai", "deepseek", "qwen", "kimi", "gemini",
        "zhipu", "siliconflow", "openrouter", "ollama",
    }
    for preset in presets.values():
        assert preset["allowed_roles"] == ["translation", "quality", "match"]
        assert preset["timeout_s"] == 30.0
        assert preset["max_retries"] == 2
        assert preset["docs_url"].startswith("https://")
        assert preset["verified_at"] == "2026-12-16"
        protocol_ids = [item["id"] for item in preset["protocols"]]
        models = {item["id"]: item for item in preset["models"]}
        assert protocol_ids, preset["id"]
        assert models, preset["id"]
        assert preset["default_protocol"] in protocol_ids
        assert preset["default_model"] in models
        assert preset["default_protocol"] in models[preset["default_model"]]["protocols"]
        for protocol in preset["protocols"]:
            assert protocol["id"] in ("openai_chat", "openai_responses")
            assert protocol["base_url"].startswith(("http://", "https://"))
        for model in preset["models"]:
            assert model["protocols"]
            assert set(model["protocols"]) <= set(protocol_ids)
            assert set(model["capabilities"]) == {"vision", "audio"}
            assert all(isinstance(value, bool) for value in model["capabilities"].values())
    assert '"api_key"' not in response.text
    assert '"extra_headers"' not in response.text
    assert {item["id"] for item in presets["openai"]["protocols"]} == {
        "openai_chat", "openai_responses",
    }
    zhipu_bases = {item["id"]: item["base_url"] for item in presets["zhipu"]["protocols"]}
    assert zhipu_bases == {
        "openai_chat": "https://open.bigmodel.cn/api/paas/v4",
        "openai_responses": "https://open.bigmodel.cn/api/v1",
    }
    assert presets["qwen"]["note_key"] == "providers.presetNote.qwen"
    assert presets["ollama"]["requires_api_key"] is False
    assert {item["id"] for item in presets["gemini"]["protocols"]} == {"openai_chat"}
    assert presets["gemini"]["models"][0]["capabilities"] == {"vision": True, "audio": True}
    assert {"openai/gpt-6.3-astra", "anthropic/claude-opus-5.5"} <= {
        item["id"] for item in presets["openrouter"]["models"]
    }
    omni = next(item for item in presets["qwen"]["models"] if item["id"] == "qwen3.8-omni-flash")
    assert omni["capabilities"] == {"vision": True, "audio": False}


def _create_provider(client, name, *, protocol="openai_chat",
                     base_url="https://example.invalid/v1", model="test-model"):
    response = client.post("/api/providers", json={
        "name": name,
        "protocol": protocol,
        "base_url": base_url,
        "model": model,
        "timeout_s": 30,
        "max_retries": 2,
        "api_key": "test-key",
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_provider_bulk_role_updates(client, memory_keyring):
    first = _create_provider(client, "First")
    second = _create_provider(client, "Second")

    response = client.put(
        f"/api/providers/{first['id']}/roles",
        json={"roles": ["translation", "quality", "match"]},
    )
    assert response.status_code == 200, response.text
    bindings = response.json()
    assert {role: bindings[role]["provider_id"] for role in ("translation", "quality", "match")} == {
        "translation": first["id"], "quality": first["id"], "match": first["id"],
    }

    bindings = client.put(
        f"/api/providers/{second['id']}/roles", json={"roles": ["translation"]},
    ).json()
    assert bindings["translation"]["provider_id"] == second["id"]
    assert bindings["quality"]["provider_id"] == first["id"]
    assert bindings["match"]["provider_id"] == first["id"]

    bindings = client.put(
        f"/api/providers/{first['id']}/roles", json={"roles": ["match"]},
    ).json()
    assert bindings["translation"]["provider_id"] == second["id"]
    assert bindings["quality"] is None
    assert bindings["match"]["provider_id"] == first["id"]

    bindings = client.put(
        f"/api/providers/{first['id']}/roles", json={"roles": []},
    ).json()
    assert bindings["match"] is None
    assert bindings["translation"]["provider_id"] == second["id"]


def test_provider_bulk_role_validation_is_atomic(client, memory_keyring):
    good = _create_provider(client, "Good")
    custom = _create_provider(
        client, "Custom", protocol="custom_http",
        base_url="https://example.invalid/api", model="custom-model",
    )
    assert client.put(
        f"/api/providers/{custom['id']}/roles", json={"roles": ["quality"]},
    ).status_code == 200
    before = client.get("/api/providers/bindings").json()

    cases = [
        (good["id"], {"roles": "quality"}, 422, "VALIDATION_ERROR"),
        (good["id"], {"roles": ["quality", "quality"]}, 422, "VALIDATION_ERROR"),
        (good["id"], {"roles": [1]}, 422, "VALIDATION_ERROR"),
        (good["id"], {"roles": ["not-a-role"]}, 400, "ROLE_INVALID"),
        (custom["id"], {"roles": ["translation", "match"]}, 400, "PROVIDER_PROTOCOL_INVALID"),
    ]
    for provider_id, body, status, code in cases:
        response = client.put(f"/api/providers/{provider_id}/roles", json=body)
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == code
    assert client.get("/api/providers/bindings").json() == before

    deleted = _create_provider(client, "Deleted")
    assert client.delete(f"/api/providers/{deleted['id']}").status_code == 200
    response = client.put(f"/api/providers/{deleted['id']}/roles", json={"roles": []})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROVIDER_DELETED"

    response = client.put("/api/providers/missing/roles", json={"roles": ["quality"]})
    assert response.status_code == 404
