#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set

import smg_store


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=(
            "Finalize forum dataset: consolidate thread IDs and normalize/dedupe posts."
        )
    )
    p.add_argument("--data-dir", default="data")
    p.add_argument("--out-dir", default="")
    p.add_argument("--forumid", default="")
    p.add_argument("--status-file", default="")
    p.add_argument("--require-scrape-done", action="store_true")
    p.add_argument("--user", default="")
    p.add_argument("--user-id", default="")

    # Thread-ID inputs
    p.add_argument("--base-ids-file", default="")
    p.add_argument("--all-discovered-ids-file", default="")
    p.add_argument("--new-ids-file", default="")

    # Canonical outputs
    p.add_argument("--complete-ids-file", default="")
    p.add_argument("--complete-ids-json", default="")
    p.add_argument("--promote-complete-to-base", action="store_true")

    p.add_argument("--posts-file", default="")
    p.add_argument("--posts-by-subject-file", default="")
    p.add_argument("--posts-markdown-file", default="")
    p.add_argument("--report-file", default="")
    return p.parse_args()


def build_default_paths(data_dir: Path, forumid: str, user: str, user_id: str) -> Dict[str, Path]:
    thread = smg_store.thread_paths(data_dir, forumid)
    user_paths = smg_store.user_paths(data_dir, forumid, user, user_id)
    global_paths = smg_store.global_paths(data_dir)
    return {
        "status_file": global_paths["status_file"],
        "base_ids_file": thread["base_ids_file"],
        "all_discovered_ids_file": thread["all_discovered_ids_file"],
        "new_ids_file": thread["new_ids_file"],
        "complete_ids_file": thread["complete_ids_file"],
        "complete_ids_json": thread["complete_ids_json"],
        "posts_file": user_paths["posts_file"],
        "posts_by_subject_file": user_paths["posts_by_subject_file"],
        "posts_markdown_file": user_paths["posts_markdown_file"],
        "report_file": thread["finalization_report_file"],
    }


def read_ids(path: Path) -> List[str]:
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for line in lines:
        val = line.strip()
        if val:
            out.append(val)
    return out


def sort_thread_ids(ids: Iterable[str]) -> List[str]:
    uniq = {x for x in ids if x}
    return sorted(uniq, key=lambda s: int(s) if s.isdigit() else s)


def write_ids(path: Path, ids: List[str]) -> None:
    path.write_text("\n".join(ids) + ("\n" if ids else ""), encoding="utf-8")


def build_post_key(post: Dict[str, Any]) -> str:
    return smg_store.build_post_key(post)


def load_posts(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, dict)]


def dedupe_posts(posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[str] = set()
    out: List[Dict[str, Any]] = []
    for post in posts:
        key = build_post_key(post)
        if key in seen:
            continue
        seen.add(key)
        out.append(post)
    return out


def sort_posts(posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def k(p: Dict[str, Any]):
        tid = str(p.get("thread_id", ""))
        tid_num = int(tid) if tid.isdigit() else 10**18
        page = p.get("page_number", 0)
        try:
            page_num = int(page)
        except Exception:
            page_num = 0
        date = str(p.get("post_date", ""))
        pid = str(p.get("post_id", ""))
        return (tid_num, tid, page_num, date, pid)

    return sorted(posts, key=k)


def build_by_subject(posts: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    by: Dict[str, List[Dict[str, Any]]] = {}
    for post in posts:
        subject = post.get("post_subject") or post.get("thread_subject") or "(no subject)"
        by.setdefault(subject, []).append(post)
    return dict(sorted(by.items(), key=lambda kv: kv[0].lower()))


def write_markdown(path: Path, by_subject: Dict[str, List[Dict[str, Any]]], max_snippet: int = 240) -> None:
    lines: List[str] = ["# Posts (By Subject)", ""]
    for subject, posts in by_subject.items():
        lines.append(f"## {subject}")
        lines.append("")
        for post in posts:
            date = post.get("post_date") or ""
            thread_id = post.get("thread_id") or ""
            page = post.get("page_number") or ""
            snippet = str(post.get("content_text") or "")
            if len(snippet) > max_snippet:
                snippet = snippet[:max_snippet] + "..."
            lines.append(f"- {date} | thread {thread_id} | page {page}")
            if snippet:
                lines.append(f"Snippet: {snippet}")
            lines.append("")
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    forumid = smg_store.normalize_forumid(args.forumid)
    data_dir = smg_store.data_dir_from_arg(args.data_dir or args.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    user = args.user.strip()
    user_id = args.user_id.strip()
    if not user and not user_id and not args.posts_file:
        raise RuntimeError("Provide --user or --user-id (or --posts-file).")

    defaults = build_default_paths(data_dir, forumid, user, user_id)
    status_path = Path(args.status_file) if args.status_file else defaults["status_file"]
    if args.require_scrape_done and status_path.is_file():
        status = json.loads(status_path.read_text(encoding="utf-8"))
        latest = None
        if isinstance(status, dict):
            forum_entry = status.get(forumid, {})
            if isinstance(forum_entry, dict):
                users = forum_entry.get("users", {})
                if isinstance(users, dict):
                    entry = users.get(smg_store.user_key(user, user_id), {})
                    if isinstance(entry, dict):
                        latest = entry.get("latest")
        if not isinstance(latest, dict) or latest.get("current_phase") != "done":
            raise RuntimeError("Scrape is not done yet; refusing finalization.")

    base_ids_path = Path(args.base_ids_file) if args.base_ids_file else defaults["base_ids_file"]
    all_discovered_path = (
        Path(args.all_discovered_ids_file)
        if args.all_discovered_ids_file
        else defaults["all_discovered_ids_file"]
    )
    new_ids_path = Path(args.new_ids_file) if args.new_ids_file else defaults["new_ids_file"]
    complete_ids_path = Path(args.complete_ids_file) if args.complete_ids_file else defaults["complete_ids_file"]
    complete_ids_json_path = Path(args.complete_ids_json) if args.complete_ids_json else defaults["complete_ids_json"]

    base_ids = read_ids(base_ids_path)
    all_discovered_ids = read_ids(all_discovered_path)
    new_ids = read_ids(new_ids_path)

    complete_ids = sort_thread_ids(base_ids + all_discovered_ids + new_ids)
    write_ids(complete_ids_path, complete_ids)
    complete_ids_json_path.write_text(
        json.dumps(
            {
                "forumid": forumid,
                "thread_ids_total": len(complete_ids),
                "thread_ids": complete_ids,
                "updated_utc": now_iso(),
            },
            indent=2,
            ensure_ascii=True,
        ),
        encoding="utf-8",
    )

    if args.promote_complete_to_base:
        write_ids(base_ids_path, complete_ids)

    posts_path = Path(args.posts_file) if args.posts_file else defaults["posts_file"]
    by_subject_path = (
        Path(args.posts_by_subject_file)
        if args.posts_by_subject_file
        else defaults["posts_by_subject_file"]
    )
    md_path = Path(args.posts_markdown_file) if args.posts_markdown_file else defaults["posts_markdown_file"]

    posts_in = load_posts(posts_path)
    for post in posts_in:
        if isinstance(post, dict):
            post.setdefault("forum_id", forumid)
            post.setdefault("user", user)
            post.setdefault("user_id", user_id or None)
    posts_deduped = dedupe_posts(posts_in)
    posts_sorted = sort_posts(posts_deduped)
    posts_path.write_text(json.dumps(posts_sorted, indent=2, ensure_ascii=True), encoding="utf-8")

    by_subject = build_by_subject(posts_sorted)
    by_subject_path.write_text(json.dumps(by_subject, indent=2, ensure_ascii=True), encoding="utf-8")
    write_markdown(md_path, by_subject)

    global_paths = smg_store.global_paths(data_dir)
    consolidated_posts = smg_store.merge_posts(global_paths["posts_file"], posts_sorted)
    consolidated_by_subject = smg_store.build_by_subject(consolidated_posts)
    smg_store.write_json(global_paths["posts_by_subject_file"], consolidated_by_subject)
    smg_store.write_markdown(global_paths["posts_markdown_file"], consolidated_by_subject)

    report = {
        "phase": "done",
        "forumid": forumid,
        "thread_ids": {
            "base_ids_total_before": len(set(base_ids)),
            "all_discovered_ids_total": len(set(all_discovered_ids)),
            "new_ids_total": len(set(new_ids)),
            "complete_ids_total": len(complete_ids),
            "complete_ids_file": str(complete_ids_path),
            "complete_ids_json": str(complete_ids_json_path),
            "promoted_complete_to_base": bool(args.promote_complete_to_base),
            "base_ids_file": str(base_ids_path),
        },
        "posts": {
            "input_total": len(posts_in),
            "deduped_total": len(posts_deduped),
            "posts_file": str(posts_path),
            "posts_by_subject_file": str(by_subject_path),
            "posts_markdown_file": str(md_path),
        },
        "updated_utc": now_iso(),
    }
    report_path = Path(args.report_file) if args.report_file else defaults["report_file"]
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")

    print(f"Complete thread IDs: {len(complete_ids)}")
    print(f"SMG posts (deduped): {len(posts_deduped)}")
    print(f"Wrote: {complete_ids_path}")
    print(f"Wrote: {complete_ids_json_path}")
    print(f"Wrote: {posts_path}")
    print(f"Wrote: {by_subject_path}")
    print(f"Wrote: {md_path}")
    print(f"Wrote: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
