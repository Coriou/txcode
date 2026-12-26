import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { statfsSync, statSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import * as NodeServices from "@effect/platform-node/NodeServices";
import * as Client from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import { runMigrations } from "./src/persistence/Migrations.ts";
import { layerFromPath } from "./src/persistence/Sqlite.ts";
import { populate } from "./populate.mjs";

assert.equal(process.env.RUNNER_ENVIRONMENT, "github-hosted");
const path = process.env.RUNNER_TEMP + "/sample.sqlite";
const free = () => {
  const { bavail, bsize } = statfsSync(process.env.RUNNER_TEMP);
  return bavail * bsize;
};
if (process.platform === "linux") {
  const size = Math.min(18e9, free() - 6e9);
  assert(size > 14e9);
  await Effect.runPromise(runMigrations({ toMigrationInclusive: 133 }).pipe(
    Effect.provide(Client.layer({ filename: path })),
  ));
  populate(path, size);
  process.exit(0);
}
assert.equal(process.arch, "x64");
const io = () => execFileSync("./io", { encoding: "utf8" }).trim().split(" ").map(Number);
const bytes = statSync(path).size;
const before = free();
const [reads, writes] = io();
let peak = 0, wal = 0;
const sample = () => {
  peak = Math.max(peak, before - free());
  wal = Math.max(wal, statSync(path + "-wal", { throwIfNoEntry: false })?.size ?? 0);
};
const timer = setInterval(sample, 20);
const start = performance.now();
try {
  await Effect.runPromise(Effect.void.pipe(Effect.provide(layerFromPath(path)), Effect.provide(NodeServices.layer)));
} finally {
  clearInterval(timer);
  sample();
  const ms = performance.now() - start;
  const [r, w] = io();
  console.log("measured", JSON.stringify({ reader: process.env.READER, bytes, ms, read: r - reads,
    written: w - writes, before, peak, wal, growth: statSync(path).size - bytes }));
}
const db = new DatabaseSync(path, { readOnly: true });
assert.equal(db.prepare("SELECT MAX(migration_id) AS id FROM effect_sql_migrations").get().id, 185);
assert.equal(db.prepare("PRAGMA quick_check").get().quick_check, "ok");
db.close();
