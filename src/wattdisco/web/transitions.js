// Changing screens: theme.css fades from one screen to the next (@view-transition). The browser skips the fade when
// it can't draw it (a hidden or minimised window, a quick second click) and reports that as an error; a skipped fade
// is fine. A plain script in each page's head, so it is listening before the new screen is first drawn.
for (const type of ["pageswap", "pagereveal"]) {
  addEventListener(type, (e) => {
    const vt = e.viewTransition;
    if (!vt) return;
    if (document.visibilityState === "hidden") vt.skipTransition();
    for (const p of [vt.ready, vt.finished, vt.updateCallbackDone]) if (p) p.catch(() => {});
  });
}

// A screen is asked for as the pointer rests on its link (the top bar's tabs, Back, a ride in History), so it is
// already here on the click. Only the page itself, once each: pages that start something (a ride, a scan) do that
// when opened, never when asked for ahead.
const fetched = new Set([location.pathname]);
addEventListener("pointerover", (e) => {
  const a = e.target.closest?.("a[href]");
  if (!a || a.target || a.origin !== location.origin || !a.pathname.endsWith(".html") || fetched.has(a.pathname)) return;
  fetched.add(a.pathname);
  const link = document.createElement("link");
  link.rel = "prefetch";
  link.href = a.pathname;
  document.head.append(link);
}, { passive: true });
