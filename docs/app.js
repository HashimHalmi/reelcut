import { MAX_UPLOAD_BYTES, ReelcutAPI, makeRequestId } from "./reelcut-api.js";

// Which repository: taken from the Pages address (owner.github.io/repo/), else the default.
const DEFAULT = { owner: "HashimHalmi", repo: "reelcut" };
function detectRepo() {
  const q = new URLSearchParams(location.search).get("repo");  // ?repo=owner/name (for testing)
  if (q && /^[\w.-]+\/[\w.-]+$/.test(q)) { const [owner, repo] = q.split("/"); return { owner, repo }; }
  const host = location.hostname;
  const first = location.pathname.split("/").filter(Boolean)[0];
  if (host.endsWith(".github.io") && first) return { owner: host.split(".")[0], repo: first };
  return DEFAULT;
}
const REPO = detectRepo();
const TOKEN_KEY = "reelcut-token";
const PENDING_KEY = "reelcut-pending";

const $ = (id) => document.getElementById(id);
let api = null;

function setMsg(id, text, kind = "") {
  const el = $(id);
  el.textContent = text;
  el.className = "msg " + kind;
}

function savedToken() {
  return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY) || "";
}

async function connect(token, remember) {
  const candidate = new ReelcutAPI({ ...REPO, token });
  setMsg("setup-msg", "Checking the token...");
  await candidate.checkAccess();
  api = candidate;
  localStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(TOKEN_KEY);
  (remember ? localStorage : sessionStorage).setItem(TOKEN_KEY, token);
  $("token").value = "";
  $("setup-body").classList.add("hidden");
  $("setup-done").classList.remove("hidden");
  $("conn-state").textContent = "connected";
  $("conn-state").className = "pill ok";
  setMsg("setup-msg", "");
  loadHistory();
  resumePending();
}

function forget() {
  localStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(TOKEN_KEY);
  api = null;
  $("setup-body").classList.remove("hidden");
  $("setup-done").classList.add("hidden");
  $("conn-state").textContent = "";
  $("conn-state").className = "pill";
  $("history-list").textContent = "Connect to see reels you made earlier.";
}

function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
    reader.onerror = () => reject(new Error("Couldn't read the file."));
    reader.readAsDataURL(file);
  });
}

function step(name, state, detail) {
  const li = document.querySelector(`#progress li[data-step="${name}"]`);
  li.classList.remove("active", "done", "failed");
  if (state) li.classList.add(state);
  if (name === "run" && detail !== undefined) {
    const d = $("run-detail");
    d.textContent = "";
    if (detail instanceof Node) d.append(detail); else d.textContent = detail;
  }
}

function link(href, text) {
  const a = document.createElement("a");
  a.href = href;
  a.textContent = text;
  a.target = "_blank";
  a.rel = "noopener";
  return a;
}

function fmtSize(bytes) {
  return bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.round(bytes / 1e3)} KB`;
}

function renderReels(container, set) {
  container.textContent = "";
  if (!set.reels.length) {
    container.textContent = "No reels in this set.";
    return;
  }
  for (const r of set.reels) {
    const div = document.createElement("div");
    div.className = "reel";
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = r.info ? `“${r.info.title}”` : r.name;
    const meta = document.createElement("div");
    meta.className = "small";
    const parts = [];
    if (r.info) parts.push(`${Math.round(r.info.duration)}s, from ${Math.floor(r.info.start / 60)}:${String(Math.floor(r.info.start % 60)).padStart(2, "0")}`);
    parts.push(fmtSize(r.size));
    meta.textContent = parts.join(" · ") + " · ";
    meta.append(link(r.url, "Download " + r.name));
    const srt = set.files.find((f) => f.name === r.name.replace(/\.mp4$/i, ".srt"));
    if (srt) { meta.append(" · "); meta.append(link(srt.url, "captions (.srt)")); }
    div.append(title, meta);
    container.append(div);
  }
}

async function loadHistory() {
  const list = $("history-list");
  list.textContent = "Loading...";
  try {
    const sets = await api.listReelSets(10);
    list.textContent = sets.length ? "" : "No reels yet.";
    for (const set of sets) {
      const box = document.createElement("div");
      box.className = "set";
      const h = document.createElement("h3");
      h.textContent = new Date(set.created).toLocaleString() + " ";
      h.append(link(set.pageUrl, "(on GitHub)"));
      const reels = document.createElement("div");
      renderReels(reels, set);
      box.append(h, reels);
      list.append(box);
    }
  } catch (e) {
    list.textContent = e.message;
  }
}

async function follow(requestId) {
  $("progress").classList.remove("hidden");
  step("run", "active", "waiting for GitHub to start it...");
  const started = Date.now();
  const run = await api.waitForRun(requestId, {
    onUpdate: (r) => {
      if (!r) return;
      step("start", "done");
      const mins = Math.floor((Date.now() - started) / 60000);
      const status = r.status === "queued" ? "waiting for a free computer" : "working";
      const span = document.createElement("span");
      span.append(`${status}, ${mins} min so far · `, link(r.html_url, "watch the log"));
      step("run", "active", span);
    },
  });
  localStorage.removeItem(PENDING_KEY);
  if (run.conclusion !== "success") {
    step("run", "failed", link(run.html_url, "open the log"));
    throw new Error(`The run ended with "${run.conclusion}". The log on GitHub says why.`);
  }
  step("run", "done", link(run.html_url, "log"));
  const set = await api.getReels(requestId);
  step("done", "done");
  renderReels($("result"), set);
  setMsg("make-msg", `${set.reels.length} reel${set.reels.length === 1 ? "" : "s"} ready.`, "ok");
  loadHistory();
}

async function makeReels() {
  if (!api) { setMsg("make-msg", "Connect to GitHub first (step 1).", "error"); return; }
  const file = $("file").files[0];
  const linkUrl = $("link").value.trim();
  if (!file && !linkUrl) { setMsg("make-msg", "Pick a video file, or paste a link to one.", "error"); return; }
  if (file && file.size > MAX_UPLOAD_BYTES) {
    $("big").open = true;
    setMsg("make-msg", `This file is ${fmtSize(file.size)}. Files over 90 MB need the release route below.`, "error");
    return;
  }
  if (!file && !/^https:\/\//i.test(linkUrl)) { setMsg("make-msg", "The link must start with https://", "error"); return; }
  const min = Number($("min").value), max = Number($("max").value);
  if (!(min < max)) { setMsg("make-msg", "Shortest must be less than longest.", "error"); return; }

  $("go").disabled = true;
  $("result").textContent = "";
  setMsg("make-msg", "");
  $("progress").classList.remove("hidden");
  for (const s of ["upload", "start", "run", "done"]) step(s, "", s === "run" ? "" : undefined);
  const requestId = makeRequestId();
  const guard = (e) => { e.preventDefault(); e.returnValue = ""; };
  window.addEventListener("beforeunload", guard);
  try {
    let video = linkUrl, branch = "";
    if (file) {
      step("upload", "active");
      setMsg("make-msg", `Uploading ${file.name} (${fmtSize(file.size)}). Keep this page open.`);
      const b64 = await readAsBase64(file);
      const up = await api.uploadVideo(b64, file.name, requestId, (s) => setMsg("make-msg", s + "..."));
      video = up.url;
      branch = up.branch;
    }
    step("upload", "done");
    window.removeEventListener("beforeunload", guard);
    step("start", "active");
    await api.startRun({
      video, requestId, cleanupBranch: branch,
      clips: $("clips").value, minSeconds: min, maxSeconds: max,
      language: $("language").value, model: $("model").value, captionStyle: $("captions").value,
    });
    localStorage.setItem(PENDING_KEY, requestId);
    setMsg("make-msg", "Started. You can close this page; your reels will appear under Your reels.");
    await follow(requestId);
  } catch (e) {
    setMsg("make-msg", e.message, "error");
  } finally {
    window.removeEventListener("beforeunload", guard);
    $("go").disabled = false;
  }
}

async function resumePending() {
  const pending = localStorage.getItem(PENDING_KEY);
  if (!pending) return;
  setMsg("make-msg", "Checking on the reels you started earlier...");
  step("upload", "done");
  try { await follow(pending); } catch (e) { setMsg("make-msg", e.message, "error"); }
}

$("repo-name").textContent = REPO.repo;
$("repo-label").textContent = `${REPO.owner}/${REPO.repo}`;
$("save-token").addEventListener("click", async () => {
  const token = $("token").value.trim();
  if (!token) { setMsg("setup-msg", "Paste the token first.", "error"); return; }
  try { await connect(token, $("remember").checked); } catch (e) { setMsg("setup-msg", e.message, "error"); }
});
$("forget").addEventListener("click", forget);
$("go").addEventListener("click", makeReels);

const existing = savedToken();
if (existing) {
  connect(existing, !!localStorage.getItem(TOKEN_KEY)).catch((e) => {
    forget();
    setMsg("setup-msg", e.message, "error");
  });
}
