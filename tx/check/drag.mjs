// Exercise the built web app against a disposable server, including a cold restart.
import * as NodeAssert from "node:assert/strict";
import * as NodeChildProcess from "node:child_process";
import * as NodeEvents from "node:events";
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import * as NodePath from "node:path";
import * as NodeSqlite from "node:sqlite";
import * as NodeTimersPromises from "node:timers/promises";

NodeAssert.equal(process.env.GITHUB_ACTIONS, "true");
const webRequire = NodeModule.createRequire(NodePath.resolve("apps/web/package.json"));
const { chromium } = webRequire("playwright");
let root = NodeFS.mkdtempSync(NodePath.resolve(process.env.RUNNER_TEMP, "drag-"));
const frames = NodePath.resolve(process.env.RUNNER_TEMP, "frames");
NodeFS.mkdirSync(frames);
const env = {
  ...process.env,
  HOME: root,
  T3CODE_TELEMETRY_ENABLED: "false",
  T3CODE_ENVIRONMENT_LABEL: "Sample",
};
const bin = NodePath.resolve("apps/server/dist/bin.mjs");
const origin = "http://127.0.0.1:4557";
const cli = (...args) =>
  NodeChildProcess.execFileSync(process.execPath, [bin, ...args], {
    cwd: root,
    env,
    encoding: "utf8",
    timeout: 60000,
  }).trim();
async function until(probe) {
  for (let i = 0; i < 200; i++) {
    if (await probe()) return;
    await NodeTimersPromises.setTimeout(150);
  }
  throw new Error("Timed out: " + probe);
}

async function serve(test) {
  const args = [bin, "serve", "--host", "127.0.0.1", "--port", "4557"];
  const server = NodeChildProcess.spawn(process.execPath, args, {
    cwd: root,
    env,
    stdio: "ignore",
  });
  try {
    await until(async () => {
      NodeAssert.equal(server.exitCode, null, "server exited");
      return fetch(origin + "/api/auth/session").then(
        (response) => response.ok,
        () => false,
      );
    });
    await test();
  } finally {
    if (server.exitCode === null) {
      const stopped = NodeEvents.once(server, "exit");
      server.kill("SIGTERM");
      await stopped;
    }
  }
}

const names = ["Layout", "Navigation", "Typography", "Spacing", "Palette"];
async function seed(grouped = false) {
  const token = cli("auth", "session", "issue", "--token-only", "--label", "sample");
  for (const title of ["Atlas", "Studio"]) {
    const workspaceRoot = NodePath.resolve(root, title);
    NodeFS.mkdirSync(workspaceRoot);
    const response = await fetch(origin + "/api/projects/mutate", {
      method: "POST",
      headers: { authorization: "Bearer " + token, "content-type": "application/json" },
      body: JSON.stringify({
        type: "project.create",
        commandId: crypto.randomUUID(),
        projectId: title,
        title,
        workspaceRoot,
      }),
    });
    NodeAssert.ok(response.ok, "create project: " + response.status);
  }
  const calls = [];
  function dispatch(payload) {
    calls.push({
      tag: "orchestration.dispatchCommand",
      payload: { commandId: crypto.randomUUID(), ...payload },
    });
  }
  for (const [i, title] of names.entries()) {
    dispatch({
      type: "thread.create",
      projectId: i === 4 ? "Studio" : "Atlas",
      threadId: title,
      title,
      createdBy: "user",
      creationSource: "web",
      modelSelection: { instanceId: "codex", model: "sample" },
      runtimeMode: "approval-required",
      interactionMode: "default",
      branch: null,
      worktreePath: null,
    });
    if (i < 3) dispatch({ type: "thread.pin", threadId: title, orderKey: ["bn", "cn", "dn"][i] });
  }
  if (grouped) {
    for (const threadId of ["Layout", "Navigation", "Spacing"])
      dispatch({ type: "thread.group.set", threadId, group: { id: "pair", name: "Sketch" } });
  }
  const replies = JSON.parse(
    NodeChildProcess.execFileSync(process.execPath, ["tx/check/rpc.mjs", origin], {
      input: JSON.stringify({ token, calls }),
      encoding: "utf8",
      timeout: 60000,
    }),
  );
  for (const reply of replies)
    NodeAssert.equal(reply._tag, "Success", JSON.stringify(reply).slice(0, 350));
}

function saved() {
  const path = NodePath.resolve(root, ".txcode/userdata/statev2.sqlite");
  const db = new NodeSqlite.DatabaseSync(path, { readOnly: true });
  try {
    const threads = db
      .prepare("SELECT payload_json FROM orchestration_v2_projection_threads")
      .all()
      .map((row) => JSON.parse(row.payload_json));
    return threads
      .filter((t) => t.pinnedAt)
      .sort((a, b) => (a.pinOrderKey < b.pinOrderKey ? -1 : 1))
      .map((t) => t.title)
      .join();
  } finally {
    db.close();
  }
}

const browser = await chromium.launch({ chromiumSandbox: true });
async function open(folders, expected, test) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const row = (title) =>
    page.locator("li[data-thread-item] [data-sidebar-row]").filter({ hasText: title });
  const studio = page.locator("[data-project-folder]").filter({ hasText: "Studio" });
  const checkOrder = async (order) => {
    await page.waitForFunction((titles) => {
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
      path: NodePath.resolve(frames, String(frame++).padStart(3, "0") + ".png"),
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
    const session = await page.request.post(origin + "/api/auth/browser-session", {
      data: { credential },
    });
    NodeAssert.ok(session.ok(), "browser session: " + session.status());
    await page.addInitScript((boringSidebarEnabled) => {
      localStorage.setItem(
        "t3code:client-settings:v1",
        JSON.stringify({
          boringSidebarEnabled,
          onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
        }),
      );
    }, folders);
    await page.goto(origin);
    if (expected) await checkOrder(expected);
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
      console.log("Escape cancelled the pin drag");
      await drag("Layout", row("Spacing"));
      await checkOrder(moved);
      console.log("Dropping below the pins left the order alone");
      await drag("Typography", studio);
      const destination = page.getByRole("dialog").getByRole("option").first();
      await destination
        .filter({ hasText: "Studio" })
        .and(page.locator("[data-highlighted]"))
        .waitFor();
      console.log("Project picker opened with Studio first and highlighted");
      await page.keyboard.press("Escape");
      await checkOrder(moved);
    });
  });
  console.log("Restarting server and opening a fresh browser context");
  await serve(async () => {
    await open(true, moved, async ({ page, row }) => {
      for (const title of ["Layout", "Typography"]) {
        await row(title).focus();
        await page.keyboard.press("Enter");
        await page.waitForFunction((id) => location.pathname.endsWith("/" + id), title);
      }
      console.log("Enter opened the second and first pins");
      const logo = page.locator('svg[aria-label="Tx"] path');
      const path = await logo.first().getAttribute("d");
      NodeAssert.ok(path.endsWith("L81.565 93Z"));
      for (const copy of await logo.all()) NodeAssert.equal(await copy.getAttribute("d"), path);
      await page.goto(origin + "/settings/general");
      await page
        .getByLabel("Failure alerts")
        .evaluate((el) => el.scrollIntoView({ block: "center" }));
      await page.screenshot({
        path: NodePath.resolve(frames, "settings.png"),
        animations: "disabled",
      });
      await page.goto(origin + "/wrapped");
      const mark = page.locator(".wr-mark path");
      await mark.waitFor();
      NodeAssert.equal(await mark.getAttribute("d"), path);
      await page.screenshot({
        path: NodePath.resolve(frames, "wrapped.png"),
        animations: "disabled",
      });
    });
    await open(false, moved, async ({ row, drag, checkOrder }) => {
      await drag("Typography", row("Navigation"));
      await checkOrder(initial);
    });
  });
  for (const folders of [true, false]) {
    root = env.HOME = NodeFS.mkdtempSync(NodePath.resolve(process.env.RUNNER_TEMP, "group-"));
    const data = NodePath.join(root, ".txcode/userdata");
    NodeFS.mkdirSync(data, { recursive: true });
    NodeFS.writeFileSync(NodePath.join(data, "settings.json"), '{"threadGroupsEnabled":true}');
    await serve(async () => {
      await seed(true);
      await open(folders, null, async ({ page, row, drag }) => {
        const heading = page.locator('[data-sidebar-row="group:pinned:pair"]');
        const composer = page.locator("form[data-thread-context-drop]");
        await heading.waitFor();
        await row("Typography").click();
        await composer.waitFor();
        await composer.evaluate((el) => {
          window.drops = [];
          el.addEventListener("t3-thread-context-drop", (event) =>
            window.drops.push(event.detail.map((ref) => ref.threadId).sort()),
          );
        });
        async function deliver(source, target) {
          await source.hover();
          const a = await source.boundingBox();
          const b = await target.boundingBox();
          await page.mouse.move(a.x + 45, a.y + a.height / 2);
          await page.mouse.down();
          await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 24 });
          await page.mouse.up();
        }
        const members = ["Layout", "Navigation", "Spacing"];
        await deliver(heading, composer);
        await until(async () => (await page.evaluate(() => window.drops.length)) === 1);
        NodeAssert.deepEqual(await page.evaluate(() => window.drops[0]), members);
        await deliver(row("Layout"), composer);
        await deliver(heading, row("Typography"));
        await until(() => saved() !== initial);
        await heading.click();
        await row("Layout").waitFor({ state: "hidden" });
        await deliver(heading, composer);
        NodeAssert.deepEqual(await page.evaluate(() => window.drops.at(-1)), members);
        await deliver(heading, row("Typography"));
        await until(() => saved() === initial);
        await heading.click();
        await row("Spacing").waitFor();
        await drag("Spacing", row("Navigation"));
        await until(() => saved() === "Layout,Spacing,Navigation,Typography");
        console.log("Pinned group move saved", folders, saved());
      });
    });
  }
} finally {
  await browser.close();
}
