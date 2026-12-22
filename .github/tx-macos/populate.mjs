import { DatabaseSync } from "node:sqlite";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";

export function populate(path, target) {
  const db = new DatabaseSync(path);
  db.exec("PRAGMA synchronous=OFF; PRAGMA cache_size=-64000");
  assert.equal(db.prepare("PRAGMA page_size").get().page_size, 4096);
  assert.equal(db.prepare("PRAGMA auto_vacuum").get().auto_vacuum, 0);
  const count = db.prepare("PRAGMA page_count");
  const insert = (table, columns) => db.prepare(
    "INSERT INTO orchestration_v2_projection_" + table + " (" + columns + ") VALUES (" +
    columns.split(",").map(() => "?").join() + ")"
  );
  const thread = insert("threads", "thread_id,project_id,title,default_provider,runtime_mode,interaction_mode,created_at,updated_at,payload_json");
  const run = insert("runs", "run_id,thread_id,ordinal,provider,status,requested_at,completed_at,payload_json");
  const attempt = insert("run_attempts", "attempt_id,thread_id,run_id,attempt_ordinal,root_node_id,provider,provider_thread_id,status,payload_json");
  const turn = insert("provider_turns", "provider_turn_id,thread_id,provider_thread_id,node_id,ordinal,status,payload_json");
  const node = insert("nodes", "node_id,thread_id,run_id,root_node_id,kind,status,payload_json");
  const item = insert("turn_items", "turn_item_id,thread_id,run_id,node_id,ordinal,type,status,updated_at,payload_json");
  const message = insert("messages", "message_id,thread_id,run_id,node_id,role,streaming,created_at,updated_at,payload_json,search_text");
  const event = db.prepare("INSERT INTO orchestration_events (event_id, aggregate_kind, stream_id, stream_version, event_type, occurred_at, actor_kind, payload_json, metadata_json, application_event_version) VALUES (?, 'thread', ?, ?, ?, ?, 'system', ?, '{}', 2)");
  const now = "2026-12-20T14:00:00.000Z";
  const threads = Array.from({length: 160}, () => randomUUID());
  db.exec("BEGIN");
  for (const t of threads) thread.run(t, "sample", t, "codex", "default", "default", now, now, "{}");
  db.exec("COMMIT");
  let runs = 0;
  while (count.get().page_count * 4096 < target) {
    db.exec("BEGIN");
    for (let batch = 0; batch < 100; batch++, runs++) {
      const t = threads[runs % threads.length], r = randomUUID(), n = randomUUID();
      const prompt = randomUUID();
      const payload = JSON.stringify({userMessageId: prompt, startedAt: now, tokenUsage: {updatedAt: now}});
      run.run(r, t, runs, "codex", "completed", now, now, payload);
      attempt.run(randomUUID(), t, r, 1, n, "codex", t, "completed", payload);
      turn.run(randomUUID(), t, t, n, runs, "completed", payload);
      node.run(n, t, r, n, "turn", "completed", payload);
      event.run(randomUUID(), t, runs * 100, "run.updated", now, payload);
      for (let i = 0; i < 24; i++) {
        const id = i === 0 ? prompt : randomUUID();
        const type = i === 0 ? "user_message" : i % 8 === 7 ? "assistant_message" : "dynamic_tool";
        const text = i === 0 ? "Inspect the example" : i === 23 ? "[example](file.md) 例文" :
          "sample output ".repeat(i === 5 ? 2200 : i % 3 ? 36 : 260);
        const data = JSON.stringify({messageId: id, text, toolName: i === 2 && runs % 20 === 0 ? "t3_widget_set" : "read"});
        if (type !== "dynamic_tool") message.run(id, t, r, n, i ? "assistant" : "user", 0, now, now, data, text);
        item.run("item:" + id, t, r, n, runs * 24 + i, type, "completed", now, data);
        event.run(randomUUID(), t, runs * 100 + i * 2 + 1, "item.updated", now, payload);
        event.run(randomUUID(), t, runs * 100 + i * 2 + 2, "item.updated", now, data);
      }
    }
    db.exec("COMMIT");
  }
  console.log("sample", { runs, items: runs * 24, events: runs * 49, messages: runs * 4 });
  db.close();
}
