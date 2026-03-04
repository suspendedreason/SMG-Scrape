const state = {
  posts: [],
  threads: [],
  selectedThreadId: null,
  filterText: "",
  postSearch: "",
  threadSort: "count",
  starredOnly: false,
  forumFilter: "",
  forumOptions: [],
  mobilePane: "threads",
  favoritePostIds: new Set(),
  status: null,
};

const els = {
  threadList: document.getElementById("thread-list"),
  threadMeta: document.getElementById("thread-meta"),
  postList: document.getElementById("post-list"),
  statusPill: document.getElementById("status-pill"),
  threadFilter: document.getElementById("thread-filter"),
  postSearch: document.getElementById("post-search"),
  forumFilter: document.getElementById("forum-filter"),
  threadSort: document.getElementById("thread-sort"),
  starredOnly: document.getElementById("starred-only"),
  showThreadsBtn: document.getElementById("show-threads"),
  showCommentsBtn: document.getElementById("show-comments"),
};

function isMobileView() {
  return window.matchMedia("(max-width: 1200px)").matches;
}

function toThreadTitle(post) {
  return (
    post.thread_subject ||
    post.post_subject ||
    `Thread ${post.thread_id || "unknown"}`
  );
}

function displayThreadTitle(title) {
  return String(title || "")
    .replace(/\s*-\s*The Something Awful Forums\s*$/i, "")
    .trim();
}

function byThread(posts) {
  const map = new Map();
  for (const post of posts) {
    const forumId = String(post.forum_id || "unknown");
    const threadId = String(post.thread_id || "unknown");
    const key = `${forumId}::${threadId}`;
    if (!map.has(key)) {
      map.set(key, {
        key,
        forumId,
        threadId,
        title: toThreadTitle(post),
        posts: [],
      });
    }
    map.get(key).posts.push(post);
  }

  const threads = Array.from(map.values());
  for (const thread of threads) {
    thread.posts.sort((a, b) => {
      const ap = Number(a.page_number || 0);
      const bp = Number(b.page_number || 0);
      if (ap !== bp) return ap - bp;
      const ad = String(a.post_date || "");
      const bd = String(b.post_date || "");
      return ad.localeCompare(bd);
    });
  }

  threads.sort(
    (a, b) => b.posts.length - a.posts.length || a.title.localeCompare(b.title),
  );
  return threads;
}

function parsePostDateToTs(raw) {
  const text = String(raw || "")
    .replace(/^#\s*\?\s*/i, "")
    .trim()
    .replace(/\s+/g, " ");
  if (!text) return null;
  const ts = Date.parse(text);
  return Number.isNaN(ts) ? null : ts;
}

function threadEarliestTs(thread) {
  let best = null;
  for (const post of thread.posts) {
    const ts = parsePostDateToTs(post.post_date);
    if (ts == null) continue;
    if (best == null || ts < best) best = ts;
  }
  return best;
}

function safeText(value) {
  return value == null ? "" : String(value);
}

function normalizeForSearch(value) {
  return String(value || "").toLowerCase();
}

function favoritePostId(post) {
  const id = String(post.post_id || "").trim();
  return id || null;
}

function favoriteKey(post) {
  const forumId = String(post.forum_id || "").trim();
  const postId = favoritePostId(post);
  if (!forumId || !postId) return "";
  return `forum:${forumId}|post:${postId}`;
}

function normalizeFavoriteKey(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  if (raw.includes("|post:") && raw.startsWith("forum:")) {
    return raw;
  }
  let id = raw;
  if (id.startsWith("post:")) {
    id = id.slice(5).trim();
  }
  return id.startsWith("post") ? `forum:unknown|post:${id}` : "";
}

function isFavorite(post) {
  const key = favoriteKey(post);
  return Boolean(key && state.favoritePostIds.has(key));
}

function postMatchesSearch(post, query) {
  if (!query) return true;
  const haystack =
    normalizeForSearch(post.content_text) +
    " " +
    normalizeForSearch(post.post_subject) +
    " " +
    normalizeForSearch(post.thread_subject);
  return haystack.includes(query);
}

function getVisibleThreads() {
  const threadFilter = state.filterText.trim().toLowerCase();
  const postQuery = state.postSearch.trim().toLowerCase();
  const starredOnly = state.starredOnly;

  const visible = state.threads
    .map((thread) => {
      const matchingPosts = thread.posts.filter((p) => {
        if (starredOnly && !isFavorite(p)) return false;
        if (postQuery && !postMatchesSearch(p, postQuery)) return false;
        return true;
      });
      return { ...thread, matchingPosts };
    })
    .filter((thread) => thread.matchingPosts.length > 0)
    .filter((thread) => {
      if (!threadFilter) return true;
      return (
        thread.title.toLowerCase().includes(threadFilter) ||
        thread.threadId.toLowerCase().includes(threadFilter) ||
        thread.forumId.toLowerCase().includes(threadFilter)
      );
    });

  if (state.threadSort === "title") {
    visible.sort((a, b) => displayThreadTitle(a.title).localeCompare(displayThreadTitle(b.title)));
  } else if (state.threadSort === "earliest") {
    visible.sort((a, b) => {
      const ta = threadEarliestTs(a);
      const tb = threadEarliestTs(b);
      if (ta == null && tb == null) return displayThreadTitle(a.title).localeCompare(displayThreadTitle(b.title));
      if (ta == null) return 1;
      if (tb == null) return -1;
      return ta - tb || displayThreadTitle(a.title).localeCompare(displayThreadTitle(b.title));
    });
  } else {
    visible.sort(
      (a, b) =>
        b.matchingPosts.length - a.matchingPosts.length ||
        displayThreadTitle(a.title).localeCompare(displayThreadTitle(b.title)),
    );
  }

  return visible;
}

function renderStatus() {
  const status = state.status;
  if (!status) {
    els.statusPill.textContent = `Posts: ${state.posts.length}`;
    return;
  }
  let active = null;
  if (status.current_phase) {
    active = status;
  } else if (state.forumFilter && status[state.forumFilter]) {
    const forumEntry = status[state.forumFilter];
    const users = forumEntry && forumEntry.users;
    if (users && typeof users === "object") {
      const keys = Object.keys(users);
      if (keys.length === 1) {
        active = users[keys[0]] && users[keys[0]].latest;
      } else if (keys.length > 1) {
        active = users[keys[0]] && users[keys[0]].latest;
      }
    }
  }

  if (!active) {
    const forumLabel = state.forumFilter ? `Forum ${state.forumFilter}` : "All forums";
    els.statusPill.textContent = `${forumLabel} | Posts: ${state.posts.length} | Starred: ${state.favoritePostIds.size}`;
    return;
  }

  const phase = safeText(active.current_phase || "unknown").toUpperCase();
  const count = Number(active.posts_found || active.supermechagodzilla_posts_found || 0);
  const done = Number(active.current_thread_index || 0);
  const total = Number(active.threads_total || 0);
  const forumLabel = state.forumFilter ? `Forum ${state.forumFilter}` : "All forums";
  els.statusPill.textContent = `${forumLabel} | ${phase} | ${done}/${total} threads scraped | Posts located: ${count} | Starred: ${state.favoritePostIds.size}`;
}

function renderThreads() {
  const visibleThreads = getVisibleThreads();
  const postQuery = state.postSearch.trim().toLowerCase();

  if (!visibleThreads.length) {
    els.threadList.innerHTML = `<li class="empty">No threads match your filter/search.</li>`;
    return;
  }

  if (
    state.selectedThreadId &&
    !visibleThreads.some((thread) => thread.key === state.selectedThreadId)
  ) {
    state.selectedThreadId = visibleThreads[0]?.key || null;
  }

  els.threadList.innerHTML = visibleThreads
    .map((thread) => {
      const active = thread.key === state.selectedThreadId ? "active" : "";
      const shown = thread.matchingPosts.length;
      const total = thread.posts.length;
      const sub = postQuery
        ? `Forum ${thread.forumId} · Thread ${thread.threadId} · ${shown}/${total} matched`
        : `Forum ${thread.forumId} · Thread ${thread.threadId} · ${total} posts`;
      return `
        <li>
          <button class="thread-item ${active}" data-thread-key="${thread.key}">
            <span class="thread-title">${escapeHtml(displayThreadTitle(thread.title))}</span>
            <span class="thread-sub">${sub}</span>
          </button>
        </li>
      `;
    })
    .join("");

  els.threadList.querySelectorAll(".thread-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedThreadId = btn.dataset.threadKey;
      if (isMobileView()) {
        state.mobilePane = "comments";
      }
      render();
    });
  });
}

function renderThreadView() {
  const thread = state.threads.find(
    (t) => t.key === state.selectedThreadId,
  );
  const postQuery = state.postSearch.trim().toLowerCase();
  const starredOnly = state.starredOnly;

  if (!thread) {
    els.threadMeta.innerHTML = `
      <h2>Select a thread</h2>
      <p>Choose any thread on the left to view all SMG posts inside it.</p>
    `;
    els.postList.innerHTML = "";
    return;
  }

  const postsToShow = thread.posts.filter((p) => {
    if (starredOnly && !isFavorite(p)) return false;
    if (postQuery && !postMatchesSearch(p, postQuery)) return false;
    return true;
  });

  let metaLine = `Forum ${escapeHtml(thread.forumId)} · Thread ${escapeHtml(thread.threadId)} · ${thread.posts.length} posts`;
  if (starredOnly && postQuery) {
    metaLine = `Forum ${escapeHtml(thread.forumId)} · Thread ${escapeHtml(thread.threadId)} · ${postsToShow.length}/${thread.posts.length} starred+matched`;
  } else if (starredOnly) {
    metaLine = `Forum ${escapeHtml(thread.forumId)} · Thread ${escapeHtml(thread.threadId)} · ${postsToShow.length}/${thread.posts.length} starred`;
  } else if (postQuery) {
    metaLine = `Forum ${escapeHtml(thread.forumId)} · Thread ${escapeHtml(thread.threadId)} · ${postsToShow.length}/${thread.posts.length} matched comments`;
  }

  els.threadMeta.innerHTML = `
    <h2>${escapeHtml(displayThreadTitle(thread.title))}</h2>
    <p>${metaLine}</p>
  `;

  if (!postsToShow.length) {
    els.postList.innerHTML = `<div class="empty">No comments in this thread match your current filters.</div>`;
    return;
  }

  els.postList.innerHTML = postsToShow
    .map((post) => {
      const rawDate = String(post.post_date || "");
      const date = escapeHtml(rawDate ? rawDate.slice(3) : "(no date)");
      const url = escapeHtml(post.post_url || "");
      const bodyHtml = sanitizePostHtml(post.content_html || "");
      const bodyText = escapeHtml(post.content_text || "");
      const favored = isFavorite(post);
      const favId = favoritePostId(post);
      const favAttr = favId ? `data-post-id="${escapeHtml(favId)}"` : "";
      const favoredAttr = favored ? `data-favorited="true"` : `data-favorited="false"`;
      return `
        <article class="post">
          <header class="post-head">
            <div class="post-date">${date}</div>
            <div class="post-actions">
              <button class="fav-btn ${favored ? "is-favorite" : ""}" ${favAttr} ${favoredAttr} ${favId ? "" : "disabled"} title="${favId ? (favored ? "Unstar comment" : "Star comment") : "No post id available"}" aria-label="${favId ? (favored ? "Unstar comment" : "Star comment") : "No post id available"}">${favored ? "★" : "☆"}</button>
              ${url ? `<a class="post-link" href="${url}" target="_blank" rel="noreferrer">Open on SA</a>` : ""}
            </div>
          </header>
          <div class="post-body">${bodyHtml || bodyText}</div>
        </article>
      `;
    })
    .join("");

  els.postList.querySelectorAll(".fav-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = String(btn.dataset.postId || "").trim();
      if (!id) return;
      const post = postsToShow.find((p) => favoritePostId(p) === id);
      if (!post) return;
      await toggleFavorite(post);
    });
  });
}

function render() {
  const mobilePane = isMobileView() ? state.mobilePane : "both";
  document.body.dataset.mobilePane = mobilePane;
  if (els.showThreadsBtn && els.showCommentsBtn) {
    els.showThreadsBtn.classList.toggle("is-active", mobilePane !== "comments");
    els.showCommentsBtn.classList.toggle("is-active", mobilePane === "comments");
  }
  renderStatus();
  renderThreads();
  renderThreadView();
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function sanitizePostHtml(raw) {
  if (!raw) return "";
  const parser = new DOMParser();
  const doc = parser.parseFromString(`<div>${raw}</div>`, "text/html");
  const root = doc.body.firstElementChild;
  if (!root) return "";

  const blocked = [
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "link",
    "meta",
  ];
  for (const selector of blocked) {
    root.querySelectorAll(selector).forEach((el) => el.remove());
  }

  root.querySelectorAll("p.editedby").forEach((el) => el.remove());

  root.querySelectorAll("*").forEach((el) => {
    for (const attr of [...el.attributes]) {
      const name = attr.name.toLowerCase();
      const value = String(attr.value || "");
      if (name.startsWith("on")) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (
        (name === "href" || name === "src") &&
        value.trim().toLowerCase().startsWith("javascript:")
      ) {
        el.removeAttribute(attr.name);
      }
    }
  });

  const comments = doc.createTreeWalker(root, NodeFilter.SHOW_COMMENT);
  const toRemove = [];
  let node = comments.nextNode();
  while (node) {
    toRemove.push(node);
    node = comments.nextNode();
  }
  toRemove.forEach((n) => n.parentNode && n.parentNode.removeChild(n));

  root.querySelectorAll("br + br + br").forEach((el) => el.remove());

  const postBody = root.querySelector("td.postbody, .postbody, div.postbody");
  return (postBody || root).innerHTML.trim();
}

function hasActiveTextSelection() {
  const sel = window.getSelection ? window.getSelection() : null;
  if (!sel) return false;
  return !sel.isCollapsed && String(sel).trim().length > 0;
}

async function fetchJson(path) {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function postJson(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function setFavorites(ids) {
  const arr = Array.isArray(ids) ? ids : [];
  state.favoritePostIds = new Set(arr.map((item) => normalizeFavoriteKey(item)).filter(Boolean));
}

function setFavoriteEntries(entries) {
  const arr = Array.isArray(entries) ? entries : [];
  const keys = arr
    .map((entry) => {
      if (!entry || typeof entry !== "object") return "";
      const forumId = String(entry.forum_id || "").trim() || "unknown";
      const postId = String(entry.post_id || "").trim();
      if (!forumId || !postId) return "";
      return `forum:${forumId}|post:${postId}`;
    })
    .filter(Boolean);
  state.favoritePostIds = new Set(keys);
}

async function toggleFavorite(post) {
  try {
    const id = favoritePostId(post);
    if (!id) return;
    const forumId = String(post.forum_id || "").trim();
    if (!forumId) return;
    const payload = { post_id: id, forum_id: forumId };
    await postJson("/api/favorites/toggle", payload);
    const favoritesResp = await fetchJson("/api/favorites");
    if (Array.isArray(favoritesResp.favorite_entries)) {
      setFavoriteEntries(favoritesResp.favorite_entries);
    } else {
      setFavorites(favoritesResp.favorite_keys || favoritesResp.favorite_post_ids || []);
    }
    render();
  } catch (err) {
    els.statusPill.textContent = "Error saving favorite";
  }
}

function updateForumOptions(forums) {
  const list = Array.isArray(forums) ? forums : [];
  const unique = Array.from(new Set(list.map((f) => String(f)))).sort();
  state.forumOptions = unique;
  if (!els.forumFilter) return;
  const current = state.forumFilter;
  const options = ['<option value="">All forums</option>'];
  for (const forumId of unique) {
    const selected = forumId === current ? "selected" : "";
    options.push(`<option value="${escapeHtml(forumId)}" ${selected}>Forum ${escapeHtml(forumId)}</option>`);
  }
  els.forumFilter.innerHTML = options.join("");
}

async function refresh() {
  try {
    if (hasActiveTextSelection()) {
      return;
    }
    const [postsResp, statusResp, favoritesResp, metaResp] = await Promise.all([
      fetchJson("/api/posts"),
      fetchJson("/api/status"),
      fetchJson("/api/favorites"),
      fetchJson("/api/meta"),
    ]);
    const posts = Array.isArray(postsResp.posts) ? postsResp.posts : [];
    const forumFilter = state.forumFilter.trim();
    state.posts = forumFilter
      ? posts.filter((p) => String(p.forum_id || "") === forumFilter)
      : posts;
    state.threads = byThread(state.posts);
    state.status = statusResp.status || null;
    if (Array.isArray(favoritesResp.favorite_entries)) {
      setFavoriteEntries(favoritesResp.favorite_entries);
    } else {
      setFavorites(favoritesResp.favorite_keys || favoritesResp.favorite_post_ids || []);
    }
    updateForumOptions(metaResp.forums || []);
    if (!state.selectedThreadId && state.threads.length > 0) {
      state.selectedThreadId = state.threads[0].key;
    }
    render();
  } catch (err) {
    els.statusPill.textContent = `Error loading data`;
  }
}

els.threadFilter.addEventListener("input", (evt) => {
  state.filterText = evt.target.value || "";
  render();
});

if (els.postSearch) {
  els.postSearch.addEventListener("input", (evt) => {
    state.postSearch = evt.target.value || "";
    render();
  });
}

if (els.forumFilter) {
  els.forumFilter.addEventListener("change", (evt) => {
    state.forumFilter = String(evt.target.value || "");
    state.selectedThreadId = null;
    refresh();
  });
}

if (els.threadSort) {
  els.threadSort.addEventListener("change", (evt) => {
    state.threadSort = String(evt.target.value || "count");
    render();
  });
}

if (els.starredOnly) {
  els.starredOnly.addEventListener("change", (evt) => {
    state.starredOnly = Boolean(evt.target.checked);
    render();
  });
}

if (els.showThreadsBtn) {
  els.showThreadsBtn.addEventListener("click", () => {
    state.mobilePane = "threads";
    render();
  });
}

if (els.showCommentsBtn) {
  els.showCommentsBtn.addEventListener("click", () => {
    state.mobilePane = "comments";
    render();
  });
}

window.addEventListener("resize", () => {
  render();
});

refresh();
setInterval(() => {
  if (hasActiveTextSelection()) return;
  refresh();
}, 10000);
