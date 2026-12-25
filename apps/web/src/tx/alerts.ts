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

function readStorage(key: string): unknown {
  const raw = localStorage.getItem(key);
  if (raw === null) return null;
  const value: unknown = JSON.parse(raw);
  if (!value || typeof value !== "object") throw new Error("Unreadable alert choices");
  return "settings" in value ? value.settings : value;
}

// Take the older choices before upstream's first browser save. Keep damaged data for recovery.
let blocked = false;
if (!bridge()) {
  try {
    if (readStorage(STORAGE_KEY) === null) {
      const old = readChoices(readStorage("t3code:client-settings:v1"));
      if (old !== NOTHING_CHOSEN)
        localStorage.setItem(STORAGE_KEY, JSON.stringify(writeChoices(old)));
    }
  } catch {
    blocked = true;
  }
}

// React needs the same snapshot object while the persisted choices are unchanged.
let snapshot = NOTHING_CHOSEN;
export function currentChoices(): AlertChoices {
  const desktop = bridge();
  try {
    const next = readChoices(desktop ? desktop.get() : readStorage(STORAGE_KEY));
    if (JSON.stringify(next) !== JSON.stringify(snapshot)) snapshot = next;
    return snapshot;
  } catch {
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
      : { [KEYS[key]]: value };
  const desktop = bridge();
  if (desktop) await desktop.set(patch);
  else {
    await navigator.locks.request(STORAGE_KEY, () => {
      const saved = readStorage(STORAGE_KEY);
      if (blocked || (saved !== null && readChoices(saved) === NOTHING_CHOSEN)) {
        throw new Error("Unreadable alert choices");
      }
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
