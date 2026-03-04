#!/usr/bin/env python3
"""
Isolate posts by a specific user from SAScraper's archive output.

Assumes SAScraper has already scraped threads into an `archive/` directory
with HTML files for each page. This script scans those HTML files, extracts
posts, filters by author, and writes aggregated outputs sorted by subject.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from bs4 import BeautifulSoup

import smg_store

POST_SELECTORS = [
    "table.post",
    "div.post",
    "article.post",
    "div.postcontainer",
    "table.postcontainer",
]

AUTHOR_SELECTORS = [
    ".postauthor a",
    ".postauthor",
    ".author a",
    ".author",
    "td.postauthor",
    "dt.author",
]

CONTENT_SELECTORS = [
    ".postbody",
    "td.postbody",
    "div.postbody",
]

SUBJECT_SELECTORS = [
    ".postsubject",
    "span.postsubject",
    ".subject",
    "h3",
]

DATE_SELECTORS = [
    ".postdate",
    "td.postdate",
    ".date",
    "time",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract and index posts by a specific user from SAScraper output."
    )
    parser.add_argument(
        "--archive-dir",
        default="archive",
        help="Path to SAScraper archive directory (default: archive)",
    )
    parser.add_argument("--forumid", default="")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument(
        "--user",
        default="",
        help="Username to filter by",
    )
    parser.add_argument(
        "--user-id",
        default="",
        help="Numeric SA user ID to filter by (optional)",
    )
    parser.add_argument(
        "--out",
        default="",
        help="Output directory (optional, overrides --data-dir layout)",
    )
    parser.add_argument(
        "--max-snippet",
        type=int,
        default=240,
        help="Max characters for markdown snippet (default: 240)",
    )
    return parser.parse_args()


def iter_html_files(archive_dir: Path) -> Iterable[Path]:
    for path in archive_dir.rglob("*.html"):
        if path.is_file():
            yield path


def first_text(node: BeautifulSoup, selectors: List[str]) -> Optional[str]:
    for sel in selectors:
        el = node.select_one(sel)
        if el:
            text = el.get_text(" ", strip=True)
            if text:
                return text
    return None


def extract_post_id(post: BeautifulSoup) -> Optional[str]:
    for attr in ("id", "name"):
        val = post.get(attr)
        if isinstance(val, str) and val:
            return val
    anchor = post.select_one("a[name], a[id]")
    if anchor:
        val = anchor.get("name") or anchor.get("id")
        if isinstance(val, str) and val:
            return val
    return None


def guess_thread_id(path: Path) -> Optional[str]:
    # Prefer numeric directory names in the path (common SAScraper layout).
    for part in path.parts[::-1]:
        if part.isdigit():
            return part
        m = re.search(r"(\d{6,})", part)
        if m:
            return m.group(1)
    return None


def extract_posts_from_html(path: Path) -> List[Dict[str, Any]]:
    html = path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")

    posts: List[BeautifulSoup] = []
    for sel in POST_SELECTORS:
        posts = soup.select(sel)
        if posts:
            break

    extracted: List[Dict[str, Any]] = []
    for post in posts:
        author = first_text(post, AUTHOR_SELECTORS)
        author_link = None
        for sel in AUTHOR_SELECTORS:
            el = post.select_one(sel)
            if el and el.get("href"):
                author_link = el.get("href")
                break
        content_el = None
        for sel in CONTENT_SELECTORS:
            content_el = post.select_one(sel)
            if content_el:
                break
        content_text = (
            content_el.get_text(" ", strip=True) if content_el else ""
        )
        content_html = str(content_el) if content_el else ""

        subject = first_text(post, SUBJECT_SELECTORS)
        date = first_text(post, DATE_SELECTORS)
        post_id = extract_post_id(post)

        extracted.append(
            {
                "author": author,
                "author_link": author_link,
                "subject": subject,
                "date": date,
                "post_id": post_id,
                "content_text": content_text,
                "content_html": content_html,
            }
        )

    return extracted


def normalize_author(author: Optional[str]) -> str:
    return (author or "").strip().lower()


def extract_user_id(author_link: Optional[str]) -> Optional[str]:
    if not author_link:
        return None
    m = re.search(r"userid=(\d+)", author_link)
    if m:
        return m.group(1)
    return None


def build_index_by_subject(posts: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    index: Dict[str, List[Dict[str, Any]]] = {}
    for post in posts:
        subject = post.get("subject") or "(no subject)"
        index.setdefault(subject, []).append(post)
    return dict(sorted(index.items(), key=lambda kv: kv[0].lower()))


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")


def markdown_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("`", "\\`")


def write_markdown(
    path: Path,
    by_subject: Dict[str, List[Dict[str, Any]]],
    max_snippet: int,
) -> None:
    lines: List[str] = ["# Posts (By Subject)", ""]
    for subject, posts in by_subject.items():
        lines.append(f"## {markdown_escape(subject)}")
        lines.append("")
        for post in posts:
            date = post.get("date") or ""
            thread_id = post.get("thread_id") or ""
            source = post.get("source_file") or ""
            snippet = post.get("content_text") or ""
            snippet = snippet[:max_snippet] + ("..." if len(snippet) > max_snippet else "")
            lines.append(f"- {markdown_escape(date)} | thread {thread_id} | {markdown_escape(source)}")
            if snippet:
                lines.append(f"Snippet: {markdown_escape(snippet)}")
            lines.append("")
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()

    archive_dir = Path(args.archive_dir)
    if not args.user and not args.user_id:
        raise RuntimeError("Provide --user or --user-id (or both).")

    forumid = smg_store.normalize_forumid(args.forumid)
    data_dir = smg_store.data_dir_from_arg(args.data_dir)
    user = args.user.strip()
    user_id = args.user_id.strip()

    if args.out:
        out_dir = Path(args.out)
    else:
        out_dir = smg_store.user_paths(data_dir, forumid, user, user_id)["posts_file"].parent
    out_dir.mkdir(parents=True, exist_ok=True)

    target_user = user.lower()
    target_user_id = user_id

    all_posts: List[Dict[str, Any]] = []
    for html_path in iter_html_files(archive_dir):
        thread_id = guess_thread_id(html_path)
        for post in extract_posts_from_html(html_path):
            post_author = normalize_author(post.get("author"))
            post_user_id = extract_user_id(post.get("author_link"))
            if post_author == target_user or (target_user_id and post_user_id == target_user_id):
                post["forum_id"] = forumid
                post["user"] = user
                post["user_id"] = user_id or None
                post["thread_id"] = thread_id
                post["source_file"] = str(html_path.relative_to(archive_dir))
                all_posts.append(post)

    by_subject = build_index_by_subject(all_posts)

    write_json(out_dir / "posts.json", all_posts)
    write_json(out_dir / "posts_by_subject.json", by_subject)
    write_markdown(out_dir / "posts_by_subject.md", by_subject, args.max_snippet)

    print(f"Found {len(all_posts)} posts by {user or user_id}")
    print(f"Wrote: {out_dir / 'posts.json'}")
    print(f"Wrote: {out_dir / 'posts_by_subject.json'}")
    print(f"Wrote: {out_dir / 'posts_by_subject.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
