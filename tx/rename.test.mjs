// node --test tx/rename.test.mjs : the script must stop on every kind of surprise and write nothing.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";

const repo = join(import.meta.dirname, "..");
const copy = mkdtempSync(join(tmpdir(), "tx-rename-"));
const git = (...args) => execFileSync("git", ["-C", copy, ...args], { encoding: "utf8" });
const rename = () =>
  spawnSync(process.execPath, [join(repo, "tx/rename.mjs"), copy], { encoding: "utf8" });
const edit = (file, change) => {
  const path = join(copy, file);
  const text = readFileSync(path, "utf8");
  assert.notEqual(change(text), text);
  writeFileSync(path, change(text));
};

before(() => {
  const archive = execFileSync(
    "git",
    [
      "-C",
      repo,
      "archive",
      "HEAD",
      "apps/desktop",
      "apps/server/src",
      "apps/web",
      "packages",
      "scripts/build-desktop-artifact.ts",
      "assets/nightly",
    ],
    { maxBuffer: 1 << 30 },
  );
  execFileSync("tar", ["xf", "-", "-C", copy], { input: archive });
  git("init", "-q");
  git("add", "-A", ".");
  git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "t");
});
after(() => rmSync(copy, { recursive: true, force: true }));

const surprises = {
  "a changed text": ["apps/server/src/os-jank.ts", (text) => text.replace('".t3"', '".t4"')],
  "one occurrence more": ["apps/web/index.html", (text) => `${text}<!-- T3 Code -->`],
  "a new data folder line": [
    "apps/server/src/config.ts",
    (text) => `${text}\nexport const home = "/.t3/new";\n`,
  ],
  "an altered known line": [
    "packages/ssh/src/tunnel.ts",
    (text) => text.replace('DEFAULT_SERVER_HOME="$HOME/.t3"', 'DEFAULT_SERVER_HOME="$HOME/.t3/x"'),
  ],
  "a name that must stay, changed": [
    "scripts/build-desktop-artifact.ts",
    (text) => text.replace('    name: "t3code",', '    name: "txcode",'),
  ],
};
for (const [title, [file, change]] of Object.entries(surprises)) {
  test(`stops on ${title}`, () => {
    edit(file, change);
    const before = git("diff");
    const { status, stderr } = rename();
    assert.equal(status, 1);
    assert.ok(stderr.includes(file), stderr);
    assert.equal(git("diff"), before);
    git("checkout", "-q", "--", ".");
  });
}

test("renames an untouched copy", () => {
  const { status, stderr } = rename();
  assert.equal(status, 0, stderr);
  assert.match(readFileSync(join(copy, "apps/server/src/os-jank.ts"), "utf8"), /"\.txcode"/);
});
