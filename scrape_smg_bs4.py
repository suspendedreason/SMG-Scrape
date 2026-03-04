#!/usr/bin/env python3
"""
Scrape Something Awful thread pages and keep only posts by a target user.

This script intentionally does not archive full forum pages to disk.
It stores only extracted target-user posts plus status/error metadata.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import configparser
import requests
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

LOGIN_URL = "https://forums.somethingawful.com/account.php"
INDEX_URL = "https://forums.somethingawful.com/index.php"
THREAD_URL = "https://forums.somethingawful.com/showthread.php"
LOGIN_ERROR_MARKER = "loginerror="
NO_ACCESS_MARKERS = (
    "Sorry, you must be a registered forums member to view this page.",
    "*** LOG IN ***",
)
THREAD_NOT_FOUND_MARKER = "Specified thread was not found in the live forums."
PAGE_TOO_HIGH_MARKER = "The page number you requested"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape SA threads and keep only posts by a target user.")
    parser.add_argument("--threads-file", default="")
    parser.add_argument("--forumid", default="")
    parser.add_argument("--config", default="SAScraper/config.ini")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--posts-file", default="")
    parser.add_argument("--posts-by-subject-file", default="")
    parser.add_argument("--posts-md-file", default="")
    parser.add_argument("--status-file", default="")
    parser.add_argument("--errors-file", default="")
    parser.add_argument("--user", default="")
    parser.add_argument("--user-id", default="")
    parser.add_argument("--cookie-header", default="")
    parser.add_argument("--start-index", type=int, default=1)
    parser.add_argument("--max-threads", type=int, default=0)
    parser.add_argument("--max-pages", type=int, default=0)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--sleep-seconds", type=float, default=0.05)
    parser.add_argument("--resume", action="store_true")
    return parser.parse_args()


def append_error(errors_file: Path, msg: str) -> None:
    with errors_file.open("a", encoding="utf-8") as fh:
        fh.write(f"{now_iso()} | {msg}\n")


def update_status(
    status_file: Path,
    forumid: str,
    user: str,
    user_id: str,
    payload: Dict[str, Any],
    *,
    append_history: bool,
) -> None:
    smg_store.update_status(
        status_file,
        forumid,
        user,
        user_id,
        payload,
        append_history=append_history,
    )


def read_thread_ids(path: Path) -> List[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return [line.strip() for line in lines if line.strip()]


def infer_forumid(threads_file: Path, explicit_forumid: str) -> str:
    forumid = str(explicit_forumid or "").strip()
    if forumid:
        return forumid
    m = re.search(r"forum_(\d+)_", threads_file.name)
    if m:
        return m.group(1)
    return "151"


def load_posts(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def save_posts(path: Path, posts: List[Dict[str, Any]]) -> None:
    path.write_text(json.dumps(posts, indent=2, ensure_ascii=True), encoding="utf-8")


def normalize_cookie_header(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and (
        (value[0] == "'" and value[-1] == "'") or (value[0] == '"' and value[-1] == '"')
    ):
        value = value[1:-1].strip()
    return value


def apply_cookie_header(session: requests.Session, cookie_header: str) -> None:
    for piece in cookie_header.split(";"):
        piece = piece.strip()
        if not piece or "=" not in piece:
            continue
        name, value = piece.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        session.cookies.set(name, value, domain="forums.somethingawful.com", path="/")


def is_logged_in(session: requests.Session, timeout: int) -> bool:
    r = session.get(INDEX_URL, timeout=timeout)
    return (
        "account.php?action=logout" in r.text or "LOG OUT" in r.text or "Log Out" in r.text
    ) and "*** LOG IN ***" not in r.text


def load_auth(config_path: Path) -> Tuple[str, str, str]:
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(config_path)
    default = cfg["DEFAULT"]
    username = default.get("username", "").strip()
    password = default.get("password", "").strip()
    cookie = normalize_cookie_header(default.get("cookie_header", ""))
    return username, password, cookie


def authenticate(
    session: requests.Session,
    username: str,
    password: str,
    cookie_header: str,
    timeout: int,
) -> Tuple[bool, str]:
    if cookie_header:
        apply_cookie_header(session, cookie_header)
        try:
            if is_logged_in(session, timeout):
                return True, "cookie"
            return False, "Cookie auth failed (cookie expired or invalid)"
        except requests.RequestException as exc:
            return False, f"Cookie auth request failed: {exc}"

    payload = {"username": username, "password": password, "action": "login"}
    try:
        resp = session.post(LOGIN_URL, data=payload, timeout=timeout)
    except requests.RequestException as exc:
        return False, f"Login request failed: {exc}"
    if LOGIN_ERROR_MARKER in resp.url:
        return False, f"Login rejected by server url={resp.url}"
    try:
        if is_logged_in(session, timeout):
            return True, "password"
    except requests.RequestException as exc:
        return False, f"Post-login check failed: {exc}"
    return False, "Login did not establish authenticated session"


def first_text(node: BeautifulSoup, selectors: Iterable[str]) -> Optional[str]:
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


def extract_user_id(author_link: Optional[str]) -> Optional[str]:
    if not author_link:
        return None
    m = re.search(r"userid=(\d+)", author_link)
    if m:
        return m.group(1)
    return None


def parse_posts(html: str, thread_id: str, page_number: int) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")

    posts: List[BeautifulSoup] = []
    for sel in POST_SELECTORS:
        posts = soup.select(sel)
        if posts:
            break

    thread_subject = first_text(soup, ["h1", "title"]) or ""
    extracted: List[Dict[str, Any]] = []
    for post in posts:
        author = first_text(post, AUTHOR_SELECTORS)

        author_link = None
        for sel in AUTHOR_SELECTORS:
            el = post.select_one(sel)
            if el and el.get("href"):
                author_link = str(el.get("href"))
                break

        content_el = None
        for sel in CONTENT_SELECTORS:
            content_el = post.select_one(sel)
            if content_el:
                break

        content_text = content_el.get_text(" ", strip=True) if content_el else ""
        content_html = str(content_el) if content_el else ""
        date_text = first_text(post, DATE_SELECTORS)
        post_subject = first_text(post, SUBJECT_SELECTORS) or thread_subject
        post_id = extract_post_id(post)
        anchor = f"#{post_id}" if post_id else ""

        extracted.append(
            {
                "thread_id": thread_id,
                "thread_subject": thread_subject,
                "page_number": page_number,
                "post_id": post_id,
                "author": author,
                "author_link": author_link,
                "author_user_id": extract_user_id(author_link),
                "post_subject": post_subject,
                "post_date": date_text,
                "post_url": f"{THREAD_URL}?threadid={thread_id}&pagenumber={page_number}{anchor}",
                "content_text": content_text,
                "content_html": content_html,
            }
        )
    return extracted


def normalize_author(author: Optional[str]) -> str:
    return (author or "").strip().lower()


def build_post_key(post: Dict[str, Any]) -> str:
    return smg_store.build_post_key(post)


def build_index_by_subject(posts: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    idx: Dict[str, List[Dict[str, Any]]] = {}
    for post in posts:
        subject = post.get("post_subject") or "(no subject)"
        idx.setdefault(subject, []).append(post)
    return dict(sorted(idx.items(), key=lambda kv: kv[0].lower()))


def write_markdown(
    path: Path,
    by_subject: Dict[str, List[Dict[str, Any]]],
    max_snippet: int = 240,
    *,
    title: str,
) -> None:
    lines: List[str] = [f"# {title}", ""]
    for subject, posts in by_subject.items():
        lines.append(f"## {subject}")
        lines.append("")
        for post in posts:
            date = post.get("post_date") or ""
            thread_id = post.get("thread_id") or ""
            page_number = post.get("page_number") or ""
            snippet = (post.get("content_text") or "")[:max_snippet]
            if len(post.get("content_text") or "") > max_snippet:
                snippet += "..."
            lines.append(f"- {date} | thread {thread_id} | page {page_number}")
            if snippet:
                lines.append(f"Snippet: {snippet}")
            lines.append("")
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()

    if not args.user and not args.user_id:
        raise RuntimeError("Provide --user or --user-id (or both).")

    data_dir = smg_store.data_dir_from_arg(args.data_dir or args.out_dir)
    config_path = Path(args.config)

    if args.threads_file:
        threads_file = Path(args.threads_file)
        forumid = infer_forumid(threads_file, args.forumid)
    else:
        forumid = smg_store.normalize_forumid(args.forumid)
        threads_file = smg_store.thread_paths(data_dir, forumid)["complete_ids_file"]

    user = args.user.strip()
    user_id = args.user_id.strip()

    global_paths = smg_store.global_paths(data_dir)
    forum_user_paths = smg_store.user_paths(data_dir, forumid, user, user_id)

    posts_file = Path(args.posts_file) if args.posts_file else forum_user_paths["posts_file"]
    posts_by_subject_file = (
        Path(args.posts_by_subject_file)
        if args.posts_by_subject_file
        else forum_user_paths["posts_by_subject_file"]
    )
    posts_md_file = (
        Path(args.posts_md_file) if args.posts_md_file else forum_user_paths["posts_markdown_file"]
    )
    status_file = Path(args.status_file) if args.status_file else global_paths["status_file"]
    errors_file = Path(args.errors_file) if args.errors_file else forum_user_paths["errors_file"]

    for path in (posts_file, posts_by_subject_file, posts_md_file, status_file, errors_file):
        path.parent.mkdir(parents=True, exist_ok=True)

    if not threads_file.is_file():
        raise FileNotFoundError(f"Missing threads file: {threads_file}")
    if not config_path.is_file():
        raise FileNotFoundError(f"Missing config file: {config_path}")

    thread_ids = read_thread_ids(threads_file)
    if not thread_ids:
        raise RuntimeError(f"No thread IDs found in {threads_file}")

    username, password, config_cookie = load_auth(config_path)
    cli_cookie = normalize_cookie_header(args.cookie_header)
    cookie_header = cli_cookie or config_cookie
    if not cookie_header and (not username or not password):
        raise RuntimeError("Need cookie_header or username/password in SAScraper/config.ini.")

    # Always preserve already-collected posts; dedupe keys prevent duplicates.
    existing_posts = load_posts(posts_file)
    for post in existing_posts:
        if isinstance(post, dict):
            post.setdefault("forum_id", forumid)
            post.setdefault("user", user)
            post.setdefault("user_id", user_id or None)
    seen_keys: Set[str] = {build_post_key(p) for p in existing_posts}
    matched_posts = list(existing_posts)

    start_index = max(1, args.start_index)
    threads_completed = 0
    completed_before_run = 0
    pages_scanned_total = 0
    last_completed_thread_index = 0
    last_completed_thread_id: Optional[str] = None
    resume_current_thread_index = 0
    resume_current_thread_id: Optional[str] = None
    resume_pages_in_current_thread = 0
    resume_phase = ""
    if args.resume and status_file.is_file():
        try:
            prior_all = json.loads(status_file.read_text(encoding="utf-8"))
            prior = None
            if isinstance(prior_all, dict):
                forum_entry = prior_all.get(forumid, {})
                if isinstance(forum_entry, dict):
                    users = forum_entry.get("users", {})
                    key = smg_store.user_key(user, user_id)
                    user_entry = users.get(key, {}) if isinstance(users, dict) else {}
                    if isinstance(user_entry, dict):
                        prior = user_entry.get("latest")
            if not isinstance(prior, dict):
                prior = {}

            prior_threads_total = int(prior.get("threads_total") or 0)
            last_completed = int(prior.get("last_completed_thread_index", 0))
            last_completed_thread_index = max(0, last_completed)
            last_completed_thread_id = prior.get("last_completed_thread_id")
            completed_before_run = last_completed_thread_index
            resume_current_thread_index = int(prior.get("current_thread_index") or 0)
            resume_current_thread_id = prior.get("current_thread_id")
            resume_pages_in_current_thread = int(prior.get("pages_scanned_in_current_thread") or 0)
            resume_phase = str(prior.get("current_phase") or "")

            # If the prior status file is from a different thread list size,
            # do not reuse its positional checkpoint.
            if prior_threads_total != len(thread_ids):
                last_completed_thread_index = 0
                last_completed_thread_id = None
                completed_before_run = 0
                resume_current_thread_index = 0
                resume_current_thread_id = None
                resume_pages_in_current_thread = 0
                resume_phase = ""
                start_index = max(1, args.start_index)
            # If caller provided an explicit --start-index (>1), honor it.
            elif args.start_index <= 1:
                # Normal resume path: continue after last fully completed thread.
                if last_completed_thread_index >= 1:
                    start_index = max(start_index, last_completed_thread_index + 1)
                # Recovery path for interrupted runs where last_completed was not yet persisted.
                elif resume_current_thread_index >= 1 and resume_phase in ("scraping", "error"):
                    start_index = max(start_index, resume_current_thread_index)

            pages_scanned_total = int(prior.get("pages_scanned_total", 0))
        except Exception:
            append_error(errors_file, "resume | failed to parse prior scrape_status.json")

    run_id = uuid.uuid4().hex
    session = requests.Session()
    ok, method = authenticate(session, username, password, cookie_header, args.timeout)
    if not ok:
        append_error(errors_file, f"login | {method}")
        update_status(
            status_file,
            forumid,
            user,
            user_id,
            {
                "run_id": run_id,
                "current_phase": "failed_login",
                "threads_source_file": str(threads_file),
                "threads_total": len(thread_ids),
                "threads_completed": 0,
                "current_thread_index": None,
                "current_thread_id": None,
                "last_completed_thread_index": 0,
                "last_completed_thread_id": None,
                "pages_scanned_total": 0,
                "posts_found": len(matched_posts),
                "last_error_message": method,
                "auth_method": "cookie" if cookie_header else "password",
            },
            append_history=True,
        )
        return 2

    target_author = user.strip().lower()
    target_user_id = user_id

    total_threads = len(thread_ids)

    for idx, thread_id in enumerate(thread_ids, start=1):
        if idx < start_index:
            continue
        if args.max_threads and threads_completed >= args.max_threads:
            break

        pages_in_thread = 0
        posts_in_thread = 0
        page_number = 1
        if (
            args.resume
            and idx == start_index
            and resume_current_thread_index == idx
            and resume_current_thread_id == thread_id
            and resume_pages_in_current_thread > 0
            and resume_phase in ("scraping", "error")
        ):
            # Resume mid-thread from the next page after the last successful page.
            pages_in_thread = resume_pages_in_current_thread
            page_number = resume_pages_in_current_thread + 1

        while True:
            if args.max_pages and pages_in_thread >= args.max_pages:
                break

            update_status(
                status_file,
                forumid,
                user,
                user_id,
                {
                    "run_id": run_id,
                    "current_phase": "scraping",
                    "threads_source_file": str(threads_file),
                    "threads_total": total_threads,
                    "threads_completed": completed_before_run + threads_completed,
                    "current_thread_index": idx,
                    "current_thread_id": thread_id,
                    "last_completed_thread_index": last_completed_thread_index,
                    "last_completed_thread_id": last_completed_thread_id,
                    "pages_scanned_total": pages_scanned_total,
                    "pages_scanned_in_current_thread": pages_in_thread,
                    "posts_found": len(matched_posts),
                    "posts_found_in_current_thread": posts_in_thread,
                    "auth_method": method,
                },
                append_history=False,
            )

            payload = {"threadid": thread_id, "pagenumber": str(page_number)}
            response = None
            fetch_error: Optional[str] = None
            for attempt in range(1, max(1, args.attempts) + 1):
                try:
                    response = session.get(THREAD_URL, params=payload, timeout=args.timeout)
                    fetch_error = None
                    break
                except requests.RequestException as exc:
                    fetch_error = f"thread {thread_id} page {page_number} request failed attempt {attempt}: {exc}"
                    if attempt < args.attempts:
                        time.sleep(0.5)

            if fetch_error:
                append_error(errors_file, f"fetch | {fetch_error}")
                update_status(
                    status_file,
                    forumid,
                    user,
                    user_id,
                    {
                        "run_id": run_id,
                        "current_phase": "error",
                        "threads_source_file": str(threads_file),
                        "threads_total": total_threads,
                        "threads_completed": completed_before_run + threads_completed,
                        "current_thread_index": idx,
                        "current_thread_id": thread_id,
                        "last_completed_thread_index": last_completed_thread_index,
                        "last_completed_thread_id": last_completed_thread_id,
                        "pages_scanned_total": pages_scanned_total,
                        "posts_found": len(matched_posts),
                        "last_error_message": fetch_error,
                        "auth_method": method,
                    },
                    append_history=True,
                )
                return 2

            assert response is not None
            html = response.text

            if any(marker in html for marker in NO_ACCESS_MARKERS):
                err = f"authentication lost while scraping thread {thread_id} page {page_number}"
                append_error(errors_file, f"auth | {err}")
                update_status(
                    status_file,
                    forumid,
                    user,
                    user_id,
                    {
                        "run_id": run_id,
                        "current_phase": "error",
                        "threads_source_file": str(threads_file),
                        "threads_total": total_threads,
                        "threads_completed": completed_before_run + threads_completed,
                        "current_thread_index": idx,
                        "current_thread_id": thread_id,
                        "last_completed_thread_index": last_completed_thread_index,
                        "last_completed_thread_id": last_completed_thread_id,
                        "pages_scanned_total": pages_scanned_total,
                        "posts_found": len(matched_posts),
                        "last_error_message": err,
                        "auth_method": method,
                    },
                    append_history=True,
                )
                return 2

            if THREAD_NOT_FOUND_MARKER in html:
                append_error(errors_file, f"thread {thread_id} not found or inaccessible")
                break

            if PAGE_TOO_HIGH_MARKER in html:
                break

            page_posts = parse_posts(html, thread_id=thread_id, page_number=page_number)
            for post in page_posts:
                author_match = normalize_author(post.get("author")) == target_author
                user_id_match = bool(target_user_id and post.get("author_user_id") == target_user_id)
                if not (author_match or user_id_match):
                    continue
                post["forum_id"] = forumid
                post["user"] = user
                post["user_id"] = user_id or None
                key = build_post_key(post)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                matched_posts.append(post)
                posts_in_thread += 1

            pages_in_thread += 1
            pages_scanned_total += 1
            page_number += 1

            if args.sleep_seconds > 0:
                time.sleep(args.sleep_seconds)

        save_posts(posts_file, matched_posts)
        by_subject = build_index_by_subject(matched_posts)
        posts_by_subject_file.write_text(
            json.dumps(by_subject, indent=2, ensure_ascii=True), encoding="utf-8"
        )
        write_markdown(posts_md_file, by_subject, title=f"{user} Posts (By Subject)")

        threads_completed += 1
        last_completed_thread_index = idx
        last_completed_thread_id = thread_id

    consolidated_posts = smg_store.merge_posts(global_paths["posts_file"], matched_posts)
    consolidated_by_subject = smg_store.build_by_subject(consolidated_posts)
    smg_store.write_json(global_paths["posts_by_subject_file"], consolidated_by_subject)
    smg_store.write_markdown(global_paths["posts_markdown_file"], consolidated_by_subject)

    update_status(
        status_file,
        forumid,
        user,
        user_id,
        {
            "run_id": run_id,
            "current_phase": "done",
            "threads_source_file": str(threads_file),
            "threads_total": total_threads,
            "threads_completed": min(total_threads, completed_before_run + threads_completed),
            "current_thread_index": None,
            "current_thread_id": None,
            "last_completed_thread_index": last_completed_thread_index,
            "last_completed_thread_id": last_completed_thread_id,
            "pages_scanned_total": pages_scanned_total,
            "posts_found": len(matched_posts),
            "auth_method": method,
            "posts_output_json": str(posts_file),
            "posts_output_by_subject_json": str(posts_by_subject_file),
            "posts_output_markdown": str(posts_md_file),
            "consolidated_posts_json": str(global_paths["posts_file"]),
            "consolidated_posts_by_subject_json": str(global_paths["posts_by_subject_file"]),
            "consolidated_posts_markdown": str(global_paths["posts_markdown_file"]),
        },
        append_history=True,
    )
    print(f"Scrape complete. Found {len(matched_posts)} posts by {user}.")
    print(f"Wrote: {posts_file}")
    print(f"Wrote: {posts_by_subject_file}")
    print(f"Wrote: {posts_md_file}")
    print(f"Wrote: {global_paths['posts_file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
