// Closes a page at a random moment while one playwright call runs, and counts errors nothing can catch.
import { chromium } from "playwright-core";
import http from "node:http";
const op = process.argv[2], mode = process.argv[3];
const uncaught = new Map(); let hits = 0;
process.on("uncaughtException", (e) => { hits++; const k = String(e.message).replace(/@[0-9a-f]+/g, "@…").split("\n")[0]; uncaught.set(k, (uncaught.get(k) ?? 0) + 1); });
process.on("unhandledRejection", () => {});
const frames = Array.from({ length: 40 }, () => '<iframe src="/f"></iframe>').join("");
const srv = http.createServer((q, r) => { r.setHeader("content-type", "text/html"); r.end(q.url === "/f" ? "<input>" : `<input id=a>${frames}`); }).listen(0);
await new Promise((r) => srv.once("listening", r));
const url = `http://127.0.0.1:${srv.address().port}/`;
const PORT = 9333;
const host = await chromium.launch({ channel: "chrome", args: [`--remote-debugging-port=${PORT}`] });
const root = await host.newBrowserCDPSession();
const ops = {
  exposeFunction: (p) => p.exposeFunction("x" + Math.random().toString(36).slice(2), () => {}),
  emulateMedia: (p) => p.emulateMedia({ colorScheme: null }),
  newCDPSession: (p) => p.context().newCDPSession(p),
  evaluateHandle: (p) => p.evaluateHandle(() => document.querySelector("#a")),
  elementHandle: async (p) => { const h = await p.locator("iframe").first().elementHandle({ timeout: 2000 }); await h.contentFrame(); },
  frameElement: (p) => p.frames().at(-1).frameElement(),
  newClose: async (p, cdp) => { await cdp.send("Runtime.addBinding", { name: "b" }); await cdp.send("Runtime.evaluate", { expression: 'addEventListener("pagehide",()=>b(""))' }); await p.close({ runBeforeUnload: true }); },
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cap = (p, ms = 4000) => Promise.race([p, sleep(ms)]);
let n = 0, interrupted = 0, completed = 0, skipped = 0; const end = Date.now() + 75_000;
while (Date.now() < end) {
  const { targetId } = await root.send("Target.createTarget", { url });
  let b;
  try {
    b = await chromium.connectOverCDP(`http://127.0.0.1:${PORT}`, { timeout: 10_000 });
    const p = b.contexts().flatMap((c) => c.pages()).find((q) => q.url().startsWith(url));
    if (!p) { skipped++; continue; }
    await p.waitForLoadState("load", { timeout: 5000 });
    const cdp = await p.context().newCDPSession(p);
    let done = false;
    // Repeats the call until the page goes, so the close always lands near one.
    const work = (async () => { try { for (let i = 0; i < 200; i++) await ops[op](p, cdp); done = true; } catch {} })();
    await sleep(Math.random() * 25);
    if (mode === "page") await root.send("Target.closeTarget", { targetId }).catch(() => {});
    else await cap(b.close().catch(() => {}));
    await cap(work); await sleep(15);
    n++; done ? completed++ : interrupted++;
  } catch { skipped++; }
  finally { await cap(Promise.resolve(b?.close()).catch(() => {})); await root.send("Target.closeTarget", { targetId }).catch(() => {}); }
}
console.log("RESULT " + JSON.stringify({ op, mode, trials: n, interrupted, completed, skipped, uncaught: hits, messages: Object.fromEntries(uncaught) }));
process.exit(0);
