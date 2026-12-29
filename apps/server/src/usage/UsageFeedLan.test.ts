// oxlint-disable effecttsgo/node-builtin-import -- Real TLS sockets and POSIX file permissions on a scratch home.
import * as NodeCrypto from "node:crypto";
import * as NodeEvents from "node:events";
import * as NodeFSP from "node:fs/promises";
import * as NodeNet from "node:net";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeTls from "node:tls";

import { assert, expect, it } from "@effect/vitest";

import * as UsageFeedLan from "./UsageFeedLan.ts";

const host = "127.0.0.1";
const randomMac = () => NodeCrypto.randomBytes(6).toString("hex").match(/../g)!.join(":");

it("requires the pinned router on the primary physical service and a private IPv4 address", () => {
  const router = randomMac();
  const address = "10." + Array.from(NodeCrypto.randomBytes(3)).join(".");
  const gateway = address.split(".").slice(0, 3).join(".") + ".1";
  const state = (name: string, ip: string) => `  PrimaryService : AA
  State:/Network/Service/AA/IPv4 : <dictionary> {
    ARPResolvedHardwareAddress : ${router}
    ARPResolvedIPAddress : ${gateway}
    Router : ${gateway}
    Addresses : <array> {
      0 : ${ip}
    }
    InterfaceName : ${name}
  }`;
  const valid = state("en0", address);
  assert.deepEqual(UsageFeedLan.homeAddress(valid, router), { name: "en0", host: address });
  assert.isUndefined(UsageFeedLan.homeAddress(valid, randomMac()));
  assert.isUndefined(
    UsageFeedLan.homeAddress(valid.replace("PrimaryService : AA", "PrimaryService : BB"), router),
  );
  assert.isUndefined(UsageFeedLan.homeAddress(state("utun0", address), router));
  assert.isUndefined(UsageFeedLan.homeAddress(state("en0", "100.64.0.1"), router));
});

const once = NodeEvents.EventEmitter.once;
const credentials = () => ({
  identity: NodeCrypto.randomBytes(12).toString("hex"),
  psk: NodeCrypto.randomBytes(32),
});
type Device = ReturnType<typeof credentials>;
const connect = (port: number, device: Device, options: NodeTls.ConnectionOptions = {}) =>
  NodeTls.connect({
    host,
    port,
    maxVersion: "TLSv1.2",
    ciphers: "ECDHE-PSK-CHACHA20-POLY1305",
    pskCallback: () => device,
    checkServerIdentity: () => undefined,
    ...options,
  });

const refused = async (socket: NodeTls.TLSSocket) => {
  try {
    await expect(once(socket, "secureConnect")).rejects.toBeDefined();
  } finally {
    socket.destroy();
  }
};

const exchange = (socket: NodeNet.Socket, line: string) =>
  new Promise<string>((resolve) => {
    const message = line + " HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n";
    let reply = "";
    socket.setEncoding("utf8");
    socket.on("data", (chunk) => {
      reply += chunk;
    });
    socket.on("error", () => socket.destroy());
    socket.on("close", () => resolve(reply));
    socket.write(message);
  });

const request = (port: number, line: string, device?: Device) =>
  exchange(device ? connect(port, device) : NodeNet.connect({ host, port }), line);

const listening = async (server: NodeNet.Server) => {
  await once(server, "listening");
  const address = server.address();
  assert.ok(address && typeof address !== "string");
  assert.equal(address.address, host);
  return address.port;
};

it.runIf(process.getuid !== undefined)(
  "serves only authenticated GETs and closes on revocation or network loss",
  async () => {
    const base = await NodeFSP.mkdtemp(NodePath.join(NodeOS.tmpdir(), "usage-feed-"));
    const file = NodePath.join(base, "usage-feed-lan");
    const router = randomMac();
    const device = credentials();
    const other = credentials();
    const keep = router + "\n" + other.identity + " " + other.psk.toString("hex");
    let network: string | undefined = host + "/8";
    let reads = 0;
    let duringRead: "revoke" | "move" | undefined;
    const feed = UsageFeedLan.make(
      base,
      async () => {
        reads++;
        if (duringRead === "move") network = host + "/32";
        if (duringRead === "revoke") await NodeFSP.writeFile(file, keep);
        return { version: 1 };
      },
      async (pin) => (pin === router ? network : undefined),
      0,
    );
    try {
      assert.isUndefined(await feed.refresh());
      const config = keep + "\n" + device.identity + " " + device.psk.toString("hex");
      await NodeFSP.writeFile(file, config.slice(0, -2), { mode: 0o600 });
      assert.isUndefined(await feed.refresh());
      await NodeFSP.writeFile(file, config);
      const target = file + ".target";
      await NodeFSP.rename(file, target);
      await NodeFSP.symlink(target, file);
      assert.isUndefined(await feed.refresh());
      await NodeFSP.rename(target, file);
      await NodeFSP.chmod(file, 0o640);
      assert.isUndefined(await feed.refresh());
      await NodeFSP.chmod(file, 0o600);
      const server = await feed.refresh();
      assert.isDefined(server);
      const port = await listening(server);
      await refused(connect(port, device, { ciphers: "PSK-AES128-GCM-SHA256" }));
      await refused(connect(port, device, { minVersion: "TLSv1.3", maxVersion: "TLSv1.3" }));
      // Simulate a routed private peer without binding outside loopback.
      server.prependOnceListener("connection", (socket) => {
        Object.defineProperty(socket, "remoteAddress", { value: "10.0.0.1" });
      });
      await refused(connect(port, device));
      const get = "GET /";
      assert.equal(await request(port, get), "");
      assert.equal(await request(port, get, { ...device, psk: NodeCrypto.randomBytes(32) }), "");
      assert.equal(
        await request(port, get, {
          ...device,
          identity: NodeCrypto.randomBytes(12).toString("hex"),
        }),
        "",
      );
      assert.equal(await request(port, "HEAD /", device), "");
      assert.equal(await request(port, "GET /other", device), "");
      assert.equal(reads, 0);
      const reply = await request(port, get, device);
      assert.match(reply, /^HTTP\/1.1 200 /);
      assert.deepEqual(JSON.parse(reply.split("\r\n\r\n")[1]!), { version: 1 });
      // Removing one credential during a slow read must suppress its pending response.
      duringRead = "revoke";
      assert.equal(await request(port, get, device), "");
      duringRead = undefined;
      assert.isFalse(server.listening);
      const reopened = await feed.refresh();
      assert.isDefined(reopened);
      const next = await listening(reopened);
      assert.equal(await request(next, get, device), "");
      assert.match(await request(next, get, other), /^HTTP\/1.1 200 /);
      const client = connect(next, other);
      await once(client, "secureConnect");
      network = undefined;
      assert.equal(await exchange(client, get), "");
      assert.equal(reads, 3);
      assert.isFalse(reopened.listening);
      network = host + "/8";
      const moving = await feed.refresh();
      assert.isDefined(moving);
      duringRead = "move";
      assert.equal(await request(await listening(moving), get, other), "");
      assert.equal(reads, 4);
      assert.isFalse(moving.listening);
      network = host + "/8";
      const active = await feed.refresh();
      assert.isDefined(active);
      await listening(active);
      network = undefined;
      assert.isUndefined(await feed.refresh());
      assert.isFalse(active.listening);
      network = host + "/8";
      await NodeFSP.writeFile(file, router + "\n");
      assert.isUndefined(await feed.refresh());
    } finally {
      feed.close();
      await NodeFSP.rm(base, { recursive: true, force: true });
    }
  },
);

it.runIf(process.getuid !== undefined)(
  "retries a busy port, caps connections and drops idle readers on revocation",
  async () => {
    const base = await NodeFSP.mkdtemp(NodePath.join(NodeOS.tmpdir(), "usage-feed-"));
    const file = NodePath.join(base, "usage-feed-lan");
    const device = credentials();
    const router = randomMac();
    const blocker = NodeNet.createServer().listen(0, host);
    const port = await listening(blocker);
    const feed = UsageFeedLan.make(
      base,
      async () => ({}),
      async () => host + "/8",
      port,
    );
    const clients: NodeTls.TLSSocket[] = [];
    try {
      await NodeFSP.writeFile(
        file,
        router + "\n" + device.identity + " " + device.psk.toString("hex"),
        { mode: 0o600 },
      );
      const busy = await feed.refresh();
      assert.isDefined(busy);
      const [error] = await once(busy, "error");
      assert.equal(error.code, "EADDRINUSE");
      assert.isFalse(busy.listening);
      await blocker[Symbol.asyncDispose]();
      const server = await feed.refresh();
      assert.isDefined(server);
      assert.notStrictEqual(server, busy);
      assert.equal(await listening(server), port);
      const incoming = once(server, "connection");
      for (let i = 0; i < 4; i++) {
        const client = connect(port, device);
        clients.push(client);
        await once(client, "secureConnect");
      }
      await refused(connect(port, device));
      const [idle] = await incoming;
      assert.ok(idle instanceof NodeNet.Socket && !idle.destroyed);
      await NodeFSP.writeFile(file, router + "\n");
      assert.isUndefined(await feed.refresh());
      assert.isTrue(idle.destroyed);
    } finally {
      for (const client of clients) client.destroy();
      if (blocker.listening) blocker.close();
      feed.close();
      await NodeFSP.rm(base, { recursive: true, force: true });
    }
  },
);
