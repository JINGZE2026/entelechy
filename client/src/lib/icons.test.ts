import { describe, expect, it } from "vitest";
import { ICON_NAMES, aliases, icons } from "./icons";

describe("icon system v0.9.39", () => {
  it("ships 56 canonical icons across seven groups", () => {
    expect(Object.keys(icons)).toHaveLength(56);
  });

  it("resolves every alias to a canonical icon", () => {
    for (const [alias, target] of Object.entries(aliases)) {
      expect(icons[target], alias).toBeTruthy();
    }
  });

  it("keeps legacy call-site names available", () => {
    for (const name of [
      "sparkles",
      "brain",
      "robot",
      "message",
      "radio",
      "calendarCheck",
      "listChecks",
      "book",
      "coin",
      "briefcase",
      "db",
      "layers",
      "sliders",
      "tune",
      "paperclip",
      "shieldCheck",
      "penLine",
      "new-task",
      "check-circle",
      "settings",
      "user",
      "terminal",
      "folder",
      "chart",
    ]) {
      expect(ICON_NAMES).toContain(name);
    }
  });
});
