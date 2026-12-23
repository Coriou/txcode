
// Appended to the updater test on the runner: a real SIGKILL at every rename, then a second run.
const mvStub = `#!/bin/sh
root=$TXCODE_UPDATE_FIXTURE_ROOT
n=$(cat "$root/mv-count" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$root/mv-count"
if [ "$n" = "\${KILL_BEFORE:-}" ]; then kill -9 $PPID; exit 1; fi
/bin/mv "$@" || exit
if [ "$n" = "\${KILL_AFTER:-}" ]; then kill -9 $PPID; fi
`;
type Fx = Awaited<ReturnType<typeof fixture>>;
const old = "20261001T000000Z";
async function profile(command: string) {
  const fx = await fixture({
    installed: "Tx Code.app",
    installedVersion: command === "update" ? older : latest,
    state: true,
  });
  fx.closeDatabases();
  await NodeFSP.writeFile(NodePath.join(fx.userdata, "usage-scan-cache-v22.json"), "current usage");
  if (command !== "update") {
    const dir = await fx.makeBackup(old, { settings: '{"generation":"old"}' });
    await NodeFSP.writeFile(NodePath.join(dir, "userdata/usage-scan-cache-v18.json"), "old usage");
  }
  await NodeFSP.writeFile(NodePath.join(fx.root, "bin/mv"), mvStub, { mode: 0o755 });
  return fx;
}
const renames = async (fx: Fx) => Number(await fx.read(NodePath.join(fx.root, "mv-count")));
// Everything the user had before: a backup must hold it all, in one place.
async function holdsCurrent(fx: Fx, id: string) {
  const dir = NodePath.join(fx.backups, id);
  const db = NodePath.join(dir, "userdata/statev2.sqlite");
  return (
    (await fx.exists(NodePath.join(dir, "complete"))) &&
    (await fx.exists(db)) &&
    countRows(db) === 4000 &&
    (await fx.read(NodePath.join(dir, "userdata/settings.json"))).includes("current") &&
    (await fx.read(NodePath.join(dir, "userdata/secrets/server-signing-key.bin"))) === "secret" &&
    (await fx.read(NodePath.join(dir, "userdata/attachments/thread/image.png"))) === "image" &&
    (await fx.read(NodePath.join(dir, "userdata/usage-scan-cache-v22.json"))) === "current usage" &&
    (await fx.read(NodePath.join(dir, "desktop/Local Storage/data"))) === "current desktop" &&
    (await fx.read(NodePath.join(dir, "desktop/IndexedDB/data"))) === "current desktop"
  );
}
async function live(fx: Fx) {
  const names = await fx.ls(fx.userdata);
  return {
    rows: countRows(NodePath.join(fx.userdata, "statev2.sqlite")),
    generation: JSON.parse(await fx.read(NodePath.join(fx.userdata, "settings.json"))).generation,
    caches: names.filter((name) => name.startsWith("usage-scan-cache")),
    secret: await fx.read(NodePath.join(fx.userdata, "secrets/server-signing-key.bin")),
    storage: await fx.read(NodePath.join(fx.desktop, "Local Storage/data")),
    indexed: await fx.read(NodePath.join(fx.desktop, "IndexedDB/data")),
    app: await fx.read(NodePath.join(fx.apps, "Tx Code.app/Contents/marker")),
    apps: await fx.ls(fx.apps),
    marker: await fx.exists(NodePath.join(fx.backups, ".rollback-in-progress")),
  };
}
const current = {
  rows: 4000,
  generation: "current",
  caches: ["usage-scan-cache-v22.json"],
  secret: "secret",
  storage: "current desktop",
  indexed: "current desktop",
  app: "current app",
  apps: ["Tx Code.app"],
  marker: false,
};
const restored = {
  rows: 3,
  generation: "old",
  caches: ["usage-scan-cache-v18.json"],
  secret: "",
  storage: "old desktop",
  indexed: "",
  app: "backup app",
  apps: ["Tx Code.app"],
  marker: false,
};

// finish: run the rollback again. return: roll back to the backup the marker names. update: update again.
it.each(["finish", "return", "update"])(
  "survives a kill at every rename, then: %s",
  { timeout: 1_500_000 },
  async (path) => {
    const args = path === "update" ? ["--yes"] : ["rollback", old, "--yes"];
    let total = 0;
    {
      await using fx = await profile(path);
      const clean = await fx.run(args);
      expect(clean.code, clean.output).toBe(0);
      total = await renames(fx);
    }
    expect(total).toBeGreaterThan(path === "update" ? 2 : 10);
    const cases = Array.from({ length: total }, (_, i) => i + 1).flatMap((n) => [
      ["KILL_BEFORE", n] as const,
      ["KILL_AFTER", n] as const,
    ]);
    const problems: string[] = [];
    let undone = 0;
    let undoRefused = 0;
    const one = async ([when, n]: (typeof cases)[number]) => {
      await using fx = await profile(path);
      const log: string[] = [];
      try {
        // The killed run leaves its temporary folder, which the fixture reports as an error.
        await fx.run(args, { env: { [when]: String(n) } }).then(
          (result) => expect(result.code).not.toBe(0),
          () => undefined,
        );
        expect(await renames(fx)).toBe(n);
        await NodeFSP.rm(NodePath.join(fx.root, "download-tmp"), { recursive: true, force: true });
        await NodeFSP.mkdir(NodePath.join(fx.root, "download-tmp"));
        const marker = await fx.read(NodePath.join(fx.backups, ".rollback-in-progress"));
        if (path !== "update") expect(marker).not.toBe("");
        const id = path === "return" ? marker.split("\t")[0]! : old;
        const second = await fx.run(path === "update" ? args : ["rollback", id, "--yes"]);
        log.push(second.output);
        expect(second.code).toBe(0);
        const want =
          path === "finish"
            ? restored
            : path === "return"
              ? current
              : { ...current, app: latest };
        expect(await live(fx)).toEqual(want);
        const keepers: string[] = [];
        for (const backup of await fx.backupIds())
          if (await holdsCurrent(fx, backup)) keepers.push(backup);
        expect(keepers.length).toBeGreaterThan(0);
        if (path === "finish") {
          const undo = await fx.run(["rollback", keepers[0]!, "--yes"]);
          log.push(undo.output);
          if (undo.code === 6 && undo.output.includes("no app copy")) undoRefused++;
          else {
            expect(undo.code).toBe(0);
            expect(await live(fx)).toEqual(current);
            undone++;
          }
        }
      } catch (error) {
        problems.push(`${when} ${n}: ${String(error).slice(0, 1500)}\n${log.join("\n---\n")}`);
      }
    };
    const queue = [...cases];
    await Promise.all(
      Array.from({ length: 4 }, async () => {
        for (let next = queue.shift(); next; next = queue.shift()) await one(next);
      }),
    );
    console.log(
      `${path}: ${total} renames, ${cases.length} kills, ${problems.length} problems, ` +
        `undo done ${undone}, undo refused for lack of an app copy ${undoRefused}`,
    );
    expect(problems.join("\n=====\n")).toBe("");
  },
);
