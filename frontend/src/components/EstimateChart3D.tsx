import { Canvas } from "@react-three/fiber";
import { Grid, Html, OrbitControls } from "@react-three/drei";

/** Read a "r g b" CSS variable triplet and return an rgb() colour. */
function cssColour(varName: string, fallback: string): [number, number, number] {
  try {
    const raw = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    const parts = raw.split(/\s+/).map(Number);
    if (parts.length === 3 && parts.every((n) => Number.isFinite(n))) return [parts[0], parts[1], parts[2]];
  } catch { /* fall through */ }
  const m = fallback.match(/\d+/g)!.map(Number);
  return [m[0], m[1], m[2]];
}

function lerp(a: [number, number, number], b: [number, number, number], t: number): string {
  const c = a.map((v, i) => Math.round(v + (b[i] - v) * t));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

/**
 * A rotatable 3D bar plot of the estimate's hours by role. Bar colours run
 * from the active theme's brand colour to its accent, so the plot re-skins
 * with the theme picker. Labels are DOM overlays (drei Html) — no webfonts,
 * so it works fully offline in the desktop app.
 */
export default function EstimateChart3D({ data }: { data: Record<string, number> }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = Math.max(...entries.map(([, v]) => v), 1);
  const brand = cssColour("--brand-600", "rgb(124, 58, 237)");
  const accent = cssColour("--accent", "rgb(217, 70, 239)");
  const barW = 0.9;
  const gap = 0.55;
  const totalW = entries.length * (barW + gap) - gap;
  const H = 3.2; // world units for the tallest bar

  return (
    <div className="h-72 w-full overflow-hidden rounded-xl border border-white/10 bg-slate-950/40" role="img"
      aria-label={`3D bar chart of hours by role: ${entries.map(([r, h]) => `${r} ${h} hours`).join(", ")}`}>
      <Canvas camera={{ position: [totalW / 2 + 2.5, 3.4, 6.5], fov: 45 }} dpr={[1, 2]}>
        <ambientLight intensity={0.75} />
        <directionalLight position={[5, 8, 4]} intensity={1.4} />
        <directionalLight position={[-4, 3, -3]} intensity={0.4} />
        {entries.map(([role, hours], i) => {
          const h = Math.max((hours / max) * H, 0.06);
          const x = -totalW / 2 + barW / 2 + i * (barW + gap);
          const colour = lerp(brand, accent, entries.length > 1 ? i / (entries.length - 1) : 0);
          return (
            <group key={role} position={[x, 0, 0]}>
              <mesh position={[0, h / 2, 0]}>
                <boxGeometry args={[barW, h, barW]} />
                <meshStandardMaterial color={colour} roughness={0.32} metalness={0.15} />
              </mesh>
              <Html position={[0, h + 0.35, 0]} center distanceFactor={9} occlude={false}>
                <div style={{ textAlign: "center", pointerEvents: "none", whiteSpace: "nowrap" }}>
                  <div style={{ fontSize: 13, fontWeight: 700, color: "#fff", textShadow: "0 1px 6px rgba(0,0,0,.8)" }}>{hours}h</div>
                  <div style={{ fontSize: 11, color: "#e2e8f0", textTransform: "capitalize", textShadow: "0 1px 6px rgba(0,0,0,.8)" }}>{role}</div>
                </div>
              </Html>
            </group>
          );
        })}
        <Grid position={[0, -0.01, 0]} args={[30, 30]} cellSize={0.75} cellColor="#334155"
          sectionSize={3} sectionColor="#64748b" fadeDistance={16} infiniteGrid />
        <OrbitControls enablePan={false} minDistance={3.5} maxDistance={14} maxPolarAngle={Math.PI / 2.1}
          target={[0, 1.1, 0]} autoRotate autoRotateSpeed={0.7} />
      </Canvas>
    </div>
  );
}
