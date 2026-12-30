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

const suffixes = ["", "-wal", "-shm", "-journal"];

function protectedSet(file, names) {
  return suffixes.some((suffix) => protectedFile(file + suffix, names));
}

export function protectedDatabase(file) {
  return protectedSet(file, [".t3", ".txcode", ".txcode-light"]);
}

export function guardHome(input) {
  const base = NodePath.resolve(input.replace(/^~(?=[/\\])/, () => NodeOS.homedir()));
  const ownData = NodePath.join(NodeOS.homedir(), ".txcode", "userdata");
  const otherHomes = [".t3", ".txcode-light"];
  if (
    protectedFile(base, otherHomes) ||
    ["userdata", "dev"].some((part) => {
      const directory = NodePath.join(base, part);
      const file = NodePath.join(directory, "statev2.sqlite");
      if (protectedFile(directory, otherHomes) || protectedSet(file, otherHomes)) return true;
      // Only the in-place profile may use its own database and journals.
      return (
        directory !== ownData &&
        suffixes.some((suffix) => matchesDatabase(resolve(file + suffix), ownData))
      );
    })
  ) {
    console.error("Refusing to use another app’s data. Choose a separate folder for Tx Code.");
    process.exit(78);
  }
  return base;
}

function protectedFile(file, names) {
  const target = resolve(NodePath.resolve(file));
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
    if (matchesDatabase(target, data)) return true;
  }
  return false;
}

const canonical = (path) => path.toLowerCase();

function matchesDatabase(target, data) {
  for (const suffix of suffixes) {
    const live = resolve(NodePath.join(data, "statev2.sqlite" + suffix));
    if (canonical(target) === canonical(live)) return true;
    const stat = NodeFS.statSync(live, { throwIfNoEntry: false, bigint: true });
    if (!stat) continue;
    const other = NodeFS.statSync(target, { throwIfNoEntry: false, bigint: true });
    if (other?.ino === stat.ino && other.dev === stat.dev) return true;
  }
  return false;
}

const inspect = (path) => NodeFS.lstatSync(path, { throwIfNoEntry: false });

export function prepareDesktop(platform, home) {
  for (const key of [
    "VITE_DEV_SERVER_URL",
    "T3CODE_DESKTOP_USER_DATA_DIR",
    "T3CODE_HOME",
    "T3CODE_PORT",
    "T3CODE_CLI_PATH",
    "T3CODE_DESKTOP_LAUNCHER_PATH",
    "T3CODE_DEV_REMOTE_T3_SERVER_ENTRY_PATH",
  ])
    delete process.env[key];
  if (platform !== "darwin") return;
  process.env.HOME = home;
  delete process.env.APPIMAGE;
  const base = NodePath.join(home, ".txcode");
  const support = NodePath.join(home, "Library", "Application Support");
  const profile = NodePath.join(support, "txcode-v2");
  if (
    [
      base,
      NodePath.join(base, "userdata"),
      profile,
      NodePath.join(support, "txcode"),
      NodePath.join(support, "Tx Code (Legacy)"),
    ].some((path) => inspect(path)?.isSymbolicLink())
  ) {
    console.error("Refusing to open a linked desktop profile.");
    process.exit(78);
  }
}

export function ownsLauncher(file, marker) {
  const bin = NodePath.dirname(file);
  const directory = inspect(bin);
  if (directory && !directory.isDirectory()) return false;
  const target = inspect(file);
  if (!target) return !directory || NodeFS.readdirSync(bin).length === 0;
  if (!target.isFile() || target.nlink !== 1) return false;
  const header = NodeFS.readFileSync(file, "utf8").split(/\r?\n/, 2)[1];
  return header === `# ${marker}` || header === `rem ${marker}`;
}
