"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/** Re-render on an interval so relative times ("found 3 min ago") stay fresh. One timer per list, not per card. */
export function useTick(ms = 30000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}

/**
 * When the person last looked at this list, so anything found after that can be marked "New".
 * Stored per browser (no account needed). Returns null on the very first visit (nothing to compare with).
 */
export function useLastVisit(scope: string): [number | null, () => void] {
  const key = `jh:lastVisit:${scope}`;
  const [since, setSince] = useState<number | null>(null);
  const mountedAt = useRef(0);

  const stamp = useCallback(() => {
    try { window.localStorage.setItem(key, String(Date.now())); } catch { /* storage unavailable: markers just reset */ }
  }, [key]);

  useEffect(() => {
    mountedAt.current = Date.now();
    try {
      const v = window.localStorage.getItem(key);
      setSince(v ? Number(v) : null);
    } catch { setSince(null); }
    const onHide = () => stamp();
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      // Ignore the instant mount/unmount pair React strict mode does in development.
      if (Date.now() - mountedAt.current > 2000) stamp();
    };
  }, [key, stamp]);

  const markSeen = useCallback(() => { stamp(); setSince(Date.now()); }, [stamp]);
  return [since, markSeen];
}
