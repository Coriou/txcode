// Tx Code's own choice of system alerts, on top of upstream's notification mode. Sounds and toasts
// stay upstream's. With nothing chosen, every answer below is upstream's behaviour.
import type { ClientSettings } from "@t3tools/contracts/settings";

import { hasDesktopNotifications } from "../threadNotifications";

import {
  type Choices,
  defaults,
  focusRules,
  foreground,
  keys,
  migrate,
  readChoices,
} from "../../../../packages/shared/src/txAlerts.ts";

export const ALERT_KINDS = ["completed", "failed", "approval", "input"] as const;
type AlertKind = (typeof ALERT_KINDS)[number];
export const FOCUS_RULES = focusRules;
type FocusRule = (typeof focusRules)[number];

const STORAGE_KEY = "txcode:alerts:v1";
const bridge = () =>
  (
    globalThis as {
      txAlerts?: { get: () => Choices | string; set: (choices: unknown) => Promise<void> };
    }
  ).txAlerts;

const BACKUP = "txcode:before-alerts:v1";

// Called before the first read or write, while upstream's parser has not dropped old fields.
export function importAlerts(key: string) {
  const old = localStorage.getItem(key) ?? localStorage.getItem(STORAGE_KEY) ?? "{}";
  if (localStorage.getItem(BACKUP) !== null) return;
  localStorage.setItem(BACKUP, old);
  if (localStorage.getItem(BACKUP) !== old) throw new Error(BACKUP);
  if (localStorage.getItem(STORAGE_KEY) !== null) return;
  const imported = migrate(old);
  if (imported?.settings) localStorage.setItem(key, imported.settings);
  if (imported) localStorage.setItem(STORAGE_KEY, JSON.stringify(imported.choices));
}

function browserChoices() {
  const saved = readChoices(localStorage.getItem(STORAGE_KEY));
  return saved ?? (localStorage.getItem(BACKUP) === null ? defaults : BACKUP);
}

function snapshotOf(value: Choices | string) {
  const saved = typeof value === "string" ? defaults : value;
  return {
    problem: typeof value === "string" ? value : null,
    focus: saved.notificationFocusRule ?? "unfocused-or-different-thread",
    kinds: {
      completed: saved.notifyOnTurnCompleted !== false,
      failed: saved.notifyOnFailure !== false,
      approval: saved.notifyOnApprovalRequested !== false,
      input: saved.notifyOnUserInputRequested !== false,
    },
    focusedKinds: saved.notificationForegroundKinds,
  };
}

let snapshot = snapshotOf(defaults);
export function currentChoices() {
  const desktop = bridge();
  const next = snapshotOf(desktop ? desktop.get() : browserChoices());
  if (JSON.stringify(next) !== JSON.stringify(snapshot)) snapshot = next;
  return snapshot;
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
      : { [keys[key]]: value, notificationForegroundKinds: null };
  const desktop = bridge();
  if (desktop) await desktop.set(patch);
  else {
    await navigator.locks.request(STORAGE_KEY, () => {
      const saved = browserChoices();
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ ...(typeof saved === "string" ? defaults : saved), ...patch }),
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
  choices: ReturnType<typeof currentChoices>,
  alert: { readonly kind: AlertKind; readonly focused: boolean; readonly onScreen: boolean },
): "show" | "hide" | "upstream" {
  if (!choices.kinds[alert.kind]) return "hide";
  if (!alert.focused || choices.focus === "unfocused") return "upstream";
  if (choices.focusedKinds?.includes(foreground[alert.kind]) === false) return "upstream";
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
