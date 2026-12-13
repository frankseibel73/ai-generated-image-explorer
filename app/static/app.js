"use strict";

const $ = (id) => document.getElementById(id);
const GAP = 8;

const state = {
  folders: [],
  folderId: localStorage.getItem("folder") || null,
  images: [],          // sorted list currently shown
  tiles: [],           // DOM tiles, same order as images
  index: -1,           // image open in the viewer
  sort: localStorage.getItem("sort") || "newest",
  thumbWidth: Number(localStorage.getItem("thumbWidth")) || 220,
  config: { roots: [], restricted: false },
  browsePath: "",
  metaToken: 0,
};

// ---- API ------------------------------------------------------------------------------------

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

const enc = encodeURIComponent;
const imageUrl = (img) => `/api/folders/${enc(state.folderId)}/image/${enc(img.name)}?v=${img.v}`;
const thumbUrl = (img) => `/api/folders/${enc(state.folderId)}/thumb/${enc(img.name)}?v=${img.v}`;
const metaUrl = (img) => `/api/folders/${enc(state.folderId)}/meta/${enc(img.name)}?v=${img.v}`;

function svg(name) {
  return `<svg><use href="#i-${name}"/></svg>`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove("show"), 1800);
}

// ---- Sidebar --------------------------------------------------------------------------------

function setCollapsed(collapsed) {
  $("app").classList.toggle("collapsed", collapsed);
  $("btnToggleSidebar").setAttribute("aria-expanded", String(!collapsed));
  localStorage.setItem("collapsed", collapsed ? "1" : "");
}

async function loadFolders() {
  state.folders = await api("/api/folders");
  renderFolderList();
  if (!state.folders.some((f) => f.id === state.folderId)) {
    state.folderId = state.folders[0]?.id || null;
  }
  await selectFolder(state.folderId);
}

function renderFolderList() {
  const list = $("folderList");
  if (!state.folders.length) {
    list.innerHTML = `<div class="none">No folders yet.<br><button type="button" data-open-settings>Add one in Settings</button></div>`;
    return;
  }
  list.innerHTML = state.folders.map((f) => `
    <button class="nav-item${f.id === state.folderId ? " active" : ""}${f.exists ? "" : " missing"}"
            data-id="${f.id}" title="${escapeHtml(f.path)}${f.exists ? "" : " (not found)"}">
      ${svg("folder")}<span class="label">${escapeHtml(f.name)}</span>
    </button>`).join("");
}

$("folderList").addEventListener("click", (e) => {
  if (e.target.closest("[data-open-settings]")) return openSettings();
  const item = e.target.closest(".nav-item");
  if (item && item.dataset.id !== state.folderId) selectFolder(item.dataset.id);
});

// ---- Grid -----------------------------------------------------------------------------------

async function selectFolder(id) {
  state.folderId = id;
  localStorage.setItem("folder", id || "");
  renderFolderList();
  const folder = state.folders.find((f) => f.id === id);
  $("folderTitle").textContent = folder ? folder.name : "No folder selected";
  $("folderTitle").title = folder ? folder.path : "";
  $("imageCount").textContent = "";
  state.images = [];
  renderGrid();
  if (!folder) return showEmpty(`Add a folder of images in <button type="button" data-open-settings>Settings</button> to get started.`);
  showEmpty("Loading…");
  try {
    const images = await api(`/api/folders/${enc(id)}/images`);
    if (state.folderId !== id) return; // switched folder while loading
    state.images = sortImages(images);
    renderGrid();
    $("scroller").scrollTop = 0;
  } catch (err) {
    showEmpty(escapeHtml(err.message));
  }
}

async function refresh() {
  if (!state.folderId) return loadFolders();
  const top = $("scroller").scrollTop;
  try {
    state.images = sortImages(await api(`/api/folders/${enc(state.folderId)}/images`));
    renderGrid();
    $("scroller").scrollTop = top;
    toast(`${state.images.length} images`);
  } catch (err) {
    toast(err.message);
  }
}

function sortImages(images) {
  const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });
  const sorters = {
    newest: (a, b) => b.mtime - a.mtime || byName(a, b),
    oldest: (a, b) => a.mtime - b.mtime || byName(a, b),
    name: byName,
    "name-desc": (a, b) => byName(b, a),
  };
  return images.slice().sort(sorters[state.sort] || sorters.newest);
}

function showEmpty(html) {
  $("empty").innerHTML = html;
  $("empty").hidden = false;
}

function renderGrid() {
  const grid = $("grid");
  grid.textContent = "";
  state.tiles = state.images.map((img, i) => {
    const tile = document.createElement("div");
    tile.className = "tile";
    tile.tabIndex = 0;
    tile.dataset.index = i;
    tile.title = img.name;
    const el = document.createElement("img");
    el.loading = "lazy";
    el.decoding = "async";
    el.alt = img.name;
    el.draggable = false;
    el.addEventListener("load", () => el.classList.add("loaded"), { once: true });
    el.src = thumbUrl(img);
    const btn = document.createElement("button");
    btn.className = "open-btn";
    btn.type = "button";
    btn.title = "Open";
    btn.setAttribute("aria-label", `Open ${img.name}`);
    btn.innerHTML = svg("open");
    tile.append(el, btn);
    return tile;
  });
  grid.append(...state.tiles);
  $("imageCount").textContent = state.folderId && state.images.length
    ? `${state.images.length} image${state.images.length === 1 ? "" : "s"}` : "";
  if (state.folderId && !state.images.length) showEmpty("No images in this folder.");
  else if (state.images.length) $("empty").hidden = true;
  layout();
}

// Masonry: as many columns as fit, each image keeps its aspect ratio and goes in the shortest column.
function layout() {
  const grid = $("grid");
  const width = grid.clientWidth;
  if (!width || !state.tiles.length) {
    grid.style.height = "0px";
    return;
  }
  const columns = Math.max(1, Math.floor((width + GAP) / (state.thumbWidth + GAP)));
  const colWidth = (width - GAP * (columns - 1)) / columns;
  const heights = new Array(columns).fill(0);
  state.images.forEach((img, i) => {
    let col = 0;
    for (let c = 1; c < columns; c++) if (heights[c] < heights[col] - 1) col = c;
    const height = Math.round(colWidth * (img.h / img.w || 1));
    const tile = state.tiles[i];
    tile.style.width = `${colWidth}px`;
    tile.style.height = `${height}px`;
    tile.style.transform = `translate(${col * (colWidth + GAP)}px, ${heights[col]}px)`;
    heights[col] += height + GAP;
  });
  grid.style.height = `${Math.max(...heights)}px`;
}

let lastWidth = 0;
new ResizeObserver(() => {
  const width = $("grid").clientWidth;
  if (width !== lastWidth) {
    lastWidth = width;
    requestAnimationFrame(layout);
  }
}).observe($("scroller"));

$("grid").addEventListener("click", (e) => {
  const btn = e.target.closest(".open-btn");
  if (btn) openViewer(Number(btn.parentElement.dataset.index));
});
$("grid").addEventListener("dblclick", (e) => {
  const tile = e.target.closest(".tile");
  if (tile) openViewer(Number(tile.dataset.index));
});
$("grid").addEventListener("keydown", (e) => {
  const tile = e.target.closest(".tile");
  if (tile && e.target === tile && e.key === "Enter") openViewer(Number(tile.dataset.index));
});
$("empty").addEventListener("click", (e) => {
  if (e.target.closest("[data-open-settings]")) openSettings();
});

$("sort").addEventListener("change", (e) => {
  state.sort = e.target.value;
  localStorage.setItem("sort", state.sort);
  state.images = sortImages(state.images);
  renderGrid();
});
$("thumbSize").addEventListener("input", (e) => {
  state.thumbWidth = Number(e.target.value);
  localStorage.setItem("thumbWidth", state.thumbWidth);
  layout();
});
$("btnRefresh").addEventListener("click", refresh);
$("btnToggleSidebar").addEventListener("click", () => setCollapsed(true));
$("btnExpandSidebar").addEventListener("click", () => setCollapsed(false));
$("btnSettings").addEventListener("click", openSettings);

// ---- Viewer ---------------------------------------------------------------------------------

function openViewer(index) {
  if (!state.images.length) return;
  $("viewer").hidden = false;
  document.body.style.overflow = "hidden";
  show(index);
  $("viewerClose").focus();
}

function closeViewer() {
  if ($("viewer").hidden) return;
  $("viewer").hidden = true;
  document.body.style.overflow = "";
  $("viewerImg").removeAttribute("src");
  const tile = state.tiles[state.index];
  if (tile) {
    tile.scrollIntoView({ block: "nearest" });
    tile.focus({ preventScroll: true });
  }
}

function step(delta) {
  const n = state.images.length;
  if (n) show((state.index + delta + n) % n); // wraps first <-> last
}

function show(index) {
  state.index = index;
  const img = state.images[index];
  const el = $("viewerImg");
  $("viewerSpinner").hidden = false;
  el.style.visibility = "hidden";
  el.onload = el.onerror = () => {
    $("viewerSpinner").hidden = true;
    el.style.visibility = "";
  };
  el.src = imageUrl(img);
  el.alt = img.name;

  const n = state.images.length;
  for (const i of [index + 1, index - 1]) new Image().src = imageUrl(state.images[(i + n) % n]); // preload neighbours

  $("infoName").textContent = img.name;
  $("infoSub").textContent = `${index + 1} of ${n} · ${img.w} × ${img.h} · ${formatSize(img.size)} · ${new Date(img.mtime * 1000).toLocaleString()}`;
  $("infoDownload").href = imageUrl(img);
  $("infoDownload").setAttribute("download", img.name);
  $("infoBody").innerHTML = `<p class="no-meta">Reading metadata…</p>`;
  loadMeta(img);
}

async function loadMeta(img) {
  const token = ++state.metaToken;
  let meta;
  try {
    meta = await api(metaUrl(img));
  } catch (err) {
    meta = { error: err.message, settings: {}, raw: {} };
  }
  if (token !== state.metaToken) return; // user moved on
  const parts = [];
  if (meta.prompt) parts.push(textSection("Prompt", meta.prompt));
  if (meta.negative) parts.push(textSection("Negative prompt", meta.negative, "negative"));
  if (!meta.prompt && !meta.negative) {
    parts.push(`<p class="no-meta">${meta.error ? "Couldn't read metadata: " + escapeHtml(meta.error) : "No prompt found in this image's metadata."}</p>`);
  }
  const settings = Object.entries(meta.settings || {}).filter(([, v]) => String(v).trim());
  if (settings.length) {
    parts.push(`<div class="section"><div class="section-head"><h4>Settings</h4></div><table class="settings-table">${
      settings.map(([k, v]) => `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(v)}</td></tr>`).join("")}</table></div>`);
  }
  const raw = Object.entries(meta.raw || {});
  if (raw.length) {
    parts.push(`<details class="raw"><summary>Raw metadata (${raw.length})</summary>${
      raw.map(([k, v]) => `<div class="section"><div class="section-head"><h4>${escapeHtml(k)}</h4></div><pre class="prompt">${escapeHtml(prettyJson(v))}</pre></div>`).join("")}</details>`);
  }
  $("infoBody").innerHTML = parts.join("");
}

function textSection(title, text, cls = "") {
  return `<div class="section"><div class="section-head"><h4>${title}</h4>
    <button class="copy-btn" type="button" data-copy="${escapeHtml(text)}">${svg("copy")}Copy</button></div>
    <pre class="prompt ${cls}">${escapeHtml(text)}</pre></div>`;
}

function prettyJson(value) {
  if (!/^\s*[{[]/.test(value)) return value;
  try { return JSON.stringify(JSON.parse(value), null, 2); } catch { return value; }
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

$("infoBody").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  try {
    await navigator.clipboard.writeText(btn.dataset.copy);
    toast("Copied");
  } catch {
    toast("Copy not available (needs https or localhost)");
  }
});

$("viewerClose").addEventListener("click", closeViewer);
$("viewerPrev").addEventListener("click", () => step(-1));
$("viewerNext").addEventListener("click", () => step(1));
$("stage").addEventListener("click", (e) => {
  if (e.target === $("stage")) closeViewer(); // click on the empty backdrop
});

// ---- Settings -------------------------------------------------------------------------------

function openSettings() {
  $("settings").hidden = false;
  $("settingsError").textContent = "";
  renderSettingsFolders();
  browse(state.browsePath);
  $("addPath").focus();
}

function closeSettings() {
  $("settings").hidden = true;
}

function renderSettingsFolders() {
  const list = $("settingsFolders");
  if (!state.folders.length) {
    list.innerHTML = `<li class="none">None yet: add one below.</li>`;
    return;
  }
  list.innerHTML = state.folders.map((f, i) => `
    <li data-id="${f.id}">
      ${svg("folder")}
      <div class="names">
        <input value="${escapeHtml(f.name)}" aria-label="Menu name for ${escapeHtml(f.path)}" data-rename>
        <div class="path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}${f.exists ? "" : " — not found"}</div>
      </div>
      <button class="icon-btn small" data-move="${i - 1}" title="Move up" aria-label="Move up" ${i === 0 ? "disabled" : ""}>${svg("up")}</button>
      <button class="icon-btn small" data-move="${i + 1}" title="Move down" aria-label="Move down" ${i === state.folders.length - 1 ? "disabled" : ""}>${svg("down")}</button>
      <button class="icon-btn small danger" data-remove title="Remove from menu" aria-label="Remove from menu">${svg("trash")}</button>
    </li>`).join("");
}

async function settingsAction(fn) {
  $("settingsError").textContent = "";
  try {
    await fn();
  } catch (err) {
    $("settingsError").textContent = err.message;
  }
}

$("settingsFolders").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  const id = li.dataset.id;
  const move = e.target.closest("[data-move]");
  if (move) {
    settingsAction(async () => {
      await api(`/api/folders/${enc(id)}`, { method: "PATCH", body: JSON.stringify({ position: Number(move.dataset.move) }) });
      await reloadFolderList();
    });
  } else if (e.target.closest("[data-remove]")) {
    const folder = state.folders.find((f) => f.id === id);
    if (!confirm(`Remove "${folder.name}" from the menu? The images on disk are not touched.`)) return;
    settingsAction(async () => {
      await api(`/api/folders/${enc(id)}`, { method: "DELETE" });
      await reloadFolderList();
      if (id === state.folderId) selectFolder(state.folders[0]?.id || null);
    });
  }
});

$("settingsFolders").addEventListener("change", (e) => {
  if (!e.target.matches("[data-rename]")) return;
  const id = e.target.closest("li").dataset.id;
  const name = e.target.value.trim();
  if (!name) return renderSettingsFolders();
  settingsAction(async () => {
    await api(`/api/folders/${enc(id)}`, { method: "PATCH", body: JSON.stringify({ name }) });
    await reloadFolderList();
    if (id === state.folderId) $("folderTitle").textContent = name;
  });
});
$("settingsFolders").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("[data-rename]")) e.target.blur();
});

async function reloadFolderList() {
  state.folders = await api("/api/folders");
  renderFolderList();
  renderSettingsFolders();
}

$("addForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const path = $("addPath").value.trim();
  settingsAction(async () => {
    const folder = await api("/api/folders", { method: "POST", body: JSON.stringify({ path }) });
    $("addPath").value = "";
    await reloadFolderList();
    toast(`Added ${folder.name}`);
    selectFolder(folder.id);
  });
});

async function browse(path) {
  const list = $("browseList");
  try {
    const data = await api(`/api/browse?path=${enc(path || "")}`);
    state.browsePath = data.path;
    $("browsePath").textContent = data.path || (state.config.restricted ? "Available folders" : "This computer");
    $("browsePath").title = data.path;
    $("browseUp").disabled = data.parent === null;
    $("browseUp").dataset.path = data.parent || "";
    if (data.path) $("addPath").value = data.path;
    const items = data.dirs.map((d) =>
      `<li><button type="button" data-path="${escapeHtml(d.path)}">${svg("folder")}<span>${escapeHtml(d.name)}</span></button></li>`);
    if (data.path) items.unshift(`<li class="note">${data.images || 0} image${data.images === 1 ? "" : "s"} here${data.dirs.length ? " · open a subfolder or press Add" : " · press Add"}</li>`);
    list.innerHTML = items.join("") || `<li class="note">No folders.</li>`;
    list.scrollTop = 0;
  } catch (err) {
    if (path) return browse(""); // a remembered folder that has gone away
    list.innerHTML = `<li class="note">${escapeHtml(err.message)}</li>`;
  }
}

$("browseList").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-path]");
  if (btn) browse(btn.dataset.path);
});
$("browseUp").addEventListener("click", (e) => browse(e.currentTarget.dataset.path));
$("settingsClose").addEventListener("click", closeSettings);
$("settings").addEventListener("mousedown", (e) => {
  if (e.target === $("settings")) closeSettings();
});

// ---- Keyboard -------------------------------------------------------------------------------

document.addEventListener("keydown", (e) => {
  if (!$("viewer").hidden) {
    if (e.key === "Escape") { e.preventDefault(); closeViewer(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
  } else if (!$("settings").hidden && e.key === "Escape") {
    e.preventDefault();
    closeSettings();
  }
});

// ---- Start ----------------------------------------------------------------------------------

(async function init() {
  setCollapsed(!!localStorage.getItem("collapsed"));
  $("sort").value = state.sort;
  $("thumbSize").value = state.thumbWidth;
  try {
    state.config = await api("/api/config");
    $("rootsHint").innerHTML = state.config.restricted
      ? `Folders must be inside ${state.config.roots.map((r) => `<code>${escapeHtml(r)}</code>`).join(", ")}, the image folder mounted into the container.`
      : "Type or paste a folder path, or browse to one.";
    await loadFolders();
  } catch (err) {
    showEmpty(escapeHtml(err.message));
  }
})();
