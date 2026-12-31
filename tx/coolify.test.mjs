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

import { compact, configuration, observe } from "../apps/server/src/usage/CoolifySnapshot.ts";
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
    NodeAssert.deepEqual(full.hosts[0].slice(0, 3), ["Blue", "down", 22]);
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
    server("one", [], -1).sentinel_updated_at,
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
  records[9].resources.push(app("last", "exited"));
  const overflow = convert(instances, ...records);
  NodeAssert.equal(overflow.partial, true);
  NodeAssert.equal(overflow.hosts[0][1], "?");
  NodeAssert.equal(overflow.resources.length, 120);
  NodeAssert.deepEqual(overflow.resources[0].slice(0, 4), [9, "a", "App 1", "down"]);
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
  f.feed = CoolifyFeed.make(base, f.keychain, clock, ca);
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
