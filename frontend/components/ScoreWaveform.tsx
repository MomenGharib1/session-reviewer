"use client";

/**
 * The signature visual element: scores rendered as an audio waveform —
 * the product's whole premise is turning speech into structured signal,
 * so the scoring UI borrows the shape of the thing it's measuring rather
 * than a generic progress bar or star rating.
 *
 * `value` is 0-10. Bar heights are seeded from the category label so the
 * same score always renders the same waveform shape (deterministic, not
 * random-on-every-render).
 */
function seededHeights(seed: string, count: number): number[] {
  let h = 0;
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  const heights: number[] = [];
  for (let i = 0; i < count; i++) {
    h = (h * 1103515245 + 12345) >>> 0;
    heights.push(0.3 + (h % 100) / 100 * 0.7); // 0.3–1.0
  }
  return heights;
}

function tierColor(value: number): string {
  if (value >= 8) return "bg-signal";
  if (value >= 5) return "bg-warn";
  return "bg-alert";
}

export function ScoreWaveform({
  value,
  seed,
  bars = 10,
  size = "md",
}: {
  value: number; // 0-10
  seed: string;
  bars?: number;
  size?: "sm" | "md" | "lg";
}) {
  const heights = seededHeights(seed, bars);
  const filledCount = Math.round((value / 10) * bars);
  const barHeight = size === "lg" ? "h-10" : size === "sm" ? "h-4" : "h-6";
  const barWidth = size === "lg" ? "w-1.5" : "w-1";
  const color = tierColor(value);

  return (
    <div className={`flex items-end gap-[3px] ${barHeight}`} role="img" aria-label={`Score ${value} out of 10`}>
      {heights.map((h, i) => (
        <span
          key={i}
          className={`${barWidth} rounded-sm origin-bottom animate-rise ${i < filledCount ? color : "bg-line"}`}
          style={{ height: `${h * 100}%`, animationDelay: `${i * 25}ms` }}
        />
      ))}
    </div>
  );
}

export function ScoreWaveformDecorative() {
  // Ambient, muted version used on the homepage hero — not tied to real data.
  const heights = seededHeights("ai-session-reviewer", 48);
  return (
    <div className="flex items-end gap-[2px] h-16 opacity-40" aria-hidden="true">
      {heights.map((h, i) => (
        <span
          key={i}
          className="w-[3px] rounded-sm bg-ink/40 origin-bottom animate-rise"
          style={{ height: `${h * 100}%`, animationDelay: `${i * 15}ms` }}
        />
      ))}
    </div>
  );
}
