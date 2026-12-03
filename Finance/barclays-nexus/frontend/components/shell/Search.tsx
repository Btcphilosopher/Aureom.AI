"use client";

import clsx from "clsx";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { api, qs } from "@/lib/api";
import type { SearchHit, SearchResults } from "@/lib/types";

const KIND_LABEL: Record<SearchHit["kind"], string> = {
  client: "Clients",
  transaction: "Transactions",
  approval: "Approvals",
  user: "Users",
};
const KIND_ORDER: SearchHit["kind"][] = ["transaction", "client", "approval", "user"];

export function GlobalSearch() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState("");
  const [results, setResults] = useState<SearchResults>({});
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(0);
  const [searching, setSearching] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const term = q.trim();
    if (term.length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setSearching(true);
      api<SearchResults>(`/api/v1/search${qs({ q: term })}`, { signal: controller.signal })
        .then((r) => {
          setResults(r);
          setCursor(0);
        })
        .catch(() => undefined)
        .finally(() => setSearching(false));
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q]);

  const flat = useMemo(() => (q.trim().length < 2 ? [] : KIND_ORDER.flatMap((k) => results[k] ?? [])), [results, q]);

  const go = (hit: SearchHit | undefined) => {
    if (!hit) return;
    setOpen(false);
    setQ("");
    router.push(hit.link);
  };

  return (
    <div className="relative w-[420px]">
      <div className="flex h-8 items-center rounded border border-line-2 bg-ink-950/60 px-2.5 focus-within:border-brand">
        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 text-steel" fill="none" stroke="currentColor" strokeWidth="1.6">
          <circle cx="7" cy="7" r="4.5" />
          <path d="m10.5 10.5 3 3" />
        </svg>
        <input
          ref={inputRef}
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 150)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setCursor((c) => Math.min(flat.length - 1, c + 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setCursor((c) => Math.max(0, c - 1));
            } else if (e.key === "Enter") {
              go(flat[cursor]);
            } else if (e.key === "Escape") {
              setOpen(false);
              inputRef.current?.blur();
            }
          }}
          placeholder="Search clients, transactions, approvals…"
          aria-label="Global search"
          className="h-full min-w-0 flex-1 bg-transparent px-2 text-[12.5px] text-white outline-none placeholder:text-steel-2 focus-visible:outline-none"
        />
        <kbd className="rounded border border-line-2 px-1 text-[10px] text-steel-2">Ctrl K</kbd>
      </div>
      {open && q.trim().length >= 2 && (
        <div className="absolute left-0 right-0 top-9 z-40 max-h-[60vh] overflow-y-auto rounded-md border border-line-2 bg-panel/95 py-1 shadow-2xl shadow-black/50 backdrop-blur">
          {flat.length === 0 && <div className="px-3 py-3 text-steel-2">{searching ? "Searching…" : "No matches you are entitled to see."}</div>}
          {KIND_ORDER.filter((k) => results[k]?.length).map((kind) => (
            <div key={kind} className="py-1">
              <div className="nx-label px-3 py-1 text-[9.5px]">{KIND_LABEL[kind]}</div>
              {results[kind]!.map((hit) => {
                const idx = flat.indexOf(hit);
                return (
                  <button
                    key={`${hit.kind}-${hit.id}`}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => go(hit)}
                    onMouseEnter={() => setCursor(idx)}
                    className={clsx("flex w-full items-baseline gap-3 px-3 py-1.5 text-left", idx === cursor ? "bg-brand/15" : "hover:bg-panel-2")}
                  >
                    <span className="nx-num w-[118px] shrink-0 text-[11.5px] text-brand">{hit.reference}</span>
                    <span className="min-w-0">
                      <span className="block truncate text-[12.5px] text-white">{hit.title}</span>
                      <span className="block truncate text-[11px] text-steel">{hit.subtitle}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
