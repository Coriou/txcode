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

import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import * as fs from "node:fs/promises";
import * as https from "node:https";
import * as os from "node:os";
import * as path from "node:path";
import * as tls from "node:tls";
import * as CoolifyFeed from "../apps/server/src/usage/CoolifyFeed.ts";
import * as Lan from "../apps/server/src/usage/UsageFeedLan.ts";

const host = "127.0.0.1";
async function fixture(t) {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), "feed-"));
  t.after(() => fs.rm(base, { recursive: true, force: true }));
  const file = path.join(base, "usage-feed-coolify.json");
  const token = randomBytes(24).toString("hex");
  const cert = path.join(base, "cert.pem");
  const pem = path.join(base, "test.pem");
  execFileSync(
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
  const key = await fs.readFile(pem);
  const ca = await fs.readFile(cert, "utf8");
  const requests = [];
  let ms = now * 1000;
  const clock = () => ms;
  const upstream = https.createServer({ key, cert: ca }, (req, res) => {
    assert.equal(req.method, "GET");
    assert.ok(req.headers.authorization === "Bearer " + token);
    requests.push(req.url);
    res.setHeader("Content-Type", "application/json");
    f.answer(req, res);
  });
  upstream.listen(0, host);
  await once(upstream, "listening");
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
    write: async (m = machine) =>
      fs.writeFile(file, JSON.stringify(config({ ...instance, origin, machines: [m] })), {
        mode: 0o600,
      }),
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
      assert.equal(service, "sample-coolify");
      assert.equal(account, "alpha");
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

test("private regular files only, no reads without demand, rotate once per minute and stop when idle", async (t) => {
  const f = await fixture(t);
  assert.equal(await f.ask(), undefined);
  await f.write({ ...machine, ids: ["one", "two"] });
  await fs.chmod(f.file, 0o640);
  assert.equal(await f.ask(), undefined);
  await fs.chmod(f.file, 0o600);
  await fs.rename(f.file, f.file + ".orig");
  await fs.symlink(f.file + ".orig", f.file);
  assert.equal(await f.ask(), undefined);
  await fs.rename(f.file + ".orig", f.file);
  f.advance(300);
  await f.feed.refresh();
  assert.equal(f.keys, 0);
  assert.equal((await f.ask()).partial, true);
  f.advance(59);
  await Promise.all([f.ask(), f.ask()]);
  assert.equal(f.keys, 1);
  f.advance(1);
  const result = await f.ask();
  assert.equal(result.partial, false);
  assert.equal(result.resources[0][3], "down");
  assert.deepEqual(f.requests, [
    "/api/v1/servers/one?resources=true",
    "/api/v1/servers/two?resources=true",
  ]);
  f.advance(300);
  await f.feed.refresh();
  assert.equal(f.keys, 2);
  await fs.unlink(f.file);
  assert.equal(await f.ask(), undefined);
});

test("reject untrusted certificates, redirects, oversized and hostile answers, including reflected tokens", async (t) => {
  const f = await fixture(t);
  await f.write();
  const untrusted = CoolifyFeed.make(f.base, f.keychain, f.clock);
  untrusted.requested();
  await untrusted.refresh();
  assert.equal(untrusted.read(), undefined);
  untrusted.close();
  assert.equal(f.requests.length, 0);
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
    assert.equal(await f.ask(), undefined);
    assert.equal(f.requests.length, ++count);
    f.advance(119);
    await f.ask();
    assert.equal(f.requests.length, count);
    f.advance(1000);
  }
  f.answer = original;
  const result = await f.ask();
  assert.equal(result.hosts[0][1], "ok");
  assert.ok(!JSON.stringify(result).includes(f.token));
});

test("honor Retry-After, lock out denied credentials until a file change even after idle", async (t) => {
  const f = await fixture(t);
  await f.write();
  f.answer = (_, res) => res.writeHead(429, { "retry-after": "650" }).end();
  await f.ask();
  f.advance(649);
  await f.ask();
  assert.equal(f.keys, 1);
  f.advance(1);
  for (const status of [401, 403]) {
    f.answer = (_, res) => res.writeHead(status).end();
    const before = f.keys;
    await f.ask();
    f.advance(3600);
    await f.ask();
    assert.equal(f.keys, before + 1);
    await f.write({ ...machine, label: "Blue " + status });
  }
});

test("authenticated LAN reads never wait for collection and cannot expose private text in output or logs", async (t) => {
  const f = await fixture(t);
  const identity = "demo-1",
    psk = randomBytes(32);
  const logs = [];
  for (const stream of [process.stdout, process.stderr]) {
    const write = stream.write;
    t.mock.method(stream, "write", function (chunk, ...args) {
      logs.push(String(chunk));
      return write.call(this, chunk, ...args);
    });
  }
  await fs.writeFile(
    path.join(f.base, "usage-feed-lan"),
    "02:00:00:00:00:01\n" + identity + " " + psk.toString("hex"),
    { mode: 0o600 },
  );
  const lan = Lan.make(
    f.base,
    async () => ({ version: 1 }),
    async () => host + "/8",
    0,
    f.feed,
  );
  t.after(lan.close);
  const listener = await lan.refresh();
  await once(listener, "listening");
  async function read() {
    const socket = tls.connect({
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
    assert.ok(!text.includes(f.token) && !text.includes(marker));
    return JSON.parse(text.split("\r\n\r\n")[1]);
  }
  assert.deepEqual(await read(), { version: 1 });
  await f.write();
  const hold = Promise.withResolvers();
  const answer = f.answer;
  f.answer = (req, res) => {
    void hold.promise.then(() => answer(req, res));
  };
  assert.deepEqual(await read(), { version: 1 });
  hold.resolve();
  await f.feed.refresh();
  const body = await read();
  assert.equal(body.coolify.resources[0][3], "down");
  assert.equal(body.version, 1);
  await fs.unlink(f.file);
  assert.deepEqual(await read(), { version: 1 });
  assert.ok(!logs.join("").includes(f.token));
});
