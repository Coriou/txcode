// oxlint-disable effecttsgo/node-builtin-import -- Fork-local Node TLS adapter and macOS network binding.
import * as NodeChildProcess from "node:child_process";
import * as NodeCrypto from "node:crypto";
import * as NodeFSP from "node:fs/promises";
import * as NodeHttps from "node:https";
import * as NodeNet from "node:net";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeTimers from "node:timers";

import * as CoolifyFeed from "./CoolifyFeed.ts";

const privateV4 = (host: string) =>
  NodeNet.isIPv4(host) && /^(?:10\.|172\.(?:1[6-9]|2\d|3[01])\.|192\.168\.)/.test(host);

const readConfig = async (path: string) => {
  const file = await NodeFSP.open(
    path,
    NodeFSP.constants.O_RDONLY | NodeFSP.constants.O_NOFOLLOW | NodeFSP.constants.O_NONBLOCK,
  );
  try {
    const stat = await file.stat();
    if (
      !stat.isFile() ||
      stat.uid !== process.getuid?.() ||
      (stat.mode & 0o777) !== 0o600 ||
      stat.size > 4096
    )
      return;
    const text = await file.readFile("utf8");
    const [router, ...devices] = text.trim().split(/\r?\n/);
    if (!router || !/^(?:[\da-f]{2}:){5}[\da-f]{2}$/i.test(router) || !devices.length) return;
    const keys = new Map<string, Buffer>();
    for (const device of devices) {
      const match = /^([\w-]{1,64}) ([\da-f]{64})$/i.exec(device);
      if (!match || keys.has(match[1]!)) return;
      const key = Buffer.from(match[2]!, "hex");
      if (Array.from(keys.values()).some((existing) => existing.equals(key))) return;
      keys.set(match[1]!, key);
    }
    return { text, router: router.toLowerCase(), keys };
  } finally {
    await file.close();
  }
};

// Take the router and the address from the same primary service. A private IP alone
// often stays identical when moving between unrelated networks.
export const homeAddress = (state: string, router: string) => {
  const id = /^  PrimaryService : ([\da-f-]+)$/im.exec(state)?.[1];
  if (!id) return;
  const service = state
    .split("  State:/Network/Service/" + id + "/IPv4 : <dictionary> {\n")[1]
    ?.split("\n  }")[0];
  if (!service) return;
  const name = /^    InterfaceName : (en\d+)$/m.exec(service)?.[1];
  const gateway = /^    Router : (.+)$/m.exec(service)?.[1];
  if (!gateway || gateway !== /^    ARPResolvedIPAddress : (.+)$/m.exec(service)?.[1]) return;
  const mac = /^    ARPResolvedHardwareAddress : (.+)$/m.exec(service)?.[1];
  const host = /^    Addresses : <array> \{\n      0 : (.+)$/m.exec(service)?.[1];
  if (!name || mac?.toLowerCase() !== router || !host || !privateV4(host)) return;
  return { name, host };
};

const currentNetwork = async (router: string) => {
  const state = await new Promise<string>((resolve) => {
    const child = NodeChildProcess.execFile(
      "/usr/sbin/scutil",
      { timeout: 1000, env: {} },
      (error, state) => resolve(error ? "" : state),
    );
    child.stdin?.on("error", () => resolve(""));
    child.stdin?.end(
      "show State:/Network/Global/IPv4\nshow State:/Network/Service/[^/]+/IPv4 pattern\n",
    );
  });
  const address = homeAddress(state, router);
  if (!address) return;
  return NodeOS.networkInterfaces()[address.name]?.find(
    (entry) => entry.address === address.host && !entry.internal,
  )?.cidr;
};

export const make = (
  baseDir: string,
  read: (signal: AbortSignal) => Promise<object>,
  network = currentNetwork,
  port = 3771,
  coolify = CoolifyFeed.make(baseDir),
) => {
  const path = NodePath.join(baseDir, "usage-feed-lan");
  let active: { text: string; cidr: string; server: NodeHttps.Server } | undefined;
  const sockets = new Set<NodeNet.Socket>();
  const stop = () => {
    active?.server.close();
    active = undefined;
    for (const socket of sockets) socket.destroy();
  };

  const snapshot = async () => {
    try {
      const config = await readConfig(path);
      const cidr = config && (await network(config.router));
      if (config && cidr) return { ...config, cidr };
    } catch {
      // Missing, unreadable or unverifiable means off.
    }
    return undefined;
  };

  let closed = false;
  const refresh = async () => {
    const next = await snapshot();
    if (closed) return;
    if (next && active?.text === next.text && active.cidr === next.cidr) {
      void coolify.refresh();
      return active.server;
    }
    stop();
    if (!next) return;
    const [host, prefix] = next.cidr.split("/");
    if (!host || !NodeNet.isIPv4(host) || !prefix) return;
    const subnet = new NodeNet.BlockList();
    subnet.addSubnet(host, Number(prefix));
    const server = NodeHttps.createServer({
      minVersion: "TLSv1.2",
      maxVersion: "TLSv1.2",
      ciphers: "ECDHE-PSK-CHACHA20-POLY1305",
      secureOptions: NodeCrypto.constants.SSL_OP_NO_TICKET,
      // Give unknown identities the same handshake failure as a wrong key.
      pskCallback: (_, identity) => next.keys.get(identity) ?? NodeCrypto.randomBytes(32),
      handshakeTimeout: 3000,
      maxHeaderSize: 2048,
      headersTimeout: 3000,
      requestTimeout: 5000,
    });
    server.maxConnections = 4;
    server.maxRequestsPerSocket = 1;
    server.on("connection", (socket) => {
      if (!(socket instanceof NodeNet.Socket)) return socket.destroy();
      const peer = socket.remoteAddress;
      if (!peer || !subnet.check(peer) || (peer !== host && !privateV4(peer)))
        return socket.destroy();
      sockets.add(socket);
      // oxlint-disable-next-line effecttsgo/global-timers -- Bound the raw socket lifetime even before a request fiber exists.
      const deadline = NodeTimers.setTimeout(() => socket.destroy(), 12_000);
      socket.once("close", () => {
        NodeTimers.clearTimeout(deadline);
        sockets.delete(socket);
      });
    });
    server.on("secureConnection", (socket) => {
      socket.disableRenegotiation();
      if (socket.isSessionReused()) socket.destroy();
    });
    server.on("clientError", (_, socket) => socket.destroy());
    server.on("checkContinue", (request) => request.destroy());
    server.on("checkExpectation", (request) => request.destroy());
    server.on("request", (request, response) => {
      if (
        request.method !== "GET" ||
        request.url !== "/" ||
        request.headers.upgrade ||
        request.headers["transfer-encoding"] ||
        Number(request.headers["content-length"] ?? 0) !== 0
      ) {
        request.destroy();
        return;
      }
      const controller = new AbortController();
      response.on("close", () => controller.abort());
      const allowed = async () => {
        const current = await snapshot();
        if (active?.server !== server || controller.signal.aborted) return false;
        if (current?.text === next.text && current.cidr === next.cidr) return true;
        stop();
        return false;
      };
      const serve = async () => {
        if (!(await allowed())) return response.destroy();
        coolify.requested();
        const usage = await read(controller.signal);
        if (!(await allowed())) return response.destroy();
        const snapshot = coolify.read();
        let body = JSON.stringify(snapshot ? { ...usage, coolify: snapshot } : usage);
        // Keep the optional inventory inside the reader's existing total body limit.
        if (snapshot && Buffer.byteLength(body) > 256 * 1024) body = JSON.stringify(usage);
        response.setHeader("content-type", "application/json");
        response.setHeader("cache-control", "no-store");
        response.setHeader("connection", "close");
        response.end(body);
      };
      void serve().catch(() => response.destroy());
    });
    server.on("error", () => {
      if (active?.server === server) stop();
    });
    active = { text: next.text, cidr: next.cidr, server };
    return server.listen(port, host);
  };
  return {
    refresh,
    close: () => {
      closed = true;
      coolify.close();
      stop();
    },
  };
};
