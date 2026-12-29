// oxlint-disable effecttsgo/node-builtin-import -- Real TLS sockets and POSIX file permissions on a scratch home.
import * as NodeCrypto from "node:crypto";
import * as NodeEvents from "node:events";
import * as NodeFSP from "node:fs/promises";
import * as NodeNet from "node:net";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeTls from "node:tls";

import { assert, it } from "@effect/vitest";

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

const request = (port: number, line: string, credentials?: { identity: string; psk: Buffer }) =>
  new Promise<string>((resolve) => {
    const message = line + " HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n";
    const socket = credentials
      ? NodeTls.connect({
          host,
          port,
          maxVersion: "TLSv1.2",
          ciphers: "ECDHE-PSK-CHACHA20-POLY1305",
          pskCallback: () => credentials,
          checkServerIdentity: () => undefined,
        })
      : NodeNet.connect({ host, port });
    let reply = "";
    socket.setEncoding("utf8");
    socket.on("data", (chunk) => {
      reply += chunk;
    });
    socket.on("error", () => socket.destroy());
    socket.on("close", () => resolve(reply));
    socket.write(message);
  });

it.runIf(process.getuid !== undefined)(
  "serves only authenticated GETs and closes on revocation or network loss",
  async () => {
    const base = await NodeFSP.mkdtemp(NodePath.join(NodeOS.tmpdir(), "usage-feed-"));
    const file = NodePath.join(base, "usage-feed-lan");
    const router = randomMac();
    const device = {
      identity: NodeCrypto.randomBytes(12).toString("hex"),
      psk: NodeCrypto.randomBytes(32),
    };
    const other = {
      identity: NodeCrypto.randomBytes(12).toString("hex"),
      psk: NodeCrypto.randomBytes(32),
    };
    const keep = router + "\n" + other.identity + " " + other.psk.toString("hex");
    let network = router;
    let reads = 0;
    const feed = UsageFeedLan.make(
      base,
      async () => {
        reads++;
        if (reads === 2) await NodeFSP.writeFile(file, keep);
        return { version: 1 };
      },
      async (pin) => (pin === network ? host + "/8" : undefined),
      0,
    );
    try {
      assert.isUndefined(await feed.refresh());
      await NodeFSP.writeFile(
        file,
        keep + "\n" + device.identity + " " + device.psk.toString("hex"),
        { mode: 0o600 },
      );
      await NodeFSP.chmod(file, 0o640);
      assert.isUndefined(await feed.refresh());
      await NodeFSP.chmod(file, 0o600);
      const server = await feed.refresh();
      assert.isDefined(server);
      await NodeEvents.EventEmitter.once(server, "listening");
      const address = server.address();
      assert.ok(address && typeof address !== "string");
      assert.equal(address.address, host);
      const { port } = address;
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
      assert.equal(await request(port, get, device), "");
      assert.isFalse(server.listening);
      const reopened = await feed.refresh();
      assert.isDefined(reopened);
      await NodeEvents.EventEmitter.once(reopened, "listening");
      const next = reopened.address();
      assert.ok(next && typeof next !== "string");
      assert.equal(await request(next.port, get, device), "");
      assert.match(await request(next.port, get, other), /^HTTP\/1.1 200 /);
      network = randomMac();
      assert.isUndefined(await feed.refresh());
      assert.isFalse(reopened.listening);
      network = router;
      await NodeFSP.writeFile(file, router + "\n");
      assert.isUndefined(await feed.refresh());
    } finally {
      feed.close();
      await NodeFSP.rm(base, { recursive: true, force: true });
    }
  },
);
