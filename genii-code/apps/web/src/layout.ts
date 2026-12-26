/** Places boxes in columns so that arrows point from left to right wherever the graph allows it. */
export interface Box { id: string; width: number; height: number }
export interface Placed { x: number; y: number }

export function ranks(ids: string[], edges: { source: string; target: string }[]): Map<string, number> {
  const following = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of edges) if (following.has(e.source) && following.has(e.target)) following.get(e.source)!.push(e.target);
  const rank = new Map<string, number>();
  const visiting = new Set<string>();
  // The rank is the longest way to a node without successors; an edge that closes a circle is left out.
  const depth = (id: string): number => {
    if (rank.has(id)) return rank.get(id)!;
    visiting.add(id);
    const value = Math.max(0, ...following.get(id)!.filter((n) => !visiting.has(n)).map((n) => depth(n) + 1));
    visiting.delete(id);
    rank.set(id, value);
    return value;
  };
  ids.forEach(depth);
  const highest = Math.max(0, ...rank.values());
  return new Map([...rank].map(([id, r]) => [id, highest - r]));
}

export function arrange(boxes: Box[], edges: { source: string; target: string }[], gapX = 90, gapY = 24, perColumn = 12): Map<string, Placed> {
  const rank = ranks(boxes.map((b) => b.id), edges);
  const columns = new Map<number, Box[]>();
  for (const box of boxes) {
    const r = rank.get(box.id)!;
    columns.set(r, [...(columns.get(r) ?? []), box]);
  }
  const placed = new Map<string, Placed>();
  let x = 0;
  const neighbours = (id: string) => edges.filter((e) => e.target === id && placed.has(e.source)).map((e) => placed.get(e.source)!.y);
  for (const r of [...columns.keys()].sort((a, b) => a - b)) {
    const mean = (id: string) => {
      const ys = neighbours(id);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 0;
    };
    const column = columns.get(r)!.slice().sort((a, b) => mean(a.id) - mean(b.id) || a.id.localeCompare(b.id));
    for (let start = 0; start < column.length; start += perColumn) {
      const part = column.slice(start, start + perColumn);
      const total = part.reduce((sum, b) => sum + b.height + gapY, -gapY);
      let y = -total / 2;
      for (const box of part) {
        placed.set(box.id, { x, y });
        y += box.height + gapY;
      }
      x += Math.max(...part.map((b) => b.width)) + gapX;
    }
  }
  return placed;
}
