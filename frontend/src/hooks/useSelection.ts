import { useState } from "react";

/** 表格勾选：整页全选、单行切换 */
export function useSelection(pageIds: string[]) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id));

  const toggle = (ids: string[], checked: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => (checked ? next.add(id) : next.delete(id)));
      return next;
    });

  return {
    selected,
    allSelected,
    someSelected: !allSelected && pageIds.some((id) => selected.has(id)),
    toggle: (id: string) => toggle([id], !selected.has(id)),
    toggleAll: () => toggle(pageIds, !allSelected),
    clear: () => setSelected(new Set())
  };
}
