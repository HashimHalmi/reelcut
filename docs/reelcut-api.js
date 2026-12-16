// Talks to the GitHub API for the reelcut upload page.
// Works in the browser and in Node 18+ (the end-to-end test uses it too).
//
// Flow: upload the video to a temporary branch -> start the "Make reels"
// workflow -> wait for it -> read the reels from the release it publishes.
// Only api.github.com is called, because GitHub's upload server
// (uploads.github.com) doesn't accept requests from web pages.

export const WORKFLOW_FILE = "make-reels.yml";
export const MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024; // 2 GB
export const CHUNK_BYTES = 8 * 1024 * 1024; // small parts: each request is short, and a failed one costs little

export function makeRequestId(now = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  const stamp = `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}` +
    `-${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}`;
  const rand = Math.random().toString(36).slice(2, 6);
  return `${stamp}-${rand}`;
}

export function safeFileName(name) {
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot).toLowerCase().replace(/[^.a-z0-9]/g, "") : ".mp4";
  const base = (dot > 0 ? name.slice(0, dot) : name)
    .normalize("NFKD").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60);
  return (base || "video") + (ext || ".mp4");
}

function decodeBase64Utf8(b64) {
  if (typeof atob === "function") {
    const bin = atob(b64);
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  }
  return Buffer.from(b64, "base64").toString("utf-8");
}

export class GitHubError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export class ReelcutAPI {
  constructor({ owner, repo, token, fetchImpl, onRetry, sleep }) {
    this.onRetry = onRetry || (() => {});   // onRetry(secondsToWait, attempt, maxAttempts, reason)
    this.sleep = sleep || ((ms) => new Promise((r) => setTimeout(r, ms)));
    this.owner = owner;
    this.repo = repo;
    this.token = token;
    this.fetch = fetchImpl || globalThis.fetch.bind(globalThis);
  }

  get base() {
    return `https://api.github.com/repos/${this.owner}/${this.repo}`;
  }

  async request(method, path, body, attempt = 0, { retries = true } = {}) {
    const MAX = retries ? 7 : 1;
    const retry = async (seconds, reason) => {
      this.onRetry(seconds, attempt + 1, MAX, reason);
      await this.sleep(seconds * 1000);
      return this.request(method, path, body, attempt + 1, { retries });
    };
    const backoff = [5, 15, 30, 60, 90, 120][Math.min(attempt, 5)];
    let res;
    try {
      res = await this.fetch(path.startsWith("http") ? path : this.base + path, {
        method,
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${this.token}`,
          "X-GitHub-Api-Version": "2022-11-28",
          ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (e) {
      // The connection dropped, or GitHub refused without a readable answer
      // (it does that when it asks callers to slow down). Wait and try again.
      if (attempt + 1 < MAX) return retry(backoff, "connection");
      throw new GitHubError(0, retries
        ? "Lost the connection to GitHub several times in a row. Check your internet and try again."
        : "Lost the connection to GitHub.");
    }
    if (res.status === 204) return null;
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { message: text }; }
    const limited = res.status === 429 || (res.status === 403 && /rate limit/i.test((data && data.message) || ""));
    if ((limited || res.status >= 500) && attempt + 1 < MAX) {
      const after = Number(res.headers && res.headers.get && res.headers.get("retry-after"));
      return retry(limited ? Math.min(after || backoff * 2, 180) : backoff, limited ? "slow down" : "server");
    }
    if (!res.ok) {
      const msg = (data && data.message) || res.statusText;
      if (res.status === 401) throw new GitHubError(401, "GitHub didn't accept the token. Check it was copied whole and hasn't expired.");
      if (res.status === 403 || res.status === 404) {
        throw new GitHubError(res.status, `GitHub refused (${msg}). The token needs access to ${this.owner}/${this.repo} with Contents and Actions set to "Read and write".`);
      }
      throw new GitHubError(res.status, `GitHub error ${res.status}: ${msg}`);
    }
    return data;
  }

  /** Confirms the token can see the repository and the workflow. */
  async checkAccess() {
    await this.request("GET", "");
    await this.request("GET", `/actions/workflows/${WORKFLOW_FILE}`);
    return true;
  }

  /**
   * Puts the video on its own new branch (upload-<id>) as one commit with no history,
   * so the main branch never grows. Big files go up in parts (name.part0001, ...),
   * which the workflow joins again. The workflow deletes the branch when done.
   *   readPart(start, end) -> Promise<base64 of bytes start..end>
   *   onProgress(sentBytes, totalBytes, partNumber, partCount)
   * Returns { branch, name, video } where video is what to pass to startRun.
   */
  async uploadVideoParts({ fileName, size, readPart, requestId, chunkBytes = CHUNK_BYTES,
                           onProgress = () => {} }) {
    if (size > MAX_UPLOAD_BYTES) throw new Error("Videos can be up to 2 GB.");
    const name = safeFileName(fileName);
    const branch = `upload-${requestId}`;
    const count = Math.max(1, Math.ceil(size / chunkBytes));
    const tree = [];
    for (let i = 0; i < count; i++) {
      const start = i * chunkBytes, end = Math.min(size, start + chunkBytes);
      onProgress(start, size, i + 1, count);
      const blob = await this.request("POST", "/git/blobs", { content: await readPart(start, end), encoding: "base64" });
      const partName = count === 1 ? name : `${name}.part${String(i + 1).padStart(4, "0")}`;
      tree.push({ path: `video/${partName}`, mode: "100644", type: "blob", sha: blob.sha });
    }
    onProgress(size, size, count, count);
    const t = await this.request("POST", "/git/trees", { tree });
    const commit = await this.request("POST", "/git/commits", {
      message: `Upload ${name} for reels (${count} part${count === 1 ? "" : "s"})`, tree: t.sha, parents: [],
    });
    try {
      await this.request("POST", "/git/refs", { ref: `refs/heads/${branch}`, sha: commit.sha });
    } catch (e) {
      // A retried request can find the branch already made by the first try.
      if (!(e.status === 422 && /already exists/i.test(e.message))) throw e;
    }
    return { branch, name, parts: count, video: `branch:${branch}/${name}` };
  }

  /** One-piece upload of an already base64-encoded video (kept for scripts). */
  async uploadVideo(base64, fileName, requestId) {
    const bytes = Math.floor(base64.length * 3 / 4);
    return this.uploadVideoParts({ fileName, size: bytes, requestId, chunkBytes: Infinity,
                                   readPart: async () => base64 });
  }

  /** Starts the Make reels workflow. Never starts it twice for one request id. */
  async startRun({ video, requestId, cleanupBranch = "", clips = 3, minSeconds = 20,
                   maxSeconds = 60, language = "auto", model = "small", captionStyle = "normal",
                   ref = "main" }) {
    const payload = {
      ref,
      inputs: {
        video, request_id: requestId, cleanup_branch: cleanupBranch,
        clips: String(clips), min_seconds: String(minSeconds), max_seconds: String(maxSeconds),
        language, model, caption_style: captionStyle,
      },
    };
    for (let attempt = 0; ; attempt++) {
      try {
        await this.request("POST", `/actions/workflows/${WORKFLOW_FILE}/dispatches`, payload, 0, { retries: false });
        return;
      } catch (e) {
        const transient = e.status === 0 || e.status === 429 || e.status >= 500;
        if (!transient || attempt >= 4) throw e;
        const wait = [10, 20, 40, 60][attempt];
        this.onRetry(wait, attempt + 1, 5, "connection");
        await this.sleep(wait * 1000);
        if (await this.findRun(requestId)) return; // the first try did start it
      }
    }
  }

  /** The run started for requestId, or null if GitHub hasn't created it yet. */
  async findRun(requestId) {
    const data = await this.request(
      "GET", `/actions/workflows/${WORKFLOW_FILE}/runs?event=workflow_dispatch&per_page=30`);
    return (data.workflow_runs || []).find((r) => (r.display_title || "").includes(requestId)) || null;
  }

  /** Polls until the run finishes. onUpdate(run or null) is called on every check. */
  async waitForRun(requestId, { onUpdate = () => {}, intervalMs = 10000, timeoutMs = 6.5 * 3600e3,
                                sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
    const started = Date.now();
    let run = null;
    while (Date.now() - started < timeoutMs) {
      run = run ? await this.request("GET", `/actions/runs/${run.id}`) : await this.findRun(requestId);
      onUpdate(run);
      if (run && run.status === "completed") return run;
      await sleep(intervalMs);
    }
    throw new Error("Stopped waiting after 6.5 hours. Open the Actions tab on GitHub to see what happened.");
  }

  /** The reels the workflow published for requestId: files and what each clip is. */
  async getReels(requestId) {
    return this.getSet(`reels-${requestId}`);
  }

  /** One published set of reels by its release tag (reels-...). */
  async getSet(tag) {
    const rel = await this.request("GET", `/releases/tags/${encodeURIComponent(tag)}`);
    return parseRelease(rel);
  }

  /** Recent reel sets, newest first. */
  async listReelSets(limit = 30) {
    const rels = await this.request("GET", "/releases?per_page=50");
    return rels.filter((r) => (r.tag_name || "").startsWith("reels-")).slice(0, limit).map(parseRelease);
  }
}

export function parseRelease(rel) {
  let clips = [];
  const m = /<!--\s*reelcut-clips:([A-Za-z0-9+/=\s]+)-->/.exec(rel.body || "");
  if (m) {
    try { clips = JSON.parse(decodeBase64Utf8(m[1].replace(/\s+/g, ""))); } catch { clips = []; }
  }
  const files = (rel.assets || []).map((a) => ({ name: a.name, url: a.browser_download_url, size: a.size }));
  let title = (rel.name || rel.tag_name || "").replace(/^Reels:?\s*/, "").replace(/_/g, " ").trim();
  if (!title || /^(run-)?[\d-]+[a-z0-9-]*$/i.test(title)) {
    // No video name recorded: use the opening words of the first reel instead.
    const first = clips[0] && clips[0].title;
    title = first ? first.split(/\s+/).slice(0, 6).join(" ").replace(/[,.…]+$/, "") + "…" : "Reels";
  }
  return {
    tag: rel.tag_name, created: rel.created_at, pageUrl: rel.html_url, title,
    clips, files,
    source: files.find((f) => /^source\./i.test(f.name)) || null,
    reels: files.filter((f) => /^reel_\d+\.mp4$/i.test(f.name)).map((f) => ({
      ...f, info: clips.find((c) => c.file === f.name) || null,
    })),
  };
}
