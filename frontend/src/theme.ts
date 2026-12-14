export interface ThemeDef {
  id: string;
  name: string;
  /** Gradient used for the picker swatch. Mirrors the CSS variables in index.css. */
  swatch: string;
}

export const THEMES: ThemeDef[] = [
  { id: "violet", name: "Violet", swatch: "linear-gradient(135deg,#8b5cf6,#d946ef)" },
  { id: "aurora", name: "Aurora", swatch: "linear-gradient(135deg,#ec4899,#2dd4bf)" },
  { id: "ocean", name: "Ocean", swatch: "linear-gradient(135deg,#0ea5e9,#22d3ee)" },
  { id: "sunset", name: "Sunset", swatch: "linear-gradient(135deg,#f97316,#f43f5e)" },
  { id: "emerald", name: "Emerald", swatch: "linear-gradient(135deg,#10b981,#a3e635)" },
  { id: "royal", name: "Royal", swatch: "linear-gradient(135deg,#6366f1,#facc15)" },
];

export const THEME_KEY = "cip-theme";
export const DEFAULT_THEME = "violet";

export function currentTheme(): string {
  try {
    return localStorage.getItem(THEME_KEY) || DEFAULT_THEME;
  } catch {
    return DEFAULT_THEME;
  }
}

export function applyTheme(id: string): void {
  document.documentElement.dataset.theme = id;
  try {
    localStorage.setItem(THEME_KEY, id);
  } catch {
    /* storage unavailable; theme still applies for this session */
  }
  window.dispatchEvent(new CustomEvent<string>("cip-theme", { detail: id }));
}

/** Page background modes, independent of the colour theme. */
export interface BgDef {
  id: string;
  name: string;
}

export const BG_MODES: BgDef[] = [
  { id: "dark", name: "Dark" },
  { id: "light", name: "Light" },
  { id: "offwhite", name: "Off-white" },
  { id: "white", name: "White" },
];

export const BG_KEY = "cip-bg";
export const DEFAULT_BG = "dark";

export function currentBg(): string {
  try {
    return localStorage.getItem(BG_KEY) || DEFAULT_BG;
  } catch {
    return DEFAULT_BG;
  }
}

export function applyBg(id: string): void {
  document.documentElement.dataset.bg = id;
  try {
    localStorage.setItem(BG_KEY, id);
  } catch {
    /* storage unavailable; background still applies for this session */
  }
  window.dispatchEvent(new CustomEvent<string>("cip-bg", { detail: id }));
}
