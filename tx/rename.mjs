// Turns a throwaway copy of the repository into Tx Code: node tx/rename.mjs <copy>
// Checks the whole list first and writes nothing unless every entry matches.
import * as NodeChildProcess from "node:child_process";
import * as NodeCrypto from "node:crypto";
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import * as NodePath from "node:path";
import { change, guard, guarded, icons, leave } from "./names.mjs";

const root = process.argv[2];
if (!root) throw new Error("Usage: node tx/rename.mjs <throwaway copy>");
const problems = [];
const warnings = [];
const edits = [];
const texts = new Map();
const read = (file) => {
  if (!texts.has(file)) {
    const path = NodePath.join(root, file);
    texts.set(file, NodeFS.existsSync(path) ? NodeFS.readFileSync(path, "utf8") : "");
  }
  return texts.get(file);
};
// Use the compiler already installed for scripts, so URLs, templates and JSX are not comments.
const requireScript = NodeModule.createRequire(new URL("../scripts/package.json", import.meta.url));
const ts = requireScript("typescript-legacy");
const sources = new Map();
function inComment(file, text, offset) {
  if (/\.(?:html|svg)$/.test(file))
    return text.lastIndexOf("<!--", offset) > text.lastIndexOf("-->", offset);
  if (!/\.[cm]?[jt]sx?$/.test(file)) return false;
  if (!sources.has(file))
    sources.set(file, ts.createSourceFile(file, text, ts.ScriptTarget.Latest));
  const source = sources.get(file);
  const token = ts.getTokenAtPosition(source, offset);
  return offset < token.getStart(source);
}

for (const entry of [...change, ...leave]) {
  const { file, find, count, why, advisory } = entry;
  const issues = advisory ? warnings : problems;
  const before = issues.length;
  const text = read(file);
  const found = text.split(find).length - 1;
  for (let at = text.indexOf(find); at >= 0; at = text.indexOf(find, at + find.length)) {
    if (inComment(file, text, at + find.search(/\S/)))
      issues.push(`${file}: in a comment (${why})`);
  }
  if (found !== count)
    issues.push(`${file}: ${found} instead of ${count} of ${JSON.stringify(find)} (${why})`);
  if (issues.length === before && "put" in entry) edits.push(entry);
}
for (const { file, find, put } of edits)
  texts.set(
    file,
    read(file).replaceAll(find, () => put),
  );

// Shipped source only. Comments, tests and translations open nothing.
const shipped =
  /^(apps\/(desktop\/(src|resources)|server\/(src|scripts\/[^/]+\.ts$)|web\/(src|public|index\.html))|packages\/[^/]+\/src|scripts\/build-desktop-artifact\.ts)/;
const skipped =
  /\.(test|spec|story)\.|TestHarness\.|\/i18n\/translations\/|\.(md|png|ico|woff2?|sqlite)$/;
const list = NodeChildProcess.execFileSync("git", ["-C", root, "ls-files", "-z"], {
  maxBuffer: 1 << 28,
});
const known = new Map(guarded.map((entry) => [entry.file, entry]));
const seen = new Set();
for (const file of list.toString().split("\0")) {
  if (!shipped.test(file) || skipped.test(file)) continue;
  const lines = read(file)
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => guard.test(line) && !/^(\/\/|\/?\*)/.test(line));
  if (lines.length === 0) continue;
  seen.add(file);
  const print = NodeCrypto.createHash("sha256")
    .update(lines.toSorted().join("\n"))
    .digest("hex")
    .slice(0, 8);
  if (known.get(file)?.lines === `${lines.length}-${print}`) continue;
  // Allow cosmetic drift, never a new home, profile or sign-in key in an advisory file.
  const entry = known.get(file);
  const sensitive = lines.some((line) =>
    guard.test(
      line
        .replaceAll("com.t3tools", "")
        .replace('t3code:desktop-welcome-sign-in-skipped:v1"', "")
        .replace(/\.t3(?=\/wsl-runtime["}]|\}\/wsl-runtime|\/sparse-checkout"| by default)/, ""),
    ),
  );
  const issues = entry?.advisory && !sensitive ? warnings : problems;
  issues.push(
    `${file}: guarded names not in the list, "${lines.length}-${print}"\n    ${lines.join("\n    ")}`,
  );
}
for (const { file, advisory } of known.values()) {
  if (!seen.has(file))
    (advisory ? warnings : problems).push(`${file}: listed as guarded, holds nothing`);
}
for (const warning of warnings) console.warn(`Warning: ${warning}`);
for (const [, ...targets] of icons)
  for (const target of targets)
    if (!NodeFS.existsSync(NodePath.join(root, target)))
      problems.push(`${target}: no icon to replace`);

if (problems.length > 0) {
  console.error(`Nothing written. ${problems.length} surprise(s):\n- ${problems.join("\n- ")}`);
  process.exit(1);
}
for (const file of new Set(edits.map((entry) => entry.file)))
  NodeFS.writeFileSync(NodePath.join(root, file), read(file));
for (const [name, ...targets] of icons)
  for (const target of targets)
    NodeFS.copyFileSync(
      NodePath.join(import.meta.dirname, "icons", name),
      NodePath.join(root, target),
    );
console.log(
  `${edits.length} changes, ${leave.length + guarded.length} left alone, ${icons.length} icons.`,
);
