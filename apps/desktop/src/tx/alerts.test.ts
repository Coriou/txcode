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
  const writable = yield* installAlerts().pipe(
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
    writable,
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
  it.effect("imports commented documents and merges concurrent window edits", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const dir = yield* fs.makeTempDirectoryScoped();
      yield* fs.writeFileString(
        path.join(dir, "client-settings.json"),
        '\uFEFF{ /* old */ "settings": { "notifyOnFailure": false, }, }',
      );
      const app = yield* start(dir);
      assert.isTrue(app.writable);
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

  it.effect("keeps the original and refuses edits until an interrupted import can retry", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const dir = yield* fs.makeTempDirectoryScoped();
      const source = path.join(dir, "client-settings.json");
      const original = '{"notifyOnFailure":false}';
      yield* fs.writeFileString(source, original);
      const app = yield* start(dir).pipe(
        Effect.provideService(
          FileSystem.FileSystem,
          FileSystem.FileSystem.of({
            ...fs,
            rename: (_, to) => fs.rename(path.join(dir, "missing"), to),
          }),
        ),
      );
      assert.isFalse(app.writable);
      assert.isTrue(yield* Effect.isFailure(app.set({ notifyOnFailure: true })));
      assert.equal(yield* fs.readFileString(source), original);
      assert.isFalse(yield* fs.exists(path.join(dir, ALERTS_FILE_NAME)));
      const dropped = yield* start(dir).pipe(
        Effect.provideService(
          FileSystem.FileSystem,
          FileSystem.FileSystem.of({ ...fs, rename: () => Effect.void }),
        ),
      );
      assert.isFalse(dropped.writable);
      assert.equal(yield* dropped.get, ALERTS_FILE_NAME);
      assert.equal(yield* fs.readFileString(source), original);
      const retry = yield* start(dir);
      assert.isTrue(retry.writable);
      assert.deepEqual(yield* retry.get, { notifyOnFailure: false });
    }),
  );

  it.effect("preserves both originals on damage and blocks both saves", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      for (const [file, raw] of [
        [ALERTS_FILE_NAME, "{}"],
        [ALERTS_FILE_NAME, "{"],
        [ALERTS_FILE_NAME, '{"notifyOnFailure":0}'],
        ["client-settings.json", '{"settings":null}'],
        ["client-settings.json", ""],
      ] as const) {
        const dir = yield* fs.makeTempDirectoryScoped();
        const source = path.join(dir, file);
        yield* fs.writeFileString(source, raw);
        const app = yield* start(dir);
        assert.isFalse(app.writable);
        assert.equal(yield* app.get, file);
        assert.isTrue(yield* Effect.isFailure(app.set({ notifyOnFailure: true })));
        assert.equal(yield* fs.readFileString(source), raw);
      }
    }),
  );
});
