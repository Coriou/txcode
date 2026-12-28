// Sends the same socket requests as the app's own window. argv: origin; stdin: {token, calls: [{tag, payload}]}
import * as NodeFS from "node:fs";
const origin = process.argv[2];
const { token, calls } = JSON.parse(NodeFS.readFileSync(0, "utf8"));
const answer = await fetch(`${origin}/api/auth/websocket-ticket`, {
  method: "POST",
  headers: { authorization: `Bearer ${token}` },
});
if (!answer.ok) throw new Error(`ticket: ${answer.status} ${await answer.text()}`);
const { ticket } = await answer.json();
const socket = new WebSocket(
  `${origin.replace(/^http/, "ws")}/ws?orchestrationProtocol=2&wsTicket=${encodeURIComponent(ticket)}`,
);
await new Promise((ok, no) => {
  socket.onopen = ok;
  socket.onerror = () => no(new Error("socket refused"));
});
const waiting = new Map();
socket.onclose = () => {
  for (const done of waiting.values()) done({ _tag: "Closed" });
};
socket.onmessage = ({ data }) => {
  for (const m of [JSON.parse(data)].flat()) {
    if (m._tag === "Exit") {
      waiting.get(String(m.requestId))?.(m.exit);
      waiting.delete(String(m.requestId));
    } else if (m._tag === "Defect" || m._tag === "ClientProtocolError")
      for (const done of waiting.values()) done(m);
  }
};
const results = [];
for (const [i, { tag, payload }] of calls.entries()) {
  const id = String(i + 1);
  results.push(
    await Promise.race([
      new Promise((done) => {
        waiting.set(id, done);
        socket.send(JSON.stringify({ _tag: "Request", id, tag, payload, headers: [] }));
      }),
      new Promise((done) => setTimeout(() => done({ _tag: "Timeout" }), 30000)),
    ]),
  );
}
process.stdout.write(JSON.stringify(results), () => process.exit(0));
