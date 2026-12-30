#!/usr/bin/env node
// Google Flow worker without the Vercel studio. Runs on the owner's PC next to flow-mcp, reads the clips
// the cloud is waiting for from GitHub, has Flow make them, uploads them, and starts the final render.
// start-flow.ps1 sets everything up and runs this. Node 22+, no dependencies.
//
// Money: every clip has a cap worked out from its length, Flow's own quote is read first, a clip that is
// already uploaded is never made again, and a clip Flow finished but flow-mcp lost is fetched, not re-bought.

import { execFile } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const env = (name, fallback) => process.env[name]?.trim() || fallback;
const REPO = env("FLOW_REPO", "gyuv/youtube-ai-agent");
const BRANCH = env("FLOW_BRANCH", "claude/epic-cannon-4u9o4s");
const FLOW_HOME = env("FLOW_MCP_HOME", join(homedir(), ".flow-mcp"));
const FLOW_PORT = Number(env("FLOW_MCP_PORT", "8787"));
const RESOLUTION = env("FLOW_RESOLUTION", "720p");
const MODEL = env("FLOW_MODEL", "Omni 1.2 Flash");
const DAILY = Number(env("FLOW_DAILY_CREDITS", "1000"));
const POLL = Number(env("FLOW_POLL_SECONDS", "180"));
const PAUSE = Number(env("FLOW_RETRY_SECONDS", "30"));
const LEDGER = join(FLOW_HOME, "github-ledger.json");
const ONCE = process.argv.includes("--once");
const PER_SECOND = RESOLUTION === "360p" ? 1 : 3;

const run = promisify(execFile);
const sleep = (s) => new Promise((r) => setTimeout(r, s * 1000));
const log = (...a) => console.log(new Date().toLocaleTimeString(), ...a);
const today = () => new Date().toLocaleDateString("en-CA");
const gh = async (...args) => (await run("gh", args, { maxBuffer: 32 * 1024 * 1024 })).stdout;
const cap = (job) => Math.ceil(job.seconds * PER_SECOND) + 5; // a little room for a price change, not a double charge

function ledger() {
  let book = { date: today(), spent: 0, failed: {}, started: {} };
  try {
    book = { ...book, ...JSON.parse(readFileSync(LEDGER, "utf8")) };
  } catch {}
  return book.date === today() ? book : { ...book, date: today(), spent: 0, failed: {} };
}
const save = (book) => (mkdirSync(FLOW_HOME, { recursive: true }), writeFileSync(LEDGER, JSON.stringify(book, null, 2)));

// ── flow-mcp on this PC ──
async function flow(method, body) {
  const token = existsSync(join(FLOW_HOME, "token")) ? readFileSync(join(FLOW_HOME, "token"), "utf8").trim() : "";
  const res = await fetch(`http://127.0.0.1:${FLOW_PORT}/api/${method}`, {
    method: "POST",
    headers: { "x-flow-token": token, "content-type": "application/json" },
    body: JSON.stringify(body ?? {}),
    signal: AbortSignal.timeout(15 * 60_000),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? `flow-mcp answered ${res.status}`);
  return data;
}

async function wait(id) {
  for (;;) {
    const out = await flow("wait", { job_ids: [id], timeout_seconds: 120 });
    if (out.finished) return out.jobs?.[0];
  }
}

/** The channel's host as a Flow character: use the one already in the account, else have it drawn (free). */
async function character(c) {
  const have = (await flow("characters")).map((x) => x.name);
  const name = [c.name, ...c.also].find((n) => have.includes(n));
  if (name) return name;
  log(`Drawing the character "${c.name}" (free)`);
  await flow("character", { name: c.name, describe: c.look });
  return c.name;
}

/** Flow made and charged for the clip but the page lost sight of it: download it by title, which is free. */
async function recover(job, rounds = 12) {
  for (let i = 0; i < rounds; i++) {
    for (const length of [100, 70, 40]) {
      const found = await flow("download", { project: "ytos-recovered", assets: [job.prompt.slice(0, length).trim()] }).catch(() => ({}));
      const file = (found.files ?? []).find((f) => f.endsWith(".mp4"));
      if (file) return file;
    }
    if (i < rounds - 1) await sleep(PAUSE);
  }
  return null;
}

async function make(job, book) {
  // Started before but never delivered (PC switched off mid-clip): it may be sitting in Flow, already paid for.
  if (book.started[job.key]) {
    const file = await recover(job, 1);
    if (file) return file;
  }
  const references = [];
  for (const c of job.characters.slice(0, 3)) references.push(`asset:${await character(c)}`);
  const scene = { prompt: job.prompt, type: "video", aspect_ratio: job.aspect, duration: job.seconds, resolution: RESOLUTION, model: MODEL, max_credits: cap(job), retries: 0 };
  if (references.length) scene.reference_images = references;
  book.started[job.key] = new Date().toISOString();
  save(book);
  const id = (await flow("generate", { project: "ytos", scenes: [scene] })).jobs?.[0]?.id;
  if (!id) throw new Error("flow-mcp queued nothing");
  const done = await wait(id);
  const nothing = /nothing was generated/i.test(done?.error ?? "");
  if (!nothing && (done?.status === "done" || done?.credits > 0)) {
    book.spent += Number.isFinite(done.credits) ? done.credits : cap(job);
    save(book);
  }
  const file = (done?.files ?? []).find((f) => f.endsWith(".mp4"));
  if (done?.status === "done" && file) return file;
  if (nothing) {
    delete book.started[job.key];
    save(book);
  } else {
    log("Flow lost sight of the clip; looking for it in the project (free)");
    const found = await recover(job);
    if (found) return found;
  }
  throw new Error(done?.error ?? `Flow ended with ${done?.status ?? "no result"}`);
}

// ── GitHub ──
async function uploaded(release) {
  try {
    return new Set(JSON.parse(await gh("release", "view", release, "--repo", REPO, "--json", "assets")).assets.map((a) => a.name));
  } catch (error) {
    if (!/not found/i.test(String(error.stderr))) throw error;
    await gh("release", "create", release, "--repo", REPO, "--prerelease", "--title", "Flow clips", "--notes", "Clips for videos being made. Not releases of this software.");
    return new Set();
  }
}

const ready = async () => {
  const status = await flow("status", { detailed: true }).catch((e) => ({ error: `flow-mcp isn't answering (${e.message})` }));
  if (status.error) return { problem: status.error };
  if (!status.flow?.signedIn || !status.flow?.inProject) return { problem: status.flow?.hint ?? "Open a Flow project in the Flow Chrome window" };
  const text = String(status.flow.credits_remaining ?? "").replace(/[^\d]/g, "");
  return { credits: text ? Number(text) : Infinity };
};

let lastIdle = 0;
let streak = 0;

async function tick() {
  const queue = JSON.parse(await gh("api", `repos/${REPO}/contents/pipeline/flow_queue.json?ref=${BRANCH}`, "-H", "Accept: application/vnd.github.raw+json"));
  const have = await uploaded(queue.release);
  const book = ledger();
  const todo = queue.jobs.filter((j) => !have.has(`${j.key}.mp4`));
  const missing = (j) => todo.some((x) => x.video_id === j.video_id && x.channel === j.channel);

  for (const j of queue.jobs) {
    // All clips are there but the video is still in the queue: the final render was never started.
    const name = `${j.channel}/${j.video_id}`;
    if (!missing(j) && book.rendered?.[name] !== today()) {
      await render(j, book);
      return 5;
    }
  }
  const job = todo.find((j) => (book.failed[j.key] ?? 0) < 2);
  if (!job) {
    if (Date.now() - lastIdle > 15 * 60_000) log(todo.length ? `${todo.length} clip(s) failed twice today; trying again tomorrow` : "No clips needed right now");
    lastIdle = Date.now();
    return POLL;
  }
  const state = await ready();
  if (state.problem) return log(state.problem), POLL;
  const left = Math.min(state.credits, DAILY - book.spent);
  if (left < job.seconds * PER_SECOND) {
    log(`${todo.length} clip(s) to go, but only ${Math.max(left, 0)} credits left (this one needs ${job.seconds * PER_SECOND}). Checking again in an hour`);
    return 60 * 60;
  }
  log(`${job.video_id} ${job.shot}: ${job.seconds}s, up to ${cap(job)} credits (${todo.length} clip(s) to go)`);
  try {
    const file = await make(job, book);
    const named = join(tmpdir(), `${job.key}.mp4`);
    copyFileSync(file, named);
    await gh("release", "upload", queue.release, named, "--repo", REPO, "--clobber");
    delete book.started[job.key];
    save(book);
    log(`Delivered. ${book.spent} credits used today`);
    streak = 0;
    if (todo.filter((j) => j.video_id === job.video_id && j.channel === job.channel).length === 1) await render(job, book);
    return 5;
  } catch (error) {
    book.failed[job.key] = (book.failed[job.key] ?? 0) + 1;
    save(book);
    log(`Failed: ${String(error.stderr || error.message).slice(0, 500)}`);
    if (++streak < 3) return 30;
    streak = 0;
    log("Three failures in a row: pausing 30 minutes so no credits are wasted. Check the Flow Chrome window");
    return 30 * 60;
  }
}

async function render(job, book) {
  await gh("workflow", "run", "yt-render.yml", "--repo", REPO, "--ref", BRANCH, "-f", `channel=${job.channel}`, "-f", `video_id=${job.video_id}`);
  book.rendered = { ...book.rendered, [`${job.channel}/${job.video_id}`]: today() };
  save(book);
  log(`All clips are in: the finished video will be on your dashboard in a few minutes`);
}

log(`Flow worker for ${REPO}: ${RESOLUTION}, ${MODEL}, at most ${DAILY} credits a day`);
for (;;) {
  const seconds = await tick().catch((e) => (log(`Error: ${String(e.stderr || e.message).slice(0, 500)}`), POLL));
  if (ONCE) break;
  await sleep(seconds);
}
