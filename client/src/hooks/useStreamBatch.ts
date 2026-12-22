import { useCallback, useEffect, useRef } from "react";
import type { StreamEvent } from "../types";

/**
 * Coalesce high-frequency SSE events (one render per ~33ms instead of one per
 * token/event) while preserving arrival order. Flush on demand for terminal
 * events and abort paths.
 */
export function useStreamBatch(handleStreamEvent: (evt: StreamEvent) => void) {
  const queueRef = useRef<StreamEvent[]>([]);
  const flushRef = useRef<number | null>(null);

  const flushStreamEvents = useCallback(() => {
    if (flushRef.current !== null) {
      window.clearTimeout(flushRef.current);
      flushRef.current = null;
    }
    const batch = queueRef.current;
    queueRef.current = [];
    for (const evt of batch) handleStreamEvent(evt);
  }, [handleStreamEvent]);

  const enqueueStreamEvent = useCallback(
    (evt: StreamEvent) => {
      queueRef.current.push(evt);
      if (flushRef.current !== null) return;
      flushRef.current = window.setTimeout(() => {
        flushRef.current = null;
        const batch = queueRef.current;
        queueRef.current = [];
        for (const item of batch) handleStreamEvent(item);
      }, 33);
    },
    [handleStreamEvent]
  );

  useEffect(
    () => () => {
      if (flushRef.current !== null) window.clearTimeout(flushRef.current);
      queueRef.current = [];
    },
    []
  );

  return { enqueueStreamEvent, flushStreamEvents };
}
