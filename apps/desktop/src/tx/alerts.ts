import { writeFileStringAtomically } from "@t3tools/shared/atomicWrite";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as Semaphore from "effect/Semaphore";

import {
  Choices,
  defaults,
  migrate,
  readChoices,
} from "../../../../packages/shared/src/txAlerts.ts";
import * as DesktopEnvironment from "../app/DesktopEnvironment.ts";
import * as DesktopIpc from "../ipc/DesktopIpc.ts";
import { GET_ALERTS_CHANNEL, SET_ALERTS_CHANNEL } from "./alertsChannels.ts";

export const ALERTS_FILE_NAME = "tx-alerts.json";
const decode = Schema.decodeUnknownEffect(Choices);

export const installAlerts = Effect.fn("desktop.tx.installAlerts")(function* () {
  const ipc = yield* DesktopIpc.DesktopIpc;
  const { stateDir, clientSettingsPath } = yield* DesktopEnvironment.DesktopEnvironment;
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const filePath = path.join(stateDir, ALERTS_FILE_NAME);
  const backup = path.join(stateDir, "client-settings.before-alerts.json");
  const mutex = yield* Semaphore.make(1);
  const save = (choices: Choices) =>
    writeFileStringAtomically({ filePath, contents: JSON.stringify(choices) });

  // The desktop holds the instance lock. The durable copy also resumes an interrupted import.
  const load = Effect.gen(function* () {
    const stored = yield* fs.exists(filePath);
    if (!(yield* fs.exists(backup))) {
      const source = (yield* fs.exists(clientSettingsPath)) ? clientSettingsPath : filePath;
      if (!stored && source === filePath) return defaults;
      const contents = yield* fs.readFileString(source);
      yield* writeFileStringAtomically({ filePath: backup, contents });
    }
    if (stored) return readChoices(yield* fs.readFileString(filePath));
    const original = yield* fs.readFileString(backup);
    const imported = migrate(original);
    if (!imported) return null;
    const client = (yield* fs.exists(clientSettingsPath))
      ? yield* fs.readFileString(clientSettingsPath)
      : undefined;
    if (client !== original && client !== imported.settings) return null;
    const contents = imported.settings;
    if (contents && client === original)
      yield* writeFileStringAtomically({ filePath: clientSettingsPath, contents });
    yield* save(imported.choices);
    return imported.choices;
  });
  let current = yield* load;
  yield* ipc.handleSync({
    channel: GET_ALERTS_CHANNEL,
    handler: () => Effect.sync(() => current ?? backup),
  });
  yield* ipc.handle({
    channel: SET_ALERTS_CHANNEL,
    handler: (raw) =>
      mutex.withPermits(1)(
        Effect.gen(function* () {
          const patch = yield* decode(raw);
          if (!Object.keys(patch).length) return yield* Effect.fail("Invalid alert settings");
          const next = { ...(current ?? defaults), ...patch };
          yield* save(next);
          current = next;
        }),
      ),
  });
});
