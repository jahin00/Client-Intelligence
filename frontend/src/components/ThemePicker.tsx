import { useEffect, useState } from "react";
import { BG_MODES, THEMES, applyBg, applyTheme, currentBg, currentTheme } from "../theme";

export function BackgroundPicker() {
  const [bg, setBg] = useState(currentBg());
  useEffect(() => {
    const onChange = (e: Event) => setBg((e as CustomEvent<string>).detail);
    window.addEventListener("cip-bg", onChange);
    return () => window.removeEventListener("cip-bg", onChange);
  }, []);
  const swatch: Record<string, string> = {
    dark: "#0b1120", light: "#dbe3f0", offwhite: "#f3eee3", white: "#ffffff",
  };
  return (
    <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Background">
      {BG_MODES.map((m) => (
        <button
          key={m.id}
          type="button"
          role="radio"
          aria-checked={bg === m.id}
          onClick={() => { applyBg(m.id); setBg(m.id); }}
          className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition ${
            bg === m.id ? "border-white/60 bg-white/10 font-medium" : "border-white/15 opacity-75 hover:opacity-100"
          }`}
        >
          <span aria-hidden className="h-3 w-3 rounded-full border border-black/20" style={{ background: swatch[m.id] }} />
          {m.name}
        </button>
      ))}
    </div>
  );
}

export default function ThemePicker({ compact = false }: { compact?: boolean }) {
  const [theme, setTheme] = useState(currentTheme());
  useEffect(() => {
    const onChange = (e: Event) => setTheme((e as CustomEvent<string>).detail);
    window.addEventListener("cip-theme", onChange);
    return () => window.removeEventListener("cip-theme", onChange);
  }, []);
  return (
    <div className="flex items-center gap-2" role="radiogroup" aria-label="Colour theme">
      {THEMES.map((t) => (
        <button
          key={t.id}
          type="button"
          role="radio"
          aria-checked={theme === t.id}
          title={t.name}
          aria-label={`${t.name} theme`}
          onClick={() => { applyTheme(t.id); setTheme(t.id); }}
          className={`rounded-full shadow-inner transition ${compact ? "h-5 w-5" : "h-6 w-6"} ${
            theme === t.id ? "ring-2 ring-white ring-offset-2 ring-offset-slate-950" : "opacity-70 hover:opacity-100"
          }`}
          style={{ background: t.swatch }}
        />
      ))}
    </div>
  );
}
