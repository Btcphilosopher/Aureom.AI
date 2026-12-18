import { useMemo, useState, type ReactNode } from "react";
import type { Row } from "../api/client";
import { cls } from "../lib/format";
import { Button, Empty, Loading } from "./ui";

export interface Column<T = Row> {
  key: string;
  header: string;
  render?: (row: T) => ReactNode;
  /** Value used for client-side sorting (defaults to row[key]). */
  sortValue?: (row: T) => string | number | null | undefined;
  sortable?: boolean;
  align?: "left" | "right" | "center";
  className?: string;
}

interface Props<T> {
  columns: Column<T>[];
  rows: T[] | undefined;
  rowKey: (row: T, index: number) => string;
  loading?: boolean;
  empty?: ReactNode;
  /** Controlled (server-side) sort. When omitted, sorting is done client-side. */
  sort?: { key: string; direction: "asc" | "desc" };
  onSort?: (key: string, direction: "asc" | "desc") => void;
  onRowClick?: (row: T) => void;
  dense?: boolean;
  caption?: string;
  maxHeight?: string;
}

export function DataTable<T extends Row>({ columns, rows, rowKey, loading, empty, sort, onSort, onRowClick, dense, caption, maxHeight }: Props<T>) {
  const [localSort, setLocalSort] = useState<{ key: string; direction: "asc" | "desc" } | null>(null);
  const active = sort ?? localSort;

  const sorted = useMemo(() => {
    if (!rows) return [];
    if (sort || !localSort) return rows;
    const col = columns.find((c) => c.key === localSort.key);
    const val = (r: T) => (col?.sortValue ? col.sortValue(r) : r[localSort.key]);
    return [...rows].sort((a, b) => {
      const va = val(a);
      const vb = val(b);
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      const r = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb), "en-GB", { numeric: true });
      return localSort.direction === "asc" ? r : -r;
    });
  }, [rows, sort, localSort, columns]);

  const clickSort = (key: string) => {
    const direction = active?.key === key && active.direction === "asc" ? "desc" : "asc";
    if (onSort) onSort(key, direction);
    else setLocalSort({ key, direction });
  };

  return (
    <div className="overflow-auto rounded-md border border-rule" style={maxHeight ? { maxHeight } : undefined}>
      <table className="w-full border-collapse text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="sticky top-0 z-10 bg-table-100">
          <tr>
            {columns.map((c) => {
              const sortable = c.sortable !== false;
              const isActive = active?.key === c.key;
              return (
                <th
                  key={c.key}
                  scope="col"
                  aria-sort={isActive ? (active!.direction === "asc" ? "ascending" : "descending") : undefined}
                  className={cls(
                    "border-b border-rule px-2.5 py-2 text-left text-xs font-semibold whitespace-nowrap text-graphite-700",
                    c.align === "right" && "text-right",
                    c.align === "center" && "text-center",
                  )}
                >
                  {sortable ? (
                    <button type="button" onClick={() => clickSort(c.key)} className="inline-flex items-center gap-1 hover:text-graphite-900">
                      {c.header}
                      <span aria-hidden className={cls("text-[10px]", isActive ? "text-steel-700" : "text-graphite-300")}>
                        {isActive ? (active!.direction === "asc" ? "▲" : "▼") : "↕"}
                      </span>
                    </button>
                  ) : (
                    c.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {loading && !rows ? (
            <tr>
              <td colSpan={columns.length} className="px-3">
                <Loading />
              </td>
            </tr>
          ) : sorted.length === 0 ? (
            <tr>
              <td colSpan={columns.length}>
                <Empty>{empty}</Empty>
              </td>
            </tr>
          ) : (
            sorted.map((r, i) => (
              <tr
                key={rowKey(r, i)}
                onClick={onRowClick ? () => onRowClick(r) : undefined}
                className={cls("border-b border-table-100 odd:bg-white even:bg-table-50", onRowClick && "cursor-pointer hover:bg-steel-50", loading && "opacity-60")}
              >
                {columns.map((c) => (
                  <td
                    key={c.key}
                    className={cls(dense ? "px-2.5 py-1" : "px-2.5 py-1.5", "align-top", c.align === "right" && "num text-right", c.align === "center" && "text-center", c.className)}
                  >
                    {c.render ? c.render(r) : (r[c.key] ?? "—")}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="mt-2 flex items-center justify-between text-xs text-graphite-500">
      <span className="num">
        {from.toLocaleString("en-GB")}–{to.toLocaleString("en-GB")} of {total.toLocaleString("en-GB")}
      </span>
      <div className="flex items-center gap-1">
        <Button variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          ‹ Previous
        </Button>
        <span className="num px-2">
          Page {page} of {pages}
        </span>
        <Button variant="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          Next ›
        </Button>
      </div>
    </div>
  );
}
