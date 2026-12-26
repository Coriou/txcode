// Loaded first in both entry points of a renamed package.
import * as NodeOS from "node:os";
import { upstreamHome } from "./protect.mjs";

const raw = process.env.T3CODE_HOME?.trim();
if (raw) {
  const base = raw.replace(/^~(?=[/\\])/, () => NodeOS.homedir());
  if (upstreamHome(base)) {
    console.error("Refusing T3CODE_HOME pointing at T3 Code data. Unset it and restart Tx Code.");
    process.exit(78);
  }
}
