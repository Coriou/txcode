import { assert, describe, it, vi } from "vite-plus/test";

import { currentChoices, decideAlert, importAlerts, saveChoice, systemAlert } from "./alerts";
import { migrate, readChoices } from "../../../../packages/shared/src/txAlerts.ts";

function snapshot(saved: unknown) {
  vi.stubGlobal("txAlerts", { get: () => saved });
  try {
    return currentChoices();
  } finally {
    vi.unstubAllGlobals();
  }
}

const focused = { focused: true, onScreen: false } as const;

describe("alert choices", () => {
  it("behaves like upstream until something was chosen", () => {
    for (const saved of [null, {}, { notificationMode: "sound" }, "broken"]) {
      const choices = snapshot(readChoices(JSON.stringify(saved)) ?? "backup");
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
    } as const;
    const choices = snapshot(saved);
    assert.deepEqual(readChoices(JSON.stringify(saved)), saved);
    assert.equal(decideAlert(choices, { kind: "completed", ...focused }), "hide");
    assert.equal(decideAlert(choices, { kind: "failed", ...focused }), "show");
    assert.equal(decideAlert(choices, { kind: "approval", ...focused }), "upstream");
  });

  it("shows another thread's alert while the window is focused, not the open one's", () => {
    const choices = snapshot({ notificationFocusRule: "unfocused-or-different-thread" });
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
    assert.equal(decideAlert(currentChoices(), { kind: "approval", ...focused }), "show");
  } finally {
    vi.unstubAllGlobals();
  }
});

it("keeps sounds and combines legacy foreground kinds with upstream alerts", () => {
  const migrateMode = (notificationMode: string) =>
    migrate(JSON.stringify({ notificationMode, notifyOnFailure: true }));
  assert.include(migrateMode("sound")?.settings, "notifications-and-sound");
  assert.deepEqual(migrateMode("notifications")?.choices, {
    notifyOnTurnCompleted: true,
    notifyOnFailure: true,
    notifyOnApprovalRequested: true,
    notifyOnUserInputRequested: true,
    notificationForegroundKinds: ["turn-failed"],
  });
});

it("never rewrites an original if the browser silently drops the backup", () => {
  const old = '{"notifyOnApprovalRequested":true}';
  const setItem = vi.fn();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => (key === "settings" ? old : null),
    setItem,
  });
  try {
    assert.throws(() => importAlerts("settings"), "txcode:before-alerts:v1");
    assert.deepEqual(setItem.mock.calls, [["txcode:before-alerts:v1", old]]);
  } finally {
    vi.unstubAllGlobals();
  }
});
