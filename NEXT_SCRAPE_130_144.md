# Next Scrape Runbook: Forums 130 and 144

Goal: discover thread IDs (current + archives) and scrape only the target user's posts for each forum, with consolidated outputs.

## Preconditions

- Let any current scrapes finish first.
- Keep valid auth in `SAScraper/config.ini` (`cookie_header` preferred, or username/password).
- Use the project venv Python (`./.venv/bin/python`).
- Outputs now live under `data/`.

## 1) Discover thread IDs per forum

Run once per forum:

```bash
./.venv/bin/python discover_forum151_threads.py --forumid 130 --data-dir data
./.venv/bin/python discover_forum151_threads.py --forumid 144 --data-dir data
```

Default outputs created per forum (under `data/forums/<forumid>/threads/`):

- `thread_ids_base.txt`
- `thread_ids_all_discovered.txt`
- `thread_ids_all_discovered.json`
- `thread_ids_new_discovered.txt`
- `thread_discovery_status.json`
- `thread_discovery_errors.log`

## 2) Build complete canonical thread-id lists

This consolidates base + discovered + new into one canonical list per forum:

```bash
./.venv/bin/python finalize_forum151_dataset.py \
  --forumid 130 \
  --user SuperMechaGodzilla \
  --user-id 118075 \
  --data-dir data

./.venv/bin/python finalize_forum151_dataset.py \
  --forumid 144 \
  --user SuperMechaGodzilla \
  --user-id 118075 \
  --data-dir data
```

Note: these commands also normalize/dedupe posts files if they exist. If not, they produce empty post outputs.

## 3) Scrape SMG-only posts per forum

Run one forum at a time (recommended). Now requires `--forumid` and `--user` or `--user-id`:

```bash
./.venv/bin/python scrape_smg_bs4.py \
  --resume \
  --forumid 130 \
  --user SuperMechaGodzilla \
  --user-id 118075 \
  --data-dir data

./.venv/bin/python scrape_smg_bs4.py \
  --resume \
  --forumid 144 \
  --user SuperMechaGodzilla \
  --user-id 118075 \
  --data-dir data
```

## 4) Optional merge after both scrapes

Consolidation is automatic: global outputs are written to `data/posts.json`, `data/posts_by_subject.json`, and `data/posts_by_subject.md`.
