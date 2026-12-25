import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import * as DesktopEnvironment from "../app/DesktopEnvironment.ts";
import * as DesktopIpc from "../ipc/DesktopIpc.ts";
import { ALERTS_FILE_NAME, installAlerts } from "./alerts.ts";
import { GET_ALERTS_CHANNEL, SET_ALERTS_CHANNEL } from "./alertsChannels.ts";

const start = Effect.fnUntraced(function* (stateDir: string) {
  const path = yield* Path.Path;
  const invoke = new Map<string, (raw: unknown) => Effect.Effect<unknown>>();
  const sync = new Map<string, () => Effect.Effect<unknown>>();
  const context = yield* Effect.context<never>();
  yield* installAlerts().pipe(
    Effect.provideService(DesktopEnvironment.DesktopEnvironment, {
      stateDir,
      clientSettingsPath: path.join(stateDir, "client-settings.json"),
    } as DesktopEnvironment.DesktopEnvironment["Service"]),
    Effect.provideService(
      DesktopIpc.DesktopIpc,
      DesktopIpc.DesktopIpc.of({
        handle: ({ channel, handler }) =>
          Effect.contextWith((services) =>
            Effect.sync(() => {
              invoke.set(channel, (raw) =>
                handler(raw).pipe(Effect.provideContext(services), Effect.orDie),
              );
            }),
          ),
        handleSync: ({ channel, handler }) =>
          Effect.contextWith((services) =>
            Effect.sync(() => {
              sync.set(channel, () =>
                handler().pipe(Effect.provideContext(services), Effect.orDie),
              );
            }),
          ),
      }),
    ),
    Effect.provideContext(context),
  );
  return {
    get: sync.get(GET_ALERTS_CHANNEL)!(),
    set: (choices: unknown) => invoke.get(SET_ALERTS_CHANNEL)!(choices),
  };
});

it.layer(NodeServices.layer)("alert choices", (it) => {
  it.effect("are taken from the older settings once, then kept in their own file", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fs.makeTempDirectoryScoped();
      const settings = path.join(stateDir, "client-settings.json");
      const old = { notifyOnTurnCompleted: false, notificationFocusRule: "always" };
      yield* fs.writeFileString(settings, JSON.stringify({ ...old, timestampFormat: "locale" }));

      const first = yield* start(stateDir);
      assert.deepEqual(yield* first.get, old);

      // Upstream's first save drops the keys it does not know.
      yield* fs.writeFileString(settings, "{}");
      assert.deepEqual(yield* (yield* start(stateDir)).get, old);

      yield* first.set({ ...old, notifyOnFailure: false });
      assert.deepEqual(yield* (yield* start(stateDir)).get, { ...old, notifyOnFailure: false });
    }),
  );

  it.effect("start empty without older settings", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fs.makeTempDirectoryScoped();
      assert.isNull(yield* (yield* start(stateDir)).get);
      assert.isFalse(yield* fs.exists(path.join(stateDir, ALERTS_FILE_NAME)));
    }),
  );
});
