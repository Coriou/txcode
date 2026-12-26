import { expect, it } from "vite-plus/test";
import { createSidebarSortingStrategy } from "./pinnedDrag";

it("shifts pins but leaves the divider and everything below it still", () => {
  const sort = createSidebarSortingStrategy({
    items: [
      { kind: "marker", marker: "pinned-header" },
      { kind: "thread", key: "a", section: "pinned" },
      { kind: "thread", key: "b", section: "pinned" },
      { kind: "marker", marker: "pinned-divider" },
      { kind: "marker", marker: "active-placeholder" },
      { kind: "marker", marker: "settled-header" },
    ],
    enabled: "pins",
    settledOrder: [],
    settledExpanded: false,
  });
  const rects = [0, 0, 83, 166, 166, 290].map((top, index) => {
    const height = index === 1 || index === 2 ? 82 : 0;
    return { top, bottom: top + height, height, left: 0, right: 260, width: 260 };
  });
  const shift = (index: number) =>
    sort({ index, rects, activeIndex: 2, overIndex: 1, activeNodeRect: rects[2]! });
  expect(shift(1)?.y).toBe(83);
  for (const index of [3, 4, 5]) expect(shift(index)).toBeNull();
});
