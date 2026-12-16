// Talks to the GitHub API for the reelcut upload page.
// Works in the browser and in Node 18+ (the end-to-end test uses it too).
//
// Flow: upload the video to a temporary branch -> start the "Make reels"
// workflow -> wait for it -> read the reels from the release it publishes.
// Only api.github.com is called, because GitHub's upload server
// (uploads.github.com) doesn't accept requests from web pages.

export const WORKFLOW_FILE = "make-reels.yml";
export const MAX_UPLOAD_BYTES = 90 * 1024 * 1024; // the Git blob API takes up to 100 MB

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
  constructor({ owner, repo, token, fetchImpl }) {
    this.owner = owner;
    this.repo = repo;
    this.token = token;
    this.fetch = fetchImpl || globalThis.fetch.bind(globalThis);
  }

  get base() {
    return `https://api.github.com/repos/${this.owner}/${this.repo}`;
  }

  async request(method, path, body) {
    const res = await this.fetch(path.startsWith("http") ? path : this.base + path, {
      method,
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${this.token}`,
        "X-GitHub-Api-Version": "2022-11-28",
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (res.status === 204) return null;
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { message: text }; }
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
   * so the main branch never grows. The workflow deletes the branch when done.
   * base64: the file's bytes, base64-encoded.
   */
  async uploadVideo(base64, fileName, requestId, onStage = () => {}) {
    const name = safeFileName(fileName);
    const branch = `upload-${requestId}`;
    onStage("Sending the video to GitHub");
    const blob = await this.request("POST", "/git/blobs", { content: base64, encoding: "base64" });
    onStage("Saving it on a temporary branch");
    const tree = await this.request("POST", "/git/trees", {
      tree: [{ path: `video/${name}`, mode: "100644", type: "blob", sha: blob.sha }],
    });
    const commit = await this.request("POST", "/git/commits", {
      message: `Upload ${name} for reels`, tree: tree.sha, parents: [],
    });
    await this.request("POST", "/git/refs", { ref: `refs/heads/${branch}`, sha: commit.sha });
    const url = `https://raw.githubusercontent.com/${this.owner}/${this.repo}/${branch}/video/${encodeURIComponent(name)}`;
    return { branch, url, name };
  }

  /** Starts the Make reels workflow. options values are strings or numbers. */
  async startRun({ video, requestId, cleanupBranch = "", clips = 3, minSeconds = 20,
                   maxSeconds = 60, language = "auto", model = "small", captionStyle = "normal",
                   ref = "main" }) {
    await this.request("POST", `/actions/workflows/${WORKFLOW_FILE}/dispatches`, {
      ref,
      inputs: {
        video, request_id: requestId, cleanup_branch: cleanupBranch,
        clips: String(clips), min_seconds: String(minSeconds), max_seconds: String(maxSeconds),
        language, model, caption_style: captionStyle,
      },
    });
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
    reels: files.filter((f) => f.name.toLowerCase().endsWith(".mp4")).map((f) => ({
      ...f, info: clips.find((c) => c.file === f.name) || null,
    })),
  };
}
