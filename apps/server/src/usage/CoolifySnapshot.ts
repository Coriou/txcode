// oxlint-disable effecttsgo/global-date -- Interpret Coolify's bare database timestamps as UTC.
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const id = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value);
const label = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9 _-]{0,23}$/.test(value);

type Machine = {
  label: string;
  ids: string[];
  labels: Map<string, string>;
  inventory: Map<string, string>;
};
type Instance = { origin: string; account: string; machines: Machine[] };

export function configuration(input: unknown) {
  if (
    !record(input) ||
    !id(input.service) ||
    !input.service.endsWith("-coolify") ||
    !Array.isArray(input.instances) ||
    !input.instances.length ||
    input.instances.length > 2
  )
    return;
  const names = new Set<string>();
  const instances: Instance[] = [];
  for (const item of input.instances) {
    if (
      !record(item) ||
      !id(item.account) ||
      typeof item.origin !== "string" ||
      !URL.canParse(item.origin) ||
      !item.origin.startsWith("https://") ||
      new URL(item.origin).origin !== item.origin ||
      instances.some((i) => i.origin === item.origin || i.account === item.account) ||
      !Array.isArray(item.machines) ||
      !item.machines.length
    )
      return;
    const configured = new Set<string>();
    const machines: Machine[] = [];
    for (const m of item.machines) {
      if (
        !record(m) ||
        !label(m.label) ||
        names.has(m.label) ||
        names.size >= 10 ||
        !Array.isArray(m.ids) ||
        !m.ids.length ||
        m.ids.length > 2
      )
        return;
      names.add(m.label);
      const ids: string[] = [];
      for (const key of m.ids) {
        if (!id(key) || configured.has(key)) return;
        configured.add(key);
        ids.push(key);
      }
      const labels = new Map<string, string>();
      if (m.labels !== undefined) {
        if (!record(m.labels)) return;
        for (const [key, value] of Object.entries(m.labels)) {
          if (!id(key) || !label(value)) return;
          labels.set(key, value);
        }
      }
      machines.push({ label: m.label, ids, labels, inventory: new Map() });
    }
    instances.push({ origin: item.origin, account: item.account, machines });
  }
  return { service: input.service, instances };
}

const order = ["down", "warn", "unhealthy", "old", "wait", "?", "run", "ok"] as const;
type State = (typeof order)[number];
const severity = (a: State, b: State) => order.indexOf(a) - order.indexOf(b);
const worst = (a: State, b: State) => (severity(a, b) <= 0 ? a : b);
const kinds = new Map<string, string>([
  ["application", "a"],
  ["service", "s"],
]);
for (const engine of [
  "postgresql",
  "mysql",
  "mariadb",
  "mongodb",
  "clickhouse",
  "redis",
  "keydb",
  "dragonfly",
  "sqlite",
]) {
  kinds.set("standalone-" + engine, "d");
}

function resourceState(status: unknown): State {
  if (typeof status !== "string" || status.length > 32) return "?";
  if (status === "running:starting") return "wait";
  const [state, health, extra] = status.split(":");
  if (
    extra !== undefined ||
    (health !== undefined && !["healthy", "unhealthy", "unknown"].includes(health))
  )
    return "?";
  switch (state) {
    // v4.7.13 caches expected stops for notifications. Inventory does not carry intent.
    case "exited":
    case "dead":
    case "stopped":
      return "down";
    case "degraded":
    case "paused":
      return "warn";
    case "created":
    case "starting":
    case "restarting":
    case "stopping":
      return "wait";
    case "running":
      return health === "healthy" ? "ok" : health === "unhealthy" ? "unhealthy" : "run";
    default:
      return "?";
  }
}

function serverState(ip: unknown, settings: Record<string, unknown>): State {
  if (
    settings.is_reachable === false ||
    settings.force_disabled === true ||
    ip === null ||
    (typeof ip === "string" && ["", "1.2.3.4", "0.0.0.0", "::"].includes(ip.trim()))
  )
    return "down";
  if (settings.is_usable === false) return "warn";
  return typeof ip === "string" &&
    settings.force_disabled === false &&
    settings.is_reachable === true &&
    settings.is_usable === true
    ? "ok"
    : "?";
}

function heartbeat(stamp: unknown, now: number) {
  if (
    typeof stamp !== "string" ||
    !/^\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d{1,6})?Z?$/.test(stamp)
  )
    return;
  const utc = stamp.slice(0, 19).replace(" ", "T");
  const time = Date.parse(utc + "Z");
  if (time > 0 && time <= now * 1000 && new Date(time).toISOString().slice(0, 19) === utc)
    return time / 1000;
}

type Observation = {
  at: number;
  state: State;
  rows: Map<string, State>;
  partial: boolean;
};

// GET /servers/{uuid}?resources=true includes settings, heartbeat and the inventory together.
export function observe(raw: unknown, uuid: string, now: number): Observation | undefined {
  if (
    !record(raw) ||
    raw.uuid !== uuid ||
    !record(raw.settings) ||
    !Array.isArray(raw.resources) ||
    raw.resources.length > 256
  )
    return;
  const rows = new Map<string, State>();
  let partial = false;
  for (const row of raw.resources) {
    if (!record(row) || !id(row.uuid) || !id(row.type)) {
      partial = true;
      continue;
    }
    const kind = kinds.get(row.type);
    if (!kind) {
      partial = true;
      continue;
    }
    const key = kind + ":" + row.uuid;
    const state = resourceState(row.status);
    if (rows.has(key) || state === "?") partial = true;
    rows.set(key, worst(state, rows.get(key) ?? "ok"));
  }
  const state = serverState(raw.ip, raw.settings);
  const at = heartbeat(raw.sentinel_updated_at, now);
  // A read with no heartbeat can establish a failure but never good health.
  // Age that failure from the read, even when later polls cannot refresh it.
  if (at === undefined) {
    for (const [key, status] of rows) rows.set(key, worst(status, "?"));
    return { at: now, state: worst(state, "?"), rows, partial: true };
  }
  return { at, state, rows, partial: partial || state === "?" };
}

type Host = [string, State, number | null, null, null, null, null, number];
type Resource = [number, string, string, State, null, null];

export function compact(
  now: number,
  instances: Instance[],
  observations: Map<string, Observation>[],
) {
  const hosts: Host[] = [];
  const resources: Resource[] = [];
  let partial = false;
  for (const [index, instance] of instances.entries()) {
    for (const machine of instance.machines) {
      let state: State = "ok";
      let incomplete = false;
      let age: number | null = null;
      const merged = new Map<string, State>();
      for (const key of machine.ids) {
        const entry = observations[index]?.get(key);
        if (!entry || entry.partial) incomplete = true;
        const seconds = entry && entry.at <= now ? now - entry.at : null;
        if (seconds !== null) age = Math.max(seconds, age ?? 0);
        const freshness = seconds === null ? "?" : seconds > 300 ? "old" : "ok";
        if (freshness !== "ok") incomplete = true;
        state = worst(state, worst(entry?.state ?? "?", freshness));
        if (!entry) continue;
        for (const [id, status] of entry.rows)
          merged.set(id, worst(merged.get(id) ?? "ok", worst(status, freshness)));
      }
      // Never use upstream names. Keep a bounded, per-configuration baseline across shorter replies.
      for (const key of machine.inventory.keys()) {
        if (!merged.has(key)) {
          merged.set(key, "?");
          incomplete = true;
        }
      }
      for (const [key, status] of merged) {
        const kind = key[0]!;
        let name = machine.inventory.get(key);
        if (!name) {
          const prefix = kind === "a" ? "App" : kind === "s" ? "Service" : "Database";
          name = machine.labels.get(key.slice(2)) ?? prefix + " " + (machine.inventory.size + 1);
          if (machine.inventory.size < 512) machine.inventory.set(key, name);
          else incomplete = true;
        }
        resources.push([hosts.length, kind, name, status, null, null]);
      }
      if (incomplete) partial = true;
      hosts.push([
        machine.label,
        incomplete ? worst(state, "?") : state,
        age,
        null,
        null,
        null,
        null,
        index,
      ]);
    }
  }
  resources.sort((a, b) => severity(a[3], b[3]) || a[0] - b[0] || a[2].localeCompare(b[2]));
  for (const [i] of resources.slice(120)) {
    partial = true;
    hosts[i]![1] = worst(hosts[i]![1], "?");
  }
  return { v: 1, at: now, partial, hosts, resources: resources.slice(0, 120) };
}
