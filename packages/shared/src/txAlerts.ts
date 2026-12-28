import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import { fromLenientJson } from "./schemaJson.ts";

export const keys = {
  completed: "notifyOnTurnCompleted",
  failed: "notifyOnFailure",
  approval: "notifyOnApprovalRequested",
  input: "notifyOnUserInputRequested",
} as const;
export const foreground = {
  completed: "turn-completed",
  failed: "turn-failed",
  approval: "approval-requested",
  input: "input-requested",
} as const;
export const focusRules = ["always", "unfocused", "unfocused-or-different-thread"] as const;
const flag = Schema.optionalKey(Schema.Boolean);
export const Choices = Schema.Struct({
  notifyOnTurnCompleted: flag,
  notifyOnFailure: flag,
  notifyOnApprovalRequested: flag,
  notifyOnUserInputRequested: flag,
  notificationFocusRule: Schema.optionalKey(Schema.Literals(focusRules)),
  notificationForegroundKinds: Schema.optionalKey(
    Schema.NullOr(Schema.Array(Schema.Literals(Object.values(foreground)))),
  ),
});
export type Choices = typeof Choices.Type;
export const defaults: Choices = { notificationFocusRule: "unfocused" };
const record = Schema.Record(Schema.String, Schema.Unknown);
const parse = Schema.decodeUnknownOption(fromLenientJson(record));
const decode = Schema.decodeUnknownOption(Choices);

export function readChoices(text: string | null) {
  const raw = Option.getOrNull(parse(text));
  const saved = Option.getOrNull(decode(raw, { onExcessProperty: "error" }));
  return saved && Object.keys(saved).length ? saved : null;
}

// Match 5954's first consolidation of independent alerts with the upstream mode.
export function migrate(text: string) {
  const doc = Option.getOrNull(parse(text));
  if (!doc) return null;
  const raw = Object.hasOwn(doc, "settings") ? doc.settings : doc;
  if (!Schema.is(record)(raw)) return null;
  const saved = Option.getOrNull(decode(raw));
  if (!saved) return null;
  const choices = { ...saved };
  let settings: string | undefined;
  if (!Object.hasOwn(raw, "notificationPreferencesVersion")) {
    const mode = raw.notificationMode;
    const enabled = mode === "notifications" || mode === "notifications-and-sound";
    const kinds = Object.keys(keys) as (keyof typeof keys)[];
    const active = kinds.filter((kind) => saved[keys[kind]]);
    if (kinds.some((kind) => keys[kind] in saved)) {
      for (const kind of kinds) choices[keys[kind]] = enabled || active.includes(kind);
    }
    if (enabled && !active.length) choices.notificationFocusRule = "unfocused";
    if (enabled && active.length)
      choices.notificationForegroundKinds = active.map((kind) => foreground[kind]);
    if (active.length && (mode === undefined || mode === "off" || mode === "sound")) {
      const notificationMode = mode === "sound" ? "notifications-and-sound" : "notifications";
      const next = { ...raw, notificationMode, notificationPreferencesVersion: 1, ...choices };
      settings = JSON.stringify(raw === doc ? next : { ...doc, settings: next });
    }
  }
  return { choices: Object.keys(choices).length ? choices : defaults, settings };
}
