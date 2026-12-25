import { assert, describe, it } from "vite-plus/test";

import { decideAlert, readChoices, writeChoices } from "./alerts";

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
});
