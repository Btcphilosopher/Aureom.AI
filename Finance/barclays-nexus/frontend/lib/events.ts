import type { NexusEvent } from "./types";

type Listener = (event: NexusEvent) => void;

const listeners = new Set<Listener>();

/** Process-wide event emitter fed by the WebSocket connection. */
export const nexusEvents = {
  emit(event: NexusEvent) {
    listeners.forEach((l) => {
      try {
        l(event);
      } catch (err) {
        console.error("Nexus event listener failed", err);
      }
    });
  },
  subscribe(listener: Listener): () => void {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
};

/** True when the event concerns business data (not connection housekeeping). */
export function isDomainEvent(e: NexusEvent): boolean {
  return !e.event_type.startsWith("system.");
}
