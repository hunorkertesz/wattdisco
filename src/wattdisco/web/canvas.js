// What every canvas chart starts from: a canvas that fits its place on the page and the screen's pixels, the app's
// chart font, and the neon palette (theme.css has the same colours as variables).

export const COLORS = {
  cyan: "#3DD9FF", pink: "#FF3D81", yellow: "#FFC93C", teal: "#36E3C4", white: "#FFF6E5", hr: "#FF6B7A",
  muted: "#B6A9D4", line: "#2A1A44", lineStrong: "#3A2660",
};

/**
 * An empty canvas, ready to draw on in CSS pixels: { ctx, w, h }. w and h are 0 while it is not on screen. A canvas
 * that is not on the page at all (a picture being made) keeps its own width and height.
 * Every drawing starts from the same settings, whatever the last one left behind.
 */
export function fit(canvas) {
  const onPage = canvas.isConnected;
  const dpr = onPage ? window.devicePixelRatio || 1 : 1;
  const w = onPage ? canvas.clientWidth : canvas.width, h = onPage ? canvas.clientHeight : canvas.height;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { // setting a size is slow
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.globalAlpha = 1;
  ctx.lineWidth = 1;
  ctx.setLineDash([]);
  ctx.shadowBlur = 0;
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  font(ctx);
  return { ctx, w, h };
}

/** The chart font, never under 11 px, as the page text. */
export function font(ctx, size = 11, spacing = 0) {
  ctx.font = `${Math.max(11, size)}px "Martian Mono", ui-monospace, monospace`;
  if ("letterSpacing" in ctx) ctx.letterSpacing = `${spacing}px`;
}

/** Whether a canvas is on screen (a hidden view has no size): nothing to draw otherwise. */
export const onScreen = (canvas) => canvas.clientWidth > 0 && canvas.clientHeight > 0;
