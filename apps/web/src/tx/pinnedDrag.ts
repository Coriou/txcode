import type { CollisionDetection } from "@dnd-kit/core";
import type { SortingStrategy } from "@dnd-kit/sortable";
import * as sidebar from "../components/Sidebar.drag";

// When folders own Active, neither the hidden section markers nor folder rows are pin slots.
export function createSidebarCollisionDetection(
  valid: (id: string) => boolean,
  options: Parameters<typeof sidebar.createSidebarCollisionDetection>[1] & { pinsOnly: boolean } = {
    pinsOnly: false,
  },
): CollisionDetection {
  const detect = sidebar.createSidebarCollisionDetection(valid, options);
  if (!options.pinsOnly || !options.items) return detect;
  const pins = new Set<string | number>();
  for (const item of options.items) {
    if (item.kind !== "marker" && item.section === "pinned") pins.add(item.key);
  }
  return (args) =>
    detect({
      ...args,
      droppableContainers: args.droppableContainers.filter(({ id }) => pins.has(id)),
    });
}

type Options = Parameters<typeof sidebar.createSidebarSortingStrategy>[0];

export function createSidebarSortingStrategy(
  input: Omit<Options, "enabled"> & { enabled: boolean | "pins" },
): SortingStrategy {
  const sort = sidebar.createSidebarSortingStrategy({ ...input, enabled: input.enabled !== false });
  if (input.enabled !== "pins") return sort;
  const divider = input.items.findIndex(
    (item) => item.kind === "marker" && item.marker === "pinned-divider",
  );
  return (args) => (args.index < divider ? sort(args) : null);
}

// A lifted pin can cover the folder on the move that first crosses the divider.
export function projectFolderAt({ x, y }: { x: number; y: number }) {
  for (const element of document.elementsFromPoint(x, y)) {
    const folder = element.closest<HTMLElement>("[data-project-folder]");
    if (folder) return folder;
    if (!element.closest("[data-thread-item]")) break;
  }
  return null;
}

export function belowPins(list: HTMLElement | null, y: number) {
  const divider = list?.querySelector('[data-testid="sidebar-pinned-divider"]');
  return divider != null && y > divider.getBoundingClientRect().bottom;
}
