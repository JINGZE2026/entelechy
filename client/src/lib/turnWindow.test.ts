import { describe, expect, it } from "vitest";
import { windowTurns } from "./turnWindow";

describe("windowTurns", () => {
  it("returns all turns when within the limit", () => {
    const turns = [1, 2, 3];
    expect(windowTurns(turns, 10)).toEqual({ visible: turns, hidden: 0 });
    expect(windowTurns(turns, 3)).toEqual({ visible: turns, hidden: 0 });
  });

  it("keeps the newest turns and reports how many are hidden", () => {
    const turns = Array.from({ length: 150 }, (_, i) => i);
    const result = windowTurns(turns, 60);
    expect(result.hidden).toBe(90);
    expect(result.visible).toHaveLength(60);
    expect(result.visible[0]).toBe(90);
    expect(result.visible[59]).toBe(149);
  });

  it("normalizes invalid limits to at least one turn", () => {
    expect(windowTurns([1, 2], 0)).toEqual({ visible: [2], hidden: 1 });
    expect(windowTurns([1, 2], -5)).toEqual({ visible: [2], hidden: 1 });
  });
});
