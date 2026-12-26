export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  if (seconds >= 60) return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
  if (seconds >= 1) return `${seconds.toFixed(1)} s`;
  if (seconds >= 1e-3) return `${+(seconds * 1e3).toPrecision(3)} ms`;
  return `${+(seconds * 1e6).toPrecision(3)} µs`;
}

export const size = (bytes: number): string => (bytes >= 1 << 20 ? `${(bytes / (1 << 20)).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

export function when(iso: string): string {
  const date = new Date(iso);
  const today = new Date().toDateString() === date.toDateString();
  return date.toLocaleString(undefined, today ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export const count = (n: number, noun: string): string => `${n} ${noun}${n === 1 ? "" : "s"}`;

export const words = (id: string): string => id.replace(/_/g, " ");

export interface Branch<T> { name: string; path: string; leaf?: T; children: Branch<T>[] }

/** Folders first, then files; a folder that only holds one folder is shown together with it. */
export function tree<T extends { path: string }>(items: T[]): Branch<T>[] {
  const root: Branch<T> = { name: "", path: "", children: [] };
  for (const item of items) {
    const parts = item.path.split("/");
    let node = root;
    parts.forEach((name, i) => {
      const path = parts.slice(0, i + 1).join("/");
      let next = node.children.find((c) => c.name === name && !c.leaf);
      if (i === parts.length - 1) node.children.push({ name, path, leaf: item, children: [] });
      else {
        if (!next) node.children.push((next = { name, path, children: [] }));
        node = next;
      }
    });
  }
  const tidy = (node: Branch<T>): Branch<T> => {
    let current = node;
    while (!current.leaf && current.path && current.children.length === 1 && !current.children[0]!.leaf) {
      const only = current.children[0]!;
      current = { ...only, name: `${current.name}/${only.name}` };
    }
    return { ...current, children: current.children.map(tidy).sort((a, b) => Number(!!a.leaf) - Number(!!b.leaf) || a.name.localeCompare(b.name)) };
  };
  return tidy(root).children;
}
