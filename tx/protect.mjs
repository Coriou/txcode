// Used by the two database tools in a renamed checkout. Resolve even the parent of a
// not-yet-created file. A hard link to a database or its journal has a different name.
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";

function resolve(file) {
  try {
    return NodeFS.realpathSync.native(file);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    if (NodeFS.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink())
      return resolve(NodePath.resolve(resolve(NodePath.dirname(file)), NodeFS.readlinkSync(file)));
    return NodePath.join(resolve(NodePath.dirname(file)), NodePath.basename(file));
  }
}

export function protectedDatabase(file) {
  return protectedFile(file, [".t3", ".txcode"]);
}

export function guardHome(input) {
  const base = NodePath.resolve(input.replace(/^~(?=[/\\])/, () => NodeOS.homedir()));
  if (
    ["", "userdata", "dev", "userdata/statev2.sqlite", "dev/statev2.sqlite"].some((part) =>
      protectedFile(NodePath.join(base, part), [".t3"]),
    )
  ) {
    console.error("Refusing to use T3 Code data. Choose a separate folder for Tx Code.");
    process.exit(78);
  }
  return base;
}

function protectedFile(file, names) {
  const target = resolve(NodePath.resolve(file));
  const canonical = (path) => path.toLowerCase();
  for (const name of names) {
    const home = resolve(NodePath.join(NodeOS.homedir(), name));
    const data = resolve(NodePath.join(home, "userdata"));
    for (const directory of [home, data]) {
      if (
        canonical(target) === canonical(directory) ||
        canonical(target).startsWith(canonical(directory + NodePath.sep))
      )
        return true;
    }
    for (const suffix of ["", "-wal", "-shm", "-journal"]) {
      const live = resolve(NodePath.join(data, "statev2.sqlite" + suffix));
      if (canonical(target) === canonical(live)) return true;
      const stat = NodeFS.statSync(live, { throwIfNoEntry: false, bigint: true });
      if (!stat) continue;
      const other = NodeFS.statSync(target, { throwIfNoEntry: false, bigint: true });
      if (other?.ino === stat.ino && other.dev === stat.dev) return true;
    }
  }
  return false;
}
