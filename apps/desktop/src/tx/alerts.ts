// Tx Code's alert choices, in their own file: upstream's settings schema drops the keys it does not
// know at its first save. Installed with the IPC handlers, so before any window can save.
import { writeFileStringAtomically } from "@t3tools/shared/atomicWrite";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";

import * as DesktopEnvironment from "../app/DesktopEnvironment.ts";
import * as DesktopIpc from "../ipc/DesktopIpc.ts";
import { GET_ALERTS_CHANNEL, SET_ALERTS_CHANNEL } from "./alertsChannels.ts";

export const ALERTS_FILE_NAME = "tx-alerts.json";

const OLD_KEYS = [
  "notifyOnTurnCompleted",
  "notifyOnFailure",
  "notifyOnApprovalRequested",
  "notifyOnUserInputRequested",
  "notificationFocusRule",
  "notificationForegroundKinds",
] as const;

type Choices = Readonly<Record<string, unknown>>;
const decodeJson = Schema.decodeUnknownEffect(Schema.fromJsonString(Schema.Unknown));
const isChoices = (value: unknown): value is Choices =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The choices an older Tx Code saved among upstream's settings, if any. */
function pickOldChoices(settings: Choices): Choices | null {
  const kept = OLD_KEYS.filter((key) => Object.hasOwn(settings, key));
  return kept.length === 0 ? null : Object.fromEntries(kept.map((key) => [key, settings[key]]));
}

export const installAlerts = Effect.fn("desktop.tx.installAlerts")(function* () {
  const ipc = yield* DesktopIpc.DesktopIpc;
  const environment = yield* DesktopEnvironment.DesktopEnvironment;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const filePath = path.join(environment.stateDir, ALERTS_FILE_NAME);

  const read = (file: string) =>
    fileSystem.readFileString(file).pipe(
      Effect.flatMap(decodeJson),
      Effect.map((value) => (isChoices(value) ? value : null)),
      Effect.orElseSucceed(() => null),
    );
  const save = (choices: Choices) =>
    writeFileStringAtomically({ filePath, contents: `${JSON.stringify(choices, null, 2)}\n` });

  let current = yield* read(filePath);
  if (current === null) {
    const settings = yield* read(environment.clientSettingsPath);
    current = settings && pickOldChoices(settings);
    if (current !== null) {
      yield* save(current).pipe(
        Effect.catchCause((cause) => Effect.logWarning("Could not import alert choices.", cause)),
      );
    }
  }

  yield* ipc.handleSync({
    channel: GET_ALERTS_CHANNEL,
    handler: () => Effect.sync(() => current),
  });
  yield* ipc.handle({
    channel: SET_ALERTS_CHANNEL,
    handler: Effect.fn("desktop.tx.setAlerts")(function* (choices) {
      if (!isChoices(choices)) return;
      yield* save(choices);
      current = choices;
    }),
  });
});
