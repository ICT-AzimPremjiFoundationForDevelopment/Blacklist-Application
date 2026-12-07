/**
 * Light or dark: each person's choice, kept in this browser.
 *
 * The top bar toggle saves "light" or "dark". Until it is used, nothing is
 * saved ("system") and the page follows the computer's own setting, live. The choice is
 * applied by setting data-theme="light" | "dark" on <html>, which styles.css
 * keys the colours on. index.html runs the same steps inline before the page
 * paints, so a dark page never flashes white while the app loads -- keep the
 * two in step (storage key and values).
 */

export type ThemePreference = "system" | "light" | "dark";

export const THEME_KEY = "theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

export function getThemePreference(): ThemePreference {
  try {
    const raw = localStorage.getItem(THEME_KEY);
    if (raw === "light" || raw === "dark") return raw;
  } catch {
    // Storage blocked (private window, policy): fall back to System.
  }
  return "system";
}

function systemIsDark(): boolean {
  return typeof matchMedia === "function" && matchMedia(DARK_QUERY).matches;
}

function apply(preference: ThemePreference) {
  const dark = preference === "dark" || (preference === "system" && systemIsDark());
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export function setThemePreference(preference: ThemePreference) {
  try {
    if (preference === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, preference);
  } catch {
    // Not remembered, but still applied for this page.
  }
  apply(preference);
}

/** Apply the saved choice and keep "system" in step with the computer. */
export function initTheme() {
  apply(getThemePreference());
  if (typeof matchMedia === "function") {
    matchMedia(DARK_QUERY).addEventListener("change", () => {
      if (getThemePreference() === "system") apply("system");
    });
  }
  // A choice made in another tab of the app applies here too.
  window.addEventListener("storage", (event) => {
    if (event.key === THEME_KEY || event.key === null) apply(getThemePreference());
  });
}
