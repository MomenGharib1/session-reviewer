"use client";

import { useEffect, useState } from "react";

/**
 * The overall score as a radial meter: a fill against a 0–100 track.
 *
 * Deliberately a meter, not a pie. A pie of "65 scored / 35 missing" invents a
 * second category that doesn't exist in the data — the score is one magnitude
 * against a limit, and a two-slice pie is the canonical way to get that wrong.
 * Same ring, same read, one honest encoding.
 *
 * Per the meter spec: the fill carries severity, and the unfilled track is a
 * lighter step of the SAME ramp (signal→signal-soft, warn→warn-soft,
 * alert→alert-soft) so the state reads across the whole ring, not just the
 * filled arc.
 */

const TIERS = [
  { min: 80, stroke: "#2F6F5E", track: "#DCEAE6", label: "Strong session", text: "text-signal" },
  { min: 60, stroke: "#C97A2B", track: "#F3E3CE", label: "Solid, with room to grow", text: "text-warn" },
  { min: 0, stroke: "#B44B3F", track: "#F1DAD6", label: "Needs attention", text: "text-alert" },
];

export function tierFor(score: number) {
  return TIERS.find((t) => score >= t.min) ?? TIERS[TIERS.length - 1];
}

export function ScoreRing({
  score,
  size = 180,
}: {
  score: number; // 0-100
  size?: number;
}) {
  const tier = tierFor(score);

  const stroke = 12;
  const r = (size - stroke) / 2;
  const circumference = 2 * Math.PI * r;
  const pct = Math.max(0, Math.min(100, score)) / 100;

  // Animate the arc drawing in: start empty, then transition to the real
  // value once mounted. Rendering the final value on the server and
  // transitioning from it would produce no motion at all.
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    const id = requestAnimationFrame(() => setDrawn(true));
    return () => cancelAnimationFrame(id);
  }, []);

  const offset = drawn ? circumference * (1 - pct) : circumference;

  return (
    <div
      className="relative shrink-0"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`Overall score ${score} out of 100. ${tier.label}.`}
    >
      <svg width={size} height={size} className="-rotate-90">
        {/* Track — a lighter step of the fill's own ramp, so the tier reads
            around the whole ring rather than only where it's filled. */}
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={tier.track}
          strokeWidth={stroke}
        />
        {/* Fill — rounded data-end, square start at the baseline (12 o'clock). */}
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={tier.stroke}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          style={{ transition: "stroke-dashoffset 900ms cubic-bezier(0.22, 1, 0.36, 1)" }}
        />
      </svg>

      {/* Hero figure: same sans as body text (a display face here reads as
          off-brand decoration), and proportional figures — tabular-nums gives
          every digit a zero's width, which makes a big number look loose. */}
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-body text-5xl font-semibold leading-none">{score}</span>
        <span className="font-mono text-xs text-ink/40 mt-1.5">/ 100</span>
      </div>
    </div>
  );
}
