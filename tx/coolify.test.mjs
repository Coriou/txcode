import assert from "node:assert/strict";
import test from "node:test";

import { compact, configuration, observe } from "../apps/server/src/usage/CoolifySnapshot.ts";

const now = 1_800_000_000;
const marker = "PrivateMarker";
const app = (uuid, status = "running:healthy") => ({
  uuid,
  type: "application",
  name: marker,
  status,
});
const server = (uuid, resources = [], age = 12) => ({
  uuid,
  resources,
  ip: marker,
  name: marker,
  user: marker,
  sentinel_updated_at: new Date((now - age) * 1000).toISOString(),
  settings: { force_disabled: false, is_reachable: true, is_usable: true, sentinel_token: marker },
});
const machine = { label: "Blue", ids: ["one"], labels: { web: "Site", db: "Store", svc: "Tools" } };
const instance = { origin: "https://alpha.invalid", account: "alpha", machines: [machine] };
const config = (...instances) => ({ service: "sample-coolify", instances });
const setup = (...machines) => configuration(config({ ...instance, machines })).instances;
const convert = (instances, ...records) =>
  compact(now, instances, [new Map(records.map((row) => [row.uuid, observe(row, row.uuid, now)]))]);
const read = (row) => convert(setup(machine), row);

test("only local labels pass through, even for simple ASCII names and inherited keys", () => {
  const source = server("one", [
    { ...app("web"), fqdn: marker, environment_variables: [{ value: marker }] },
    { ...app("db", "exited:unhealthy"), type: "standalone-postgresql", password: marker },
    { ...app("svc", "degraded:healthy"), type: "service", docker_compose: marker },
    app("__proto__"),
    app("constructor"),
  ]);
  const result = read(source);
  assert.deepEqual(result, {
    v: 1,
    at: now,
    partial: false,
    hosts: [["Blue", "ok", 12, null, null, null, null, 0]],
    resources: [
      [0, "d", "Store", "down", null, null],
      [0, "s", "Tools", "warn", null, null],
      [0, "a", "App 4", "ok", null, null],
      [0, "a", "App 5", "ok", null, null],
      [0, "a", "Site", "ok", null, null],
    ],
  });
  assert.ok(!JSON.stringify(result).includes(marker));
});

test("aliases keep the worst result and shortened inventories cannot silently drop a failure", () => {
  const instances = setup({ ...machine, ids: ["one", "two"] });
  const first = server("one", [app("web")]);
  const other = server("two", [app("web", "exited"), app("svc")], 22);
  other.settings.is_reachable = false;
  const full = convert(instances, first, other);
  assert.deepEqual(full.hosts[0].slice(0, 3), ["Blue", "down", 22]);
  assert.deepEqual(
    full.resources.map((r) => r[3]),
    ["down", "ok"],
  );
  for (const missing of [[], [server("two")], [server("two", null)]]) {
    const result = convert(instances, first, ...missing);
    assert.equal(result.partial, true);
    assert.deepEqual(
      result.resources.map((r) => r.slice(2, 4)),
      [
        ["Tools", "?"],
        ["Site", "ok"],
      ],
    );
  }
  assert.deepEqual(convert(instances, first, other), full);
});

test("disabled, placeholder and ambiguous servers cannot claim success", () => {
  const source = server("one");
  for (const ip of ["1.2.3.4", "0.0.0.0", "::", "", " ", null])
    assert.equal(read({ ...source, ip }).hosts[0][1], "down");
  for (const [fields, state] of [
    [{ force_disabled: true }, "down"],
    [{ is_usable: false }, "warn"],
    [{ force_disabled: "false" }, "?"],
    [{ is_reachable: "yes" }, "?"],
  ]) {
    assert.equal(
      read({ ...source, settings: { ...source.settings, ...fields } }).hosts[0][1],
      state,
    );
  }
  for (const fields of [
    { settings: null },
    { resources: Array(257).fill(app("web")) },
    { uuid: "other" },
  ]) {
    assert.equal(observe({ ...source, ...fields }, "one", now), undefined);
  }
});

test("a fresh reply cannot renew an old or impossible heartbeat or hide an outage", () => {
  const source = server("one", [app("web"), app("db", "exited")], 301);
  const old = read(source);
  assert.deepEqual(old.hosts[0].slice(1, 3), ["old", 301]);
  assert.deepEqual(
    old.resources.map((r) => r[3]),
    ["down", "old"],
  );
  for (const stamp of [
    null,
    undefined,
    "2027-02-31 00:00:00",
    server("one", [], -1).sentinel_updated_at,
    "bad",
  ]) {
    const result = read({ ...source, sentinel_updated_at: stamp });
    assert.deepEqual(result.hosts[0].slice(1, 3), ["?", null]);
    assert.deepEqual(
      result.resources.map((r) => r[3]),
      ["down", "?"],
    );
  }
  source.sentinel_updated_at = server("one", [], 300)
    .sentinel_updated_at.slice(0, 19)
    .replace("T", " ");
  assert.deepEqual(read(source).hosts[0].slice(1, 3), ["ok", 300]);
});

test("distinguish startup, unmonitored, unhealthy and exited resources", () => {
  for (const [status, state] of [
    ["running:healthy:excluded", "?"],
    ["running:unknown", "run"],
    ["running", "run"],
    ["running:unhealthy", "warn"],
    ["running:starting", "wait"],
    ["created:unknown", "wait"],
    ["starting:unhealthy", "wait"],
    ["exited", "down"],
    ["stopped", "down"],
    ["running:healthy\n", "?"],
    [null, "?"],
    [["running"], "?"],
  ]) {
    assert.equal(read(server("one", [app("web", status)])).resources[0][3], state);
  }
  const huge = "x".repeat(100000);
  const result = read(
    server("one", [
      null,
      {},
      app(huge),
      app("../etc"),
      { ...app("bad"), type: ["application"] },
      app("web", huge),
    ]),
  );
  assert.equal(result.partial, true);
  assert.deepEqual(result.resources, [[0, "a", "Site", "?", null, null]]);
});

test("reject ambiguous mappings, untrusted labels and anything except canonical HTTPS origins", () => {
  for (const machines of [
    [machine, machine],
    [machine, { ...machine, label: "Green" }],
    [{ ...machine, ids: [] }],
    [{ ...machine, ids: ["../etc"] }],
    [{ ...machine, label: "a".repeat(25) }],
    [{ ...machine, labels: { db: "a\nb" } }],
  ]) {
    assert.equal(configuration(config({ ...instance, machines })), undefined);
  }
  for (const origin of [
    "http://alpha.invalid",
    "https://u@alpha.invalid",
    "https://alpha.invalid/",
    "https://alpha.invalid?q",
    "https://alpha.invalid#x",
    "file:///tmp",
  ]) {
    assert.equal(configuration(config({ ...instance, origin })), undefined);
  }
  assert.equal(configuration(config(instance, instance)), undefined);
});

test("ten hosts and 120 full labels fit, late failures displace less severe rows", (t) => {
  const machines = Array.from({ length: 10 }, (_, i) => ({
    label: ("Host" + i).padEnd(24, "x"),
    ids: ["id" + i],
  }));
  const rows = Array.from({ length: 120 }, (_, i) => app("r" + i, "starting:unknown"));
  machines[0].labels = Object.fromEntries(rows.map((row) => [row.uuid, row.uuid.padEnd(24, "x")]));
  const records = machines.map((m, i) => server(m.ids[0], i ? [] : rows));
  const instances = setup(...machines);
  const result = convert(instances, ...records);
  assert.equal(result.partial, false);
  assert.equal(result.resources.length, 120);
  const bytes = Buffer.byteLength(JSON.stringify(result));
  t.diagnostic("Full fixture, compact JSON bytes = " + bytes);
  assert.ok(bytes <= 8192);
  records[9].resources.push(app("last", "exited"));
  const overflow = convert(instances, ...records);
  assert.equal(overflow.partial, true);
  assert.equal(overflow.hosts[0][1], "?");
  assert.equal(overflow.resources.length, 120);
  assert.deepEqual(overflow.resources[0].slice(0, 4), [9, "a", "App 1", "down"]);
});
