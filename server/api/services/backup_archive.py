# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Encrypted backup export and incremental merge restore (.mwbak).

Uses AES-256-GCM with PBKDF2-HMAC-SHA256 when a password is provided.
If credentials (cookies/sessions) are included, encryption with a non-empty
password is strictly enforced.
"""

from __future__ import annotations

import json
import os
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

import paths
from . import content_favorites, creator_favorites, gallery_archive, source_runtime, tag_filter

BACKUP_MAGIC = b"MWBAK1\x00"
BACKUP_VERSION = 1
_PBKDF2_ITERATIONS = 200_000
_SALT_LEN = 16
_NONCE_LEN = 12


def _reading_progress_path() -> Path:
    return paths.RUNTIME_DIR / "reading_progress.json"


def _platform_accounts_path() -> Path:
    return paths.RUNTIME_DIR / "platform_accounts.json"


def _read_json_safe(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _derive_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    return kdf.derive(password.encode("utf-8"))


def _collect_source_plugin_configs(include_credentials: bool) -> dict[str, dict[str, Any]]:
    raw = source_runtime._load_all_plugin_configs()
    out: dict[str, dict[str, Any]] = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        if key == "__global__":
            out[key] = {
                "default_proxy_url": str(val.get("default_proxy_url") or ""),
                "health_interval_sec": int(
                    val.get("health_interval_sec", source_runtime.DEFAULT_HEALTH_INTERVAL_SEC)
                ),
            }
            continue
        entry: dict[str, Any] = {
            "proxy_url": str(val.get("proxy_url") or ""),
            "enabled": bool(val.get("enabled", True)),
        }
        if include_credentials and val.get("cookie"):
            entry["cookie"] = str(val.get("cookie") or "")
        out[key] = entry
    return out


def _collect_source_plugins() -> dict[str, str]:
    root = source_runtime._plugins_dir()
    if not root.is_dir():
        return {}
    plugins: dict[str, str] = {}
    for file_path in sorted(root.glob("*.js")):
        pid = file_path.stem
        if not source_runtime._PLUGIN_ID_RE.match(pid):
            continue
        try:
            plugins[pid] = file_path.read_text(encoding="utf-8")
        except OSError:
            continue
    return plugins


def build_backup_payload(include_credentials: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "format": "media-workbench-backup",
        "version": BACKUP_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "include_credentials": bool(include_credentials),
        "content_favorites": content_favorites.load_contents(),
        "creator_favorites": creator_favorites._read_all(),
        "tag_filter": tag_filter.load_config(),
        "reading_progress": _read_json_safe(_reading_progress_path(), {}),
        "private_favorites": gallery_archive.load_private_favorites(),
        "source_plugin_configs": _collect_source_plugin_configs(include_credentials=include_credentials),
        "source_plugins": _collect_source_plugins(),
    }
    if include_credentials:
        accounts = _read_json_safe(_platform_accounts_path(), {})
        payload["credentials"] = accounts if isinstance(accounts, dict) else {}
    return payload


def export_backup_bytes(
    password: Optional[str] = None,
    include_credentials: bool = False,
) -> tuple[bytes, bool]:
    """Serialize and optionally encrypt a backup archive.

    Returns (archive_bytes, is_encrypted).
    """
    pwd = str(password or "").strip()
    if include_credentials and not pwd:
        raise ValueError("包含登录凭据的备份必须设置加密密码")

    payload = build_backup_payload(include_credentials=include_credentials)
    raw_json = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if not pwd:
        return raw_json, False

    compressed = zlib.compress(raw_json, level=6)
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    key = _derive_key(pwd, salt)
    ciphertext = AESGCM(key).encrypt(nonce, compressed, BACKUP_MAGIC)
    return BACKUP_MAGIC + salt + nonce + ciphertext, True


def parse_backup_bytes(raw: bytes, password: Optional[str] = None) -> dict[str, Any]:
    if not raw:
        raise ValueError("备份文件为空")

    if raw.startswith(BACKUP_MAGIC):
        pwd = str(password or "").strip()
        if not pwd:
            raise ValueError("该备份已加密，请提供解密密码")
        header_len = len(BACKUP_MAGIC) + _SALT_LEN + _NONCE_LEN
        if len(raw) <= header_len:
            raise ValueError("加密备份格式损坏")
        offset = len(BACKUP_MAGIC)
        salt = raw[offset : offset + _SALT_LEN]
        nonce = raw[offset + _SALT_LEN : header_len]
        ciphertext = raw[header_len:]
        key = _derive_key(pwd, salt)
        try:
            compressed = AESGCM(key).decrypt(nonce, ciphertext, BACKUP_MAGIC)
        except InvalidTag as exc:
            raise ValueError("解密失败：密码错误或备份已损坏") from exc
        raw_json = zlib.decompress(compressed)
        data = json.loads(raw_json.decode("utf-8"))
    else:
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("无法识别的备份文件格式") from exc

    if not isinstance(data, dict) or data.get("format") != "media-workbench-backup":
        raise ValueError("备份文件签名校验失败")
    return data


def _merge_content_favorites(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, list):
        return {"added": 0, "updated": 0}
    existing = content_favorites._read_all()
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in existing:
        if isinstance(item, dict):
            k = content_favorites._key(item)
            if k[0] and k[1]:
                by_key[k] = item

    added = 0
    updated = 0
    for item in incoming:
        if not isinstance(item, dict):
            continue
        k = content_favorites._key(item)
        if not k[0] or not k[1]:
            continue
        cur = by_key.get(k)
        if cur is None:
            by_key[k] = item
            added += 1
        elif str(item.get("saved_at") or "") > str(cur.get("saved_at") or ""):
            by_key[k] = item
            updated += 1

    merged = list(by_key.values())
    merged.sort(key=lambda it: str(it.get("saved_at") or ""), reverse=True)
    content_favorites._write_all(merged[: content_favorites.MAX_CONTENTS])
    return {"added": added, "updated": updated}


def _merge_creator_favorites(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, list):
        return {"added": 0, "skipped": 0}
    existing = creator_favorites._read_all()
    seen: set[tuple[str, str]] = {
        creator_favorites._key(item)
        for item in existing
        if isinstance(item, dict)
    }
    added = 0
    skipped = 0
    for item in incoming:
        if not isinstance(item, dict):
            continue
        k = creator_favorites._key(item)
        if not k[0] or not k[1]:
            continue
        if k in seen:
            skipped += 1
            continue
        seen.add(k)
        existing.append(item)
        added += 1
    creator_favorites._write_all(existing[: creator_favorites.MAX_FAVORITES])
    return {"added": added, "skipped": skipped}


def _merge_tag_filter(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, dict):
        return {"rules_added": 0}
    cur = tag_filter.load_config()
    inc = tag_filter.normalize_config(incoming)

    before_count = len(cur["rules"]) + len(cur["strong_rules"])
    merged_rules = tag_filter._dedupe_str_list(cur["rules"] + inc["rules"])
    merged_strong = tag_filter._dedupe_str_list(cur["strong_rules"] + inc["strong_rules"])

    merged_aliases: dict[str, list[str]] = dict(cur["aliases"])
    for k, vals in inc["aliases"].items():
        merged_aliases[k] = tag_filter._dedupe_str_list(merged_aliases.get(k, []) + vals)

    merged_trans = dict(cur["tag_translations"])
    merged_trans.update(inc["tag_translations"])

    tag_filter.save_config(
        {
            "enabled": cur["enabled"],
            "match_title": cur["match_title"],
            "strong_enabled": cur["strong_enabled"],
            "rules": merged_rules,
            "strong_rules": merged_strong,
            "aliases": merged_aliases,
            "tag_translations": merged_trans,
        }
    )
    after_count = len(merged_rules) + len(merged_strong)
    return {"rules_added": max(0, after_count - before_count)}


def _merge_reading_progress(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, dict):
        return {"merged": 0}
    path = _reading_progress_path()
    cur = _read_json_safe(path, {})
    if not isinstance(cur, dict):
        cur = {}
    merged_count = 0
    for key, val in incoming.items():
        if not isinstance(val, dict):
            continue
        existing = cur.get(key)
        if not isinstance(existing, dict) or str(val.get("updated_at") or "") > str(existing.get("updated_at") or ""):
            cur[key] = val
            merged_count += 1
    _write_json_atomic(path, cur)
    return {"merged": merged_count}


def _merge_private_favorites(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, list):
        return {"added": 0, "skipped": 0}
    existing = gallery_archive.load_private_favorites()
    seen = {(str(x.get("source_id") or ""), str(x.get("item_id") or "")) for x in existing}
    added = 0
    skipped = 0
    for item in incoming:
        if not isinstance(item, dict):
            continue
        k = (str(item.get("source_id") or ""), str(item.get("item_id") or ""))
        if not k[0] or not k[1]:
            continue
        if k in seen:
            skipped += 1
            continue
        seen.add(k)
        existing.append(item)
        added += 1
    gallery_archive._write_list_json(gallery_archive._private_favorites_path(), existing)
    return {"added": added, "skipped": skipped}


def _merge_source_plugin_configs(incoming: Any, *, restore_credentials: bool = False) -> dict[str, int]:
    if not isinstance(incoming, dict):
        return {"merged": 0}
    merged = 0
    global_cfg = incoming.get("__global__")
    if isinstance(global_cfg, dict):
        cur_global = source_runtime.get_global_config()
        next_proxy = str(global_cfg.get("default_proxy_url") or "").strip()
        next_interval = global_cfg.get("health_interval_sec")
        source_runtime.save_global_config(
            default_proxy_url=next_proxy if next_proxy and not cur_global.get("default_proxy_url") else None,
            health_interval_sec=int(next_interval) if next_interval is not None else None,
        )
        merged += 1
    for pid, val in incoming.items():
        if pid == "__global__" or not isinstance(val, dict):
            continue
        if not source_runtime._PLUGIN_ID_RE.match(str(pid)):
            continue
        cookie_val = str(val.get("cookie") or "").strip() if restore_credentials else None
        proxy_val = str(val.get("proxy_url") or "").strip() if "proxy_url" in val else None
        enabled_val = bool(val["enabled"]) if "enabled" in val else None
        source_runtime.save_plugin_config(
            str(pid),
            cookie=cookie_val if cookie_val else None,
            proxy_url=proxy_val if proxy_val else None,
            enabled=enabled_val,
        )
        merged += 1
    return {"merged": merged}


def _merge_source_plugins(incoming: Any) -> dict[str, int]:
    if not isinstance(incoming, dict):
        return {"added": 0, "skipped": 0}
    root = source_runtime._plugins_dir()
    root.mkdir(parents=True, exist_ok=True)
    added = 0
    skipped = 0
    for pid, code in incoming.items():
        pid_str = str(pid or "").strip()
        if not source_runtime._PLUGIN_ID_RE.match(pid_str) or not isinstance(code, str) or not code.strip():
            continue
        dest = root / f"{pid_str}.js"
        if dest.is_file():
            skipped += 1
            continue
        tmp = dest.with_name(f"{dest.name}.tmp")
        tmp.write_text(code, encoding="utf-8")
        os.replace(tmp, dest)
        added += 1
    if added > 0:
        source_runtime._MANIFEST_CACHE.clear()
    return {"added": added, "skipped": skipped}


def restore_backup_bytes(
    raw: bytes,
    password: Optional[str] = None,
    restore_credentials: bool = False,
) -> dict[str, Any]:
    data = parse_backup_bytes(raw, password=password)
    report: dict[str, Any] = {
        "version": data.get("version"),
        "exported_at": data.get("exported_at"),
        "content_favorites": _merge_content_favorites(data.get("content_favorites")),
        "creator_favorites": _merge_creator_favorites(data.get("creator_favorites")),
        "tag_filter": _merge_tag_filter(data.get("tag_filter")),
        "reading_progress": _merge_reading_progress(data.get("reading_progress")),
        "private_favorites": _merge_private_favorites(data.get("private_favorites")),
        "source_plugin_configs": _merge_source_plugin_configs(
            data.get("source_plugin_configs"),
            restore_credentials=restore_credentials,
        ),
        "source_plugins": _merge_source_plugins(data.get("source_plugins")),
        "credentials_restored": False,
    }
    if restore_credentials and isinstance(data.get("credentials"), dict):
        cred_path = _platform_accounts_path()
        cur_creds = _read_json_safe(cred_path, {})
        if not isinstance(cur_creds, dict):
            cur_creds = {}
        cur_creds.update(data["credentials"])
        _write_json_atomic(cred_path, cur_creds)
        report["credentials_restored"] = True
    return report
