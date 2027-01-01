// oxlint-disable effecttsgo/global-date -- Interpret Coolify's bare database timestamps as UTC.
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const id = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(value);
const name = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9 _-]*$/.test(value);
const label = (value: unknown): value is string => name(value) && value.length <= 24;

export type Target = { destination: string; port: number; key: string; knownHosts: string };
type Machine = {
  label: string;
  ids: string[];
  labels: Map<string, string>;
  stopped: Set<string>;
  inventory: Map<string, { ordinal: number; label: string }>;
  figures: Target | undefined;
  sample?: Sample | undefined;
};
type Instance = { origin: string; account: string; machines: Machine[] };

// These values become ssh arguments. The leading letter, the absolute paths and the missing
// spaces, quotes, "%" and "$" leave nothing that ssh could read as an option or expand.
const destination = (value: unknown): value is string =>
  typeof value === "string" &&
  /^[A-Za-z_][A-Za-z0-9_-]{0,31}@[A-Za-z0-9][A-Za-z0-9.-]{0,252}$/.test(value);
const path = (value: unknown): value is string =>
  typeof value === "string" && value.length <= 512 && /^(?:\/[A-Za-z0-9._-]+)+$/.test(value);

function target(input: unknown): Target | undefined {
  if (!record(input)) return;
  const { destination: to, port = 22, key, knownHosts } = input;
  if (
    !destination(to) ||
    typeof port !== "number" ||
    !Number.isInteger(port) ||
    port < 1 ||
    port > 65535 ||
    !path(key) ||
    !path(knownHosts)
  )
    return;
  // ssh ignores the case of host names. One spelling keeps duplicate destinations visible.
  const host = to.indexOf("@");
  return { destination: to.slice(0, host) + to.slice(host).toLowerCase(), port, key, knownHosts };
}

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
  const destinations = new Set<string>();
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
      const stopped = new Set<string>();
      if (m.stopped !== undefined) {
        if (!Array.isArray(m.stopped)) return;
        for (const key of m.stopped) {
          if (!id(key) || stopped.has(key)) return;
          stopped.add(key);
        }
      }
      const figures = m.figures === undefined ? undefined : target(m.figures);
      if (m.figures !== undefined) {
        const place = figures && figures.destination + ":" + figures.port;
        if (!place || destinations.has(place)) return;
        destinations.add(place);
      }
      machines.push({ label: m.label, ids, labels, stopped, inventory: new Map(), figures });
    }
    instances.push({ origin: item.origin, account: item.account, machines });
  }
  return { service: input.service, instances };
}

const order = ["down", "warn", "unhealthy", "old", "wait", "?", "run", "ok", "off"] as const;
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
  // Clocks on two machines differ by a few seconds, as for the figures.
  if (time > 0 && time <= (now + 5) * 1000 && new Date(time).toISOString().slice(0, 19) === utc)
    return Math.min(time / 1000, now);
}

type Row = { state: State; label: string | undefined };
type Observation = {
  at: number;
  state: State;
  rows: Map<string, Row>;
  partial: boolean;
  // The last read succeeded and carried a real heartbeat.
  known: boolean;
};

// GET /servers/{uuid}?resources=true includes settings, heartbeat and the inventory together.
export function observe(
  raw: unknown,
  uuid: string,
  now: number,
  token?: string,
): Observation | undefined {
  if (
    !record(raw) ||
    raw.uuid !== uuid ||
    !record(raw.settings) ||
    !Array.isArray(raw.resources) ||
    raw.resources.length > 256
  )
    return;
  const rows = new Map<string, Row>();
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
    if (rows.has(key)) partial = true;
    // Validate the full name before clipping. Discard reflected credentials even if label-safe.
    const display =
      name(row.name) && !(token && row.name.includes(token)) ? row.name.slice(0, 24) : undefined;
    const previous = rows.get(key);
    if (!previous || severity(state, previous.state) < 0) rows.set(key, { state, label: display });
  }
  const state = serverState(raw.ip, raw.settings);
  const at = heartbeat(raw.sentinel_updated_at, now);
  // A read with no heartbeat can establish a failure but never good health.
  // Age that failure from the read, even when later polls cannot refresh it.
  if (at === undefined) {
    for (const row of rows.values()) row.state = worst(row.state, "?");
    return { at: now, state: worst(state, "?"), rows, partial: true, known: false };
  }
  return { at, state, rows, partial: partial || state === "?", known: true };
}

type Figure = number | null;
type Sample = {
  at: number;
  cpu: Figure;
  mem: Figure;
  disk: Figure;
  apps: Map<string, { cpu: Figure; mem: Figure }>;
};
const hour = 3600;
const maxMemory = 131_070;
const figure = (value: unknown, max: number): value is Figure =>
  value === null || (typeof value === "number" && value >= 0 && value <= max);
const whole = (value: Figure) => value && Math.round(value);
// A running app never reads as zero just because its share is small.
const visible = (value: Figure, scale: number) =>
  value && Math.max(1, Math.round(value * scale)) / scale;

// The command's whole answer is accepted or dropped. Unknown figures arrive as null.
// Null means a sound answer whose collector has stopped, so the figures are unknown.
export function sampled(raw: unknown, now: number): Sample | null | undefined {
  if (
    !record(raw) ||
    raw.v !== 1 ||
    typeof raw.at !== "number" ||
    !Number.isInteger(raw.at) ||
    raw.at <= 0 ||
    // Clocks on two machines differ by a few seconds. Anything further ahead is wrong.
    raw.at > now + 5 ||
    !figure(raw.cpu, 100) ||
    !figure(raw.mem, 100) ||
    !figure(raw.disk, 100) ||
    !Array.isArray(raw.apps)
  )
    return;
  const apps: Sample["apps"] = new Map();
  for (const app of raw.apps) {
    if (
      !record(app) ||
      !id(app.id) ||
      apps.has(app.id) ||
      !figure(app.cpu, 100) ||
      !figure(app.mem_mb, maxMemory)
    )
      return;
    apps.set(app.id, { cpu: visible(app.cpu, 10), mem: visible(app.mem_mb, 1) });
  }
  if (now - raw.at > 180) return null;
  return {
    at: Math.min(raw.at, now),
    cpu: whole(raw.cpu),
    mem: whole(raw.mem),
    disk: whole(raw.disk),
    apps,
  };
}

type Host = [string, State, number | null, Figure, Figure, Figure, number | null, number];
type Resource = [number, string, string, State, Figure, Figure];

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
      // Missing figures are normal. They never make the states partial.
      const latest = machine.sample;
      const sample = latest && latest.at <= now && now - latest.at <= hour ? latest : undefined;
      const merged = new Map<string, Row>();
      const records = machine.ids.map((key) => {
        const entry = observations[index]?.get(key);
        return { entry, seconds: entry && entry.at <= now ? now - entry.at : null };
      });
      // Records of one machine can share a Sentinel that reports to only one of them. When all
      // were read, the newest heartbeat proves the machine alive and a stale one ages only its apps.
      const newest = Math.min(...records.map((r) => r.seconds ?? Infinity));
      const alive =
        records.length > 1 &&
        newest <= 300 &&
        records.every((r) => r.entry?.known && r.seconds !== null);
      const live = new Set(
        records.flatMap((r) =>
          r.entry && r.seconds !== null && r.seconds <= 300
            ? [...r.entry.rows.keys()].map((key) => key.slice(2))
            : [],
        ),
      );
      for (const { entry, seconds } of records) {
        if (!entry || entry.partial) incomplete = true;
        if (seconds !== null) age = alive ? newest : Math.max(seconds, age ?? 0);
        const freshness = seconds === null ? "?" : seconds > 300 ? "old" : "ok";
        const stale = alive && freshness === "old";
        if (freshness !== "ok" && !stale) incomplete = true;
        state = worst(state, worst(entry?.state ?? "?", stale ? "ok" : freshness));
        if (!entry) continue;
        for (const [id, row] of entry.rows) {
          const uuid = id.slice(2);
          let status =
            row.state === "down" && machine.stopped.has(uuid) ? "off" : worst(row.state, freshness);
          if (!stale) {
            if (row.state === "?") incomplete = true;
          } else if (live.has(uuid)) {
            // The fresh record speaks for this app. Only a failure or an old warning can add to it.
            if (status === "old") continue;
            if (row.state !== "down") partial = true;
          } else if (
            sample &&
            now - sample.at <= 300 &&
            sample.apps.get(uuid)?.mem &&
            ["ok", "run", "down"].includes(row.state)
          ) {
            // Memory in use proves running containers, not health. Starting, unhealthy, paused
            // and degraded apps also use memory, so any other state becomes old instead.
            status = "run";
          } else if (row.state !== "down") {
            status = "old";
            partial = true;
          }
          const previous = merged.get(id);
          if (!previous || severity(status, previous.state) < 0)
            merged.set(id, { state: status, label: row.label });
        }
      }
      const present = new Set(merged.keys());
      // A missing resource keeps its last display label, never its previous health or figures.
      for (const [key, item] of machine.inventory) {
        if (!merged.has(key)) {
          merged.set(key, { state: "?", label: item.label });
          incomplete = true;
        }
      }
      for (const [key, row] of merged) {
        const kind = key[0]!;
        const ordinal = machine.inventory.get(key)?.ordinal ?? machine.inventory.size + 1;
        const prefix = kind === "a" ? "App" : kind === "s" ? "Service" : "Database";
        const display = machine.labels.get(key.slice(2)) ?? row.label ?? prefix + " " + ordinal;
        if (machine.inventory.has(key) || machine.inventory.size < 512)
          machine.inventory.set(key, { ordinal, label: display });
        else incomplete = true;
        const use = present.has(key) ? sample?.apps.get(key.slice(2)) : undefined;
        resources.push([
          hosts.length,
          kind,
          display,
          row.state,
          use?.cpu ?? null,
          use?.mem ?? null,
        ]);
      }
      if (incomplete) partial = true;
      hosts.push([
        machine.label,
        incomplete ? worst(state, "?") : state,
        age,
        sample?.cpu ?? null,
        sample?.mem ?? null,
        sample?.disk ?? null,
        sample ? now - sample.at : null,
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
