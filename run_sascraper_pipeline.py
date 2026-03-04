#!/usr/bin/env python3
"""
Run the original SAScraper thread archiver across a thread-id list, then
extract posts for a target user from the archived HTML.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import smg_store


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run SAScraper pipeline (archive + isolate posts)")
    p.add_argument(
        "--threads-file",
        default="",
        help="Path to text file with one thread ID per line",
    )
    p.add_argument(
        "--scraper-dir",
        default="SAScraper",
        help="Directory containing SAScraper/main.py and config.ini",
    )
    p.add_argument(
        "--data-dir",
        default="data",
        help="Data directory for pipeline status/logs and extracted posts",
    )
    p.add_argument("--out-dir", default="", help="Deprecated; use --data-dir")
    p.add_argument("--forumid", default="")
    p.add_argument(
        "--user",
        default="",
        help="Username to isolate from archived HTML",
    )
    p.add_argument(
        "--user-id",
        default="",
        help="Optional numeric user ID to disambiguate author matching",
    )
    p.add_argument(
        "--start-index",
        type=int,
        default=1,
        help="1-based start index in the thread list (default: 1)",
    )
    p.add_argument(
        "--max-threads",
        type=int,
        default=0,
        help="Maximum number of threads to process this run (0 = no limit)",
    )
    p.add_argument(
        "--resume",
        action="store_true",
        help="Resume from the pipeline status file in data/",
    )
    p.add_argument(
        "--python",
        default=sys.executable,
        help="Python interpreter to use for child scripts",
    )
    p.add_argument(
        "--thread-timeout",
        type=int,
        default=600,
        help="Timeout in seconds for each SAScraper thread run (default: 600)",
    )
    return p.parse_args()


def read_thread_ids(path: Path) -> List[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return [line.strip() for line in lines if line.strip()]


def status_path(out_dir: Path) -> Path:
    return out_dir / "pipeline_status.json"


def log_path(out_dir: Path) -> Path:
    return out_dir / "pipeline_errors.log"


def write_status(out_dir: Path, payload: Dict[str, Any]) -> None:
    payload["updated_utc"] = now_iso()
    status_path(out_dir).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def append_error(out_dir: Path, msg: str) -> None:
    with log_path(out_dir).open("a", encoding="utf-8") as f:
        f.write(f"{now_iso()} | {msg}\n")


def run_one_thread(py: str, scraper_dir: Path, thread_id: str, timeout_s: int) -> int:
    try:
        proc = subprocess.run(
            [py, "main.py", thread_id],
            cwd=str(scraper_dir),
            check=False,
            timeout=timeout_s,
        )
        return proc.returncode
    except subprocess.TimeoutExpired:
        return 124


def run_isolate(
    py: str,
    archive_dir: Path,
    out_dir: Path,
    forumid: str,
    user: str,
    user_id: str,
) -> int:
    cmd = [
        py,
        "isolate_smg_posts.py",
        "--archive-dir",
        str(archive_dir),
        "--out",
        str(out_dir),
        "--forumid",
        forumid,
        "--user",
        user,
    ]
    if user_id:
        cmd.extend(["--user-id", user_id])
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def main() -> int:
    args = parse_args()

    if not args.user and not args.user_id:
        raise RuntimeError("Provide --user or --user-id (or both).")

    data_dir = smg_store.data_dir_from_arg(args.data_dir or args.out_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    forumid = smg_store.normalize_forumid(args.forumid)
    user = args.user.strip()
    user_id = args.user_id.strip()

    threads_file = Path(args.threads_file) if args.threads_file else smg_store.thread_paths(data_dir, forumid)["complete_ids_file"]
    scraper_dir = Path(args.scraper_dir)
    user_paths = smg_store.user_paths(data_dir, forumid, user, user_id)
    out_dir = user_paths["posts_file"].parent
    out_dir.mkdir(parents=True, exist_ok=True)

    if not threads_file.is_file():
        raise FileNotFoundError(f"Missing threads file: {threads_file}")
    if not (scraper_dir / "main.py").is_file():
        raise FileNotFoundError(f"Missing SAScraper main.py in: {scraper_dir}")
    if not (scraper_dir / "config.ini").is_file():
        raise FileNotFoundError(f"Missing config.ini in: {scraper_dir}")

    thread_ids = read_thread_ids(threads_file)
    if not thread_ids:
        raise RuntimeError(f"No thread IDs found in {threads_file}")

    start_index = max(1, args.start_index)
    completed_threads = 0

    if args.resume and status_path(out_dir).is_file():
        try:
            prior = json.loads(status_path(out_dir).read_text(encoding="utf-8"))
            last_completed = int(prior.get("last_completed_index", 0))
            if last_completed >= 1:
                start_index = max(start_index, last_completed + 1)
        except Exception:
            append_error(out_dir, "resume | failed to parse prior status file")

    total = len(thread_ids)
    for idx, thread_id in enumerate(thread_ids, start=1):
        if idx < start_index:
            continue
        if args.max_threads and completed_threads >= args.max_threads:
            break

        write_status(
            out_dir,
            {
                "phase": "scraping",
                "total_threads": total,
                "current_index": idx,
                "current_thread_id": thread_id,
                "last_completed_index": idx - 1,
                "last_completed_thread_id": thread_ids[idx - 2] if idx > 1 else None,
                "processed_threads_this_run": completed_threads,
            },
        )

        print(f"[{idx}/{total}] Scraping thread {thread_id} with SAScraper/main.py")
        rc = run_one_thread(args.python, scraper_dir, thread_id, args.thread_timeout)
        if rc != 0:
            append_error(out_dir, f"thread {thread_id} failed with exit code {rc}")
            write_status(
                out_dir,
                {
                    "phase": "error",
                    "total_threads": total,
                    "current_index": idx,
                    "current_thread_id": thread_id,
                    "last_completed_index": idx - 1,
                    "last_completed_thread_id": thread_ids[idx - 2] if idx > 1 else None,
                    "processed_threads_this_run": completed_threads,
                    "last_error": f"thread {thread_id} exit code {rc}",
                },
            )
            return 2

        completed_threads += 1
        write_status(
            out_dir,
            {
                "phase": "scraping",
                "total_threads": total,
                "current_index": idx,
                "current_thread_id": thread_id,
                "last_completed_index": idx,
                "last_completed_thread_id": thread_id,
                "processed_threads_this_run": completed_threads,
            },
        )

    write_status(
        out_dir,
        {
            "phase": "extracting",
            "total_threads": total,
            "current_index": None,
            "current_thread_id": None,
            "processed_threads_this_run": completed_threads,
        },
    )

    rc = run_isolate(
        args.python,
        archive_dir=scraper_dir / "archive",
        out_dir=out_dir,
        forumid=forumid,
        user=user,
        user_id=user_id,
    )
    if rc != 0:
        append_error(out_dir, f"isolate_smg_posts.py failed with exit code {rc}")
        write_status(
            out_dir,
            {
                "phase": "error",
                "total_threads": total,
                "current_index": None,
                "current_thread_id": None,
                "processed_threads_this_run": completed_threads,
                "last_error": f"isolate_smg_posts.py exit code {rc}",
            },
        )
        return 2

    write_status(
        out_dir,
        {
            "phase": "done",
            "total_threads": total,
            "current_index": None,
            "current_thread_id": None,
            "processed_threads_this_run": completed_threads,
            "output_json": str(out_dir / "posts.json"),
            "output_json_by_subject": str(out_dir / "posts_by_subject.json"),
            "output_markdown": str(out_dir / "posts_by_subject.md"),
        },
    )
    print("Pipeline complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
