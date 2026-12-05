import { useCallback, useRef, useState } from "react";

export interface Box {
  w: number;
  h: number;
}

/**
 * Live size of an element. Returns a callback ref (so it keeps working when
 * the element is unmounted and mounted again) and the latest content box.
 */
export function useElementSize<T extends HTMLElement>(initial: Box = { w: 1280, h: 800 }) {
  const [box, setBox] = useState<Box>(initial);
  const observer = useRef<ResizeObserver | null>(null);

  const ref = useCallback((el: T | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setBox({ w: width, h: height });
    });
    ro.observe(el);
    observer.current = ro;
  }, []);

  return [ref, box] as const;
}
