import { assert, describe, it, vi } from "vite-plus/test";

import {
  decideAlert,
  importAlerts,
  readChoices,
  saveChoice,
  systemAlert,
  writeChoices,
} from "./alerts";

const focused = { focused: true, onScreen: false } as const;

describe("alert choices", () => {
  it("behaves like upstream until something was chosen", () => {
    for (const saved of [null, {}, { notificationMode: "sound" }, "broken"]) {
      const choices = readChoices(saved);
      assert.equal(decideAlert(choices, { kind: "completed", ...focused }), "upstream");
    }
  });

  it("keeps what an older version saved, both ways", () => {
    const saved = {
      notifyOnTurnCompleted: false,
      notifyOnFailure: true,
      notifyOnApprovalRequested: true,
      notifyOnUserInputRequested: true,
      notificationFocusRule: "always",
      notificationForegroundKinds: ["turn-failed"],
    };
    const choices = readChoices(saved);
    assert.deepEqual(writeChoices(choices), saved);
    assert.equal(decideAlert(choices, { kind: "completed", ...focused }), "hide");
    assert.equal(decideAlert(choices, { kind: "failed", ...focused }), "show");
    assert.equal(decideAlert(choices, { kind: "approval", ...focused }), "upstream");
  });

  it("shows another thread's alert while the window is focused, not the open one's", () => {
    const choices = readChoices({ notificationFocusRule: "unfocused-or-different-thread" });
    assert.equal(decideAlert(choices, { kind: "input", ...focused }), "show");
    assert.equal(
      decideAlert(choices, { kind: "input", focused: true, onScreen: true }),
      "upstream",
    );
  });

  it("uses always even in a focused popout and sends just the changed setting", async () => {
    const set = vi.fn();
    vi.stubGlobal("Notification", { permission: "granted" });
    vi.stubGlobal("txAlerts", { get: () => ({ notificationFocusRule: "always" }), set });
    try {
      assert.equal(systemAlert("input", "approval", false, "notifications", true), "show");
      await saveChoice("input", false);
      assert.deepEqual(set.mock.calls, [
        [{ notifyOnUserInputRequested: false, notificationForegroundKinds: null }],
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

it("can switch approvals back on after importing foreground kinds", async () => {
  let saved = { notificationFocusRule: "always", notificationForegroundKinds: ["turn-failed"] };
  vi.stubGlobal("txAlerts", {
    get: () => saved,
    set: (patch: object) => {
      saved = { ...saved, ...patch };
    },
  });
  try {
    await saveChoice("approval", false);
    await saveChoice("approval", true);
    assert.equal(decideAlert(readChoices(saved), { kind: "approval", ...focused }), "show");
  } finally {
    vi.unstubAllGlobals();
  }
});

it("verifies the browser copy and preserves a later change on the next import", () => {
  const key = "txcode:alerts:v1";
  const storage = new Map([["t3code:client-settings:v1", '{"notifyOnFailure":false}']]);
  vi.stubGlobal("localStorage", {
    getItem: (name: string) => storage.get(name) ?? null,
    setItem: (name: string, value: string) => storage.set(name, value),
  });
  try {
    const imported = importAlerts();
    assert.isFalse(imported?.notifyOnFailure);
    assert.equal(storage.get(key), JSON.stringify(imported));
    storage.set(key, '{"notifyOnFailure":true}');
    assert.isTrue(importAlerts()?.notifyOnFailure);
    storage.set(key, "{}");
    assert.throws(importAlerts);
  } finally {
    vi.unstubAllGlobals();
  }
});
