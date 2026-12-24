# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Tag rule filtering and offline tag translation service.

Supports plain terms, namespace prefixes (tag:, title:, author:, platform:,
or custom <ns>:), wildcards (*, ?), case-insensitive regex (regex:<expr>),
strong/broad rule sets, aliases, and offline tag translation dictionaries.
Original cached records are never mutated; filtering is applied at query/view time.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

import paths

_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9_.\- ]+$")


def _config_path() -> Path:
    return paths.RUNTIME_DIR / "tag_filter_rules.json"


def _default_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "match_title": True,
        "strong_enabled": False,
        "rules": [],
        "strong_rules": [],
        "aliases": {},
        "tag_translations": {},
    }


def _dedupe_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def normalize_config(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    cfg = _default_config()
    if not isinstance(raw, dict):
        return cfg
    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    if "match_title" in raw:
        cfg["match_title"] = bool(raw["match_title"])
    if "strong_enabled" in raw:
        cfg["strong_enabled"] = bool(raw["strong_enabled"])
    cfg["rules"] = _dedupe_str_list(raw.get("rules"))
    cfg["strong_rules"] = _dedupe_str_list(raw.get("strong_rules"))

    aliases: dict[str, list[str]] = {}
    raw_aliases = raw.get("aliases")
    if isinstance(raw_aliases, dict):
        active_keys = set(cfg["rules"]) | set(cfg["strong_rules"])
        for key, vals in raw_aliases.items():
            k = str(key or "").strip()
            if not k or (active_keys and k not in active_keys):
                continue
            aliases[k] = _dedupe_str_list(vals)
    cfg["aliases"] = aliases

    translations: dict[str, str] = {}
    raw_trans = raw.get("tag_translations")
    if isinstance(raw_trans, dict):
        for k, v in raw_trans.items():
            src = str(k or "").strip()
            dst = str(v or "").strip()
            if src and dst:
                translations[src] = dst
    cfg["tag_translations"] = translations
    return cfg


def load_config() -> dict[str, Any]:
    target = _config_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return _default_config()
    return normalize_config(data)


def save_config(raw: dict[str, Any]) -> dict[str, Any]:
    cfg = normalize_config(raw)
    target = _config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, target)
    return cfg


@dataclass(frozen=True)
class CompiledRule:
    raw: str
    scope: str  # "plain" | "tag" | "title" | "author" | "platform" | "ns:<name>"
    pattern: re.Pattern[str]
    title_pattern: Optional[re.Pattern[str]]


def _wildcard_to_regex(expr: str, full_match: bool) -> str:
    parts: list[str] = []
    for ch in expr:
        if ch == "*":
            parts.append(".*")
        elif ch == "?":
            parts.append(".")
        else:
            parts.append(re.escape(ch))
    body = "".join(parts)
    return f"^{body}$" if full_match else body


def compile_rule(raw_rule: str, match_title: bool = True) -> tuple[Optional[CompiledRule], Optional[str]]:
    """Compile a single filter rule. Returns (CompiledRule, error_message)."""
    text = str(raw_rule or "").strip()
    if not text:
        return None, None

    scope = "plain"
    expr = text

    if ":" in text:
        prefix, rest = text.split(":", 1)
        prefix_lower = prefix.strip().lower()
        if prefix_lower in ("tag", "title", "author", "platform"):
            scope = prefix_lower
            expr = rest.strip()
        elif prefix_lower != "regex" and prefix_lower:
            scope = f"ns:{prefix_lower}"
            expr = rest.strip()

    if not expr:
        return None, f"Empty expression in rule: {text}"

    is_regex = False
    if expr.lower().startswith("regex:"):
        is_regex = True
        expr = expr[6:].strip()
        if not expr:
            return None, f"Empty regex in rule: {text}"

    try:
        if is_regex:
            pat = re.compile(expr, re.IGNORECASE)
            title_pat = pat if (scope == "title" or (scope == "plain" and match_title)) else None
        else:
            has_wildcard = "*" in expr or "?" in expr
            if has_wildcard:
                pat = re.compile(_wildcard_to_regex(expr, full_match=True), re.IGNORECASE)
                title_pat = (
                    re.compile(_wildcard_to_regex(expr, full_match=False), re.IGNORECASE)
                    if (scope == "title" or (scope == "plain" and match_title))
                    else None
                )
            else:
                pat = re.compile(f"^{re.escape(expr)}$", re.IGNORECASE)
                if scope == "title" or (scope == "plain" and match_title):
                    if _ASCII_WORD_RE.match(expr):
                        title_pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(expr)}(?![A-Za-z0-9_])", re.IGNORECASE)
                    else:
                        title_pat = re.compile(re.escape(expr), re.IGNORECASE)
                else:
                    title_pat = None
    except re.error as exc:
        return None, f"Invalid regex in rule '{text}': {exc}"

    return CompiledRule(raw=text, scope=scope, pattern=pat, title_pattern=title_pat), None


def _expand_rules_with_aliases(rules: Iterable[str], aliases: dict[str, list[str]]) -> list[str]:
    expanded: list[str] = []
    seen: set[str] = set()
    for rule in rules:
        r = str(rule or "").strip()
        if not r:
            continue
        if r not in seen:
            seen.add(r)
            expanded.append(r)
        prefix = ""
        if ":" in r:
            head = r.split(":", 1)[0].strip().lower()
            if head in ("tag", "title", "author", "platform"):
                prefix = f"{head}:"
        for alias in aliases.get(r, []):
            a = str(alias or "").strip()
            if not a:
                continue
            effective = a if ":" in a else f"{prefix}{a}"
            if effective not in seen:
                seen.add(effective)
                expanded.append(effective)
    return expanded


def compile_config(config: Optional[dict[str, Any]] = None) -> tuple[list[CompiledRule], list[str]]:
    cfg = normalize_config(config) if config is not None else load_config()
    if not cfg.get("enabled", True):
        return [], []

    raw_rules = list(cfg.get("rules") or [])
    if cfg.get("strong_enabled"):
        raw_rules.extend(cfg.get("strong_rules") or [])

    expanded = _expand_rules_with_aliases(raw_rules, cfg.get("aliases") or {})
    compiled: list[CompiledRule] = []
    errors: list[str] = []
    match_title = bool(cfg.get("match_title", True))
    for rule in expanded:
        cr, err = compile_rule(rule, match_title=match_title)
        if err:
            errors.append(err)
        elif cr is not None:
            compiled.append(cr)
    return compiled, errors


def _extract_tags(item: dict[str, Any]) -> list[str]:
    raw_tags = item.get("tags") or item.get("tag_list") or item.get("topics") or []
    if isinstance(raw_tags, str):
        return [t.strip() for t in re.split(r"[,，|]+", raw_tags) if t.strip()]
    if not isinstance(raw_tags, list):
        return []
    out: list[str] = []
    for entry in raw_tags:
        if isinstance(entry, dict):
            val = str(entry.get("name") or entry.get("tag") or entry.get("title") or "").strip()
        else:
            val = str(entry or "").strip()
        if val:
            out.append(val)
    return out


def match_item(item: dict[str, Any], compiled_rules: list[CompiledRule]) -> Optional[str]:
    """Return the first matching rule string, or None if the item passes."""
    if not compiled_rules or not isinstance(item, dict):
        return None

    tags = _extract_tags(item)
    title = str(item.get("title") or item.get("desc") or "").strip()
    author = str(item.get("author") or item.get("nickname") or "").strip()
    platform = str(item.get("platform") or "").strip()

    for rule in compiled_rules:
        if rule.scope == "plain":
            if any(rule.pattern.search(t) for t in tags):
                return rule.raw
            if rule.title_pattern and title and rule.title_pattern.search(title):
                return rule.raw
        elif rule.scope == "tag":
            if any(rule.pattern.search(t) for t in tags):
                return rule.raw
        elif rule.scope == "title":
            if rule.title_pattern and title and rule.title_pattern.search(title):
                return rule.raw
        elif rule.scope == "author":
            if author and rule.pattern.search(author):
                return rule.raw
        elif rule.scope == "platform":
            if platform and rule.pattern.search(platform):
                return rule.raw
        elif rule.scope.startswith("ns:"):
            ns = rule.scope[3:]
            ns_prefix = f"{ns}:"
            for t in tags:
                t_lower = t.lower()
                if t_lower.startswith(ns_prefix):
                    val = t[len(ns_prefix) :].strip()
                    if rule.pattern.search(val):
                        return rule.raw
    return None


def filter_items(
    items: list[dict[str, Any]],
    config: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    compiled, errors = compile_config(config)
    if not compiled:
        return {
            "items": list(items),
            "filtered_count": 0,
            "matched": [],
            "invalid_rules": errors,
        }

    kept: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []
    for item in items:
        hit = match_item(item, compiled)
        if hit is not None:
            matched.append(
                {
                    "id": item.get("note_id") or item.get("id") or "",
                    "title": item.get("title") or "",
                    "rule": hit,
                }
            )
        else:
            kept.append(item)

    return {
        "items": kept,
        "filtered_count": len(matched),
        "matched": matched,
        "invalid_rules": errors,
    }


def translate_tags(
    tags: Iterable[str],
    overrides: Optional[dict[str, str]] = None,
) -> list[dict[str, str]]:
    cfg = load_config()
    mapping = dict(cfg.get("tag_translations") or {})
    if overrides:
        for k, v in overrides.items():
            ks = str(k or "").strip()
            vs = str(v or "").strip()
            if ks and vs:
                mapping[ks] = vs
    lower_map = {k.lower(): v for k, v in mapping.items()}

    results: list[dict[str, str]] = []
    for raw_tag in tags:
        tag = str(raw_tag or "").strip()
        if not tag:
            continue
        translated = mapping.get(tag) or lower_map.get(tag.lower()) or ""
        if not translated and ":" in tag:
            _, tail = tag.split(":", 1)
            tail = tail.strip()
            translated = mapping.get(tail) or lower_map.get(tail.lower()) or ""
        results.append({"tag": tag, "translated": translated or tag, "matched": bool(translated)})
    return results
