import { useEffect, useState } from "react";

import { setThemePreference } from "../theme";

function currentTheme(): "light" | "dark" {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function Sun() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
      <circle cx="12" cy="12" r="5" fill="currentColor" />
      <g stroke="currentColor" strokeWidth="2" strokeLinecap="round">
        <line x1="12" y1="1.5" x2="12" y2="4" />
        <line x1="12" y1="20" x2="12" y2="22.5" />
        <line x1="1.5" y1="12" x2="4" y2="12" />
        <line x1="20" y1="12" x2="22.5" y2="12" />
        <line x1="4.6" y1="4.6" x2="6.3" y2="6.3" />
        <line x1="17.7" y1="17.7" x2="19.4" y2="19.4" />
        <line x1="4.6" y1="19.4" x2="6.3" y2="17.7" />
        <line x1="17.7" y1="6.3" x2="19.4" y2="4.6" />
      </g>
    </svg>
  );
}

function Moon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
      <path fill="currentColor" d="M20.5 14.6A8.5 8.5 0 0 1 9.4 3.5a8.5 8.5 0 1 0 11.1 11.1Z" />
    </svg>
  );
}

/**
 * Light / dark toggle in the top bar: a day sky with a sun, or a night sky
 * with a moon. Until someone uses it, the page follows the computer's own
 * setting; once used, the choice is remembered in this browser.
 */
export default function ThemeSwitch() {
  const [theme, setTheme] = useState(currentTheme);

  // Follow every way the theme can change: this toggle, another tab, or the
  // computer switching while no choice has been made.
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(currentTheme()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  const dark = theme === "dark";
  return (
    <button
      type="button"
      role="switch"
      aria-checked={dark}
      aria-label="Dark mode"
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
      className={`theme-toggle${dark ? " is-dark" : ""}`}
      onClick={() => setThemePreference(dark ? "light" : "dark")}
    >
      <span className="theme-toggle-stars" aria-hidden="true" />
      <span className="theme-toggle-knob">{dark ? <Moon /> : <Sun />}</span>
    </button>
  );
}
