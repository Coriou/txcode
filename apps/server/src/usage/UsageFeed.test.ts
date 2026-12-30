// oxlint-disable t3code/no-mock-soup-in-tests -- The feed only reads four services; the real ones read this machine's accounts.
import { assert, it } from "@effect/vitest";
import { ProviderDriverKind, ProviderInstanceId } from "@t3tools/contracts/providerInstance";
import type { ServerProvider } from "@t3tools/contracts/server";
import {
  USAGE_CONTRACT_VERSION,
  UsageSummary,
  type UsageSummaryInput,
} from "@t3tools/contracts/usage";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import * as TestClock from "effect/testing/TestClock";
import * as HttpServerRequest from "effect/http/HttpServerRequest";
import * as HttpServerResponse from "effect/http/HttpServerResponse";

import * as ProviderRegistry from "../provider/ProviderRegistry.ts";
import * as ServerSettings from "../serverSettings.ts";
import * as UsageFeed from "./UsageFeed.ts";
import * as UsageLimitSources from "./UsageLimitSources.ts";
import * as UsageService from "./UsageService.ts";

const NOW = Date.parse("2026-06-15T12:00:00.000Z");
const SERVED = { host: "mac.tail1234.ts.net", "tailscale-user-login": "reader@example.com" };

const LABELS: Record<string, string> = {
  home: "home@example.com",
  work: "Codex 2",
  grok: "Grok",
};

const codex = (name: string, usedPercent: number, resetsAt: string): ServerProvider => ({
  instanceId: ProviderInstanceId.make(name),
  driver: ProviderDriverKind.make("codex"),
  displayName: LABELS[name] ?? name,
  enabled: true,
  installed: true,
  version: null,
  status: "ready",
  auth: { status: "authenticated", email: `${name}@example.com`, label: "Secret plan" },
  checkedAt: "2026-06-15T11:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
  usageLimits: {
    checkedAt: "2026-06-15T11:00:00.000Z",
    windows: [
      {
        id: "primary",
        kind: "session",
        label: "Session",
        usedPercent,
        resetsAt,
        windowDurationMins: 300,
      },
    ],
    resetCredits: {
      availableCount: 1,
      nextExpiresAt: "2026-07-01T00:00:00.000Z",
      nextCreditId: "secret-credit",
      options: [
        {
          creditId: "secret-option",
          label: "Weekly reset",
          description: "Resets the week",
          availableCount: 1,
          expiresAt: "2026-06-20T00:00:00.000Z",
        },
      ],
    },
  },
});

const grokBuild: ServerProvider = {
  ...codex("grok", 0, ""),
  driver: ProviderDriverKind.make("cursor"),
  usageLimits: {
    checkedAt: "2026-06-15T11:00:00.000Z",
    windows: ["autoPercentUsed", "totalPercentUsed"].map((id) => ({
      id,
      kind: "monthly",
      label: id,
      usedPercent: 68,
      resetsAt: "2026-06-16T12:00:00.000Z",
      windowDurationMins: 10_080,
    })),
  },
};

const decodeSummary = Schema.decodeSync(UsageSummary);
const summaryOf = (input: UsageSummaryInput) =>
  decodeSummary({
    contractVersion: USAGE_CONTRACT_VERSION,
    readAt: "2026-06-15T12:00:00.000Z",
    timeZone: input.timeZone,
    sinceDay: input.sinceDay,
    untilDay: input.untilDay,
    buckets: [
      {
        day: input.untilDay,
        provider: "claude",
        model: "secret-model",
        totals: {
          uncachedInputTokens: 100,
          cachedInputTokens: 20,
          cacheCreationTokens: 3,
          outputTokens: 4,
          reasoningTokens: 2,
        },
        costUsd: 1.23456,
        cacheSavingsUsd: 0,
        costSource: "modelPriced",
        records: 1,
        unpricedRecords: 0,
        sessions: 1,
      },
    ],
    sources: [
      {
        fingerprint: {
          hostId: "secret-host",
          provider: "claude",
          resolvedHomePath: "/Users/secret",
          volumeId: "secret-volume",
        },
        status: "ok",
        scannedFiles: 1,
        skippedFiles: 0,
        malformedRecords: 0,
        distinctSessions: 1,
        message: null,
      },
    ],
    pricing: { status: "fresh", source: "test", fetchedAt: null, knownModels: 1 },
    scanDurationMs: 1,
  });

const setup = Effect.fn(function* (
  readSummary: UsageService.UsageService["Service"]["readSummary"],
  refreshUsageLimits: Effect.Effect<void> = Effect.void,
) {
  yield* TestClock.setTime(NOW);
  const { tailnet } = yield* UsageFeed.make.pipe(
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(ProviderRegistry.ProviderRegistry)({
          getProviders: Effect.succeed([
            codex("work", 20, "2026-06-15T14:00:00.000Z"),
            codex("home", 90, "2026-06-15T13:00:00.000Z"),
            grokBuild,
          ]),
          refreshUsageLimits: () => refreshUsageLimits,
        }),
        Layer.mock(UsageLimitSources.UsageLimitSources)({
          current: Effect.succeed([]),
          refresh: Effect.void,
        }),
        Layer.mock(UsageService.UsageService)({ readSummary }),
        ServerSettings.layerTest(),
      ),
    ),
  );
  return (headers: Record<string, string>, method = "GET") =>
    tailnet.pipe(
      Effect.provideService(
        HttpServerRequest.HttpServerRequest,
        HttpServerRequest.fromWeb(new Request("http://127.0.0.1/", { headers, method })),
      ),
      Effect.map(HttpServerResponse.toWeb),
    );
});

it.effect("refuses cross-site requests and callers without a tailnet identity or host", () =>
  Effect.gen(function* () {
    const get = yield* setup(() => Effect.die("a refused request must not read usage"));
    assert.equal((yield* get({ ...SERVED, origin: "https://other.example.org" })).status, 403);
    assert.equal((yield* get({ ...SERVED, "sec-fetch-site": "cross-site" })).status, 403);
    const { host, ...identityOnly } = SERVED;
    assert.equal((yield* get(SERVED, "POST")).status, 405);
    assert.equal((yield* get({ host })).status, 403);
    assert.equal((yield* get({ host, "tailscale-user-login": " " })).status, 403);
    assert.equal((yield* get({ ...identityOnly, host: "127.0.0.1:3770" })).status, 403);
    assert.equal((yield* get({ ...identityOnly, host: "ts.net.evil.example" })).status, 403);
  }),
);

it.effect("serves pooled limits and 90 days of spend without account details", () =>
  Effect.gen(function* () {
    const get = yield* setup((input) => Effect.succeed(summaryOf(input)));
    assert.equal((yield* get(SERVED, "HEAD")).status, 200);
    const response = yield* get({ ...SERVED, host: "mac.tail1234.ts.net.:443" });
    assert.equal(response.status, 200);
    const body = yield* Effect.promise(() => response.text());
    assert.notMatch(body, /@|secret|work|home/i);

    const { days, timeZone, ...rest } = JSON.parse(body);
    assert.equal(timeZone, Intl.DateTimeFormat().resolvedOptions().timeZone);
    assert.deepEqual(rest, {
      version: 1,
      generatedAt: "2026-06-15T12:00:00.000Z",
      limits: [
        {
          provider: "codex",
          name: "Codex",
          accounts: 2,
          bankedResets: { available: 2, nextExpiresAt: "2026-06-20T00:00:00.000Z" },
          checkedAt: "2026-06-15T11:00:00.000Z",
          windows: [
            {
              id: "session",
              kind: "session",
              label: "Session",
              remainingPercent: 45,
              // 55% used against 70% of the pooled time gone.
              pace: "under",
              paceRemainingPercent: 30,
              windowMinutes: 300,
              resetsAt: "2026-06-15T13:00:00.000Z",
              resets: [
                { at: "2026-06-15T13:00:00.000Z", restoresPercent: 45 },
                { at: "2026-06-15T14:00:00.000Z", restoresPercent: 10 },
              ],
              byAccount: [
                {
                  name: "Codex",
                  remainingPercent: 10,
                  pace: "ahead",
                  paceRemainingPercent: 20,
                  resetsAt: "2026-06-15T13:00:00.000Z",
                  bankedResets: { available: 1, nextExpiresAt: "2026-06-20T00:00:00.000Z" },
                  checkedAt: "2026-06-15T11:00:00.000Z",
                },
                {
                  name: "Codex 2",
                  remainingPercent: 80,
                  pace: "under",
                  paceRemainingPercent: 40,
                  resetsAt: "2026-06-15T14:00:00.000Z",
                  bankedResets: { available: 1, nextExpiresAt: "2026-06-20T00:00:00.000Z" },
                  checkedAt: "2026-06-15T11:00:00.000Z",
                },
              ],
            },
          ],
        },
        {
          provider: "cursor",
          name: "Grok Build",
          accounts: 1,
          bankedResets: { available: 0, nextExpiresAt: null },
          checkedAt: "2026-06-15T11:00:00.000Z",
          windows: [
            {
              id: "autoPercentUsed",
              kind: "weekly",
              label: "Weekly",
              remainingPercent: 32,
              pace: "under",
              paceRemainingPercent: 14,
              windowMinutes: 10_080,
              resetsAt: "2026-06-16T12:00:00.000Z",
              resets: [{ at: "2026-06-16T12:00:00.000Z", restoresPercent: 68 }],
              byAccount: [
                {
                  name: "Grok",
                  remainingPercent: 32,
                  pace: "under",
                  paceRemainingPercent: 14,
                  resetsAt: "2026-06-16T12:00:00.000Z",
                  bankedResets: { available: 0, nextExpiresAt: null },
                  checkedAt: "2026-06-15T11:00:00.000Z",
                },
              ],
            },
          ],
        },
      ],
    });
    assert.equal(days.length, 90);
    assert.deepEqual(days[0].providers, []);
    assert.deepEqual(days[89].providers, [
      {
        provider: "claude",
        name: "Claude",
        costUsd: 1.23,
        tokens: 127,
        inputTokens: 100,
        outputTokens: 4,
        cacheReadTokens: 20,
        cacheWriteTokens: 3,
      },
    ]);
  }),
);

it.effect("answers within 8 seconds while one slow refresh goes on", () =>
  Effect.gen(function* () {
    let started = 0;
    let interrupted = 0;
    const get = yield* setup(
      () => Effect.never,
      Effect.sync(() => void started++).pipe(
        Effect.andThen(Effect.never),
        Effect.onInterrupt(() => Effect.sync(() => void interrupted++)),
      ),
    );
    const requests = yield* Effect.forkChild(
      Effect.all([get(SERVED), get(SERVED)], { concurrency: 2 }),
    );
    yield* TestClock.adjust("8 seconds");
    const responses = yield* Fiber.join(requests);
    const body = JSON.parse(yield* Effect.promise(() => responses[0].text()));
    assert.equal(body.limits.length, 2);
    assert.equal(body.days, null);
    assert.deepEqual({ started, interrupted }, { started: 1, interrupted: 0 });
  }),
);

it.effect("retries a busy feed port and stops as soon as the bind succeeds", () =>
  Effect.gen(function* () {
    let calls = 0;
    const bind = Effect.suspend(() =>
      ++calls < 3 ? Effect.fail({ cause: { code: "EADDRINUSE" } }) : Effect.succeed("bound"),
    );
    const job = yield* Effect.forkChild(UsageFeed.retryBind(bind));
    yield* TestClock.adjust("2 seconds");
    assert.equal(yield* Fiber.join(job), "bound");
    assert.equal(calls, 3);
  }),
);

it.effect("does not retry unrelated bind errors", () =>
  Effect.gen(function* () {
    let calls = 0;
    const bind = Effect.suspend(() => {
      calls++;
      return Effect.fail({ cause: { code: "EACCES" } });
    });
    yield* Effect.flip(UsageFeed.retryBind(bind));
    assert.equal(calls, 1);
  }),
);
