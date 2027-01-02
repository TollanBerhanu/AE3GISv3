const TRY_MS = 50;
const GIVE_UP_MS = 3000;

/** Put the keyboard in a part of the page that is just being opened. It may still be
 *  loading, and the menu or dialog it was opened from first hands the keyboard back to
 *  its own button as it closes. */
export function focusWhenShown(find: () => HTMLElement | null | undefined): void {
  const until = Date.now() + GIVE_UP_MS;
  const look = () => {
    const el = find();
    if (!el) {
      if (Date.now() < until) setTimeout(look, TRY_MS);
      return;
    }
    if (el.tabIndex < 0) el.tabIndex = -1; // a whole section: Tab goes on inside it
    el.focus({ preventScroll: true });
  };
  setTimeout(look, TRY_MS);
}
