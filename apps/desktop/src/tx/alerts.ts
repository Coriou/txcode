// Import before a window can save: upstream drops the keys it does not know.
import { writeFileStringAtomically } from "@t3tools/shared/atomicWrite";
import { fromLenientJson } from "@t3tools/shared/schemaJson";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";

import * as DesktopEnvironment from "../app/DesktopEnvironment.ts";
import * as DesktopIpc from "../ipc/DesktopIpc.ts";
import { GET_ALERTS_CHANNEL, SET_ALERTS_CHANNEL } from "./alertsChannels.ts";

export const ALERTS_FILE_NAME = "tx-alerts.json";

const decodeDocument = Schema.decodeEffect(
  fromLenientJson(Schema.Record(Schema.String, Schema.Unknown)),
);
const Choices = Schema.Struct({
  notifyOnTurnCompleted: Schema.optionalKey(Schema.Boolean),
  notifyOnFailure: Schema.optionalKey(Schema.Boolean),
  notifyOnApprovalRequested: Schema.optionalKey(Schema.Boolean),
  notifyOnUserInputRequested: Schema.optionalKey(Schema.Boolean),
  notificationFocusRule: Schema.optionalKey(
    Schema.Literals(["always", "unfocused", "unfocused-or-different-thread"]),
  ),
  notificationForegroundKinds: Schema.optionalKey(
    Schema.NullOr(
      Schema.Array(
        Schema.Literals(["turn-completed", "turn-failed", "approval-requested", "input-requested"]),
      ),
    ),
  ),
});
const decodeChoices = Schema.decodeUnknownEffect(Choices);
const invalid = Effect.fail("Cannot save settings until alert choices are recovered.");

export const installAlerts = Effect.fn("desktop.tx.installAlerts")(function* () {
  const ipc = yield* DesktopIpc.DesktopIpc;
  const environment = yield* DesktopEnvironment.DesktopEnvironment;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const filePath = path.join(environment.stateDir, ALERTS_FILE_NAME);
  const mutex = yield* Semaphore.make(1);

  const read = (file: string) =>
    fileSystem.readFileString(file).pipe(
      Effect.catchIf(
        (cause) => cause.reason._tag === "NotFound",
        () => Effect.succeed(null),
      ),
      Effect.flatMap((raw) => (raw === null ? Effect.succeed(null) : decodeDocument(raw))),
    );
  const encode = (choices: typeof Choices.Type) => `${JSON.stringify(choices, null, 2)}\n`;
  const save = (choices: typeof Choices.Type) =>
    writeFileStringAtomically({ filePath, contents: encode(choices) });

  let current: typeof Choices.Type | null = null;
  let problem = ALERTS_FILE_NAME;
  const writable = yield* Effect.gen(function* () {
    const saved = yield* read(filePath);
    if (saved !== null) {
      const choices = yield* decodeChoices(saved);
      const count = Object.keys(choices).length;
      if (!count || count !== Object.keys(saved).length) return yield* invalid;
      current = choices;
    } else {
      problem = "client-settings.json";
      const old = yield* read(environment.clientSettingsPath);
      if (old !== null) {
        const choices = yield* decodeChoices(Object.hasOwn(old, "settings") ? old.settings : old);
        if (Object.keys(choices).length) {
          problem = ALERTS_FILE_NAME;
          yield* save(choices);
          const copy = yield* fileSystem.readFileString(filePath);
          if (copy !== encode(choices)) return yield* invalid;
          current = choices;
        }
      }
    }
    return true;
  }).pipe(
    Effect.catch(() =>
      Effect.logWarning("Settings are read-only until alert choices are recovered.").pipe(
        Effect.as(false),
      ),
    ),
  );

  yield* ipc.handleSync({
    channel: GET_ALERTS_CHANNEL,
    handler: () => Effect.sync(() => (writable ? current : problem)),
  });
  yield* ipc.handle({
    channel: SET_ALERTS_CHANNEL,
    handler: (raw) =>
      mutex.withPermits(1)(
        Effect.gen(function* () {
          if (!writable) return yield* invalid;
          const patch = yield* decodeChoices(raw);
          if (!Object.keys(patch).length) return yield* invalid;
          const next = {
            ...(current ?? { notificationFocusRule: "unfocused" as const }),
            ...patch,
          };
          yield* save(next);
          current = next;
        }),
      ),
  });
  return writable;
});
