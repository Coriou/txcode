import { describe, expect, it } from "@effect/vitest";
import { ExecutionEnvironmentDescriptor } from "@t3tools/contracts";
import { Effect, Layer, Schema } from "effect";
import { HttpClient } from "effect/http";
import { Atom, AtomRegistry } from "effect/reactivity";
import { vi } from "vite-plus/test";

import { checkEnvironmentUpdate } from "./environmentUpdate.ts";
import { newerRelease, releasesFromFeed } from "./environmentUpdate.logic.ts";

describe("releasesFromFeed", () => {
  it("reads release tags from GitHub's Atom feed in order", () => {
    const feed = [
      "<entry><id>tag:github.com,2008:Repository/123/v0.0.30-nightly.20261126.1</id></entry>",
      "<entry><id>tag:github.com,2008:Repository/123/v0.0.29</id></entry>",
    ].join("");
    expect(releasesFromFeed(feed)).toEqual([
      { tag_name: "v0.0.30-nightly.20261126.1" },
      { tag_name: "v0.0.29" },
    ]);
  });
});

describe("newerRelease", () => {
  it("offers a newer release on the same channel", () => {
    expect(newerRelease("0.0.28", [{ tag_name: "v0.0.29" }])).toBe("0.0.29");
  });

  it("is null when the environment already runs the newest release", () => {
    expect(newerRelease("0.0.29", [{ tag_name: "v0.0.29" }])).toBeNull();
  });

  it("is undefined when no release on the channel is listed", () => {
    expect(newerRelease("0.0.28", [{ tag_name: "v0.0.30-nightly.20261126.1" }])).toBeUndefined();
    expect(newerRelease("0.0.28", [{ tag_name: "v0.0.29", draft: true }])).toBeUndefined();
  });
});

vi.mock("../../connection/runtime.ts", () => ({
  connectionAtomRuntime: Atom.runtime(
    Layer.succeed(
      HttpClient.HttpClient,
      HttpClient.make(() => Effect.die("Unexpected release feed request")),
    ),
  ),
}));

it.effect("never contacts the upstream feed for manual or unidentified hosts", () =>
  Effect.gen(function* () {
    const registry = AtomRegistry.make();
    const decode = Schema.decodeUnknownEffect(ExecutionEnvironmentDescriptor);
    for (const updatePolicy of [
      undefined,
      { distribution: "txcode", serverUpdate: "manual", desktopUpdate: "manual" },
      { distribution: "t3", serverUpdate: "supported", desktopUpdate: "manual" },
    ]) {
      const host = yield* decode({
        environmentId: "env-nitro",
        label: "Local",
        platform: { os: "darwin", arch: "arm64" },
        capabilities: { repositoryIdentity: true, serverSelfUpdate: "desktop-managed" },
        serverVersion: "0.0.28",
        updatePolicy,
      });
      expect(yield* checkEnvironmentUpdate.run(registry, host)).toBeNull();
    }
  }),
);
