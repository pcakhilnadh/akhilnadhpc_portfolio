/**
 * Where (and how big) the avatar sits for each layout.
 *
 * Coordinates are relative to the avatar stage (the canvas box):
 *  - "wide"    stage = the whole page area; avatar on the left, info on the right.
 *              Used on desktop, landscape tablets and landscape phones.
 *  - "tablet"  stage = top block of the page; the info flows below it.
 *  - "mobile"  same stacked layout, tuned for narrow portrait screens.
 *
 * `variant` picks the model. Today every layout uses "head" (head GLB +
 * roll-neck). A modelled bust / full-body GLB can add "bust" / "full" later,
 * e.g. full body on wide screens and head-only on phones.
 *
 * Keep the wide media query in pages/home.css (and personal-info.css) in sync with `layoutFor`.
 */
export type Layout = "mobile" | "tablet" | "wide";
export type AvatarVariant = "head" | "bust" | "full";

export interface Framing {
  variant: AvatarVariant;
  /** Head centre in stage NDC (-1..1, y up). */
  x: number;
  y: number;
  /** Head width (hat brim) as a fraction of the stage's smaller side. */
  size: number;
  /** Floating paper count. */
  papers: number;
}

export const FRAMING: Record<Layout, Framing> = {
  mobile: { variant: "head", x: 0, y: 0.06, size: 0.72, papers: 5 },
  tablet: { variant: "head", x: 0, y: 0.06, size: 0.6, papers: 6 },
  wide: { variant: "head", x: -0.42, y: 0.04, size: 0.52, papers: 8 },
};

/** Mirrors `@media (min-width: 1024px), (min-width: 640px) and (min-aspect-ratio: 6/5)`. */
export function layoutFor(width: number, height: number): Layout {
  if (width >= 1024 || (width >= 640 && width / height >= 1.2)) return "wide";
  if (width >= 640) return "tablet";
  return "mobile";
}

/**
 * Framing inside the chat view (features/chat). The stage there is its own box:
 *  - "wide"            the left column beside the chat panel.
 *  - "tablet"/"mobile" a small round medallion in the panel's top-left corner,
 *                      so the head fills it and no papers float around.
 */
export const CHAT_FRAMING: Record<Layout, Framing> = {
  mobile: { variant: "head", x: 0, y: -0.04, size: 0.95, papers: 0 },
  tablet: { variant: "head", x: 0, y: -0.04, size: 0.95, papers: 0 },
  wide: { variant: "head", x: 0, y: 0.04, size: 0.58, papers: 6 },
};

/**
 * Where the head sits in a stage box of `w` x `h` px, as CSS variables
 * (--hx / --hy head centre from the box's top-left, --hr head radius).
 * Avatar2D reads them so the portrait lines up exactly with the 3D head.
 */
export function headVars(framing: Framing, box: { w: number; h: number }): Record<string, string> {
  return {
    "--hx": `${((framing.x + 1) / 2) * box.w}px`,
    "--hy": `${((1 - framing.y) / 2) * box.h}px`,
    "--hr": `${(framing.size * Math.min(box.w, box.h)) / 2}px`,
  };
}
