// Exercise the built web app against a disposable server, including a cold restart.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdirSync, mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { setTimeout as delay } from "node:timers/promises";

assert.equal(process.env.GITHUB_ACTIONS, "true");
const { chromium } = createRequire(resolve("apps/web/package.json"))("playwright");
const root = mkdtempSync(resolve(process.env.RUNNER_TEMP, "drag-"));
const frames = resolve(process.env.RUNNER_TEMP, "frames");
mkdirSync(frames);
const env = { ...process.env, HOME: root, T3CODE_TELEMETRY_ENABLED: "false", T3CODE_ENVIRONMENT_LABEL: "Sample" };
const bin = resolve("apps/server/dist/bin.mjs");
const origin = "http://127.0.0.1:4557";
const cli = (...args) =>
  execFileSync(process.execPath, [bin, ...args], { cwd: root, env, encoding: "utf8", timeout: 60000 }).trim();
async function until(probe) {
  for (let i = 0; i < 200; i++) {
    if (await probe()) return;
    await delay(150);
  }
  throw new Error("Timed out: " + probe);
}

async function serve(test) {
  const server = spawn(process.execPath, [bin, "serve", "--host", "127.0.0.1", "--port", "4557"], {
    cwd: root, env, stdio: "ignore",
  });
  try {
    await until(async () => {
      assert.equal(server.exitCode, null, "server exited");
      return fetch(origin + "/api/auth/session").then((response) => response.ok, () => false);
    });
    await test();
  } finally {
    if (server.exitCode === null) {
      const stopped = once(server, "exit");
      server.kill("SIGTERM");
      await stopped;
    }
  }
}

const names = ["Layout", "Navigation", "Typography", "Spacing", "Palette"];
async function seed() {
  const token = cli("auth", "session", "issue", "--token-only", "--label", "sample");
  for (const title of ["Atlas", "Studio"]) {
    const workspaceRoot = resolve(root, title);
    mkdirSync(workspaceRoot);
    const response = await fetch(origin + "/api/projects/mutate", {
      method: "POST",
      headers: { authorization: "Bearer " + token, "content-type": "application/json" },
      body: JSON.stringify({ type: "project.create", commandId: crypto.randomUUID(), projectId: title, title, workspaceRoot }),
    });
    assert.ok(response.ok, "create project: " + response.status);
  }
  const calls = [];
  function dispatch(payload) {
    calls.push({ tag: "orchestration.dispatchCommand", payload: { commandId: crypto.randomUUID(), ...payload } });
  }
  for (const [i, title] of names.entries()) {
    dispatch({
      type: "thread.create", projectId: i === 4 ? "Studio" : "Atlas", threadId: title, title,
      createdBy: "user", creationSource: "web", modelSelection: { instanceId: "codex", model: "sample" },
      runtimeMode: "approval-required", interactionMode: "default", branch: null, worktreePath: null,
    });
    if (i < 3) dispatch({ type: "thread.pin", threadId: title, orderKey: ["bn", "cn", "dn"][i] });
  }
  const replies = JSON.parse(execFileSync(process.execPath, ["tx/check/rpc.mjs", origin], {
    input: JSON.stringify({ token, calls }), encoding: "utf8", timeout: 60000,
  }));
  for (const reply of replies) assert.equal(reply._tag, "Success", JSON.stringify(reply).slice(0, 350));
}

function saved() {
  const db = new DatabaseSync(resolve(root, ".t3/userdata/statev2.sqlite"), { readOnly: true });
  try {
    const threads = db.prepare("SELECT payload_json FROM orchestration_v2_projection_threads").all().map(row => JSON.parse(row.payload_json));
    return threads.filter(t => t.pinnedAt).sort((a,b) => a.pinOrderKey < b.pinOrderKey ? -1 : 1).map(t => t.title).join();
  } finally {
    db.close();
  }
}

const browser = await chromium.launch({ chromiumSandbox: true });
async function open(folders, expected, test) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const row = (title) => page.locator("li[data-thread-item] [data-sidebar-row]").filter({ hasText: title });
  const studio = page.locator("[data-project-folder]").filter({ hasText: "Studio" });
  const checkOrder = async (order) => {
    await page.waitForFunction(titles => {
      const rows = [...document.querySelectorAll("li[data-thread-item] [data-sidebar-row]")];
      return titles.every((title, i) => rows[i]?.innerText.includes(title));
    }, order.split(","));
    await until(() => saved() === order);
    console.log("Rendered and stored order", order);
  };
  let frame = 0;
  async function capture() {
    const bounds = await row("Layout").boundingBox();
    await page.screenshot({
      path: resolve(frames, String(frame++).padStart(3, "0") + ".png"),
      clip: { x: 0, y: 0, width: Math.ceil(bounds.x + bounds.width + 6), height: 680 },
    });
  }
  async function drag(from, to, mode) {
    await row(from).hover({ position: { x: 45, y: 20 } });
    const start = await row(from).boundingBox();
    const end = await to.boundingBox();
    const x = start.x + 45;
    const y = start.y + start.height / 2;
    await page.mouse.move(x, y);
    const record = mode === "record";
    if (record) await capture();
    await page.mouse.down();
    for (let step = 1; step <= 16; step++) {
      await page.mouse.move(x, y + (end.y + end.height / 2 - y) * (step / 16));
      if (record) await capture();
    }
    if (mode === "cancel") await page.keyboard.press("Escape");
    await page.mouse.up();
  }
  try {
    const { credential } = JSON.parse(cli("auth", "pairing", "create", "--json"));
    const session = await page.request.post(origin + "/api/auth/browser-session", { data: { credential } });
    assert.ok(session.ok(), "browser session: " + session.status());
    await page.addInitScript(boringSidebarEnabled => {
      localStorage.setItem("t3code:client-settings:v1", JSON.stringify({
        boringSidebarEnabled, onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
      }));
    }, folders);
    await page.goto(origin);
    await checkOrder(expected);
    await studio.waitFor({ state: folders ? "visible" : "detached" });
    await test({ page, row, studio, drag, checkOrder, capture });
  } catch (error) {
    console.error("Page text", (await page.locator("body").innerText()).slice(0, 500));
    throw error;
  } finally {
    await page.close();
  }
}

const initial = "Layout,Navigation,Typography";
const moved = "Typography,Layout,Navigation";
try {
  await serve(async () => {
    await seed();
    await open(true, initial, async ({ page, row, studio, drag, checkOrder, capture }) => {
      await drag("Typography", row("Layout"), "record");
      await checkOrder(moved);
      await row("Typography").hover();
      await capture();
      await drag("Layout", row("Typography"), "cancel");
      await checkOrder(moved);
      await drag("Typography", studio);
      await page.getByRole("dialog").getByRole("radio", { name: /Studio/, checked: true }).waitFor();
      console.log("Project move opened with Studio selected");
      await page.keyboard.press("Escape");
      await checkOrder(moved);
    });
  });
  console.log("Restarting server and opening a fresh browser context");
  await serve(async () => {
    await open(true, moved, async ({ page, row }) => {
      await row("Typography").focus();
      await page.keyboard.press("Enter");
      await page.waitForFunction(() => location.pathname.includes("Typography"));
      console.log("Enter opened the first pin");
    });
    await open(false, moved, async ({ row, drag, checkOrder }) => {
      await drag("Typography", row("Navigation"));
      await checkOrder(initial);
    });
  });
} finally {
  await browser.close();
}
