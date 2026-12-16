import { CHUNK_BYTES, MAX_UPLOAD_BYTES, ReelcutAPI, makeRequestId } from "./reelcut-api.js?v=20261216e";

// ---------- repository and storage ----------
const DEFAULT = { owner: "HashimHalmi", repo: "reelcut" };
function detectRepo() {
  const q = new URLSearchParams(location.search).get("repo"); // ?repo=owner/name (testing)
  if (q && /^[\w.-]+\/[\w.-]+$/.test(q)) { const [owner, repo] = q.split("/"); return { owner, repo }; }
  const first = location.pathname.split("/").filter(Boolean)[0];
  if (location.hostname.endsWith(".github.io") && first) return { owner: location.hostname.split(".")[0], repo: first };
  return DEFAULT;
}
const REPO = detectRepo();
const TOKEN_KEY = "reelcut-token";
const JOBS_KEY = "reelcut-jobs"; // runs started from this browser: { id: {name, started} }

const $ = (id) => document.getElementById(id);
let api = null;
const live = {}; // jobs known in this tab: id -> { name, started, steps, runUrl, failed, following }

const jobs = {
  all() { try { return JSON.parse(localStorage.getItem(JOBS_KEY) || "{}"); } catch { return {}; } },
  put(id, v) { const a = jobs.all(); a[id] = { ...(a[id] || {}), ...v }; localStorage.setItem(JOBS_KEY, JSON.stringify(a)); },
  drop(id) { const a = jobs.all(); delete a[id]; localStorage.setItem(JOBS_KEY, JSON.stringify(a)); },
};

// ---------- helpers ----------
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (v === true) e.setAttribute(k, "");
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v);
  }
  if (attrs.muted) e.muted = true;
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined) e.append(kid);
  return e;
}
const fmtSize = (b) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
let toastTimer;
function toast(text, error = false) {
  const t = $("toast");
  t.textContent = text;
  t.className = "toast" + (error ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), error ? 9000 : 4000);
}

// ---------- connection ----------
function savedToken() { return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY) || ""; }

function showConnected(on) {
  const c = $("conn");
  c.textContent = on ? "Connected" : "Connect GitHub";
  c.classList.toggle("ok", on);
  c.title = on ? "Click to disconnect" : "";
}

let retryTarget = null; // { id, step } of the job step a retry belongs to
function onRetry(seconds, attempt, max, reason) {
  if (!retryTarget) return;
  const text = reason === "slow down"
    ? `GitHub asked to slow down. Carrying on in ${seconds} s…`
    : `The connection to GitHub dropped. Trying again in ${seconds} s (${attempt} of ${max - 1})…`;
  setStep(retryTarget.id, retryTarget.step, "active", text);
}

async function connect(token, remember) {
  const candidate = new ReelcutAPI({ ...REPO, token, onRetry });
  await candidate.checkAccess();
  api = candidate;
  localStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(TOKEN_KEY);
  (remember ? localStorage : sessionStorage).setItem(TOKEN_KEY, token);
  showConnected(true);
}

function openSetup(message = "") {
  $("setup").classList.remove("hidden");
  $("setup-msg").textContent = message;
  $("setup-msg").className = "msg" + (message ? " error" : "");
  setTimeout(() => $("token").focus(), 50);
}
function closeSetup() { $("setup").classList.add("hidden"); }

$("repo-name").textContent = REPO.repo;
$("conn").addEventListener("click", () => {
  if (!api) { openSetup(); return; }
  if (!window.confirm("Disconnect and forget the token on this browser?")) return;
  localStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(TOKEN_KEY);
  api = null;
  showConnected(false);
  route();
});
$("setup-close").addEventListener("click", closeSetup);
$("setup").addEventListener("click", (e) => { if (e.target === $("setup")) closeSetup(); });
$("save-token").addEventListener("click", async () => {
  const token = $("token").value.trim();
  if (!token) { openSetup("Paste the token first."); return; }
  $("save-token").disabled = true;
  $("setup-msg").textContent = "Checking…";
  $("setup-msg").className = "msg";
  try {
    await connect(token, $("remember").checked);
    $("token").value = "";
    closeSetup();
    toast("Connected to GitHub.");
    route();
    resumeJobs();
  } catch (e) {
    openSetup(e.message);
  } finally {
    $("save-token").disabled = false;
  }
});

// ---------- create ----------
let chosen = null;
function setFile(file) {
  chosen = file || null;
  const drop = $("drop");
  drop.classList.toggle("has", !!chosen);
  if (!chosen) {
    $("drop-title").textContent = "Drop a video here";
    $("drop-sub").textContent = "or click to choose · up to 2 GB";
    return;
  }
  $("drop-title").textContent = chosen.name;
  $("drop-sub").textContent = chosen.size > MAX_UPLOAD_BYTES
    ? `${fmtSize(chosen.size)}: over the 2 GB limit`
    : `${fmtSize(chosen.size)} · ready`;
}
$("file").addEventListener("change", () => setFile($("file").files[0]));
const dropZone = $("drop");
["dragenter", "dragover"].forEach((ev) => dropZone.addEventListener(ev, (e) => { e.preventDefault(); dropZone.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => dropZone.addEventListener(ev, (e) => { e.preventDefault(); dropZone.classList.remove("over"); }));
dropZone.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) setFile(f); });

function readAsBase64(blob) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] || "");
    r.onerror = () => reject(new Error("Couldn't read the file."));
    r.readAsDataURL(blob);
  });
}

// A pasted link: add https:// if it's missing, and turn away YouTube with a clear reason.
function cleanLink(raw) {
  let link = raw.trim();
  if (!link) return { link: "" };
  if (/(^|\/\/|\.)(youtube\.com|youtu\.be)\b/i.test(link)) {
    return { error: "YouTube links can't be used: YouTube doesn't allow downloading. For your own videos, download the file in YouTube Studio and drop it in here." };
  }
  if (!/^https?:\/\//i.test(link)) link = "https://" + link.replace(/^\/+/, "");
  try { new URL(link); } catch { return { error: "That doesn't look like a web link." }; }
  return { link };
}
const chunkMB = Number(new URLSearchParams(location.search).get("chunk")); // testing: smaller parts
const CHUNK = chunkMB > 0 ? chunkMB * 1024 * 1024 : CHUNK_BYTES;

$("go").addEventListener("click", () => {
  if (!api) { openSetup(); return; }
  const useFile = chosen || null;
  let link = "";
  if (!useFile) {
    const cleaned = cleanLink($("link").value);
    if (cleaned.error) { document.querySelector(".biglink").open = true; toast(cleaned.error, true); return; }
    link = cleaned.link;
    if (!link) { toast("Choose a video first, or paste a link to one.", true); return; }
  } else if (useFile.size > MAX_UPLOAD_BYTES) {
    toast(`This video is ${fmtSize(useFile.size)}. Videos can be up to 2 GB.`, true);
    return;
  }
  const [minSeconds, maxSeconds] = $("length").value.split("-").map(Number);
  const id = makeRequestId();
  const name = useFile ? useFile.name : decodeURIComponent(link.split("?")[0].split("/").pop() || "video");
  const opts = {
    clips: $("clips").value, minSeconds, maxSeconds, language: $("language").value,
    model: $("model").value, captionStyle: $("captions").value,
  };
  live[id] = { name, started: Date.now(), steps: {} };
  location.hash = `#/job/${id}`;
  runJob(id, useFile, link, opts);
});

async function runJob(id, file, link, opts) {
  const guard = (e) => { e.preventDefault(); e.returnValue = ""; };
  try {
    let video = link, branch = "";
    if (file) {
      window.addEventListener("beforeunload", guard);
      retryTarget = { id, step: "upload" };
      const up = await api.uploadVideoParts({
        fileName: file.name, size: file.size, requestId: id, chunkBytes: CHUNK,
        readPart: (start, end) => readAsBase64(file.slice(start, end)),
        onProgress: (sent, total, part, parts) => {
          const pct = Math.floor((sent / total) * 100);
          setStep(id, "upload", "active", parts > 1
            ? `${pct}% · ${fmtSize(sent)} of ${fmtSize(total)} · keep this page open`
            : `Sending ${fmtSize(total)} to GitHub · keep this page open`);
        },
      });
      video = up.video;
      branch = up.branch;
      window.removeEventListener("beforeunload", guard);
    }
    setStep(id, "upload", "done", file ? "Uploaded" : "Using your link");
    setStep(id, "start", "active", "Starting the run on GitHub");
    retryTarget = { id, step: "start" };
    await api.startRun({ ...opts, video, requestId: id, cleanupBranch: branch });
    retryTarget = null;
    jobs.put(id, { name: live[id].name, started: live[id].started });
    await follow(id);
  } catch (e) {
    fail(id, e.message);
  } finally {
    retryTarget = null;
    window.removeEventListener("beforeunload", guard);
  }
}

function setStep(id, step, state, text) {
  const j = live[id] || (live[id] = { steps: {} });
  j.steps[step] = { state, text };
  if (currentJob() === id) paintJob(id);
}
function fail(id, message) {
  const j = live[id] || (live[id] = { steps: {} });
  j.failed = message;
  for (const s of Object.values(j.steps)) if (s.state === "active") s.state = "failed";
  if (currentJob() === id) paintJob(id); else toast(message, true);
}

async function follow(id) {
  const j = live[id] || (live[id] = { ...jobs.all()[id], steps: {} });
  if (j.following || j.failed) return;
  j.following = true;
  if (!j.steps.upload) j.steps.upload = { state: "done", text: "Uploaded" };
  try {
    const run = await api.waitForRun(id, {
      intervalMs: 8000,
      onUpdate: (r) => {
        if (!r) { setStep(id, "start", "active", "Waiting for GitHub to pick it up"); return; }
        j.runUrl = r.html_url;
        if (["queued", "waiting", "pending", "requested"].includes(r.status)) {
          setStep(id, "start", "active", "Waiting for a free GitHub computer");
        } else {
          setStep(id, "start", "done", "Started");
          setStep(id, "run", "active", "Transcribing, picking moments, cutting and captioning");
        }
      },
    });
    jobs.drop(id);
    if (run.conclusion !== "success") {
      fail(id, `The run ended with "${run.conclusion}". The log says why.`);
      return;
    }
    setStep(id, "start", "done", "Started");
    setStep(id, "run", "done", "Done");
    setStep(id, "done", "done", "Opening your reels");
    if (currentJob() === id) location.hash = `#/set/reels-${id}`;
    else toast(`Reels for ${j.name || "your video"} are ready in My reels.`);
  } catch (e) {
    fail(id, e.message);
  } finally {
    j.following = false;
  }
}

function resumeJobs() {
  if (!api) return;
  for (const [id, saved] of Object.entries(jobs.all())) {
    if (!live[id]) live[id] = { ...saved, steps: {} };
    follow(id);
  }
}

// ---------- job view ----------
let timer = null;
function currentJob() { const m = /^#\/job\/([A-Za-z0-9-]+)/.exec(location.hash); return m && m[1]; }
function paintJob(id) {
  const j = live[id] || { steps: {} };
  const done = j.steps.done?.state === "done";
  $("job-file").textContent = j.name || "";
  $("job-title").textContent = j.failed ? "Something went wrong" : done ? "Your reels are ready" : "Making your reels";
  $("job-spinner").className = "spinner" + (j.failed ? " failed" : done ? " done" : "");
  for (const li of $("steps").children) {
    const s = j.steps[li.dataset.step];
    li.className = s ? s.state : "";
    if (s?.text) li.querySelector("span").textContent = s.text;
  }
  const log = $("job-log");
  log.textContent = "";
  if (j.failed) log.append(el("span", { class: "msg error" }, j.failed + " "));
  if (j.runUrl) log.append(el("a", { href: j.runUrl, target: "_blank", rel: "noopener" }, "Open the run log on GitHub"));
  $("job-note").classList.toggle("hidden", !!j.failed || j.steps.upload?.state !== "done");
}
function showJob(id) {
  if (!live[id]) {
    const saved = jobs.all()[id];
    if (!saved) { location.hash = `#/set/reels-${id}`; return; } // finished earlier
    live[id] = { ...saved, steps: {} };
    if (api) follow(id);
  }
  paintJob(id);
  timer = setInterval(() => {
    const j = live[id];
    if (!j || j.failed || j.steps.done?.state === "done") return;
    $("job-timer").textContent = fmtTime((Date.now() - (j.started || Date.now())) / 1000);
  }, 1000);
}

// ---------- reels ----------
function reelCard(r, set) {
  const info = r.info || {};
  const srt = set.files.find((f) => f.name === r.name.replace(/\.mp4$/i, ".srt"));
  const why = (info.why || []).filter((w) => !w.startsWith("-"));
  return el("article", { class: "reel" },
    el("video", { src: r.url, controls: true, preload: "metadata", playsinline: true }),
    el("div", { class: "body" },
      info.hook ? el("div", { class: "quote" }, info.title) : el("div", { class: "quote" }, info.title ? `“${info.title}”` : r.name),
      info.hook ? el("div", { class: "hook" }, `“${info.hook}”`) : null,
      el("div", { class: "meta" },
        [info.duration ? `${Math.round(info.duration)} s` : null,
         info.start !== undefined ? `from ${fmtTime(info.start)}` : null, fmtSize(r.size)].filter(Boolean).join(" · ")),
      why.length ? el("details", {}, el("summary", {}, "Why this moment"),
        el("ul", {}, why.map((w) => el("li", {}, w.replace(/^\+[\d.]+\s*/, "").replace(/^picked by Gemini:\s*/, "Gemini: "))))) : null,
      el("div", { class: "actions" },
        el("a", { class: "ghost dl", href: r.url, download: r.name }, "Download"),
        srt ? el("a", { class: "ghost", href: srt.url, download: srt.name, title: "Captions as a subtitle file" }, "Captions") : null),
    ));
}

async function showSet(tag) {
  const grid = $("set-grid");
  grid.textContent = "";
  $("set-title").textContent = "Loading…";
  $("set-sub").textContent = "";
  if (!api) { $("set-title").textContent = "Connect to see these reels"; openSetup(); return; }
  try {
    const set = await api.getSet(tag);
    if (location.hash !== `#/set/${tag}`) return;
    $("set-title").textContent = set.title;
    $("set-sub").textContent = `${set.reels.length} reel${set.reels.length === 1 ? "" : "s"} · ${new Date(set.created).toLocaleString()}`;
    if (!set.reels.length) grid.append(el("div", { class: "empty" }, "No reels in this set."));
    for (const r of set.reels) grid.append(reelCard(r, set));
  } catch (e) {
    $("set-title").textContent = e.status === 404 ? "Not found" : "Couldn't load these reels";
    grid.append(el("div", { class: "empty" },
      e.status === 404 ? "These reels aren't there. They may still be in progress, or they were deleted." : e.message));
  }
}

async function showLibrary() {
  const grid = $("lib-grid");
  grid.textContent = "";
  if (!api) { grid.append(el("div", { class: "empty" }, "Connect your GitHub to see your reels.")); openSetup(); return; }
  for (const [id, j] of Object.entries(jobs.all())) {
    grid.append(el("a", { class: "setcard", href: `#/job/${id}` },
      el("div", { class: "ph" }, el("div", { class: "spinner" })),
      el("div", { class: "body" }, el("div", { class: "t" }, j.name || "Your video"), el("div", { class: "small" }, "In progress"))));
  }
  const loading = el("div", { class: "small" }, "Loading…");
  grid.append(loading);
  try {
    const sets = await api.listReelSets(30);
    loading.remove();
    if (!sets.length && !Object.keys(jobs.all()).length) {
      grid.append(el("div", { class: "empty" }, "No reels yet. ", el("a", { href: "#/" }, "Make your first ones.")));
    }
    for (const set of sets) {
      const first = set.reels[0];
      grid.append(el("a", { class: "setcard", href: `#/set/${set.tag}` },
        first ? el("video", { src: first.url + "#t=1", preload: "metadata", muted: true, playsinline: true })
              : el("div", { class: "ph" }, "No reels"),
        el("div", { class: "body" },
          el("div", { class: "t" }, set.title),
          el("div", { class: "small" },
            `${set.reels.length} reel${set.reels.length === 1 ? "" : "s"} · ${new Date(set.created).toLocaleDateString()}`))));
    }
  } catch (e) {
    loading.remove();
    grid.append(el("div", { class: "empty" }, e.message));
  }
}

// ---------- router ----------
function route() {
  const h = location.hash || "#/";
  for (const v of document.querySelectorAll(".view")) v.classList.add("hidden");
  for (const a of document.querySelectorAll("[data-nav]")) a.classList.remove("on");
  clearInterval(timer);
  let m;
  if ((m = /^#\/job\/([A-Za-z0-9-]+)/.exec(h))) {
    $("view-job").classList.remove("hidden");
    showJob(m[1]);
  } else if ((m = /^#\/set\/(reels-[A-Za-z0-9-]+)/.exec(h))) {
    $("view-set").classList.remove("hidden");
    document.querySelector('[data-nav="library"]').classList.add("on");
    showSet(m[1]);
  } else if (h.startsWith("#/library")) {
    $("view-library").classList.remove("hidden");
    document.querySelector('[data-nav="library"]').classList.add("on");
    showLibrary();
  } else {
    $("view-home").classList.remove("hidden");
    document.querySelector('[data-nav="home"]').classList.add("on");
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

// ---------- start ----------
(async () => {
  const token = savedToken();
  if (token) {
    try { await connect(token, !!localStorage.getItem(TOKEN_KEY)); }
    catch (e) { toast(e.message, true); }
  }
  route();
  resumeJobs();
})();
