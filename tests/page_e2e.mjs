// End-to-end test of the reelcut site in Google Chrome against the real GitHub API.
// Serves docs/ locally, connects with a token, uploads a spoken test video, waits
// for the reels, checks every reel actually plays, checks My reels, then deletes
// the test release. Screenshots are saved and also printed as base64 between
// SCREENSHOT markers so they can be read from the log.
//
// Needs: GITHUB_TOKEN (Contents and Actions read/write), REPO=owner/name, VIDEO=path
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

const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
let browser;
try {
  browser = await chromium.launch({ channel: "chrome" }); // real Chrome: plays H.264 like users' browsers
} catch (e) {
  log("Google Chrome not available, using Chromium:", e.message.split("\n")[0]);
  browser = await chromium.launch();
}
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errors.push(m.text()));

async function shot(name, opts = {}) {
  const buf = await page.screenshot({ path: `${name}.jpg`, type: "jpeg", quality: 55, ...opts });
  console.log(`SCREENSHOT ${name} BEGIN`);
  console.log(buf.toString("base64"));
  console.log(`SCREENSHOT ${name} END`);
}

let tag = null;
try {
  // CHUNK_MB: optional smaller parts; by default the site's own part size is used.
  const chunk = process.env.CHUNK_MB ? `&chunk=${process.env.CHUNK_MB}` : "";
  await page.goto(`http://localhost:8123/?repo=${repo}${chunk}`);
  await shot("home");
  await page.click("#conn");
  await page.waitForSelector("#setup:not(.hidden)");
  await shot("connect");
  await page.fill("#token", token);
  await page.click("#save-token");
  await page.waitForSelector("#conn.ok", { timeout: 30000 });
  log("connected");

  await page.setInputFiles("#file", video);
  await page.selectOption("#captions", "capitals");
  await page.selectOption("#length", "20-60");
  await page.click("#go");
  await page.waitForFunction(() => location.hash.startsWith("#/job/"));
  const t0 = Date.now();
  let lastText = "";
  while (!(await page.$('#steps li[data-step="upload"].done'))) {
    if (await page.$("#job-spinner.failed")) throw new Error("upload failed: " + (await page.textContent("#job-log")));
    const text = await page.textContent('#steps li[data-step="upload"] span');
    if (text !== lastText) { log("upload:", text); lastText = text; }
    if (Date.now() - t0 > 20 * 60000) throw new Error("upload took over 20 minutes");
    await page.waitForTimeout(1000);
  }
  log(`uploaded in ${Math.round((Date.now() - t0) / 1000)} s`);
  await page.waitForSelector('#steps li[data-step="run"].active', { timeout: 300000 });
  await shot("progress");
  log("running");
  await page.waitForFunction(() => location.hash.startsWith("#/set/") || document.querySelector("#job-spinner.failed"),
    null, { timeout: 30 * 60000, polling: 3000 });
  if (!(await page.evaluate(() => location.hash.startsWith("#/set/")))) {
    throw new Error("run failed: " + (await page.textContent("#job-log")));
  }
  tag = await page.evaluate(() => location.hash.replace("#/set/", ""));
  await page.waitForSelector(".reel video", { timeout: 30000 });
  const n = await page.$$eval(".reel", (r) => r.length);
  log("reels on page:", n, "title:", await page.textContent("#set-title"));
  log("quotes:", JSON.stringify(await page.$$eval(".reel .quote", (q) => q.map((x) => x.textContent))));

  // Every reel must load and actually play in the page.
  const playback = await page.$$eval(".reel video", async (videos) => {
    const results = [];
    for (const v of videos) {
      v.muted = true;
      const r = await new Promise((resolve) => {
        const done = (ok, why) => resolve({ ok, why, duration: v.duration, w: v.videoWidth, h: v.videoHeight, t: v.currentTime });
        const t = setTimeout(() => done(false, "timeout"), 30000);
        v.addEventListener("error", () => { clearTimeout(t); done(false, "error " + (v.error && v.error.code)); }, { once: true });
        v.addEventListener("timeupdate", function tick() {
          if (v.currentTime > 0.8) { v.removeEventListener("timeupdate", tick); clearTimeout(t); v.pause(); done(true, "played"); }
        });
        v.play().catch((e) => { clearTimeout(t); done(false, "play() " + e.message); });
      });
      results.push(r);
    }
    return results;
  });
  log("playback:", JSON.stringify(playback));
  await page.evaluate(() => { for (const v of document.querySelectorAll(".reel video")) v.currentTime = 2; });
  await page.waitForTimeout(1500);
  await shot("results", { fullPage: true });
  if (!n || playback.some((p) => !p.ok || p.w !== 1080 || p.h !== 1920)) throw new Error("a reel didn't play as 1080x1920");

  await page.click('[data-nav="library"]');
  await page.waitForSelector(".setcard", { timeout: 30000 });
  await page.waitForTimeout(2500);
  log("library cards:", await page.$$eval(".setcard", (c) => c.length));
  await shot("library");

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`http://localhost:8123/?repo=${repo}#/set/${tag}`);
  await page.waitForSelector(".reel video");
  await page.waitForTimeout(2000);
  await shot("phone-results");
  await page.goto(`http://localhost:8123/?repo=${repo}#/`);
  await shot("phone-home");

  if (errors.length) throw new Error("browser errors: " + errors.join(" | "));
  log("SITE TEST PASSED");
} finally {
  await browser.close();
  server.close();
  if (tag) { // remove what this test published
    const h = { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" };
    const rel = await (await fetch(`https://api.github.com/repos/${repo}/releases/tags/${tag}`, { headers: h })).json();
    if (rel.id) await fetch(`https://api.github.com/repos/${repo}/releases/${rel.id}`, { method: "DELETE", headers: h });
    await fetch(`https://api.github.com/repos/${repo}/git/refs/tags/${tag}`, { method: "DELETE", headers: h });
    log("removed test release", tag);
  }
}
