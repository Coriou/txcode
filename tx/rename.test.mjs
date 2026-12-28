// node --test tx/rename.test.mjs : the script must stop on every kind of surprise and write nothing.
import * as NodeAssert from "node:assert/strict";
import * as NodeChildProcess from "node:child_process";
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeTest from "node:test";

const repo = NodePath.join(import.meta.dirname, "..");
const copy = NodeFS.mkdtempSync(NodePath.join(NodeOS.tmpdir(), "tx-rename-"));
const git = (...args) =>
  NodeChildProcess.execFileSync("git", ["-C", copy, ...args], { encoding: "utf8" });
const rename = () =>
  NodeChildProcess.spawnSync(process.execPath, [NodePath.join(repo, "tx/rename.mjs"), copy], {
    encoding: "utf8",
  });
const edit = (file, change) => {
  const path = NodePath.join(copy, file);
  const text = NodeFS.readFileSync(path, "utf8");
  NodeAssert.notEqual(change(text), text);
  NodeFS.writeFileSync(path, change(text));
};

NodeTest.before(() => {
  const archive = NodeChildProcess.execFileSync(
    "git",
    [
      "-C",
      repo,
      "archive",
      "HEAD",
      "apps/desktop",
      "apps/server/src",
      "apps/server/scripts",
      "apps/web",
      "packages",
      "scripts/build-desktop-artifact.ts",
      "assets/prod",
    ],
    { maxBuffer: 1 << 30 },
  );
  NodeChildProcess.execFileSync("tar", ["xf", "-", "-C", copy], { input: archive });
  git("init", "-q");
  git("add", "-A", ".");
  git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "t");
});
NodeTest.after(() => NodeFS.rmSync(copy, { recursive: true, force: true }));

const prompt = "apps/web/src/components/onboarding/DesktopSignInStep.tsx";
const surprises = {
  "a changed migration reader": [
    "apps/server/src/persistence/Migrations.ts",
    (s) => s.replace('platform !== "darwin"', 'platform != "darwin"'),
  ],
  "a new path in an advisory file": [prompt, (s) => s + '\nconst x = ".t3";'],
  "a new key in an advisory file": [prompt, (s) => s + '\nconst x = "t3code:token";'],
  "a profile generation": ["apps/server/src/config.ts", (s) => s + '\nconst x = "t3code-v3";'],
  "a new data path": ["apps/server/src/config.ts", (s) => s + '\nconst x = ".t3-data";'],
  "a sign-in key": ["apps/web/src/cloud/dpop.ts", (s) => s.replace("cloud-auth", "cloud-login")],
  "a new sign-in key": ["apps/web/src/cloud/dpop.ts", (s) => s + '\nconst x = "t3code:auth:v2";'],
  "a name moved into a comment": [
    "apps/server/src/os-jank.ts",
    (s) => s.replace('".t3"', '"other" /* ".t3" */'),
  ],
  "a key kept only in a comment": [
    "apps/web/src/cloud/dpop.ts",
    (s) => s.replace("const DPOP_KEY_ID", "// const DPOP_KEY_ID"),
  ],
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
  NodeTest.test(`stops on ${title}`, (t) => {
    t.after(() => git("checkout", "-q", "--", "."));
    edit(file, change);
    const before = git("diff");
    const { status, stderr } = rename();
    NodeAssert.equal(status, 1);
    NodeAssert.ok(stderr.includes(file), stderr);
    NodeAssert.equal(git("diff"), before);
  });
}

NodeTest.test("warns on a display edit and a changed prompt", (t) => {
  t.after(() => git("checkout", "-q", "--", "."));
  edit(prompt, (s) => s.replace("SKIPPED_STORAGE_KEY", "OTHER"));
  const file = "apps/web/public/manifest.webmanifest";
  edit(file, (s) => s.replace("T3 Code", "New name"));
  const { status, stderr } = rename();
  NodeAssert.equal(status, 0, stderr);
  NodeAssert.ok(stderr.includes(prompt) && stderr.includes(file), stderr);
});

NodeTest.test("renames an untouched copy", () => {
  const { status, stderr } = rename();
  NodeAssert.equal(status, 0, stderr);
  NodeAssert.match(
    NodeFS.readFileSync(NodePath.join(copy, "apps/server/src/os-jank.ts"), "utf8"),
    /"\.txcode-light"/,
  );
});
