#!/usr/bin/env python3
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

DEFAULT_DATA_DIR = Path("data")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_forumid(forumid: str) -> str:
    value = str(forumid or "").strip()
    if not value:
        raise ValueError("forumid is required")
    return value


def slugify_user(user: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "_", (user or "").strip()).strip("_").lower()
    return text or "unknown_user"


def user_key(user: str, user_id: str) -> str:
    if user:
        return str(user)
    if user_id:
        return f"userid:{user_id}"
    return "unknown"


def data_dir_from_arg(value: str | None) -> Path:
    return Path(value) if value else DEFAULT_DATA_DIR


def forum_dir(data_dir: Path, forumid: str) -> Path:
    return data_dir / "forums" / normalize_forumid(forumid)


def thread_paths(data_dir: Path, forumid: str) -> Dict[str, Path]:
    base = forum_dir(data_dir, forumid) / "threads"
    return {
        "base_ids_file": base / "thread_ids_base.txt",
        "all_discovered_ids_file": base / "thread_ids_all_discovered.txt",
        "all_discovered_ids_json": base / "thread_ids_all_discovered.json",
        "new_ids_file": base / "thread_ids_new_discovered.txt",
        "complete_ids_file": base / "thread_ids_complete.txt",
        "complete_ids_json": base / "thread_ids_complete.json",
        "discovery_status_file": base / "thread_discovery_status.json",
        "discovery_errors_file": base / "thread_discovery_errors.log",
        "finalization_report_file": base / "finalization_report.json",
    }


def user_paths(data_dir: Path, forumid: str, user: str, user_id: str) -> Dict[str, Path]:
    slug = slugify_user(user) if user else f"userid_{user_id}"
    base = forum_dir(data_dir, forumid) / "users" / slug
    return {
        "posts_file": base / "posts.json",
        "posts_by_subject_file": base / "posts_by_subject.json",
        "posts_markdown_file": base / "posts_by_subject.md",
        "errors_file": base / "scrape_errors.log",
        "pipeline_status_file": base / "pipeline_status.json",
        "pipeline_errors_file": base / "pipeline_errors.log",
    }


def global_paths(data_dir: Path) -> Dict[str, Path]:
    return {
        "status_file": data_dir / "status.json",
        "posts_file": data_dir / "posts.json",
        "posts_by_subject_file": data_dir / "posts_by_subject.json",
        "posts_markdown_file": data_dir / "posts_by_subject.md",
        "favorites_file": data_dir / "favorites.json",
    }


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, payload: Any) -> None:
    ensure_parent(path)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")


def build_post_key(post: Dict[str, Any]) -> str:
    forum_id = str(post.get("forum_id", "")).strip()
    user = str(post.get("user", "")).strip()
    thread_id = str(post.get("thread_id", "")).strip()
    post_id = str(post.get("post_id", "")).strip()
    if post_id:
        return f"{forum_id}::{user}::{thread_id}::{post_id}"
    return (
        f"{forum_id}::{user}::{thread_id}::"
        f"{post.get('page_number','')}::{post.get('post_date','')}::"
        f"{str(post.get('content_text',''))[:120]}"
    )


def merge_posts(path: Path, new_posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    existing = read_json(path, [])
    if not isinstance(existing, list):
        existing = []
    merged: List[Dict[str, Any]] = []
    seen = set()
    for post in existing + new_posts:
        if not isinstance(post, dict):
            continue
        key = build_post_key(post)
        if key in seen:
            continue
        seen.add(key)
        merged.append(post)
    write_json(path, merged)
    return merged


def build_by_subject(posts: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    by: Dict[str, List[Dict[str, Any]]] = {}
    for post in posts:
        subject = post.get("post_subject") or post.get("thread_subject") or "(no subject)"
        by.setdefault(subject, []).append(post)
    return dict(sorted(by.items(), key=lambda kv: str(kv[0]).lower()))


def write_markdown(path: Path, by_subject: Dict[str, List[Dict[str, Any]]], max_snippet: int = 240) -> None:
    lines: List[str] = ["# Posts (By Subject)", ""]
    for subject, posts in by_subject.items():
        lines.append(f"## {subject}")
        lines.append("")
        for post in posts:
            date = post.get("post_date") or ""
            thread_id = post.get("thread_id") or ""
            page = post.get("page_number") or ""
            forum_id = post.get("forum_id") or ""
            user = post.get("user") or ""
            snippet = str(post.get("content_text") or "")
            if len(snippet) > max_snippet:
                snippet = snippet[:max_snippet] + "..."
            lines.append(f"- {date} | forum {forum_id} | {user} | thread {thread_id} | page {page}")
            if snippet:
                lines.append(f"Snippet: {snippet}")
            lines.append("")
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def update_status(
    status_path: Path,
    forumid: str,
    user: str,
    user_id: str,
    payload: Dict[str, Any],
    *,
    append_history: bool,
) -> Dict[str, Any]:
    status = read_json(status_path, {})
    if not isinstance(status, dict):
        status = {}
    forum_key = normalize_forumid(forumid)
    forum_entry = status.setdefault(forum_key, {"users": {}, "updated_utc": now_iso()})
    users = forum_entry.setdefault("users", {})
    key = user_key(user, user_id)
    user_entry = users.setdefault(key, {"history": [], "latest": None})

    payload = dict(payload)
    payload["forumid"] = forum_key
    payload["user"] = user
    payload["user_id"] = user_id or None
    payload["updated_utc"] = now_iso()

    user_entry["latest"] = payload
    if append_history:
        history = user_entry.setdefault("history", [])
        history.append(payload)

    forum_entry["updated_utc"] = now_iso()
    status["updated_utc"] = now_iso()

    write_json(status_path, status)
    return status
