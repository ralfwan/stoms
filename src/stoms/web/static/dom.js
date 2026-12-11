"use strict";

// Helpers shared by the ledger pages (app.js), the structure viewer
// (viewer.js) and the embedded viewer (embed.js). Loaded first.

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return String(value);
  if (value === 0) return "0";
  const magnitude = Math.abs(value);
  if (magnitude >= 1e5 || magnitude < 1e-3) return value.toExponential(2);
  return String(Number(value.toPrecision(4)));
}

// Light or dark colours: the browser's choice by default; the sun/moon
// button sets the page's own (data-theme on <html>, kept in this browser as
// "stoms.theme"). Choosing the browser's own mode again follows it again.
const THEME_KEY = "stoms.theme";
const browserDark = () => typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;
function storedTheme() {
  try { const value = localStorage.getItem(THEME_KEY); return value === "light" || value === "dark" ? value : null; } catch { return null; }
}
const currentTheme = () => document.documentElement.dataset.theme || storedTheme() || (browserDark() ? "dark" : "light");
function applyTheme() {
  const chosen = storedTheme();
  if (chosen) document.documentElement.dataset.theme = chosen; else delete document.documentElement.dataset.theme;
}
function setTheme(theme) {
  const follows = theme === (browserDark() ? "dark" : "light");
  try { if (follows) localStorage.removeItem(THEME_KEY); else localStorage.setItem(THEME_KEY, theme); } catch { /* this page only */ }
  if (follows) delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = theme;
  // Drawings read the colours when they draw: redraw them.
  window.dispatchEvent(new Event("stoms-theme"));
}
// The button: a moon in light mode (to go dark), a sun in dark mode.
function createThemeToggle(floating = false) {
  const NS = "http://www.w3.org/2000/svg";
  const button = el("button", { type: "button", class: `theme-toggle${floating ? " floating" : ""}` });
  const icon = (dark) => {
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = dark
      ? '<circle cx="12" cy="12" r="4.5" fill="currentColor"/><g stroke="currentColor" stroke-width="2" stroke-linecap="round">'
        + '<path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8"/></g>'
      : '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z" fill="currentColor"/>';
    return svg;
  };
  const sync = () => {
    const dark = currentTheme() === "dark";
    button.replaceChildren(icon(dark));
    const label = dark ? "Switch to light mode" : "Switch to dark mode";
    button.title = `${label} (default: as the browser is set)`;
    button.setAttribute("aria-label", label);
  };
  button.addEventListener("click", () => setTheme(currentTheme() === "dark" ? "light" : "dark"));
  window.addEventListener("stoms-theme", sync);
  window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener?.("change", () => { applyTheme(); sync(); window.dispatchEvent(new Event("stoms-theme")); });
  sync();
  return button;
}
if (typeof document === "object") applyTheme();
