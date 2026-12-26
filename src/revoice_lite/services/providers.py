"""AI provider configuration, encrypted credential storage and role bindings."""
from __future__ import annotations

import copy
from typing import Any, Mapping

from ..ai import (
    CUSTOM_HTTP,
    OPENAI_CHAT,
    OPENAI_RESPONSES,
    PROVIDER_PROTOCOLS,
    ProviderSpec,
    provider_connectivity_check,
    validate_base_url,
    validate_extra_headers,
)
from ..db import transaction
from ..errors import AppError
from ..provider_presets import PRESETS
from ..utils import json_dumps, json_loads, new_id, utcnow

ROLES = ("translation", "quality", "match")
CAPABILITY_KEYS = ("vision", "audio")
MAX_NAME_LENGTH = 100


def _keyring():
    try:
        import keyring
    except Exception as exc:  # pragma: no cover - dependency is declared
        raise AppError("SECRET_STORE_UNAVAILABLE", "Operating-system credential storage is unavailable") from exc
    return keyring


def _secret_username(provider_id: str) -> str:
    return f"provider:{provider_id}"


def _store_secret(service: str, provider_id: str, api_key: str) -> None:
    try:
        _keyring().set_password(service, _secret_username(provider_id), api_key)
    except Exception as exc:
        raise AppError("SECRET_STORE_UNAVAILABLE", "Could not store the API key in secure storage") from exc


def _load_secret(service: str, provider_id: str) -> str | None:
    try:
        return _keyring().get_password(service, _secret_username(provider_id))
    except Exception as exc:
        raise AppError("SECRET_STORE_UNAVAILABLE", "Could not read the API key from secure storage") from exc


def _delete_secret(service: str, provider_id: str) -> None:
    try:
        _keyring().delete_password(service, _secret_username(provider_id))
    except Exception:
        # Deleting a missing credential is not an error; other backend
        # failures are surfaced when a credential is next required.
        pass


def _capabilities(raw: Any, existing: Mapping[str, Any] | None = None) -> dict[str, bool]:
    base = {key: bool((existing or {}).get(key, False)) for key in CAPABILITY_KEYS}
    if raw is None:
        return base
    if not isinstance(raw, Mapping):
        raise AppError("PROVIDER_INVALID", "Capabilities must be an object")
    for key, value in raw.items():
        if key not in CAPABILITY_KEYS:
            raise AppError("PROVIDER_INVALID", f"Unknown capability: {key}")
        if not isinstance(value, bool):
            raise AppError("PROVIDER_INVALID", f"Capability {key} must be a boolean")
        base[key] = value
    return base


def provider_payload(row: Any) -> dict[str, Any]:
    payload = {
        "id": row["id"],
        "name": row["name"],
        "protocol": row["protocol"],
        "base_url": row["base_url"],
        "model": row["model"],
        "timeout_s": row["timeout_s"],
        "max_retries": row["max_retries"],
        "capabilities": _capabilities(json_loads(row["capabilities_json"], {})),
        "has_api_key": bool(row["api_key_secret_name"]),
        "has_extra_headers": bool(json_loads(row["extra_headers_json"], {})),
        "extra_header_names": sorted(json_loads(row["extra_headers_json"], {}).keys()),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted": row["deleted_at"] is not None,
        "deleted_at": row["deleted_at"],
    }
    return payload


def get_provider_row(conn, provider_id: str, *, include_deleted: bool = True):
    row = conn.execute("SELECT * FROM provider_configs WHERE id = ?", (provider_id,)).fetchone()
    if row is None:
        raise AppError("PROVIDER_NOT_FOUND", "AI provider was not found")
    if not include_deleted and row["deleted_at"] is not None:
        raise AppError("PROVIDER_DELETED", "AI provider has been deleted")
    return row


def get_provider(conn, provider_id: str, *, include_deleted: bool = True) -> dict[str, Any]:
    return provider_payload(get_provider_row(conn, provider_id, include_deleted=include_deleted))


def list_providers(conn, *, include_deleted: bool = False) -> list[dict[str, Any]]:
    if include_deleted:
        rows = conn.execute(
            "SELECT * FROM provider_configs ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM provider_configs WHERE deleted_at IS NULL ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
    return [provider_payload(row) for row in rows]


def _validate_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise AppError("PROVIDER_INVALID", "Provider name is required")
    value = name.strip()
    if len(value) > MAX_NAME_LENGTH:
        raise AppError("PROVIDER_INVALID", "Provider name is too long")
    return value


def _validate_protocol(protocol: Any) -> str:
    if protocol not in PROVIDER_PROTOCOLS:
        raise AppError("PROVIDER_PROTOCOL_INVALID", "Unsupported provider protocol")
    return protocol


def _validate_model(model: Any, protocol: str) -> str:
    if not isinstance(model, str):
        raise AppError("PROVIDER_INVALID", "Model must be a string")
    value = model.strip()
    if protocol in (OPENAI_RESPONSES, OPENAI_CHAT) and not value:
        raise AppError("PROVIDER_INVALID", "Model is required for OpenAI-compatible providers")
    if len(value) > 200:
        raise AppError("PROVIDER_INVALID", "Model name is too long")
    return value


def _number(value: Any, name: str, default: float, *, minimum: float, maximum: float) -> float:
    if value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise AppError("PROVIDER_INVALID", f"{name} must be a number") from exc
    if not (minimum < result <= maximum):
        raise AppError("PROVIDER_INVALID", f"{name} is out of range")
    return result


def _retries(value: Any, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 5):
        raise AppError("PROVIDER_INVALID", "max_retries must be an integer between 0 and 5")
    return value


def _api_key(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AppError("PROVIDER_INVALID", "API key must be a string")
    key = value.strip()
    if len(key) > 4096:
        raise AppError("PROVIDER_INVALID", "API key is too long")
    return key


def create_provider(ctx, conn, data: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise AppError("PROVIDER_INVALID", "Provider payload must be an object")
    name = _validate_name(data.get("name"))
    protocol = _validate_protocol(data.get("protocol"))
    base_url = validate_base_url(data.get("base_url") or "")
    model = _validate_model(data.get("model", ""), protocol)
    timeout_s = _number(data.get("timeout_s"), "timeout_s", 30.0, minimum=0.0, maximum=600.0)
    max_retries = _retries(data.get("max_retries"), 2)
    headers = validate_extra_headers(data.get("extra_headers"))
    capabilities = _capabilities(data.get("capabilities"))
    api_key = _api_key(data.get("api_key")) or None
    provider_id = new_id()
    now = utcnow()
    secret_name = _secret_username(provider_id) if api_key else None
    if api_key:
        _store_secret(ctx.settings.secret_service_name, provider_id, api_key)
    try:
        with transaction(conn):
            conn.execute(
                """
                INSERT INTO provider_configs
                    (id, name, protocol, base_url, model, api_key_secret_name,
                     extra_headers_json, timeout_s, max_retries, capabilities_json,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider_id,
                    name,
                    protocol,
                    base_url,
                    model,
                    secret_name,
                    json_dumps(headers),
                    timeout_s,
                    max_retries,
                    json_dumps(capabilities),
                    now,
                    now,
                ),
            )
    except BaseException:
        if api_key:
            _delete_secret(ctx.settings.secret_service_name, provider_id)
        raise
    return get_provider(conn, provider_id)


def update_provider(ctx, conn, provider_id: str, data: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise AppError("PROVIDER_INVALID", "Provider payload must be an object")
    row = get_provider_row(conn, provider_id, include_deleted=False)
    name = _validate_name(data["name"]) if "name" in data else row["name"]
    protocol = _validate_protocol(data["protocol"]) if "protocol" in data else row["protocol"]
    base_url = validate_base_url(data["base_url"]) if "base_url" in data else row["base_url"]
    model = _validate_model(data.get("model", row["model"]), protocol)
    timeout_s = _number(data.get("timeout_s"), "timeout_s", row["timeout_s"], minimum=0.0, maximum=600.0)
    max_retries = _retries(data.get("max_retries"), int(row["max_retries"]))
    if "extra_headers" in data:
        headers = validate_extra_headers(data.get("extra_headers"))
    else:
        headers = json_loads(row["extra_headers_json"], {})
    capabilities = _capabilities(
        data.get("capabilities") if "capabilities" in data else None,
        json_loads(row["capabilities_json"], {}),
    )
    secret_name = row["api_key_secret_name"]
    new_key = _api_key(data.get("api_key")) if "api_key" in data else None
    clear_key = bool(data.get("clear_api_key", False))
    if clear_key:
        new_key = ""
    if new_key:
        _store_secret(ctx.settings.secret_service_name, provider_id, new_key)
        secret_name = _secret_username(provider_id)
    elif clear_key and secret_name:
        _delete_secret(ctx.settings.secret_service_name, provider_id)
        secret_name = None
    now = utcnow()
    with transaction(conn):
        conn.execute(
            """
            UPDATE provider_configs
               SET name = ?, protocol = ?, base_url = ?, model = ?,
                   api_key_secret_name = ?, extra_headers_json = ?,
                   timeout_s = ?, max_retries = ?, capabilities_json = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                name,
                protocol,
                base_url,
                model,
                secret_name,
                json_dumps(headers),
                timeout_s,
                max_retries,
                json_dumps(capabilities),
                now,
                provider_id,
            ),
        )
    return get_provider(conn, provider_id)


def soft_delete_provider(ctx, conn, provider_id: str) -> dict[str, Any]:
    get_provider_row(conn, provider_id, include_deleted=False)
    now = utcnow()
    with transaction(conn):
        # Keep role bindings in place.  A deleted provider leaves an explicit,
        # invalid binding that the UI can surface and the user can replace,
        # rather than silently falling back to "no provider bound".
        conn.execute(
            "UPDATE provider_configs SET deleted_at = ?, updated_at = ? WHERE id = ?",
            (now, now, provider_id),
        )
    if conn.execute(
        "SELECT api_key_secret_name FROM provider_configs WHERE id = ?", (provider_id,)
    ).fetchone()["api_key_secret_name"]:
        _delete_secret(ctx.settings.secret_service_name, provider_id)
    return get_provider(conn, provider_id)


def provider_spec(ctx, row: Any) -> ProviderSpec:
    api_key = None
    if row["api_key_secret_name"]:
        api_key = _load_secret(ctx.settings.secret_service_name, row["id"])
    return ProviderSpec(
        protocol=row["protocol"],
        base_url=row["base_url"],
        model=row["model"],
        api_key=api_key,
        extra_headers=json_loads(row["extra_headers_json"], {}),
        timeout_s=float(row["timeout_s"]),
        max_retries=int(row["max_retries"]),
        capabilities=_capabilities(json_loads(row["capabilities_json"], {})),
    )


def test_provider(ctx, conn, provider_id: str) -> dict[str, Any]:
    row = get_provider_row(conn, provider_id, include_deleted=False)
    provider_connectivity_check(provider_spec(ctx, row))
    return {"ok": True, "provider": provider_payload(row)}


def get_bindings(conn) -> dict[str, Any]:
    result: dict[str, Any] = {role: None for role in ROLES}
    rows = conn.execute(
        """
        SELECT b.role, b.updated_at AS binding_updated_at, p.*
          FROM role_bindings b
          JOIN provider_configs p ON p.id = b.provider_id
        """
    ).fetchall()
    for row in rows:
        result[row["role"]] = {
            "role": row["role"],
            "provider_id": row["id"],
            "valid": row["deleted_at"] is None,
            "provider": provider_payload(row),
            "updated_at": row["binding_updated_at"],
        }
    return result


def bind_role(conn, role: str, provider_id: Any) -> dict[str, Any]:
    if role not in ROLES:
        raise AppError("ROLE_INVALID", "Role must be translation, quality or match")
    if not isinstance(provider_id, str) or not provider_id:
        raise AppError("VALIDATION_ERROR", "provider_id is required")
    provider = get_provider_row(conn, provider_id, include_deleted=False)
    if role == "translation" and provider["protocol"] not in ("openai_responses", "openai_chat"):
        raise AppError(
            "PROVIDER_PROTOCOL_INVALID",
            "The translation role only supports OpenAI-compatible protocols (openai_responses or openai_chat)",
            details={"protocol": provider["protocol"], "role": role},
        )
    now = utcnow()
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO role_bindings(role, provider_id, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(role) DO UPDATE SET provider_id = excluded.provider_id, updated_at = excluded.updated_at
            """,
            (role, provider_id, now),
        )
    return get_bindings(conn)


def unbind_role(conn, role: str) -> dict[str, Any]:
    if role not in ROLES:
        raise AppError("ROLE_INVALID", "Role must be translation, quality or match")
    with transaction(conn):
        conn.execute("DELETE FROM role_bindings WHERE role = ?", (role,))
    return get_bindings(conn)


def bound_provider(ctx, conn, role: str) -> tuple[dict[str, Any], ProviderSpec] | None:
    row = conn.execute(
        """
        SELECT p.* FROM role_bindings b
          JOIN provider_configs p ON p.id = b.provider_id
         WHERE b.role = ?
        """,
        (role,),
    ).fetchone()
    if row is None:
        return None
    if row["deleted_at"] is not None:
        raise AppError(
            "PROVIDER_BINDING_INVALID",
            f"The provider bound to the {role} role was deleted; bind another provider",
            details={"role": role, "provider_id": row["id"]},
        )
    return provider_payload(row), provider_spec(ctx, row)


def require_bound_provider(ctx, conn, role: str) -> tuple[dict[str, Any], ProviderSpec]:
    bound = bound_provider(ctx, conn, role)
    if bound is None:
        code = {
            "translation": "NO_TRANSLATION_PROVIDER",
            "quality": "NO_QUALITY_PROVIDER",
            "match": "NO_MATCH_PROVIDER",
        }.get(role, "NO_MATCH_PROVIDER")
        raise AppError(code, f"No AI provider is bound for the {role} role")
    return bound


def _allowed_roles_for_protocols(protocols) -> list[str]:
    protocol_ids = {item["id"] for item in protocols}
    return [
        role
        for role in ROLES
        if role != "translation" or protocol_ids & {OPENAI_CHAT, OPENAI_RESPONSES}
    ]


def set_provider_roles(conn, provider_id: str, roles: Any) -> dict[str, Any]:
    provider = get_provider_row(conn, provider_id, include_deleted=False)
    if not isinstance(roles, list):
        raise AppError("VALIDATION_ERROR", "roles must be an array")
    seen: set[str] = set()
    for role in roles:
        if not isinstance(role, str):
            raise AppError("VALIDATION_ERROR", "roles must contain only role names")
        if role not in ROLES:
            raise AppError(
                "ROLE_INVALID",
                "Role must be translation, quality or match",
                details={"role": role},
            )
        if role in seen:
            raise AppError("VALIDATION_ERROR", "roles must not contain duplicates")
        seen.add(role)
    if "translation" in seen and provider["protocol"] not in (OPENAI_RESPONSES, OPENAI_CHAT):
        raise AppError(
            "PROVIDER_PROTOCOL_INVALID",
            "The translation role only supports OpenAI-compatible protocols "
            "(openai_responses or openai_chat)",
            details={"protocol": provider["protocol"], "role": "translation"},
        )
    now = utcnow()
    with transaction(conn):
        owned = {
            row["role"]
            for row in conn.execute(
                "SELECT role FROM role_bindings WHERE provider_id = ?", (provider_id,)
            )
        }
        for role in roles:
            conn.execute(
                "INSERT INTO role_bindings(role, provider_id, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(role) DO UPDATE SET "
                "provider_id = excluded.provider_id, updated_at = excluded.updated_at",
                (role, provider_id, now),
            )
        for role in owned - seen:
            conn.execute(
                "DELETE FROM role_bindings WHERE role = ? AND provider_id = ?",
                (role, provider_id),
            )
    return get_bindings(conn)


def list_presets() -> list[dict[str, Any]]:
    """Return safe preset metadata for the UI, with allowed roles filled in."""
    result: list[dict[str, Any]] = []
    for item in PRESETS:
        preset = copy.deepcopy(item)
        preset["allowed_roles"] = _allowed_roles_for_protocols(preset["protocols"])
        result.append(preset)
    return result
