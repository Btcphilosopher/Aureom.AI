import { describe, expect, it } from "vitest";
import { duration, tree } from "./format";
import { arrange, ranks } from "./layout";

describe("ranks", () => {
  it("puts what is used to the right of what uses it", () => {
    const r = ranks(["kernel", "engine", "dashboard"], [{ source: "engine", target: "kernel" }, { source: "dashboard", target: "engine" }]);
    expect([r.get("dashboard"), r.get("engine"), r.get("kernel")]).toEqual([0, 1, 2]);
  });
  it("copes with circles", () => {
    const r = ranks(["a", "b"], [{ source: "a", target: "b" }, { source: "b", target: "a" }]);
    expect(new Set(r.values()).size).toBe(2);
  });
});

it("never lets boxes overlap", () => {
  const boxes = Array.from({ length: 40 }, (_, i) => ({ id: `n${i}`, width: 100, height: 20 + (i % 3) * 10 }));
  const placed = arrange(boxes, boxes.slice(1).map((b, i) => ({ source: `n${i % 7}`, target: b.id })));
  for (const a of boxes)
    for (const b of boxes) {
      if (a.id >= b.id) continue;
      const p = placed.get(a.id)!, q = placed.get(b.id)!;
      expect(p.x + a.width <= q.x || q.x + b.width <= p.x || p.y + a.height <= q.y || q.y + b.height <= p.y).toBe(true);
    }
});

it("builds a file tree with folders first and single folders joined", () => {
  const made = tree([{ path: "README.md" }, { path: "python/src/app/main.py" }, { path: "python/src/app/api.py" }]);
  expect(made.map((n) => n.name)).toEqual(["python/src/app", "README.md"]);
  expect(made[0]!.children.map((n) => n.name)).toEqual(["api.py", "main.py"]);
});

it("writes durations in a readable unit", () => {
  expect([duration(0.00548), duration(0.0000042), duration(12.34), duration(95)]).toEqual(["5.48 ms", "4.2 µs", "12.3 s", "1 min 35 s"]);
});
