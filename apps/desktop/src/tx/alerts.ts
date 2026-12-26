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

  // Publish a complete copy exclusively, before exposing either writer to a window.
  let current = yield* Effect.scoped(
    Effect.gen(function* () {
      const stored = yield* fs.exists(filePath);
      if (!(yield* fs.exists(backup))) {
        const source = (yield* fs.exists(clientSettingsPath)) ? clientSettingsPath : filePath;
        if (!stored && source === filePath) return defaults;
        const temp = yield* fs.makeTempFileScoped({ directory: stateDir });
        yield* fs.copyFile(source, temp);
        yield* fs.chmod(temp, 0o600);
        yield* fs.link(temp, backup);
        if (!stored) {
          const imported = migrate(yield* fs.readFileString(backup));
          if (!imported) return null;
          if (imported.settings)
            yield* writeFileStringAtomically({
              filePath: clientSettingsPath,
              contents: imported.settings,
            });
          yield* save(imported.choices);
          return imported.choices;
        }
      }
      return stored ? readChoices(yield* fs.readFileString(filePath)) : null;
    }),
  );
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
