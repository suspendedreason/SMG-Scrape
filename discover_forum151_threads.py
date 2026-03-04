#!/usr/bin/env python3
from __future__ import annotations

import argparse
import configparser
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import requests
from bs4 import BeautifulSoup

import smg_store

FORUM_ID_DEFAULT = "151"
FORUMDISPLAY_URL = "https://forums.somethingawful.com/forumdisplay.php"
INDEX_URL = "https://forums.somethingawful.com/index.php"
LOGIN_URL = "https://forums.somethingawful.com/account.php"
LOGIN_ERROR_MARKER = "loginerror="


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Discover forum thread IDs from current + archive views.")
    p.add_argument("--forumid", default=FORUM_ID_DEFAULT)
    p.add_argument("--config", default="SAScraper/config.ini")
    p.add_argument("--data-dir", default="data")
    p.add_argument("--out-dir", default="")
    p.add_argument("--base-ids-file", default="")
    p.add_argument("--all-ids-file", default="")
    p.add_argument("--all-ids-json", default="")
    p.add_argument("--new-ids-file", default="")
    p.add_argument("--status-file", default="")
    p.add_argument("--errors-file", default="")
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument("--max-pages-per-context", type=int, default=5000)
    p.add_argument("--cookie-header", default="")
    return p.parse_args()


def build_default_paths(data_dir: Path, forumid: str) -> Dict[str, Path]:
    thread = smg_store.thread_paths(data_dir, forumid)
    return {
        "base_ids_file": thread["base_ids_file"],
        "all_ids_file": thread["all_discovered_ids_file"],
        "all_ids_json": thread["all_discovered_ids_json"],
        "new_ids_file": thread["new_ids_file"],
        "status_file": thread["discovery_status_file"],
        "errors_file": thread["discovery_errors_file"],
    }


def append_error(path: Path, msg: str) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"{now_iso()} | {msg}\n")


def write_status(path: Path, payload: Dict) -> None:
    payload["updated_utc"] = now_iso()
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")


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


def authenticate(session: requests.Session, username: str, password: str, cookie_header: str, timeout: int) -> str:
    if cookie_header:
        apply_cookie_header(session, cookie_header)
        if is_logged_in(session, timeout):
            return "cookie"
        raise RuntimeError("Cookie auth failed (cookie expired or invalid).")

    payload = {"username": username, "password": password, "action": "login"}
    resp = session.post(LOGIN_URL, data=payload, timeout=timeout)
    if LOGIN_ERROR_MARKER in resp.url or not is_logged_in(session, timeout):
        raise RuntimeError("Username/password auth failed.")
    return "password"


def parse_archive_years(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    sel = soup.select_one("form#ac_timemachine select[name='ac_year']")
    if not sel:
        return []
    years = []
    for opt in sel.find_all("option"):
        text = opt.get_text(" ", strip=True)
        if re.fullmatch(r"\d{4}", text):
            years.append(text)
    # descending on page; crawl older-to-newer for deterministic ordering
    return sorted(set(years))


def extract_thread_ids(html: str) -> Set[str]:
    soup = BeautifulSoup(html, "html.parser")
    out: Set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        m = re.search(r"showthread\.php\?threadid=(\d+)", href)
        if m:
            out.add(m.group(1))
    return out


def extract_max_page(html: str, forumid: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    max_page = 1
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "forumdisplay.php" not in href:
            continue
        if f"forumid={forumid}" not in href:
            continue
        m = re.search(r"pagenumber=(\d+)", href)
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


@dataclass
class ContextResult:
    context: str
    pages_fetched: int
    thread_ids: Set[str]


def fetch_context(
    session: requests.Session,
    forumid: str,
    context_name: str,
    timeout: int,
    max_pages: int,
) -> ContextResult:
    thread_ids: Set[str] = set()
    pages_fetched = 0
    max_page_seen = 1
    page = 1
    while page <= max_page_seen and page <= max_pages:
        r = session.get(FORUMDISPLAY_URL, params={"forumid": forumid, "pagenumber": str(page)}, timeout=timeout)
        html = r.text
        pages_fetched += 1
        thread_ids |= extract_thread_ids(html)
        max_page_seen = max(max_page_seen, extract_max_page(html, forumid))
        page += 1
    return ContextResult(context=context_name, pages_fetched=pages_fetched, thread_ids=thread_ids)


def main() -> int:
    args = parse_args()
    data_dir = smg_store.data_dir_from_arg(args.data_dir or args.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    defaults = build_default_paths(data_dir, args.forumid)
    status_path = Path(args.status_file) if args.status_file else defaults["status_file"]
    errors_path = Path(args.errors_file) if args.errors_file else defaults["errors_file"]
    all_ids_path = Path(args.all_ids_file) if args.all_ids_file else defaults["all_ids_file"]
    all_ids_json_path = Path(args.all_ids_json) if args.all_ids_json else defaults["all_ids_json"]
    new_ids_path = Path(args.new_ids_file) if args.new_ids_file else defaults["new_ids_file"]
    base_ids_path = Path(args.base_ids_file) if args.base_ids_file else defaults["base_ids_file"]

    if not Path(args.config).is_file():
        raise FileNotFoundError(f"Missing config file: {args.config}")

    username, password, cfg_cookie = load_auth(Path(args.config))
    cookie = normalize_cookie_header(args.cookie_header) or cfg_cookie
    if not cookie and (not username or not password):
        raise RuntimeError("Need either valid cookie_header or username/password in config.")

    session = requests.Session()
    auth_method = authenticate(session, username, password, cookie, args.timeout)

    first = session.get(FORUMDISPLAY_URL, params={"forumid": args.forumid}, timeout=args.timeout)
    years = parse_archive_years(first.text)

    write_status(
        status_path,
        {
            "phase": "discovering",
            "forumid": args.forumid,
            "auth_method": auth_method,
            "archive_years": years,
            "contexts_total": 1 + len(years),
            "contexts_completed": 0,
            "current_context": "current",
            "thread_ids_discovered_total": 0,
        },
    )

    all_ids: Set[str] = set()
    provenance: Dict[str, Set[str]] = defaultdict(set)
    context_summaries: List[Dict] = []

    # current forum view (no archive cookie)
    current_result = fetch_context(
        session=session,
        forumid=args.forumid,
        context_name="current",
        timeout=args.timeout,
        max_pages=args.max_pages_per_context,
    )
    for tid in current_result.thread_ids:
        all_ids.add(tid)
        provenance[tid].add("current")
    context_summaries.append(
        {
            "context": "current",
            "pages_fetched": current_result.pages_fetched,
            "thread_ids_found": len(current_result.thread_ids),
        }
    )

    completed = 1
    write_status(
        status_path,
        {
            "phase": "discovering",
            "forumid": args.forumid,
            "auth_method": auth_method,
            "archive_years": years,
            "contexts_total": 1 + len(years),
            "contexts_completed": completed,
            "current_context": None,
            "thread_ids_discovered_total": len(all_ids),
            "context_summaries": context_summaries,
        },
    )

    for year in years:
        try:
            # Setting archive year updates forumdisplay filter cookie.
            session.post(
                FORUMDISPLAY_URL,
                params={"forumid": args.forumid},
                data={"ac_year": year, "set": "GO"},
                timeout=args.timeout,
            )
            res = fetch_context(
                session=session,
                forumid=args.forumid,
                context_name=f"archive_{year}",
                timeout=args.timeout,
                max_pages=args.max_pages_per_context,
            )
            for tid in res.thread_ids:
                all_ids.add(tid)
                provenance[tid].add(f"archive_{year}")
            context_summaries.append(
                {
                    "context": f"archive_{year}",
                    "pages_fetched": res.pages_fetched,
                    "thread_ids_found": len(res.thread_ids),
                }
            )
        except Exception as exc:
            append_error(errors_path, f"archive year {year} failed: {exc}")
        completed += 1
        write_status(
            status_path,
            {
                "phase": "discovering",
                "forumid": args.forumid,
                "auth_method": auth_method,
                "archive_years": years,
                "contexts_total": 1 + len(years),
                "contexts_completed": completed,
                "current_context": f"archive_{year}",
                "thread_ids_discovered_total": len(all_ids),
                "context_summaries": context_summaries,
            },
        )

    sorted_ids = sorted(all_ids, key=lambda x: int(x))
    all_ids_path.write_text("\n".join(sorted_ids) + "\n", encoding="utf-8")

    all_json = [
        {"thread_id": tid, "sources": sorted(provenance.get(tid, set()))}
        for tid in sorted_ids
    ]
    all_ids_json_path.write_text(json.dumps(all_json, indent=2, ensure_ascii=True), encoding="utf-8")

    base_ids: Set[str] = set()
    if base_ids_path.is_file():
        base_ids = {line.strip() for line in base_ids_path.read_text(encoding="utf-8").splitlines() if line.strip()}
    new_ids = [tid for tid in sorted_ids if tid not in base_ids]
    new_ids_path.write_text("\n".join(new_ids) + ("\n" if new_ids else ""), encoding="utf-8")

    write_status(
        status_path,
        {
            "phase": "done",
            "forumid": args.forumid,
            "auth_method": auth_method,
            "archive_years": years,
            "contexts_total": 1 + len(years),
            "contexts_completed": completed,
            "thread_ids_discovered_total": len(sorted_ids),
            "base_thread_ids_total": len(base_ids),
            "new_thread_ids_total": len(new_ids),
            "output_all_ids_file": str(all_ids_path),
            "output_all_ids_json": str(all_ids_json_path),
            "output_new_ids_file": str(new_ids_path),
            "context_summaries": context_summaries,
        },
    )

    print(f"Discovered total thread IDs: {len(sorted_ids)}")
    print(f"New thread IDs vs base: {len(new_ids)}")
    print(f"Wrote: {all_ids_path}")
    print(f"Wrote: {all_ids_json_path}")
    print(f"Wrote: {new_ids_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
