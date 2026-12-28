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
  const invoke = new Map<string, (raw: unknown) => Effect.Effect<unknown, string>>();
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
                handler(raw).pipe(Effect.provideContext(services), Effect.mapError(String)),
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
      yield* fs.writeFileString(
        settings,
        JSON.stringify({ ...old, notificationPreferencesVersion: 1, timestampFormat: "locale" }),
      );

      const first = yield* start(stateDir);
      assert.deepEqual(yield* first.get, old);

      // Upstream's first save drops the keys it does not know.
      yield* fs.writeFileString(settings, "{}");
      assert.deepEqual(yield* (yield* start(stateDir)).get, old);

      yield* first.set({ ...old, notifyOnFailure: false });
      assert.deepEqual(yield* (yield* start(stateDir)).get, { ...old, notifyOnFailure: false });
    }),
  );

  it.effect("resumes from the synced copy even after updating the older settings", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const dir = yield* fs.makeTempDirectoryScoped();
      const backup = path.join(dir, "client-settings.before-alerts.json");
      const source = path.join(dir, "client-settings.json");
      const old = JSON.stringify({ notifyOnFailure: true, notificationMode: "off" });
      yield* fs.writeFileString(backup, old);
      yield* fs.writeFileString(source, old);
      for (let attempt = 0; attempt < 2; attempt++) {
        const app = yield* start(dir);
        assert.include(yield* app.get, { notifyOnFailure: true });
        assert.equal(yield* fs.readFileString(backup), old);
        assert.equal(
          JSON.parse(yield* fs.readFileString(source)).notificationMode,
          "notifications",
        );
        yield* fs.remove(path.join(dir, ALERTS_FILE_NAME));
      }
    }),
  );

  it.effect("start empty without older settings", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const stateDir = yield* fs.makeTempDirectoryScoped();
      assert.deepEqual(yield* (yield* start(stateDir)).get, { notificationFocusRule: "unfocused" });
      assert.isFalse(yield* fs.exists(path.join(stateDir, ALERTS_FILE_NAME)));
    }),
  );
  it.effect("imports commented documents and merges concurrent window edits", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const dir = yield* fs.makeTempDirectoryScoped();
      yield* fs.writeFileString(
        path.join(dir, "client-settings.json"),
        '\uFEFF{ /* old */ "settings": { "notificationPreferencesVersion": 1, "notifyOnFailure": false, }, }',
      );
      const app = yield* start(dir);
      assert.deepEqual(yield* app.get, { notifyOnFailure: false });
      yield* Effect.all(
        [
          app.set({ notifyOnUserInputRequested: false }),
          app.set({ notificationFocusRule: "always" }),
        ],
        { concurrency: 2 },
      );
      assert.deepEqual(yield* (yield* start(dir)).get, {
        notifyOnFailure: false,
        notifyOnUserInputRequested: false,
        notificationFocusRule: "always",
      });
    }),
  );

  it.effect("converts only unversioned opt-ins and keeps the original through later saves", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      for (const version of [undefined, 1]) {
        const dir = yield* fs.makeTempDirectoryScoped();
        const source = path.join(dir, "client-settings.json");
        const copy = path.join(dir, "client-settings.before-alerts.json");
        const alerts = path.join(dir, ALERTS_FILE_NAME);
        const old = JSON.stringify({
          notifyOnApprovalRequested: true,
          notificationMode: "off",
          notificationPreferencesVersion: version,
        });
        yield* fs.writeFileString(source, old);
        const app = yield* start(dir);
        assert.include(yield* app.get, { notifyOnApprovalRequested: true });
        assert.equal(
          JSON.parse(yield* fs.readFileString(source)).notificationMode,
          version ? "off" : "notifications",
        );
        const off = '{"notificationMode":"off"}';
        yield* fs.writeFileString(source, off);
        for (const raw of ["{", "{}", '{"notifyOnFailure":0}', null]) {
          if (raw === null) yield* fs.remove(alerts);
          else yield* fs.writeFileString(alerts, raw);
          const again = yield* start(dir);
          assert.equal(yield* again.get, copy);
          yield* again.set({ notifyOnFailure: false });
          assert.deepEqual(yield* (yield* start(dir)).get, {
            notificationFocusRule: "unfocused",
            notifyOnFailure: false,
          });
          assert.equal(yield* fs.readFileString(copy), old);
          assert.equal(yield* fs.readFileString(source), off);
        }
      }
    }),
  );
});
