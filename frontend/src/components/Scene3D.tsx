import { Canvas } from "@react-three/fiber";
import { Html, OrbitControls } from "@react-three/drei";
import { useMemo } from "react";
import type { SceneData } from "../api";

const SEVERITY_COLOR: Record<number, string> = { 3: "#ef4444", 2: "#f59e0b", 1: "#22c55e" };
const PRIORITY_COLOR: Record<string, string> = { must: "#3b82f6", should: "#a855f7", could: "#64748b" };

function place(angle: number, radius: number, height: number): [number, number, number] {
  const rad = (angle * Math.PI) / 180;
  return [Math.cos(rad) * radius, height, Math.sin(rad) * radius];
}

/** 3D view of problems and features. The same data is shown in the accessible list below it. */
export default function Scene3D({ data }: { data: SceneData }) {
  const reduceMotion = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const nodes = useMemo(() => data.nodes, [data]);

  return (
    <div className="h-80 w-full overflow-hidden rounded-2xl border border-white/10 bg-gradient-to-b from-slate-900 to-slate-950">
      <Canvas camera={{ position: [0, 4, 9], fov: 50 }} dpr={[1, 1.5]} role="img"
        aria-label="3D overview of detected problems and proposed features">
        <ambientLight intensity={0.6} />
        <directionalLight position={[4, 6, 4]} intensity={1} />
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -1, 0]}>
          <ringGeometry args={[2.4, 2.5, 64]} />
          <meshBasicMaterial color="#334155" />
        </mesh>
        {nodes.map((n) => {
          const isProblem = n.type === "problem";
          const radius = isProblem ? 2.5 : 4.5;
          const height = isProblem ? (n.severity ?? 1) * 0.5 : 0;
          const color = isProblem
            ? SEVERITY_COLOR[n.severity ?? 1]
            : PRIORITY_COLOR[n.priority ?? "could"];
          return (
            <group key={n.id} position={place(n.angle, radius, height)}>
              {isProblem ? (
                <mesh>
                  <sphereGeometry args={[0.28 + (n.severity ?? 1) * 0.05, 24, 24]} />
                  <meshStandardMaterial color={color} emissive={color} emissiveIntensity={0.2} />
                </mesh>
              ) : (
                <mesh>
                  <boxGeometry args={[0.45, 0.45, 0.45]} />
                  <meshStandardMaterial color={color} />
                </mesh>
              )}
              <Html distanceFactor={12} center style={{ pointerEvents: "none" }}>
                <span className="whitespace-nowrap rounded bg-slate-900/80 px-2 py-0.5 text-xs text-slate-100">
                  {n.label.length > 36 ? `${n.label.slice(0, 35)}…` : n.label}
                </span>
              </Html>
            </group>
          );
        })}
        <OrbitControls enablePan={false} autoRotate={!reduceMotion} autoRotateSpeed={0.6} />
      </Canvas>
    </div>
  );
}
