// End-to-end test of the upload page in a real browser against the real GitHub API.
// Serves docs/ locally, opens it in Chromium, connects with a token, uploads a
// spoken test video, waits for the reels, then deletes the test release.
//
// Needs: GITHUB_TOKEN (Contents and Actions read/write), REPO=owner/name, VIDEO=path
// Run:   node tests/page_e2e.mjs   (with playwright installed)
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { chromium } from "playwright";

const { GITHUB_TOKEN: token, REPO: repo, VIDEO: video } = process.env;
if (!token || !repo || !video) throw new Error("Set GITHUB_TOKEN, REPO and VIDEO");
const root = new URL("../docs/", import.meta.url).pathname;
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };

const server = createServer(async (req, res) => {
  const path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname)).replace(/^\/+/, "");
  try {
    const body = await readFile(join(root, path || "index.html"));
    res.writeHead(200, { "Content-Type": types[extname(path || "index.html")] || "application/octet-stream" });
    res.end(body);
  } catch { res.writeHead(404); res.end(); }
}).listen(8123);

const browser = await chromium.launch();
const page = await browser.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
let tag = null;
try {
  await page.goto(`http://localhost:8123/?repo=${repo}`);
  await page.fill("#token", token);
  await page.click("#save-token");
  await page.waitForSelector("#setup-done:not(.hidden)", { timeout: 30000 });
  log("connected");
  await page.setInputFiles("#file", video);
  await page.selectOption("#captions", "capitals");
  await page.fill("#min", "15");
  await page.fill("#max", "45");
  await page.click("#go");
  await page.waitForSelector('#progress li[data-step="upload"].done', { timeout: 120000 });
  log("uploaded");
  await page.waitForSelector('#progress li[data-step="start"].done', { timeout: 180000 });
  log("run started:", await page.textContent("#run-detail"));
  await page.waitForFunction(() => {
    const m = document.querySelector("#make-msg");
    return m.classList.contains("ok") || m.classList.contains("error");
  }, null, { timeout: 30 * 60000, polling: 5000 });
  const msg = await page.textContent("#make-msg");
  log("result:", msg);
  const links = await page.$$eval("#result a", (as) => as.map((a) => [a.textContent, a.href]));
  const titles = await page.$$eval("#result .title", (ts) => ts.map((t) => t.textContent));
  log("titles:", JSON.stringify(titles));
  log("links:", JSON.stringify(links));
  const m = links.map(([, href]) => /releases\/download\/(reels-[^/]+)\//.exec(href)).find(Boolean);
  tag = m && m[1];
  if (!/ready/.test(msg) || !links.some(([t]) => t.startsWith("Download reel_"))) throw new Error("no reels shown");
  await page.waitForFunction(() => document.querySelectorAll("#history-list .set").length > 0, null, { timeout: 30000 });
  log("history shows", await page.$$eval("#history-list .set", (s) => s.length), "set(s)");
  if (errors.length) throw new Error("browser errors: " + errors.join(" | "));
  log("PAGE TEST PASSED");
} finally {
  await page.screenshot({ path: "page-e2e.png", fullPage: true });
  await browser.close();
  server.close();
  if (tag) {  // remove what this test published
    const h = { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" };
    const rel = await (await fetch(`https://api.github.com/repos/${repo}/releases/tags/${tag}`, { headers: h })).json();
    if (rel.id) await fetch(`https://api.github.com/repos/${repo}/releases/${rel.id}`, { method: "DELETE", headers: h });
    await fetch(`https://api.github.com/repos/${repo}/git/refs/tags/${tag}`, { method: "DELETE", headers: h });
    log("removed test release", tag);
  }
}
