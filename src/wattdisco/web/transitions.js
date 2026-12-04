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
