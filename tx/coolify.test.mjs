import * as NodeAssert from "node:assert/strict";
import * as NodeTest from "node:test";
import * as NodeChildProcess from "node:child_process";
import * as NodeCrypto from "node:crypto";
import * as NodeEvents from "node:events";
import * as NodeFSP from "node:fs/promises";
import * as NodeHttps from "node:https";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeTls from "node:tls";

import {
  compact,
  configuration,
  observe,
  sampled,
} from "../apps/server/src/usage/CoolifySnapshot.ts";
import * as CoolifyFeed from "../apps/server/src/usage/CoolifyFeed.ts";
import * as Lan from "../apps/server/src/usage/UsageFeedLan.ts";

const now = 1_800_000_000;
const marker = "PrivateMarker";
const app = (uuid, status = "running:healthy") => ({
  uuid,
  type: "application",
  name: "invalid.name",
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

NodeTest.test("private labels win and inherited keys cannot supply labels", () => {
  const source = server("one", [
    { ...app("web"), name: marker, fqdn: marker, environment_variables: [{ value: marker }] },
    { ...app("db", "exited:unhealthy"), type: "standalone-postgresql", password: marker },
    { ...app("svc", "degraded:healthy"), type: "service", docker_compose: marker },
    app("__proto__"),
    app("constructor"),
  ]);
  const result = read(source);
  NodeAssert.deepEqual(result, {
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
  NodeAssert.ok(!JSON.stringify(result).includes(marker));
});

NodeTest.test(
  "only whole label-safe names are clipped, with stable fallbacks after renames",
  () => {
    const instances = setup(machine);
    const prefix = "A".repeat(24);
    for (const [name, expected] of [
      ["My API_1-2", "My API_1-2"],
      [prefix + "A", prefix],
      [prefix + ".invalid", "App 1"],
      [prefix + "\n", "App 1"],
      ["_bad", "App 1"],
      ["é", "App 1"],
      [null, "App 1"],
      [["ok"], "App 1"],
      ["Renamed", "Renamed"],
    ]) {
      const row = { ...app("other", "exited"), name };
      NodeAssert.equal(convert(instances, server("one", [row])).resources[0][2], expected);
    }
    NodeAssert.deepEqual(convert(instances, server("one")).resources[0].slice(2, 4), [
      "Renamed",
      "?",
    ]);
  },
);

NodeTest.test(
  "only listed terminal states are off, sorted last, and scoped to their machine",
  () => {
    const instances = setup(
      { ...machine, ids: ["one", "alias"], stopped: ["web", "db", "svc", "mixed", "run", "sick"] },
      { label: "Green", ids: ["other"] },
    );
    const result = convert(
      instances,
      server("one", [
        app("web", "exited:unhealthy"),
        app("db", "dead"),
        app("svc", "stopped"),
        app("mixed", "exited"),
        app("run", "running"),
        app("sick", "running:unhealthy"),
      ]),
      server("alias", [app("mixed")]),
      server("other", [app("web", "exited")]),
    );
    NodeAssert.deepEqual(
      result.resources.map((r) => r[3]),
      ["down", "unhealthy", "run", "ok", "off", "off", "off"],
    );
    NodeAssert.equal(result.resources[0][0], 1);
    NodeAssert.equal(result.partial, false);
  },
);

NodeTest.test(
  "aliases keep the worst result and shortened inventories cannot silently drop a failure",
  () => {
    const instances = setup({ ...machine, ids: ["one", "two"] });
    const first = server("one", [app("web")]);
    const other = server("two", [app("web", "exited"), app("svc")], 22);
    other.settings.is_reachable = false;
    const full = convert(instances, first, other);
    NodeAssert.deepEqual(full.hosts[0].slice(0, 3), ["Blue", "down", 12]);
    NodeAssert.deepEqual(
      full.resources.map((r) => r[3]),
      ["down", "ok"],
    );
    for (const missing of [[], [server("two")], [server("two", null)]]) {
      const result = convert(instances, first, ...missing);
      NodeAssert.equal(result.partial, true);
      NodeAssert.deepEqual(
        result.resources.map((r) => r.slice(2, 4)),
        [
          ["Tools", "?"],
          ["Site", "ok"],
        ],
      );
    }
    NodeAssert.deepEqual(convert(instances, first, other), full);
  },
);

NodeTest.test("disabled, placeholder and ambiguous servers cannot claim success", () => {
  const source = server("one");
  for (const ip of ["1.2.3.4", "0.0.0.0", "::", "", " ", null])
    NodeAssert.equal(read({ ...source, ip }).hosts[0][1], "down");
  for (const [fields, state] of [
    [{ force_disabled: true }, "down"],
    [{ is_usable: false }, "warn"],
    [{ force_disabled: "false" }, "?"],
    [{ is_reachable: "yes" }, "?"],
  ]) {
    NodeAssert.equal(
      read({ ...source, settings: { ...source.settings, ...fields } }).hosts[0][1],
      state,
    );
  }
  for (const fields of [
    { settings: null },
    { resources: Array(257).fill(app("web")) },
    { uuid: "other" },
  ]) {
    NodeAssert.equal(observe({ ...source, ...fields }, "one", now), undefined);
  }
});

NodeTest.test("a fresh reply cannot renew an old or impossible heartbeat or hide an outage", () => {
  const source = server("one", [app("web"), app("db", "exited")], 301);
  const old = read(source);
  NodeAssert.deepEqual(old.hosts[0].slice(1, 3), ["old", 301]);
  NodeAssert.deepEqual(
    old.resources.map((r) => r[3]),
    ["down", "old"],
  );
  for (const stamp of [
    null,
    undefined,
    "2027-02-31 00:00:00",
    "1970-01-01 00:00:00",
    "1960-01-01 00:00:00",
    server("one", [], -6).sentinel_updated_at,
    "bad",
  ]) {
    const result = read({ ...source, sentinel_updated_at: stamp });
    NodeAssert.deepEqual(result.hosts[0].slice(1, 3), ["?", 0]);
    NodeAssert.deepEqual(
      result.resources.map((r) => r[3]),
      ["down", "?"],
    );
  }
  source.sentinel_updated_at = server("one", [], 300)
    .sentinel_updated_at.slice(0, 19)
    .replace("T", " ");
  NodeAssert.deepEqual(read(source).hosts[0].slice(1, 3), ["ok", 300]);
  // A few seconds of clock difference are normal and never give a negative age.
  for (const ahead of [-1, -5])
    NodeAssert.deepEqual(read(server("one", [], ahead)).hosts[0].slice(1, 3), ["ok", 0]);
});

NodeTest.test("distinguish startup, unmonitored, unhealthy and exited resources", () => {
  for (const [status, state] of [
    ["running:healthy:excluded", "?"],
    ["running:unknown", "run"],
    ["running", "run"],
    ["running:unhealthy", "unhealthy"],
    ["running:starting", "wait"],
    ["created:unknown", "wait"],
    ["starting:unhealthy", "wait"],
    ["exited", "down"],
    ["stopped", "down"],
    ["running:healthy\n", "?"],
    [null, "?"],
    [["running"], "?"],
  ]) {
    NodeAssert.equal(read(server("one", [app("web", status)])).resources[0][3], state);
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
  NodeAssert.equal(result.partial, true);
  NodeAssert.deepEqual(result.resources, [[0, "a", "Site", "?", null, null]]);
});

NodeTest.test(
  "reject ambiguous mappings, untrusted labels and anything except canonical HTTPS origins",
  () => {
    for (const machines of [
      [machine, machine],
      ...[null, "web", ["web", "web"], ["invalid/id"], [{}]].map((stopped) => [
        { ...machine, stopped },
      ]),
      [machine, { ...machine, label: "Green" }],
      [{ ...machine, ids: [] }],
      [{ ...machine, ids: ["../etc"] }],
      [{ ...machine, label: "a".repeat(25) }],
      [{ ...machine, labels: { db: "a\nb" } }],
    ]) {
      NodeAssert.equal(configuration(config({ ...instance, machines })), undefined);
    }
    for (const origin of [
      "http://alpha.invalid",
      "https://u@alpha.invalid",
      "https://alpha.invalid/",
      "https://alpha.invalid?q",
      "https://alpha.invalid#x",
      "file:///tmp",
    ]) {
      NodeAssert.equal(configuration(config({ ...instance, origin })), undefined);
    }
    NodeAssert.equal(configuration(config(instance, instance)), undefined);
  },
);

NodeTest.test("ten hosts and 120 full labels fit, late failures displace less severe rows", (t) => {
  const machines = Array.from({ length: 10 }, (_, i) => ({
    label: ("Host" + i).padEnd(24, "x"),
    ids: ["id" + i],
  }));
  const rows = Array.from({ length: 120 }, (_, i) => app("r" + i, "starting:unknown"));
  machines[0].labels = Object.fromEntries(rows.map((row) => [row.uuid, row.uuid.padEnd(24, "x")]));
  const records = machines.map((m, i) => server(m.ids[0], i ? [] : rows));
  const instances = setup(...machines);
  const result = convert(instances, ...records);
  NodeAssert.equal(result.partial, false);
  NodeAssert.equal(result.resources.length, 120);
  const bytes = Buffer.byteLength(JSON.stringify(result));
  t.diagnostic("Full fixture, compact JSON bytes = " + bytes);
  NodeAssert.ok(bytes <= 8192);
  const extreme = structuredClone(result);
  for (const h of extreme.hosts) h.splice(1, 6, "down", 9999999999, 100, 100, 100, 3600);
  for (const r of extreme.resources) r.splice(3, 3, "unhealthy", 99.9, 131070);
  const most = Buffer.byteLength(JSON.stringify(extreme));
  t.diagnostic("Longest states, ages and figures, bytes = " + most);
  NodeAssert.ok(most <= 8192);
  records[9].resources.push(app("last", "exited"));
  const overflow = convert(instances, ...records);
  NodeAssert.equal(overflow.partial, true);
  NodeAssert.equal(overflow.hosts[0][1], "?");
  NodeAssert.equal(overflow.resources.length, 120);
  NodeAssert.deepEqual(overflow.resources[0].slice(0, 4), [9, "a", "App 1", "down"]);
});

const place = (name) => ({
  destination: "figures@" + name + ".invalid",
  port: 2222,
  key: "/invented/" + marker,
  knownHosts: "/invented/known_hosts",
});
const figures = (fields) => ({
  v: 1,
  at: now,
  cpu: 12.4,
  mem: 79.6,
  disk: 90,
  apps: [],
  ...fields,
});

NodeTest.test("figures join on the exact uuid, once, and their absence is normal", () => {
  const instances = setup(
    { ...machine, ids: ["one", "two"] },
    { label: "Green", ids: ["other"] },
    { label: "Red", ids: ["last"] },
  );
  const [blue, green] = instances[0].machines;
  blue.sample = sampled(
    figures({
      at: now - 7,
      apps: [
        { id: "web", cpu: 0.3, mem_mb: 411.6 },
        { id: "db", cpu: 0.001, mem_mb: 0.2 },
        { id: "svc", cpu: null, mem_mb: 300 },
        { id: "WEB", cpu: 50, mem_mb: 50 },
        { id: "elsewhere", cpu: 50, mem_mb: 50 },
      ],
    }),
    now,
  );
  green.sample = sampled(
    figures({ cpu: null, at: now + 5, apps: [{ id: "web", cpu: 0, mem_mb: null }] }),
    now,
  );
  const result = convert(
    instances,
    server("one", [app("web"), { ...app("db"), type: "standalone-redis" }]),
    server("two", [app("web"), { ...app("svc"), type: "service" }]),
    server("other", [app("web"), app("unlisted")]),
    server("last", [app("web")]),
  );
  NodeAssert.equal(result.partial, false);
  NodeAssert.deepEqual(
    result.hosts.map((h) => h.slice(0, 7)),
    [
      ["Blue", "ok", 12, 12, 80, 90, 7],
      ["Green", "ok", 12, null, 80, 90, 0],
      ["Red", "ok", 12, null, null, null, null],
    ],
  );
  NodeAssert.deepEqual(
    result.resources.map((r) => [r[0], r[2], ...r.slice(4)]),
    [
      [0, "Site", 0.3, 412],
      [0, "Store", 0.1, 1],
      [0, "Tools", null, 300],
      [1, "App 1", 0, null],
      [1, "App 2", null, null],
      [2, "App 1", null, null],
    ],
  );
  // An old sample keeps its true age, then disappears after an hour.
  const records = [new Map([["one", observe(server("one", [app("web")], 0), "one", now)]])];
  for (const [later, age] of [
    [301, 308],
    [3593, 3600],
    [3594, null],
    [-8, null],
  ]) {
    const { hosts, resources } = compact(now + later, instances, records);
    NodeAssert.equal(hosts[0][6], age);
    NodeAssert.equal(hosts[0][3], age && 12);
    NodeAssert.equal(resources.find((r) => r[2] === "Site")[4], age && 0.3);
  }
  // A row kept only as a reminder of a missing app has no figures, even if its uuid lives on.
  const moved = convert(instances, server("one", [{ ...app("web"), type: "service" }]));
  NodeAssert.deepEqual(
    moved.resources.filter((r) => r[0] === 0).map((r) => [r[1], r[2], r[3], ...r.slice(4)]),
    [
      ["a", "Site", "?", null, null],
      ["d", "Store", "?", null, null],
      ["s", "Tools", "?", null, null],
      ["s", "Site", "ok", 0.3, 412],
    ],
  );
});

// Two records of one machine, one Sentinel that reports to the first of them only.
const pair = (fields) => setup({ ...machine, ids: ["one", "two"], ...fields });
const using = (instances, ids, at = now - 45) => {
  const apps = ids.map((id) => ({ id, cpu: null, mem_mb: 64 }));
  instances[0].machines[0].sample = { ...sampled(figures({ apps }), now), at };
  return instances;
};
const states = (result) => Object.fromEntries(result.resources.map((r) => [r[2], r[3]]));

NodeTest.test(
  "the newest heartbeat ages a machine, its records keep the worst reachability",
  () => {
    const fresh = server("one", [app("web")], 60);
    for (const age of [60, 200, 300, 301, 1320]) {
      const result = convert(pair(), fresh, server("two", [], age));
      NodeAssert.deepEqual(result.hosts[0].slice(0, 3), ["Blue", "ok", 60]);
      NodeAssert.deepEqual(states(result), { Site: "ok" });
      NodeAssert.equal(result.partial, false);
      NodeAssert.deepEqual(
        convert(pair(), server("one", [], age), server("two", [], 60)).hosts[0],
        ["Blue", "ok", 60, null, null, null, null, 0],
      );
    }
    // At exactly 300 seconds the record is still fresh, and so is what it says about an app.
    const copies = ["one", "two"].map((id, i) => server(id, [app("web")], i ? 1320 : 300));
    const edge = convert(pair(), ...copies);
    NodeAssert.deepEqual(edge.hosts[0].slice(1, 3), ["ok", 300]);
    NodeAssert.deepEqual(states(edge), { Site: "ok" });
    NodeAssert.equal(edge.partial, false);
    for (const [fields, state] of [
      [{ is_reachable: false }, "down"],
      [{ is_usable: false }, "warn"],
    ]) {
      const other = server("two", [], 1320);
      Object.assign(other.settings, fields);
      NodeAssert.deepEqual(convert(pair(), fresh, other).hosts[0].slice(1, 3), [state, 60]);
    }
  },
);

NodeTest.test("on a stale record only memory in use now proves that an app runs", () => {
  const statuses = {
    ok: "running:healthy",
    sick: "running:unhealthy",
    gone: "exited",
    off: "exited",
    wait: "restarting:unhealthy",
    odd: "running:healthy:excluded",
    half: "degraded:unhealthy",
    held: "paused",
  };
  const ids = Object.keys(statuses);
  const labels = Object.fromEntries(ids.map((id) => [id, id]));
  const rows = ids.map((id) => app(id, statuses[id]));
  const records = [server("one", [], 60), server("two", rows, 1320)];
  const make = () => pair({ labels, stopped: ["off"] });
  const unproven = {
    ok: "old",
    sick: "old",
    gone: "down",
    off: "off",
    wait: "old",
    odd: "old",
    half: "old",
    held: "old",
  };
  const proven = {
    // Starting, unhealthy, paused and degraded apps use memory too, so it clears none of these.
    ok: "run",
    sick: "old",
    gone: "run",
    off: "run",
    wait: "old",
    odd: "old",
    half: "old",
    held: "old",
  };
  for (const [at, expected] of [
    [now - 45, proven],
    [now - 300, proven],
    [now - 301, unproven],
    [now + 1, unproven],
  ]) {
    const result = convert(using(make(), ids, at), ...records);
    NodeAssert.deepEqual(states(result), expected);
    // The machine is alive either way. Only what is shown old makes the snapshot partial.
    NodeAssert.deepEqual(result.hosts[0].slice(1, 3), ["ok", 60]);
    NodeAssert.equal(result.partial, true);
  }
  NodeAssert.deepEqual(states(convert(make(), ...records)), unproven);
  // Another uuid, unknown memory and no memory prove nothing.
  for (const apps of [
    [{ id: "OK", cpu: 1, mem_mb: 1 }],
    [{ id: "ok", cpu: 1, mem_mb: null }],
    [{ id: "ok", cpu: 0, mem_mb: 0 }],
  ]) {
    const instances = make();
    instances[0].machines[0].sample = sampled(figures({ apps }), now);
    NodeAssert.deepEqual(states(convert(instances, ...records)), unproven);
  }
  // Nothing old or unknown remains, so nothing is partial. A lasting failure is not old.
  const some = ["ok"];
  const clean = server(
    "two",
    [...some, "gone", "off"].map((id) => app(id, statuses[id])),
    1320,
  );
  const result = convert(using(make(), some), records[0], clean);
  NodeAssert.deepEqual(states(result), {
    ok: "run",
    gone: "down",
    off: "off",
  });
  NodeAssert.equal(result.partial, false);
});

NodeTest.test("figures never overrule a fresh record, nor does a stale copy age it", () => {
  for (const [status, state] of [
    ["running:healthy", "ok"],
    ["running:unhealthy", "unhealthy"],
    ["degraded", "warn"],
    ["starting", "wait"],
    ["exited", "down"],
    ["bogus", "?"],
  ]) {
    for (const copy of [[], [app("web")]]) {
      const instances = using(pair(), ["web"]);
      const result = convert(
        instances,
        server("one", [app("web", status)], 60),
        server("two", copy, 1320),
      );
      NodeAssert.deepEqual(states(result), { Site: state });
      NodeAssert.equal(result.partial, state === "?");
      NodeAssert.equal(result.hosts[0][1], state === "?" ? "?" : "ok");
    }
  }
  // A failure on either record still counts, whatever the figures say.
  const failed = convert(
    using(pair(), ["web"]),
    server("one", [app("web")], 60),
    server("two", [app("web", "exited")], 1320),
  );
  NodeAssert.deepEqual(states(failed), { Site: "down" });
  NodeAssert.equal(failed.partial, false);
  for (const [status, state] of [
    ["degraded", "warn"],
    ["running:unhealthy", "unhealthy"],
  ]) {
    const warned = convert(
      using(pair(), ["web"]),
      server("one", [app("web")], 60),
      server("two", [app("web", status)], 1320),
    );
    NodeAssert.deepEqual(states(warned), { Site: state });
    NodeAssert.equal(warned.partial, true);
  }
  const intended = convert(
    using(pair({ stopped: ["web"] }), ["web"]),
    server("one", [app("web", "exited")], 60),
    server("two", [app("web", "exited")], 1320),
  );
  NodeAssert.deepEqual(states(intended), { Site: "off" });
});

NodeTest.test("without a fresh record, a complete read or a second record nothing changes", () => {
  const stale = (uuid, age) => server(uuid, [app("web")], age);
  const check = (result, age) => {
    NodeAssert.deepEqual(result.hosts[0].slice(1, 3), ["old", age]);
    NodeAssert.deepEqual(states(result), { Site: "old" });
    NodeAssert.equal(result.partial, true);
  };
  check(convert(using(pair(), ["web"]), stale("one", 400), stale("two", 1320)), 1320);
  check(convert(using(setup(machine), ["web"]), stale("one", 1320)), 1320);
  check(convert(using(pair(), ["web"]), stale("two", 1320)), 1320);
  // A record without a heartbeat is not fresh: its time is only that of the read.
  const silent = { ...server("one"), sentinel_updated_at: null };
  check(convert(using(pair(), ["web"]), silent, stale("two", 1320)), 1320);
  // Neither is a stale record whose latest read failed.
  const late = observe(stale("two", 1320), "two", now);
  Object.assign(late, { partial: true, known: false });
  const entries = new Map([
    ["one", observe(server("one", [], 60), "one", now)],
    ["two", late],
  ]);
  check(compact(now, using(pair(), ["web"]), [entries]), 1320);
});

NodeTest.test("one wrong field, unit or time drops the whole reading", () => {
  NodeAssert.ok(sampled(figures({ extra: true, at: now - 180 }), now));
  // Sound but old: the collector stopped. Nothing it says is current.
  for (const at of [now - 181, now - 3601, 1])
    NodeAssert.equal(sampled(figures({ at }), now), null);
  NodeAssert.equal(sampled(figures({ at: now - 181, cpu: 101 }), now), undefined);
  const use = { id: "web", cpu: 1, mem_mb: 1 };
  for (const fields of [
    { v: 2 },
    { v: "1" },
    ...[now + 6, now + 0.5, 0, -1, 1e15, now * 1000, null, String(now)].map((at) => ({
      at,
    })),
    ...[-0.1, 100.1, "12", true, undefined, [], Infinity, NaN].flatMap((value) => [
      { cpu: value },
      { mem: value },
      { disk: value },
      { apps: [{ ...use, cpu: value }] },
    ]),
    ...[-1, 131071, "1", undefined, Infinity].map((mem_mb) => ({ apps: [{ ...use, mem_mb }] })),
    ...[null, {}, "web", [null], [[]], [use, use]].map((apps) => ({ apps })),
    ...["", "../etc", "a b", null, 1, "x".repeat(65)].map((id) => ({ apps: [{ ...use, id }] })),
  ]) {
    NodeAssert.equal(sampled(figures(fields), now), undefined, JSON.stringify(fields));
  }
  for (const raw of [undefined, null, [], "", 1]) NodeAssert.equal(sampled(raw, now), undefined);
});

NodeTest.test("no configured value can become an ssh option or widen what ssh may use", () => {
  const good = place("blue");
  const parse = (...list) =>
    configuration(
      config({
        ...instance,
        machines: list.map((f, i) => ({ label: "Host" + i, ids: ["id" + i], figures: f })),
      }),
    );
  NodeAssert.equal(parse({ ...good, port: undefined }).instances[0].machines[0].figures.port, 22);
  NodeAssert.ok(parse(good, { ...good, port: 2223 }));
  NodeAssert.equal(parse(good, good), undefined);
  NodeAssert.equal(parse(good, { ...good, destination: "figures@BLUE.invalid" }), undefined);
  for (const fields of [
    ...[
      "-oProxyCommand=x",
      "-oProxyCommand=x@node.invalid",
      "node.invalid",
      "a@-node",
      "a@b@c",
      "a@b c",
      "a@b\n",
      "a@b/c",
      "a@%h",
      "ssh://a@b",
      "@b",
      "a@",
      null,
      ["a@b"],
    ].map((destination) => ({ destination })),
    ...[0, 65536, 22.5, "22", -1, null].map((port) => ({ port })),
    ...[
      "key",
      "~/key",
      "/a b",
      "/a%d",
      "/$HOME/a",
      '/a"',
      "/a\n",
      "/a/",
      "//a",
      "",
      "-i",
      null,
    ].flatMap((value) => [{ key: value }, { knownHosts: value }]),
  ]) {
    NodeAssert.equal(parse({ ...good, ...fields }), undefined, JSON.stringify(fields));
  }
  for (const bad of [null, "figures@node.invalid", []]) NodeAssert.equal(parse(bad), undefined);

  // -G prints what ssh would use and exits without connecting.
  const args = CoolifyFeed.sshArguments(good);
  NodeAssert.deepEqual(args.slice(-2), ["--", good.destination]);
  const out = NodeChildProcess.execFileSync("/usr/bin/ssh", ["-G", ...args], {
    env: {},
    encoding: "utf8",
  });
  const lines = out.toLowerCase().split("\n");
  for (const line of [
    "hostname blue.invalid",
    "user figures",
    "port 2222",
    "batchmode yes",
    "clearallforwardings yes",
    "forwardagent no",
    "forwardx11 no",
    "identitiesonly yes",
    "identityagent none",
    "identityfile " + good.key.toLowerCase(),
    "preferredauthentications publickey",
    "stricthostkeychecking true",
    "updatehostkeys false",
    "globalknownhostsfile /dev/null",
    "userknownhostsfile " + good.knownHosts,
    "requesttty false",
    "controlmaster false",
    "permitlocalcommand no",
  ])
    NodeAssert.ok(lines.includes(line), line);
  for (const name of ["identityfile ", "proxycommand ", "proxyjump ", "remotecommand ", "sendenv "])
    NodeAssert.equal(
      lines.filter((line) => line.startsWith(name)).length,
      name === "identityfile " ? 1 : 0,
      name,
    );
});

const host = "127.0.0.1";
async function fixture(t) {
  const base = await NodeFSP.mkdtemp(NodePath.join(NodeOS.tmpdir(), "feed-"));
  t.after(() => NodeFSP.rm(base, { recursive: true, force: true }));
  const file = NodePath.join(base, "usage-feed-coolify.json");
  const token = NodeCrypto.randomBytes(24).toString("hex");
  const cert = NodePath.join(base, "cert.pem");
  const pem = NodePath.join(base, "test.pem");
  NodeChildProcess.execFileSync(
    "openssl",
    [
      "req",
      "-x509",
      "-newkey",
      "ec",
      "-pkeyopt",
      "ec_paramgen_curve:prime256v1",
      "-nodes",
      "-subj",
      "/CN=localhost",
      "-addext",
      "subjectAltName=IP:127.0.0.1",
      "-days",
      "1",
      "-out",
      cert,
      "-keyout",
      pem,
    ],
    { stdio: ["ignore", "pipe", "ignore"] },
  );
  const key = await NodeFSP.readFile(pem);
  const ca = await NodeFSP.readFile(cert, "utf8");
  const requests = [];
  let ms = now * 1000;
  const clock = () => ms;
  const upstream = NodeHttps.createServer({ key, cert: ca }, (req, res) => {
    NodeAssert.equal(req.method, "GET");
    NodeAssert.ok(req.headers.authorization === "Bearer " + token);
    requests.push(req.url);
    res.setHeader("Content-Type", "application/json");
    f.answer(req, res);
  });
  upstream.listen(0, host);
  await NodeEvents.once(upstream, "listening");
  t.after(() => {
    upstream.closeAllConnections();
    upstream.close();
  });
  const origin = "https://" + host + ":" + upstream.address().port;
  const f = {
    base,
    file,
    requests,
    token,
    origin,
    clock,
    ca,
    keys: 0,
    advance: (seconds) => {
      ms += seconds * 1000;
    },
    write: async (m = machine, ...others) =>
      NodeFSP.writeFile(
        file,
        JSON.stringify(config({ ...instance, origin, machines: [m, ...others] })),
        {
          mode: 0o600,
        },
      ),
    answer: (req, res) =>
      res.end(
        JSON.stringify({
          ...server(
            req.url.split("/")[4].split("?")[0],
            [{ ...app("web", "exited"), name: token }],
            0,
          ),
          sentinel_updated_at: new Date(ms).toISOString(),
          note: token,
        }),
      ),
    keychain: async (service, account) => {
      NodeAssert.equal(service, "sample-coolify");
      NodeAssert.equal(account, "alpha");
      f.keys++;
      return token;
    },
  };
  // A stand-in for ssh. It logs its call, then follows the plan left for that destination.
  const ssh = NodePath.join(base, "ssh");
  await NodeFSP.writeFile(
    ssh,
    `#!${process.execPath}
const fs = require("node:fs");
const args = process.argv.slice(2);
const name = args.at(-1).split("@")[1].split(".")[0];
fs.appendFileSync(__dirname + "/calls", JSON.stringify({ name, args, env: process.env, pid: process.pid }) + "\\n");
const plan = JSON.parse(fs.readFileSync(__dirname + "/plan-" + name, "utf8"));
fs.writeSync(2, "${marker} " + args.join(" ") + " ${token}\\n");
if (plan.out) fs.writeSync(1, plan.out);
if (plan.flood) for (;;) fs.writeSync(1, "x".repeat(4096));
if (plan.hang) setInterval(() => {}, 1000);
else process.exitCode = plan.code ?? 0;
`,
    { mode: 0o700 },
  );
  f.plan = (name, plan) =>
    NodeFSP.writeFile(NodePath.join(base, "plan-" + name), JSON.stringify(plan));
  f.calls = async (name) =>
    (await NodeFSP.readFile(NodePath.join(base, "calls"), "utf8").catch(() => ""))
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line))
      .filter((call) => !name || call.name === name);
  f.until = (test, timeout = 5000) =>
    t.waitFor(async () => (await test()) || NodeAssert.fail("not yet"), { interval: 20, timeout });
  f.feed = CoolifyFeed.make(base, f.keychain, clock, ca, ssh);
  t.after(f.feed.close);
  f.ask = async () => {
    f.feed.requested();
    await f.feed.refresh();
    return f.feed.read();
  };
  return f;
}

NodeTest.test(
  "private regular files only, no reads without demand, one round per minute and stop when idle",
  async (t) => {
    const f = await fixture(t);
    NodeAssert.equal(await f.ask(), undefined);
    await f.write({ ...machine, ids: ["one", "two"] });
    await NodeFSP.chmod(f.file, 0o640);
    NodeAssert.equal(await f.ask(), undefined);
    await NodeFSP.chmod(f.file, 0o600);
    await NodeFSP.rename(f.file, f.file + ".orig");
    await NodeFSP.symlink(f.file + ".orig", f.file);
    NodeAssert.equal(await f.ask(), undefined);
    await NodeFSP.rename(f.file + ".orig", f.file);
    f.advance(300);
    await f.feed.refresh();
    NodeAssert.equal(f.keys, 0);
    NodeAssert.equal((await f.ask()).partial, false);
    f.advance(59);
    await Promise.all([f.ask(), f.ask()]);
    NodeAssert.equal(f.keys, 1);
    f.advance(1);
    const result = await f.ask();
    NodeAssert.equal(result.partial, false);
    NodeAssert.equal(result.resources[0][3], "down");
    const round = ["/api/v1/servers/one?resources=true", "/api/v1/servers/two?resources=true"];
    NodeAssert.deepEqual(f.requests, [...round, ...round]);
    f.advance(300);
    await f.feed.refresh();
    NodeAssert.equal(f.keys, 2);
    await NodeFSP.unlink(f.file);
    NodeAssert.equal(await f.ask(), undefined);
  },
);

for (const status of [401, 403, 429, 0]) {
  NodeTest.test(
    "sequential round stops at second record on " + (status || "disconnect"),
    async (t) => {
      const f = await fixture(t);
      await f.write({ ...machine, ids: ["one", "alias"] }, { label: "Green", ids: ["two"] });
      const answer = f.answer;
      let active = false;
      f.answer = (req, res) => {
        NodeAssert.equal(active, false);
        active = true;
        setTimeout(() => {
          active = false;
          if (!req.url.includes("/alias?")) answer(req, res);
          else if (status) res.writeHead(status).end();
          else res.destroy();
        }, 10);
      };
      const result = await f.ask();
      NodeAssert.equal(result.partial, true);
      const first = ["/api/v1/servers/one?resources=true", "/api/v1/servers/alias?resources=true"];
      NodeAssert.deepEqual(f.requests, first);
      f.advance(status === 401 || status === 403 ? 3600 : 119);
      await f.ask();
      NodeAssert.equal(f.keys, 1);
      if (status === 401 || status === 403) return;
      f.advance(1);
      await f.ask();
      NodeAssert.deepEqual(f.requests, [...first, ...first]);
      f.advance(239);
      await f.ask();
      NodeAssert.equal(f.keys, 2);
      f.answer = answer;
      f.advance(1);
      NodeAssert.equal((await f.ask()).partial, false);
      NodeAssert.deepEqual(f.requests.slice(4), [...first, "/api/v1/servers/two?resources=true"]);
    },
  );
}

NodeTest.test(
  "reject untrusted certificates, redirects, oversized and hostile answers, including reflected tokens",
  async (t) => {
    const f = await fixture(t);
    await f.write({ ...machine, labels: {} });
    const untrusted = CoolifyFeed.make(f.base, f.keychain, f.clock);
    untrusted.requested();
    await untrusted.refresh();
    NodeAssert.equal(untrusted.read(), undefined);
    untrusted.close();
    NodeAssert.equal(f.requests.length, 0);
    const original = f.answer;
    let count = 0;
    for (const answer of [
      (_, res) => res.writeHead(302, { location: f.origin + "/other" }).end(),
      (_, res) => res.end("x".repeat(524289)),
      (_, res) => res.end('{"bad":' + f.token),
      (_, res) => res.end(JSON.stringify(server("wrong"))),
      (_, res) => res.writeHead(200, { "content-encoding": "gzip" }).end("{}"),
      (_, res) => res.end(JSON.stringify(server("one", Array(257).fill(app("web"))))),
      (_, res) => res.destroy(),
    ]) {
      f.answer = answer;
      NodeAssert.equal(await f.ask(), undefined);
      NodeAssert.equal(f.requests.length, ++count);
      f.advance(119);
      await f.ask();
      NodeAssert.equal(f.requests.length, count);
      f.advance(1000);
    }
    f.answer = original;
    const result = await f.ask();
    NodeAssert.equal(result.hosts[0][1], "ok");
    NodeAssert.equal(result.resources[0][2], "App 1");
    NodeAssert.ok(!JSON.stringify(result).includes(f.token.slice(0, 24)));
  },
);

NodeTest.test(
  "honor Retry-After, lock out denied credentials until a file change even after idle",
  async (t) => {
    const f = await fixture(t);
    await f.write();
    f.answer = (_, res) => res.writeHead(429, { "retry-after": "650" }).end();
    await f.ask();
    f.advance(649);
    await f.ask();
    NodeAssert.equal(f.keys, 1);
    f.advance(1);
    for (const status of [401, 403]) {
      f.answer = (_, res) => res.writeHead(status).end();
      const before = f.keys;
      await f.ask();
      await NodeFSP.rename(f.file, f.file + ".away");
      NodeAssert.equal(await f.ask(), undefined);
      await NodeFSP.rename(f.file + ".away", f.file);
      f.advance(3600);
      await f.ask();
      NodeAssert.equal(f.keys, before + 1);
      await f.write({ ...machine, label: "Blue " + status });
    }
  },
);

NodeTest.test(
  "authenticated LAN reads never wait for collection and cannot expose private text in output or logs",
  async (t) => {
    const f = await fixture(t);
    const identity = "demo-1",
      psk = NodeCrypto.randomBytes(32);
    const logs = [];
    for (const stream of [process.stdout, process.stderr]) {
      const write = stream.write;
      t.mock.method(stream, "write", function (chunk, ...args) {
        logs.push(String(chunk));
        return write.call(this, chunk, ...args);
      });
    }
    await NodeFSP.writeFile(
      NodePath.join(f.base, "usage-feed-lan"),
      "02:00:00:00:00:01\n" + identity + " " + psk.toString("hex"),
      { mode: 0o600 },
    );
    let usage = { version: 1 };
    const lan = Lan.make(
      f.base,
      async () => usage,
      async () => host + "/8",
      0,
      f.feed,
    );
    t.after(lan.close);
    const listener = await lan.refresh();
    await NodeEvents.once(listener, "listening");
    async function read() {
      const socket = NodeTls.connect({
        host,
        port: listener.address().port,
        maxVersion: "TLSv1.2",
        ciphers: "ECDHE-PSK-CHACHA20-POLY1305",
        pskCallback: () => ({ identity, psk }),
        checkServerIdentity: () => undefined,
      });
      socket.write("GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
      let text = "";
      for await (const chunk of socket) text += chunk;
      NodeAssert.ok(!text.includes(f.token) && !text.includes(marker));
      return JSON.parse(text.split("\r\n\r\n")[1]);
    }
    NodeAssert.deepEqual(await read(), { version: 1 });
    await f.write();
    const hold = Promise.withResolvers();
    const answer = f.answer;
    f.answer = (req, res) => {
      void hold.promise.then(() => answer(req, res));
    };
    NodeAssert.deepEqual(await read(), { version: 1 });
    hold.resolve();
    await f.feed.refresh();
    const body = await read();
    NodeAssert.equal(body.coolify.resources[0][3], "down");
    NodeAssert.equal(body.version, 1);
    usage = { version: 1, pad: "é".repeat(131050) };
    const nearLimit = await read();
    NodeAssert.equal(nearLimit.coolify, undefined);
    NodeAssert.equal(nearLimit.pad.length, usage.pad.length);
    usage = { version: 1 };
    await NodeFSP.unlink(f.file);
    NodeAssert.deepEqual(await read(), { version: 1 });
    NodeAssert.ok(!logs.join("").includes(f.token));
  },
);

NodeTest.test("a failed refresh cannot renew a cached outage without a heartbeat", async (t) => {
  const f = await fixture(t);
  await f.write();
  const down = server("one", [app("web")]);
  down.settings.is_reachable = false;
  delete down.sentinel_updated_at;
  f.answer = (_, res) => res.end(JSON.stringify(down));
  NodeAssert.deepEqual((await f.ask()).hosts[0].slice(1, 3), ["down", 0]);
  f.advance(3600);
  f.answer = (_, res) => res.writeHead(503).end();
  const result = await f.ask();
  NodeAssert.deepEqual(result.hosts[0].slice(1, 3), ["down", 3600]);
  NodeAssert.equal(result.resources[0][3], "old");
});

const alive = (pid) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

NodeTest.test(
  "figures arrive beside the states, once a minute, only on demand and only where configured",
  async (t) => {
    const f = await fixture(t);
    await f.write(
      { ...machine, figures: place("blue") },
      { label: "Green", ids: ["two"], labels: { web: "Other" } },
    );
    const answer = (fields) =>
      f.plan("blue", {
        out: JSON.stringify(
          figures({
            at: Math.floor(f.clock() / 1000),
            apps: [{ id: "web", cpu: 0.34, mem_mb: 512 }],
            ...fields,
          }),
        ),
      });
    await answer();
    await f.feed.refresh();
    NodeAssert.equal((await f.calls()).length, 0);
    const result = await f.until(async () => {
      const value = await f.ask();
      return value.hosts[0][6] !== null && value;
    });
    NodeAssert.equal(result.partial, false);
    NodeAssert.deepEqual(result.hosts[0].slice(3, 7), [12, 80, 90, 0]);
    NodeAssert.deepEqual(result.hosts[1].slice(3, 7), [null, null, null, null]);
    NodeAssert.deepEqual(
      result.resources.map((r) => r.slice(2)),
      [
        ["Site", "down", 0.3, 512],
        ["Other", "down", null, null],
      ],
    );
    const [call] = await f.calls();
    NodeAssert.deepEqual(call.args, CoolifyFeed.sshArguments({ ...place("blue") }));
    for (const name of ["HOME", "PATH", "SSH_AUTH_SOCK", "USER"])
      NodeAssert.ok(!(name in call.env), name);
    f.advance(59);
    await Promise.all([f.ask(), f.ask()]);
    NodeAssert.equal((await f.calls()).length, 1);
    f.advance(1);
    await answer({ cpu: 55 });
    await f.until(async () => (await f.ask()).hosts[0][3] === 55);
    NodeAssert.equal((await f.calls()).length, 2);
    // A stopped collector clears the figures at once, leaves states alone and needs no backoff.
    f.advance(60);
    await answer({ at: Math.floor(f.clock() / 1000) - 181 });
    const stopped = await f.until(async () => {
      const value = await f.ask();
      return value.hosts[0][6] === null && value;
    });
    NodeAssert.equal(stopped.partial, false);
    NodeAssert.deepEqual(stopped.hosts[0].slice(3, 7), [null, null, null, null]);
    NodeAssert.deepEqual(stopped.resources[0].slice(2), ["Site", "down", null, null]);
    f.advance(60);
    await answer({ cpu: 21 });
    await f.until(async () => (await f.ask()).hosts[0][3] === 21);
    NodeAssert.equal((await f.calls()).length, 4);
    // Without a reader the figures stop like everything else.
    f.advance(301);
    await f.feed.refresh();
    NodeAssert.equal((await f.calls()).length, 4);
  },
);

NodeTest.test("a shared Sentinel leaves its machine current until a read fails", async (t) => {
  const f = await fixture(t);
  await f.write({ ...machine, ids: ["one", "two"], figures: place("blue") });
  const seconds = () => Math.floor(f.clock() / 1000);
  const age = { one: 60, two: 1320 };
  const reply = (req, res) => {
    const uuid = req.url.split("/")[4].split("?")[0];
    const row = uuid === "two" ? [app("web")] : [];
    res.end(JSON.stringify(server(uuid, row, age[uuid] + now - seconds())));
  };
  f.answer = reply;
  const apps = [{ id: "web", cpu: null, mem_mb: 512 }];
  await f.plan("blue", { out: JSON.stringify(figures({ at: seconds() - 45, apps })) });
  const result = await f.until(async () => {
    const value = await f.ask();
    return value.hosts[0][6] === 45 && value;
  });
  NodeAssert.deepEqual(result.hosts[0].slice(0, 3), ["Blue", "ok", 60]);
  NodeAssert.deepEqual(result.resources[0].slice(2), ["Site", "run", null, 512]);
  NodeAssert.equal(result.partial, false);
  f.advance(60);
  f.answer = (req, res) => (req.url.includes("/two?") ? res.writeHead(503).end() : reply(req, res));
  const failed = await f.ask();
  NodeAssert.deepEqual(failed.hosts[0].slice(1, 3), ["old", 1380]);
  NodeAssert.equal(failed.resources[0][3], "old");
  NodeAssert.equal(failed.partial, true);
});

NodeTest.test(
  "failed figures leave states alone, age honestly, back off and never repeat what ssh said",
  async (t) => {
    const logs = [];
    for (const stream of [process.stdout, process.stderr]) {
      const write = stream.write;
      t.mock.method(stream, "write", function (chunk, ...args) {
        logs.push(String(chunk));
        return write.call(this, chunk, ...args);
      });
    }
    const f = await fixture(t);
    await f.write({ ...machine, figures: place("blue") });
    const good = () => JSON.stringify(figures({ at: Math.floor(f.clock() / 1000) }));
    await f.plan("blue", { out: good() });
    await f.until(async () => (await f.ask()).hosts[0][6] === 0);
    f.advance(60);
    let age = 60;
    for (const [i, plan] of [
      { code: 255 }, // wrong host key, refused key or no network
      { out: good(), code: 1 },
      { out: '{"v":1,"at":' + marker },
      { out: good() + good() },
      { flood: true },
      { out: good().padEnd(32769) },
      { out: good().replace("12.4", "1234") },
    ].entries()) {
      await f.plan("blue", plan);
      const count = (await f.calls()).length;
      await f.ask();
      await f.until(async () => (await f.calls()).length === count + 1);
      const { pid } = (await f.calls()).at(-1);
      await f.until(() => !alive(pid));
      const result = await f.ask();
      NodeAssert.equal(result.partial, false);
      NodeAssert.equal(result.hosts[0][1], "ok");
      NodeAssert.deepEqual(result.hosts[0].slice(3, 7), [12, 80, 90, age]);
      NodeAssert.ok(!/Private|invalid|invented/.test(JSON.stringify(result)));
      NodeAssert.ok(!JSON.stringify(result).includes(f.token));
      const wait = 60 * 2 ** Math.min(i + 1, 4);
      f.advance(wait - 1);
      await f.ask();
      NodeAssert.equal((await f.calls()).length, count + 1);
      f.advance(1);
      age += wait;
      if (age > 3600) break;
    }
    NodeAssert.ok(age > 3600);
    const last = await f.ask();
    NodeAssert.equal(last.hosts[0][1], "ok");
    NodeAssert.deepEqual(last.hosts[0].slice(3, 7), [null, null, null, null]);
    NodeAssert.ok(!/PrivateMarker|invented/.test(logs.join("")));
    NodeAssert.ok(!logs.join("").includes(f.token));
  },
);

NodeTest.test(
  "a cancelled reading does not delay the configuration that replaces it",
  async (t) => {
    const f = await fixture(t);
    await f.write({ ...machine, figures: place("blue") });
    await f.plan("blue", { hang: true });
    await f.ask();
    await f.until(async () => (await f.calls()).length === 1);
    const [{ pid }] = await f.calls();
    f.advance(5);
    await f.write({
      ...machine,
      label: "Green",
      figures: { ...place("blue"), key: "/invented/new" },
    });
    await f.ask();
    await f.until(() => !alive(pid));
    await f.plan("blue", { out: JSON.stringify(figures()) });
    f.advance(55);
    await f.until(async () => (await f.ask()).hosts[0][6] === 60);
    NodeAssert.equal((await f.calls()).length, 2);
  },
);

NodeTest.test("hung machines cannot hold up states or other machines and are killed", async (t) => {
  const f = await fixture(t);
  const names = ["a", "b", "c", "d", "e", "f"];
  await f.write(
    ...names.map((name) => ({ label: "Host" + name, ids: ["id" + name], figures: place(name) })),
  );
  const good = { out: JSON.stringify(figures()) };
  for (const name of names) await f.plan(name, name === "a" ? { ...good, hang: true } : good);
  const first = await f.ask();
  NodeAssert.equal(first.partial, false);
  NodeAssert.equal(first.hosts.length, 6);
  await f.until(async () => (await f.ask()).hosts.slice(1).every((h) => h[6] === 0));
  NodeAssert.equal(f.feed.read().hosts[0][6], null);
  const [hung] = await f.calls("a");
  NodeAssert.ok(alive(hung.pid));
  await f.until(() => !alive(hung.pid), 12_000);

  // At most four at once: the fifth starts when one ends. Closing the feed ends them all.
  for (const name of names) await f.plan(name, { hang: true });
  f.advance(120);
  const before = (await f.calls()).length;
  await f.ask();
  const begun = (count) =>
    f.until(async () => {
      const calls = (await f.calls()).slice(before);
      return calls.length >= count && calls;
    });
  const four = await begun(4);
  NodeAssert.equal(four.length, 4);
  process.kill(four[0].pid);
  const five = await begun(5);
  NodeAssert.equal(five.length, 5);
  f.feed.close();
  await f.until(() => five.every((call) => !alive(call.pid)), 2000);
  NodeAssert.equal((await f.calls()).length, before + 5);
});
