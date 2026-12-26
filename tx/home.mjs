// Loaded first in both entry points of a renamed package.
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import { protectedDatabase } from "./protect.mjs";

const raw = process.env.T3CODE_HOME?.trim();
if (raw) {
  const base = raw.replace(/^~(?=[/\\])/, () => NodeOS.homedir());
  if (protectedDatabase(NodePath.resolve(base, "userdata", "statev2.sqlite"), [".t3"])) {
    console.error("Refusing T3CODE_HOME pointing at T3 Code data. Unset it and restart Tx Code.");
    process.exit(78);
  }
}
