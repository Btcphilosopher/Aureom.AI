"use client";

import { createContext, useContext, useEffect, useState } from "react";

import { nexusEvents } from "@/lib/events";
import type { NexusEvent } from "@/lib/types";

export type LinkState = "connecting" | "live" | "offline";

const RealtimeContext = createContext<{ state: LinkState; lastEventAt: number | null }>({ state: "connecting", lastEventAt: null });

export function useRealtime() {
  return useContext(RealtimeContext);
}

function wsUrl(): string {
  const configured = process.env.NEXT_PUBLIC_NEXUS_WS_URL;
  if (configured) return configured;
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.hostname}:8000/api/v1/ws`;
}

/** One WebSocket per tab. Events are re-emitted on ``nexusEvents``; reconnects with capped exponential backoff. */
export function RealtimeProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<LinkState>("connecting");
  const [lastEventAt, setLastEventAt] = useState<number | null>(null);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let stopped = false;

    const connect = () => {
      if (stopped) return;
      try {
        socket = new WebSocket(wsUrl());
      } catch {
        schedule();
        return;
      }
      socket.onopen = () => {
        attempt = 0;
        setState("live");
        ping = setInterval(() => socket?.readyState === WebSocket.OPEN && socket.send("ping"), 25_000);
      };
      socket.onmessage = (msg) => {
        try {
          const event = JSON.parse(String(msg.data)) as NexusEvent;
          setLastEventAt(Date.now());
          nexusEvents.emit(event);
        } catch {
          /* ignore malformed frames */
        }
      };
      socket.onclose = () => {
        clearInterval(ping);
        setState("offline");
        schedule();
      };
      socket.onerror = () => socket?.close();
    };

    const schedule = () => {
      if (stopped) return;
      const delay = Math.min(30_000, 1000 * 2 ** attempt) + Math.floor(Math.random() * 400);
      attempt += 1;
      timer = setTimeout(connect, delay);
    };

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearInterval(ping);
      socket?.close();
    };
  }, []);

  return <RealtimeContext.Provider value={{ state, lastEventAt }}>{children}</RealtimeContext.Provider>;
}
