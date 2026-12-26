// Tx Code's own choice of system alerts, on top of upstream's notification mode. Sounds and toasts
// stay upstream's. With nothing chosen, every answer below is upstream's behaviour.
import type { ClientSettings } from "@t3tools/contracts/settings";

import { hasDesktopNotifications } from "../threadNotifications";

export const ALERT_KINDS = ["completed", "failed", "approval", "input"] as const;
export type AlertKind = (typeof ALERT_KINDS)[number];
export const FOCUS_RULES = ["always", "unfocused", "unfocused-or-different-thread"] as const;
export type FocusRule = (typeof FOCUS_RULES)[number];

export interface AlertChoices {
  readonly kinds: Readonly<Record<AlertKind, boolean>>;
  readonly focus: FocusRule;
  /** Kinds that may show while the window is focused; null means all of them. */
  readonly focusedKinds: readonly AlertKind[] | null;
}

const NOTHING_CHOSEN: AlertChoices = {
  kinds: { completed: true, failed: true, approval: true, input: true },
  focus: "unfocused",
  focusedKinds: null,
};

// The names older Tx Code versions saved, kept so that either version reads the other's file.
const KEYS = {
  completed: "notifyOnTurnCompleted",
  failed: "notifyOnFailure",
  approval: "notifyOnApprovalRequested",
  input: "notifyOnUserInputRequested",
} as const satisfies Record<AlertKind, string>;
const FOCUSED_KINDS: Record<string, AlertKind> = {
  "turn-completed": "completed",
  "turn-failed": "failed",
  "approval-requested": "approval",
  "input-requested": "input",
};

export function readChoices(saved: unknown): AlertChoices {
  if (typeof saved !== "object" || saved === null) return NOTHING_CHOSEN;
  const raw = saved as Record<string, unknown>;
  if (
    !Object.values(KEYS).some((key) => key in raw) &&
    !("notificationFocusRule" in raw) &&
    !("notificationForegroundKinds" in raw)
  ) {
    return NOTHING_CHOSEN;
  }
  const foreground = raw.notificationForegroundKinds;
  return {
    kinds: {
      completed: raw[KEYS.completed] !== false,
      failed: raw[KEYS.failed] !== false,
      approval: raw[KEYS.approval] !== false,
      input: raw[KEYS.input] !== false,
    },
    // The default of the versions that wrote these keys.
    focus:
      FOCUS_RULES.find((rule) => rule === raw.notificationFocusRule) ??
      "unfocused-or-different-thread",
    focusedKinds: Array.isArray(foreground)
      ? foreground.flatMap((kind) => FOCUSED_KINDS[String(kind)] ?? [])
      : null,
  };
}

export function writeChoices(choices: AlertChoices): Record<string, unknown> {
  return {
    ...Object.fromEntries(ALERT_KINDS.map((kind) => [KEYS[kind], choices.kinds[kind]])),
    notificationFocusRule: choices.focus,
    notificationForegroundKinds:
      choices.focusedKinds &&
      Object.entries(FOCUSED_KINDS).flatMap(([name, kind]) =>
        choices.focusedKinds?.includes(kind) ? [name] : [],
      ),
  };
}

const STORAGE_KEY = "txcode:alerts:v1";
const bridge = () =>
  (
    globalThis as {
      txAlerts?: { get: () => unknown; set: (choices: unknown) => Promise<void> };
    }
  ).txAlerts;

let failedImport = false;
const LEGACY_KEY = "t3code:client-settings:v1";

function readStorage(key: string) {
  const raw = localStorage.getItem(key);
  if (raw === null) return null;
  const value: unknown = JSON.parse(raw);
  const saved = value && typeof value === "object" && "settings" in value ? value.settings : value;
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) throw new Error(key);
  const choices = readChoices(saved);
  if (choices === NOTHING_CHOSEN && key === LEGACY_KEY) return null;
  const normalized = writeChoices(choices);
  for (const [name, item] of Object.entries(saved)) {
    if (key === LEGACY_KEY && !Object.hasOwn(normalized, name)) continue;
    if (name === "notificationForegroundKinds" && Array.isArray(item)) {
      if (item.every((kind) => typeof kind === "string" && Object.hasOwn(FOCUSED_KINDS, kind))) {
        normalized[name] = item;
        continue;
      }
    }
    if (JSON.stringify(normalized[name]) !== JSON.stringify(item)) throw new Error(key);
  }
  if (choices === NOTHING_CHOSEN) throw new Error(key);
  return normalized;
}

// Also called immediately before a browser save can discard the older keys.
export function importAlerts() {
  if (failedImport) throw new Error(STORAGE_KEY);
  const saved = readStorage(STORAGE_KEY);
  if (saved) return saved;
  const old = readStorage(LEGACY_KEY);
  if (old) {
    const encoded = JSON.stringify(old);
    failedImport = true;
    localStorage.setItem(STORAGE_KEY, encoded);
    if (localStorage.getItem(STORAGE_KEY) !== encoded) throw new Error(STORAGE_KEY);
    failedImport = false;
  }
  return old;
}

// React needs the same snapshot object while the persisted choices are unchanged.
let snapshot = NOTHING_CHOSEN;
let problem: string | null = null;
export const alertProblem = () => problem;
export function currentChoices(): AlertChoices {
  const desktop = bridge();
  try {
    if (!desktop && failedImport) throw new Error(STORAGE_KEY);
    const saved = desktop ? desktop.get() : (readStorage(STORAGE_KEY) ?? readStorage(LEGACY_KEY));
    problem = typeof saved === "string" ? saved : null;
    const next = readChoices(saved);
    if (JSON.stringify(next) !== JSON.stringify(snapshot)) snapshot = next;
    return snapshot;
  } catch {
    problem = STORAGE_KEY;
    return NOTHING_CHOSEN;
  }
}

export function subscribeChoices(update: () => void) {
  const channel = new BroadcastChannel(STORAGE_KEY);
  channel.onmessage = update;
  return () => channel.close();
}

export async function saveChoice(key: AlertKind | "focus", value: boolean | FocusRule) {
  const patch =
    key === "focus"
      ? { notificationFocusRule: value, notificationForegroundKinds: null }
      : { [KEYS[key]]: value, notificationForegroundKinds: null };
  const desktop = bridge();
  if (desktop) await desktop.set(patch);
  else {
    await navigator.locks.request(STORAGE_KEY, () => {
      const saved = importAlerts();
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ ...(saved ?? writeChoices(NOTHING_CHOSEN)), ...patch }),
      );
    });
  }
  const channel = new BroadcastChannel(STORAGE_KEY);
  // oxlint-disable-next-line unicorn/require-post-message-target-origin -- BroadcastChannel only reaches this origin.
  channel.postMessage(null);
  channel.close();
}

/** "show" and "hide" are ours; "upstream" leaves the usual rule: only while no window is focused. */
export function decideAlert(
  choices: AlertChoices,
  alert: { readonly kind: AlertKind; readonly focused: boolean; readonly onScreen: boolean },
): "show" | "hide" | "upstream" {
  if (!choices.kinds[alert.kind]) return "hide";
  if (!alert.focused || choices.focus === "unfocused") return "upstream";
  if (choices.focusedKinds?.includes(alert.kind) === false) return "upstream";
  return choices.focus === "always" || !alert.onScreen ? "show" : "upstream";
}

/** What `present` asks for each alert. */
export function systemAlert(
  kind: "completion" | "input",
  status: string,
  onScreen: boolean,
  mode: ClientSettings["notificationMode"],
  focusedPopout = false,
): "show" | "hide" | "upstream" {
  // Without the means to show one, upstream's toast must still appear.
  if (
    !hasDesktopNotifications(mode) ||
    typeof Notification === "undefined" ||
    Notification.permission !== "granted"
  )
    return "upstream";
  return decideAlert(currentChoices(), {
    kind:
      kind === "completion"
        ? "completed"
        : status === "approval"
          ? "approval"
          : status === "failed" || status === "limited"
            ? "failed"
            : "input",
    focused: focusedPopout || (document.visibilityState === "visible" && document.hasFocus()),
    onScreen: focusedPopout || onScreen,
  });
}
