// Evaluates one expression in the running app's window through its DevTools port.
const [port, expression] = process.argv.slice(2);
const pages = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const socket = new WebSocket(pages.find((page) => page.type === "page").webSocketDebuggerUrl);
const answer = (value) => {
  console.log(JSON.stringify(value));
  process.exit(0);
};
socket.onerror = () => answer({ error: "no window" });
socket.onmessage = ({ data }) => {
  const { result } = JSON.parse(data);
  const failed = result.exceptionDetails;
  answer(
    failed
      ? { error: failed.exception?.description ?? failed.text }
      : { value: result.result.value ?? null },
  );
};
socket.onopen = () =>
  socket.send(
    JSON.stringify({
      id: 1,
      method: "Runtime.evaluate",
      params: { expression, awaitPromise: true, returnByValue: true },
    }),
  );
setTimeout(() => answer({ error: "no answer in 45 s" }), 45_000);
