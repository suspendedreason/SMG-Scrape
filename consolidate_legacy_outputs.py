#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import smg_store


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Consolidate legacy out/* files into data/ layout.")
    p.add_argument("--legacy-dir", default="out")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--user", default="SuperMechaGodzilla")
    p.add_argument("--user-id", default="")
    return p.parse_args()


def copy_if_exists(src: Path, dst: Path) -> bool:
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    return True


def load_posts(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [p for p in data if isinstance(p, dict)]


def add_post_metadata(posts: List[Dict[str, Any]], forumid: str, user: str, user_id: str) -> None:
    for post in posts:
        post.setdefault("forum_id", forumid)
        post.setdefault("user", user)
        post.setdefault("user_id", user_id or None)


def discover_forums(legacy_dir: Path) -> Set[str]:
    forums: Set[str] = set()
    for path in legacy_dir.glob("forum_*_*"):
        m = re.match(r"forum_(\d+)_", path.name)
        if m:
            forums.add(m.group(1))
    # Legacy forum 151 files may be unprefixed.
    if (legacy_dir / "smg_posts.json").is_file():
        forums.add("151")
    return forums


def migrate_threads(legacy_dir: Path, data_dir: Path, forumid: str) -> None:
    thread = smg_store.thread_paths(data_dir, forumid)
    mappings = {
        f"forum_{forumid}_thread_ids.txt": thread["base_ids_file"],
        f"forum_{forumid}_thread_ids_all_discovered.txt": thread["all_discovered_ids_file"],
        f"forum_{forumid}_thread_ids_all_discovered.json": thread["all_discovered_ids_json"],
        f"forum_{forumid}_thread_ids_new_discovered.txt": thread["new_ids_file"],
        f"forum_{forumid}_thread_ids_complete.txt": thread["complete_ids_file"],
        f"forum_{forumid}_thread_ids_complete.json": thread["complete_ids_json"],
        f"forum_{forumid}_thread_discovery_status.json": thread["discovery_status_file"],
        f"forum_{forumid}_thread_discovery_errors.log": thread["discovery_errors_file"],
        f"forum_{forumid}_finalization_report.json": thread["finalization_report_file"],
    }
    # Legacy forum 151 special cases.
    if forumid == "151":
        mappings.update(
            {
                "forum_151_thread_ids.txt": thread["base_ids_file"],
                "forum_151_thread_ids_all_discovered.txt": thread["all_discovered_ids_file"],
                "forum_151_thread_ids_all_discovered.json": thread["all_discovered_ids_json"],
                "forum_151_thread_ids_new_discovered.txt": thread["new_ids_file"],
                "forum_151_thread_ids_complete.txt": thread["complete_ids_file"],
                "forum_151_thread_ids_complete.json": thread["complete_ids_json"],
                "thread_discovery_status.json": thread["discovery_status_file"],
                "thread_discovery_errors.log": thread["discovery_errors_file"],
                "finalization_report.json": thread["finalization_report_file"],
            }
        )
    for name, dst in mappings.items():
        copy_if_exists(legacy_dir / name, dst)


def migrate_posts(legacy_dir: Path, data_dir: Path, forumid: str, user: str, user_id: str) -> List[Dict[str, Any]]:
    legacy_posts = legacy_dir / f"forum_{forumid}_smg_posts.json"
    if forumid == "151" and not legacy_posts.is_file():
        legacy_posts = legacy_dir / "smg_posts.json"
    posts = load_posts(legacy_posts)
    add_post_metadata(posts, forumid, user, user_id)

    user_paths = smg_store.user_paths(data_dir, forumid, user, user_id)
    smg_store.write_json(user_paths["posts_file"], posts)
    by_subject = smg_store.build_by_subject(posts)
    smg_store.write_json(user_paths["posts_by_subject_file"], by_subject)
    smg_store.write_markdown(user_paths["posts_markdown_file"], by_subject)
    return posts


def migrate_status(legacy_dir: Path, data_dir: Path, forumid: str, user: str, user_id: str) -> None:
    legacy_status = legacy_dir / f"forum_{forumid}_scrape_status.json"
    if forumid == "151" and not legacy_status.is_file():
        legacy_status = legacy_dir / "scrape_status.json"
    if not legacy_status.is_file():
        return
    try:
        payload = json.loads(legacy_status.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    if "supermechagodzilla_posts_found" in payload and "posts_found" not in payload:
        payload["posts_found"] = payload.get("supermechagodzilla_posts_found")
    payload["source"] = "legacy_migration"
    status_path = smg_store.global_paths(data_dir)["status_file"]
    smg_store.update_status(status_path, forumid, user, user_id, payload, append_history=True)


def migrate_favorites(legacy_dir: Path, data_dir: Path) -> None:
    legacy_favorites = legacy_dir / "favorites.json"
    if not legacy_favorites.is_file():
        return
    try:
        data = json.loads(legacy_favorites.read_text(encoding="utf-8"))
    except Exception:
        return

    posts = smg_store.read_json(smg_store.global_paths(data_dir)["posts_file"], [])
    post_forum: Dict[str, Set[str]] = {}
    if isinstance(posts, list):
        for post in posts:
            if not isinstance(post, dict):
                continue
            post_id = str(post.get("post_id") or "").strip()
            forum_id = str(post.get("forum_id") or "").strip()
            if not post_id or not forum_id:
                continue
            post_forum.setdefault(post_id, set()).add(forum_id)

    entries: List[Dict[str, str]] = []
    if isinstance(data, list):
        for item in data:
            post_id = str(item or "").strip()
            if not post_id:
                continue
            forums = post_forum.get(post_id, set())
            forum_id = sorted(forums)[0] if len(forums) == 1 else "unknown"
            entries.append({"post_id": post_id, "forum_id": forum_id})
    elif isinstance(data, dict):
        keys = data.get("favorite_keys") or []
        if isinstance(keys, list):
            for item in keys:
                post_id = str(item or "").strip()
                if not post_id:
                    continue
                forums = post_forum.get(post_id, set())
                forum_id = sorted(forums)[0] if len(forums) == 1 else "unknown"
                entries.append({"post_id": post_id, "forum_id": forum_id})

    smg_store.write_json(smg_store.global_paths(data_dir)["favorites_file"], entries)


def main() -> int:
    args = parse_args()
    legacy_dir = Path(args.legacy_dir)
    data_dir = smg_store.data_dir_from_arg(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    forums = sorted(discover_forums(legacy_dir))
    all_posts: List[Dict[str, Any]] = []

    for forumid in forums:
        migrate_threads(legacy_dir, data_dir, forumid)
        posts = migrate_posts(legacy_dir, data_dir, forumid, args.user, args.user_id)
        all_posts.extend(posts)
        migrate_status(legacy_dir, data_dir, forumid, args.user, args.user_id)

    if all_posts:
        global_paths = smg_store.global_paths(data_dir)
        consolidated = smg_store.merge_posts(global_paths["posts_file"], all_posts)
        by_subject = smg_store.build_by_subject(consolidated)
        smg_store.write_json(global_paths["posts_by_subject_file"], by_subject)
        smg_store.write_markdown(global_paths["posts_markdown_file"], by_subject)

    migrate_favorites(legacy_dir, data_dir)
    print(f"Migrated forums: {', '.join(forums) if forums else '(none)'}")
    print(f"Wrote consolidated data to {data_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
