// oxlint-disable effecttsgo/node-builtin-import -- Fork-local macOS Keychain and HTTPS adapter.
// oxlint-disable effecttsgo/global-date -- HTTP dates and UTC inventory timestamps at the Node boundary.
import * as NodeChildProcess from "node:child_process";
import * as NodeFSP from "node:fs/promises";
import * as NodeHttps from "node:https";
import * as NodePath from "node:path";

import { compact, configuration, observe } from "./CoolifySnapshot.ts";

const minute = 60_000;
const maxFile = 32 * 1024;

async function readFile(path: string) {
  const file = await NodeFSP.open(
    path,
    NodeFSP.constants.O_RDONLY | NodeFSP.constants.O_NOFOLLOW | NodeFSP.constants.O_NONBLOCK,
  );
  try {
    const stat = await file.stat({ bigint: true });
    if (
      !stat.isFile() ||
      stat.uid !== BigInt(process.getuid!()) ||
      (stat.mode & 0o7777n) !== 0o600n ||
      stat.size > maxFile
    )
      return;
    const buffer = Buffer.alloc(Number(stat.size) + 1);
    const { bytesRead } = await file.read(buffer);
    if (bytesRead !== Number(stat.size)) return;
    return {
      text: new TextDecoder("utf8", { fatal: true }).decode(buffer.subarray(0, bytesRead)),
      revision: String(stat.ino) + ":" + stat.mtimeNs,
    };
  } finally {
    await file.close();
  }
}

function password(service: string, account: string, signal: AbortSignal) {
  return new Promise<string>((resolve) => {
    NodeChildProcess.execFile(
      "/usr/bin/security",
      ["find-generic-password", "-s", service, "-a", account, "-w"],
      { signal, env: {}, timeout: 3000, maxBuffer: 4096 },
      (error, stdout) => resolve(error ? "" : stdout.replace(/\r?\n$/, "")),
    );
  });
}

type Reply = { status: number; retry?: number; value?: unknown };

function get(url: URL, token: string, signal: AbortSignal, ca?: string) {
  return new Promise<Reply>((resolve) => {
    const request = NodeHttps.request(
      url,
      {
        agent: false,
        signal,
        ca,
        rejectUnauthorized: true,
        maxHeaderSize: 8192,
      },
      (response) => {
        const status = response.statusCode ?? 0;
        if (status !== 200) {
          const after = response.headers["retry-after"] ?? "";
          const delay = /^\d+$/.test(after) ? Number(after) * 1000 : Date.parse(after) - Date.now();
          resolve({ status, retry: delay > 0 ? delay : 0 });
          response.destroy();
          return;
        }
        const chunks: Buffer[] = [];
        let size = 0;
        response.on("error", () => resolve({ status: 0 }));
        response.on("close", () => resolve({ status: 0 }));
        response.on("data", (chunk: Buffer) => {
          size += chunk.length;
          if (size > 512 * 1024) response.destroy();
          else chunks.push(chunk);
        });
        response.on("end", () => {
          try {
            if (
              !response.complete ||
              response.headers["content-encoding"] ||
              !/^application\/json(?:;|$)/i.test(response.headers["content-type"] ?? "")
            )
              return resolve({ status: 0 });
            const text = new TextDecoder("utf8", { fatal: true }).decode(Buffer.concat(chunks));
            resolve({ status, value: JSON.parse(text) });
          } catch {
            resolve({ status: 0 });
          }
        });
      },
    );
    request.on("error", () => resolve({ status: 0 }));
    // Keep credentials out of connection options, debug dumps and all failure paths.
    request.setHeader("Authorization", "Bearer " + token);
    request.setHeader("Accept", "application/json");
    request.end();
  });
}

type Config = NonNullable<ReturnType<typeof configuration>>;
type Observations = Map<string, NonNullable<ReturnType<typeof observe>>>;

export function make(baseDir: string, keychain = password, clock = Date.now, ca?: string) {
  const path = NodePath.join(baseDir, "usage-feed-coolify.json");
  const next = new Map<string, number>();
  let active: ReturnType<typeof start> | undefined;
  // Keep denials through transient read failures, but only for the same file revision.
  const denied = new Set<string>();
  let lastFile: { revision: string; text: string } | undefined;
  let readerUntil = 0;
  let ready = false;
  let closed = false;
  let pending: Promise<ReturnType<typeof start> | undefined> | undefined;

  function start(config: Config, file: { revision: string; text: string }) {
    const controller = new AbortController();
    const instances = config.instances.map((instance) => {
      const ids = instance.machines.flatMap((machine) => machine.ids);
      const data: Observations = new Map();
      let failures = 0;
      const poll = async () => {
        const { origin, account } = instance;
        if (denied.has(origin) || (next.get(origin) ?? 0) > clock()) return;
        next.set(origin, clock() + minute);
        // A single deadline and credential lookup cover the whole sequential round.
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);
        let completed = 0;
        let reply: Reply = { status: 0 };
        try {
          const token = await keychain(config.service, account, signal);
          if (/^[\x21-\x7e]{1,4096}$/.test(token)) {
            for (const id of ids) {
              if (signal.aborted) break;
              reply = await get(
                new URL("/api/v1/servers/" + id + "?resources=true", origin),
                token,
                signal,
                ca,
              );
              const reading = observe(reply.value, id, Math.floor(clock() / 1000), token);
              if (!reading) break;
              data.set(id, reading);
              completed++;
            }
          }
        } catch {
          // No native errors, upstream text or child output leave this boundary.
        }
        if (controller.signal.aborted) return;
        if (completed === ids.length) {
          failures = 0;
          return;
        }
        failures = Math.min(failures + 1, 4);
        if (reply.status === 401 || reply.status === 403) denied.add(origin);
        for (const id of denied.has(origin) ? ids : ids.slice(completed)) {
          const old = data.get(id);
          if (old) old.partial = true;
        }
        next.set(origin, clock() + Math.max(minute * 2 ** failures, reply.retry ?? 0));
      };
      return { data, poll };
    });
    const data = instances.map((i) => i.data);
    let cached: ReturnType<typeof compact> | undefined;
    let polling: Promise<void> | undefined;
    return {
      file,
      controller,
      poll: () => {
        polling ??= Promise.all(instances.map((i) => i.poll()))
          .then(() => {
            if (!controller.signal.aborted && data.some((d) => d.size))
              cached = compact(Math.floor(clock() / 1000), config.instances, data);
          })
          .finally(() => {
            polling = undefined;
          });
        return polling;
      },
      read: () => cached,
    };
  }

  async function update() {
    const file = await readFile(path).catch(() => undefined);
    if (closed) return;
    if (!file || active?.file.revision !== file.revision || active.file.text !== file.text) {
      active?.controller.abort();
      active = undefined;
      if (!file) return;
      const config = configuration(JSON.parse(file.text));
      if (!config) return;
      if (lastFile?.revision !== file.revision || lastFile.text !== file.text) denied.clear();
      lastFile = file;
      active = start(config, file);
    }
    ready = true;
    return active;
  }

  // Reuse the LAN adapter's five-second tick. Only authenticated reads renew demand.
  const refresh = async () => {
    if (closed || clock() >= readerUntil) return;
    pending ??= update()
      .catch(() => {
        active = undefined;
        return undefined;
      })
      .finally(() => {
        pending = undefined;
      });
    const current = await pending;
    if (current && !current.controller.signal.aborted) await current.poll().catch(() => undefined);
  };
  return {
    refresh,
    requested: () => {
      ready = false;
      readerUntil = clock() + 5 * minute;
      void refresh();
    },
    read: () => (ready ? active?.read() : undefined),
    close: () => {
      closed = true;
      active?.controller.abort();
      active = undefined;
    },
  };
}
