#!/usr/bin/env python3
from __future__ import annotations

import json
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import smg_store


ROOT = Path(__file__).resolve().parent
VIEWER_DIR = ROOT / "viewer"
DATA_DIR = ROOT / "data"
GLOBAL_PATHS = smg_store.global_paths(DATA_DIR)
POSTS_PATH = GLOBAL_PATHS["posts_file"]
STATUS_PATH = GLOBAL_PATHS["status_file"]
FAVORITES_PATH = GLOBAL_PATHS["favorites_file"]


class ViewerHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(VIEWER_DIR), **kwargs)

    def _send_json(self, payload: object, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def end_headers(self) -> None:
        # Prevent stale JS/CSS from masking local UI changes during rapid iteration.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _read_json_file(self, path: Path):
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _read_request_json(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if content_length <= 0:
            return None
        raw = self.rfile.read(content_length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def _normalize_post_id(self, value: object) -> str:
        text = str(value or "").strip()
        if text.startswith("post:"):
            text = text.split(":", 1)[1].strip()
        return text if text.startswith("post") else ""

    def _post_forum_map(self) -> dict[str, set[str]]:
        posts = self._read_json_file(POSTS_PATH)
        mapping: dict[str, set[str]] = {}
        if isinstance(posts, list):
            for post in posts:
                if not isinstance(post, dict):
                    continue
                post_id = self._normalize_post_id(post.get("post_id"))
                forum_id = str(post.get("forum_id") or "").strip()
                if not post_id or not forum_id:
                    continue
                mapping.setdefault(post_id, set()).add(forum_id)
        return mapping

    def _favorite_entries(self) -> list[dict]:
        data = self._read_json_file(FAVORITES_PATH)
        entries: list[dict] = []
        post_forum_map = None

        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    post_id = self._normalize_post_id(item.get("post_id") or item.get("key"))
                    forum_id = str(item.get("forum_id") or "").strip()
                    if post_id:
                        entries.append({"post_id": post_id, "forum_id": forum_id or "unknown"})
                else:
                    post_id = self._normalize_post_id(item)
                    if post_id:
                        entries.append({"post_id": post_id, "forum_id": ""})

        elif isinstance(data, dict):
            if isinstance(data.get("favorite_entries"), list):
                for item in data["favorite_entries"]:
                    if not isinstance(item, dict):
                        continue
                    post_id = self._normalize_post_id(item.get("post_id") or item.get("key"))
                    forum_id = str(item.get("forum_id") or "").strip()
                    if post_id:
                        entries.append({"post_id": post_id, "forum_id": forum_id or "unknown"})
            elif isinstance(data.get("favorite_keys"), list):
                for item in data["favorite_keys"]:
                    post_id = self._normalize_post_id(item)
                    if post_id:
                        entries.append({"post_id": post_id, "forum_id": ""})
            elif isinstance(data.get("favorites"), list):
                for item in data["favorites"]:
                    if isinstance(item, dict):
                        post_id = self._normalize_post_id(item.get("key"))
                        if post_id:
                            entries.append({"post_id": post_id, "forum_id": ""})

        # Backfill forum_id where missing.
        post_forum_map = post_forum_map or self._post_forum_map()
        normalized: list[dict] = []
        seen = set()
        for item in entries:
            post_id = self._normalize_post_id(item.get("post_id"))
            forum_id = str(item.get("forum_id") or "").strip()
            if not forum_id:
                forums = post_forum_map.get(post_id, set())
                forum_id = sorted(forums)[0] if len(forums) == 1 else "unknown"
            key = f"{forum_id}::{post_id}"
            if not post_id or key in seen:
                continue
            seen.add(key)
            normalized.append({"post_id": post_id, "forum_id": forum_id})

        return normalized

    def _write_favorites(self, entries: list[dict]) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        FAVORITES_PATH.write_text(
            json.dumps(entries, indent=2, ensure_ascii=True),
            encoding="utf-8",
        )

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/posts":
            data = self._read_json_file(POSTS_PATH)
            if data is None:
                return self._send_json({"posts": [], "error": "posts file missing or invalid"})
            if not isinstance(data, list):
                return self._send_json({"posts": [], "error": "posts file is not a list"})
            params = parse_qs(parsed.query)
            forum_filter = (params.get("forumid") or [""])[0].strip()
            user_filter = (params.get("user") or [""])[0].strip()
            if forum_filter or user_filter:
                filtered = []
                for post in data:
                    if not isinstance(post, dict):
                        continue
                    if forum_filter and str(post.get("forum_id") or "") != forum_filter:
                        continue
                    if user_filter and str(post.get("user") or "") != user_filter:
                        continue
                    filtered.append(post)
                return self._send_json({"posts": filtered})
            return self._send_json({"posts": data})
        if parsed.path == "/api/status":
            data = self._read_json_file(STATUS_PATH)
            if data is None:
                return self._send_json({"status": None, "error": "status file missing or invalid"})
            if not isinstance(data, dict):
                return self._send_json({"status": None, "error": "status file is not an object"})
            params = parse_qs(parsed.query)
            forum_filter = (params.get("forumid") or [""])[0].strip()
            user_filter = (params.get("user") or [""])[0].strip()
            if forum_filter and user_filter:
                forum_entry = data.get(forum_filter, {})
                users = forum_entry.get("users", {}) if isinstance(forum_entry, dict) else {}
                status = users.get(user_filter) if isinstance(users, dict) else None
                return self._send_json({"status": status or None})
            return self._send_json({"status": data})
        if parsed.path == "/api/meta":
            status = self._read_json_file(STATUS_PATH)
            forums: list[str] = []
            users_by_forum: dict[str, list[str]] = {}
            if isinstance(status, dict):
                for forum_id, entry in status.items():
                    if forum_id == "updated_utc":
                        continue
                    if not isinstance(entry, dict):
                        continue
                    forums.append(forum_id)
                    users = entry.get("users", {})
                    if isinstance(users, dict):
                        users_by_forum[forum_id] = sorted(users.keys())
            forums = sorted(set(forums))
            return self._send_json({"forums": forums, "users_by_forum": users_by_forum})
        if parsed.path == "/api/favorites":
            entries = self._favorite_entries()
            return self._send_json(
                {
                    "favorite_entries": entries,
                    "favorite_post_ids": [e["post_id"] for e in entries],
                    "favorite_keys": [f"forum:{e['forum_id']}|post:{e['post_id']}" for e in entries],
                    "count": len(entries),
                }
            )
        if parsed.path == "/healthz":
            return self._send_json({"ok": True}, status=HTTPStatus.OK)
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/favorites/toggle":
            return self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

        body = self._read_request_json()
        if not isinstance(body, dict):
            return self._send_json({"error": "invalid json body"}, status=HTTPStatus.BAD_REQUEST)

        post_id = self._normalize_post_id(body.get("post_id") or body.get("key"))
        forum_id = str(body.get("forum_id") or "").strip()
        if not post_id:
            return self._send_json({"error": "missing post_id"}, status=HTTPStatus.BAD_REQUEST)
        if not forum_id:
            return self._send_json({"error": "missing forum_id"}, status=HTTPStatus.BAD_REQUEST)

        entries = self._favorite_entries()
        key = f"{forum_id}::{post_id}"
        existing_keys = {f"{e.get('forum_id')}::{e.get('post_id')}" for e in entries}

        if key in existing_keys:
            entries = [e for e in entries if f"{e.get('forum_id')}::{e.get('post_id')}" != key]
            favorited = False
        else:
            entries.append({"post_id": post_id, "forum_id": forum_id})
            favorited = True

        self._write_favorites(entries)
        return self._send_json(
            {
                "ok": True,
                "favorited": favorited,
                "favorite_entries": entries,
                "favorite_post_ids": [e["post_id"] for e in entries],
                "favorite_keys": [f"forum:{e['forum_id']}|post:{e['post_id']}" for e in entries],
                "favorites_count": len(entries),
            }
        )


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Local viewer for SMG scraped posts.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    args = parser.parse_args()

    VIEWER_DIR.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer((args.host, args.port), ViewerHandler)
    print(f"Serving viewer on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
