// oxlint-disable effecttsgo/node-builtin-import -- The feed is its own loopback Node HTTP listener.
import * as NodeHttp from "node:http";

import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import { EnvironmentId } from "@t3tools/contracts/baseSchemas";
import { PROVIDER_DISPLAY_NAMES } from "@t3tools/contracts/model";
import { ProviderDriverKind } from "@t3tools/contracts/providerInstance";
import { USAGE_CONTRACT_VERSION } from "@t3tools/contracts/usage";
import * as HostProcess from "@t3tools/shared/HostProcess";
import { enumerateDays, makeWindow } from "@t3tools/shared/usageFormat";
import {
  collectLimitAccounts,
  collectLimitPools,
  cursorUsageWindowDetails,
  displayLimitWindows,
  type LimitAccount,
  paceOf,
  paceRemainingPercent,
  remainingPercent,
} from "@t3tools/shared/usageLimits";
import { mergeUsage } from "@t3tools/shared/usageMerge";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as References from "effect/References";
import * as Schedule from "effect/Schedule";
import * as HttpMiddleware from "effect/http/HttpMiddleware";
import * as HttpServerRequest from "effect/http/HttpServerRequest";
import * as HttpServerResponse from "effect/http/HttpServerResponse";

import * as ServerConfig from "../config.ts";
import { resolveBaseDir } from "../os-jank.ts";
import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerActivation from "../serverActivation.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as UsageFeedLan from "./UsageFeedLan.ts";
import * as UsageLimitSources from "./UsageLimitSources.ts";
import * as UsageService from "./UsageService.ts";

// Fork-local: a read-only copy of the Usage page for a phone widget, reached through `tailscale serve`.
const USAGE_FEED_PORT = 3770;
const REFRESH_INTERVAL = "5 minutes";
const SPEND_DAYS = 90;
const WEEK_MINUTES = 7 * 24 * 60;

const environmentId = EnvironmentId.make("usage-feed");
const label = "usage-feed";
const iso = (millis: number) => DateTime.formatIso(DateTime.makeUnsafe(millis));
const displayName = (driver: string) =>
  PROVIDER_DISPLAY_NAMES[ProviderDriverKind.make(driver)] ?? driver;

const bankedResets = (accounts: readonly LimitAccount[]) => {
  const credits = accounts.flatMap(({ limits }) =>
    limits.resetCredits?.availableCount ? [limits.resetCredits] : [],
  );
  return {
    available: credits.reduce((sum, credit) => sum + credit.availableCount, 0),
    // The next credit to redeem need not be the first to expire.
    nextExpiresAt:
      credits
        .flatMap(({ nextExpiresAt, options }) => [
          nextExpiresAt ?? [],
          ...(options ?? []).map((option) => option.expiresAt ?? []),
        ])
        .flat()
        .sort()[0] ?? null,
  };
};

/** @public */
export const make = Effect.gen(function* () {
  const registry = yield* ProviderRegistry.ProviderRegistry;
  const sources = yield* UsageLimitSources.UsageLimitSources;
  const usage = yield* UsageService.UsageService;
  const settings = yield* ServerSettings.ServerSettingsService;

  // Caching the fiber, not its result, lets a slow refresh outlive the requests that wait for it.
  const refresh = yield* Effect.all([registry.refreshUsageLimits(), sources.refresh], {
    concurrency: "unbounded",
    discard: true,
  }).pipe(Effect.forkIn(yield* Effect.scope), Effect.cachedWithTTL(REFRESH_INTERVAL));

  const readLimits = Effect.fn("UsageFeed.readLimits")(function* () {
    yield* refresh.pipe(Effect.flatMap(Fiber.await), Effect.timeoutOption("5 seconds"));
    const serverConfig = {
      providers: yield* registry.getProviders,
      usageLimitSources: yield* sources.current,
    };
    const now = DateTime.toEpochMillis(yield* DateTime.now);
    const accounts = collectLimitAccounts(
      new Map([[environmentId, { entry: { target: { label } }, serverConfig }]]),
    );
    return collectLimitPools(accounts, now).map((pool) => {
      return {
        provider: pool.driver,
        name: displayName(pool.driver),
        accounts: pool.accounts.length,
        // The pool is only as fresh as its oldest reading.
        checkedAt: pool.accounts.map((account) => account.limits.checkedAt).sort()[0],
        bankedResets: bankedResets(pool.accounts),
        windows: displayLimitWindows(pool).map((window) => {
          const upcoming = window.resets.filter(({ at }) => at > now);
          const next = upcoming.find(({ restoresPercent }) => restoresPercent > 0) ?? upcoming[0];
          const reset = next ?? window.resets[0];
          const lengths = new Set(window.members.map((member) => member.window.windowDurationMins));
          const windowMinutes = (lengths.size === 1 && [...lengths][0]) || null;
          // Cursor calls every billing cycle monthly, even Grok Build's weekly allowance.
          const kind = windowMinutes === WEEK_MINUTES ? "weekly" : window.kind;
          const details = cursorUsageWindowDetails(window.id, pool);
          return {
            id: window.id,
            kind,
            // A null label marks the plan's only allowance, which its cycle names best.
            label:
              details?.label === null
                ? kind === "weekly"
                  ? "Weekly"
                  : "Monthly"
                : (details?.label ?? window.label),
            remainingPercent: Math.max(0, Math.min(100, window.remainingPercent)),
            pace: window.pace,
            paceRemainingPercent: window.paceRemainingPercent,
            windowMinutes,
            resetsAt: reset ? iso(reset.at) : null,
            resets: window.resets.map(({ at, restoresPercent }) => ({
              at: iso(at),
              restoresPercent,
            })),
            byAccount: window.members.map((member) => {
              const { account } = member;
              const accountReset = window.resets.find((entry) => entry.member === member);
              return {
                // A hub account's name can be its e-mail or file name, so only instances are named.
                name:
                  account.namedBy && account.displayName && !account.displayName.includes("@")
                    ? account.displayName
                    : displayName(pool.driver),
                remainingPercent: remainingPercent(member.window),
                pace: paceOf(member.window, now),
                paceRemainingPercent: paceRemainingPercent(member.window, now),
                resetsAt: accountReset ? iso(accountReset.at) : null,
                bankedResets: bankedResets([account]),
                checkedAt: account.limits.checkedAt,
              };
            }),
          };
        }),
      };
    });
  });

  const readDays = Effect.fn("UsageFeed.readDays")(function* (
    window: ReturnType<typeof makeWindow>,
  ) {
    const { usageModelFilter: modelFilter } = yield* settings.getSettings;
    const input = { ...window, ...(modelFilter === undefined ? {} : { modelFilter }) };
    const summary = yield* usage
      .readSummary({ ...input, awaitRefresh: true, maxStaleMs: 5 * 60_000 })
      .pipe(
        Effect.timeoutOrElse({
          duration: "5 seconds",
          // The full read goes on and warms the cache; meanwhile the last scan can answer.
          orElse: () =>
            usage.readSummary({ ...input, provisional: true }).pipe(Effect.timeout("2 seconds")),
        }),
      );
    const byDay = Map.groupBy(summary.buckets, (bucket): string => bucket.day);
    return enumerateDays(window.sinceDay, window.untilDay).map((day) => ({
      day,
      providers: Array.from(
        Map.groupBy(byDay.get(day) ?? [], (bucket) => bucket.provider),
        ([provider, buckets]) => {
          const totals = mergeUsage(
            [{ environmentId, label, summary: { ...summary, buckets } }],
            USAGE_CONTRACT_VERSION,
          );
          return {
            provider,
            name: displayName(provider === "claude" ? "claudeAgent" : provider),
            costUsd: Math.round(totals.costUsd * 100) / 100,
            tokens: totals.totalTokens,
            inputTokens: totals.uncachedInputTokens,
            outputTokens: totals.outputTokens,
            cacheReadTokens: totals.cachedInputTokens,
            cacheWriteTokens: totals.cacheCreationTokens,
          };
        },
      ),
    }));
  });

  const read = Effect.gen(function* () {
    const now = yield* DateTime.now;
    const window = makeWindow(SPEND_DAYS, DateTime.toDateUtc(now));
    const [limits, days] = yield* Effect.all(
      [
        readLimits(),
        readDays(window).pipe(
          Effect.catchCause((cause) =>
            Effect.logWarning("usage feed could not read spend", { cause }).pipe(Effect.as(null)),
          ),
        ),
      ],
      { concurrency: "unbounded" },
    );
    return {
      version: 1,
      generatedAt: DateTime.formatIso(now),
      timeZone: window.timeZone,
      limits,
      days,
    };
  });

  const tailnet = Effect.gen(function* () {
    const { headers, method } = yield* HttpServerRequest.HttpServerRequest;
    // Tailscale Serve replaces this header with the signed-in user, and sends none for tagged devices
    // or Funnel. The Host check keeps a web page on this machine from rebinding its name to loopback.
    // A native widget sends no Origin. Cross-site GETs can omit it but carry Fetch Metadata.
    if (
      headers.origin !== undefined ||
      headers["sec-fetch-site"] === "cross-site" ||
      !headers["tailscale-user-login"]?.trim() ||
      !/\.ts\.net\.?(:\d+)?$/i.test(headers.host ?? "")
    ) {
      return HttpServerResponse.empty({ status: 403 });
    }
    if (method !== "GET" && method !== "HEAD") {
      return HttpServerResponse.empty({ status: 405, headers: { allow: "GET, HEAD" } });
    }
    return HttpServerResponse.jsonUnsafe(yield* read, { headers: { "cache-control": "no-store" } });
  });
  return { read, tailnet };
});

// Another program can still hold the port while the app starts: keep trying for a minute.
export const retryBind = <A, E extends { readonly cause: unknown }, R>(
  bind: Effect.Effect<A, E, R>,
) =>
  bind.pipe(
    Effect.retry({
      while: ({ cause }) =>
        typeof cause === "object" &&
        cause !== null &&
        "code" in cause &&
        cause.code === "EADDRINUSE",
      schedule: Schedule.spaced("1 second"),
      times: 60,
    }),
  );

export const layer = Layer.effectDiscard(
  Effect.gen(function* () {
    const config = yield* ServerConfig.ServerConfig;
    // The port is machine-wide, so a server on a scratch home must not take it from the real one.
    if (config.devUrl !== undefined || config.baseDir !== (yield* resolveBaseDir(undefined)))
      return;
    yield* ServerActivation.forkParked(
      Effect.gen(function* () {
        const { read, tailnet } = yield* make;
        if ((yield* HostProcess.Platform) === "darwin") {
          const run = Effect.runPromiseWith(yield* Effect.context<never>());
          const quietRead = Effect.provideService(read, References.MinimumLogLevel, "None");
          const lan = UsageFeedLan.make(config.baseDir, (signal) => run(quietRead, { signal }));
          yield* Effect.addFinalizer(() => Effect.sync(lan.close));
          yield* Effect.promise(lan.refresh).pipe(
            Effect.catchCause(() => Effect.void),
            Effect.repeat({ schedule: Schedule.spaced("5 seconds") }),
            Effect.forkScoped,
          );
        }
        const server = yield* NodeHttpServer.make(NodeHttp.createServer, {
          host: "127.0.0.1",
          port: USAGE_FEED_PORT,
          gracefulShutdownTimeout: 0,
        }).pipe(retryBind);
        yield* server.serve(Effect.interruptible(tailnet));
      }).pipe(
        // Request spans would record the caller's login.
        Effect.provideService(HttpMiddleware.TracerDisabledWhen, () => true),
        Effect.catchCause((cause) =>
          Effect.logWarning(
            `Tailscale usage feed is off: could not listen on port ${USAGE_FEED_PORT}`,
            {
              cause,
            },
          ),
        ),
      ),
    );
  }),
);
