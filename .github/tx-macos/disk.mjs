import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { statfsSync, statSync, fstatSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Client from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import { runMigrations } from "./src/persistence/Migrations.ts";
import { layerFromPath } from "./src/persistence/Sqlite.ts";
import { populate } from "./populate.mjs";

assert.equal(process.env.GITHUB_ACTIONS, "true");
const path = process.env.RUNNER_TEMP + "/sample.sqlite";
const free = () => {
  const { bavail, bsize } = statfsSync(process.env.RUNNER_TEMP);
  return bavail * bsize;
};
const target = Math.min(Number(process.env.MB) * 1e6, Math.floor((free() - 2e9) / 2));
assert(target > 400e6);
if (process.env.SEED_ONLY || Number(process.env.MB) !== 14000 || process.platform !== "darwin") {
  await Effect.runPromise(runMigrations({ toMigrationInclusive: 133 }).pipe(
    Effect.provide(Client.layer({ filename: path })),
  ));
  populate(path, target);
  if (process.env.SEED_ONLY) process.exit(0);
}
const bytes = statSync(path).size;
const before = free();
if (process.platform === "darwin") {
  assert.match(execFileSync("diskutil", ["info", "/System/Volumes/Data"], { encoding: "utf8" }), /File System Personality: +APFS/i);
  execFileSync("/bin/cp", ["-c", path, path + ".clone"]);
}
console.log("baseline", { bytes, before, cloneCost: before - free() });
let peak = 0, row, start, previous = 0, salt, timer;
const privatePages = new Set();
const started = performance.now();
function sample() {
  const loss = before - free();
  peak = Math.max(peak, loss);
  row.loss = Math.max(row.loss, loss);
  row.wal = Math.max(row.wal, statSync(path + "-wal", { throwIfNoEntry: false })?.size ?? 0);
  // SQLite unlinks temporary sort files on open. The writer thread shares our fd table.
  let temp = 0;
  for (let fd = 3; fd < 96; fd++) {
    try {
      const s = fstatSync(fd);
      if (s.isFile() && !s.nlink) temp += s.blocks * 512;
    } catch (e) {
      if (e.code !== "EBADF") throw e;
    }
  }
  row.temp = Math.max(row.temp, temp);
}
globalThis.beginStep = (id) => {
  row = { id, loss: 0, wal: 0, temp: 0 };
  sample();
  timer = setInterval(sample, 20);
  start = performance.now();
};
globalThis.endStep = () => {
  row.ms = Math.round(performance.now() - start);
  clearInterval(timer);
  sample();
  // Read committed page numbers from the WAL index between transactions. A separate
  // process must close the descriptor to preserve the writer's POSIX locks.
  const shm = execFileSync("/bin/cat", [path + "-shm"], { maxBuffer: 128 << 20 });
  const generation = shm.toString("hex", 32, 40);
  if (generation !== salt) previous = 0;
  salt = generation;
  const frames = shm.readUInt32LE(16);
  const pages = new Set();
  for (let i = previous; i < frames; i++) {
    const n = i + 34;
    const page = shm.readUInt32LE(Math.floor(n / 4096) * 32768 + (n % 4096) * 4);
    assert(page > 0);
    pages.add(page);
    if (page * 4096 <= bytes) privatePages.add(page);
  }
  previous = frames;
  row.changed = pages.size;
  row.privatePages = privatePages.size;
  row.growth = shm.readUInt32LE(20) * 4096 - bytes;
  row.fileGrowth = statSync(path).size - bytes;
  console.log("step", JSON.stringify(row));
};
try {
  await Effect.runPromise(Effect.void.pipe(Effect.provide(layerFromPath(path)), Effect.provide(NodeServices.layer)));
} finally {
  clearInterval(timer);
}
sample();
console.log("migration", { wallMs: performance.now() - started, maxRSSKiB: process.resourceUsage().maxRSS });
console.log("result", { bytes, peak, after: before - free(), growth: statSync(path).size - bytes });
const db = new DatabaseSync(path, { readOnly: true });
assert.equal(db.prepare("SELECT MAX(migration_id) AS id FROM effect_sql_migrations").get().id, 178);
assert.equal(db.prepare("PRAGMA quick_check").get().quick_check, "ok");
db.close();
