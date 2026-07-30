"use client";

import { CATEGORY_LABELS, CATEGORY_ORDER, CategoryScore, Report } from "@/lib/api";
import { ScoreRing, tierFor } from "./ScoreRing";
import { ScoreWaveform } from "./ScoreWaveform";

/** Tier styling for a 0–10 category score — mirrors the ring's 80/60 cutoffs. */
function catTier(score: number): { bar: string; text: string; dot: string } {
  if (score >= 8) return { bar: "bg-signal", text: "text-signal", dot: "bg-signal" };
  if (score >= 5) return { bar: "bg-warn", text: "text-warn", dot: "bg-warn" };
  return { bar: "bg-alert", text: "text-alert", dot: "bg-alert" };
}

/**
 * Evidence quotes arrive as "INSTRUCTOR: [14:48] the words…". Pull the speaker
 * and timestamp out so they can be shown once as chips and the quote reads
 * clean — for both the English and the original-language version.
 */
function parseQuote(raw: string): { speaker: string | null; time: string | null; text: string } {
  let text = raw.trim();
  let speaker: string | null = null;
  let time: string | null = null;

  const spk = text.match(/\b(INSTRUCTOR|STUDENT)\b/i);
  if (spk) {
    speaker = spk[1].toUpperCase();
    text = text.replace(spk[0], "");
  }
  const ts = text.match(/\[?\b(\d{1,2}:\d{2}(?::\d{2})?)\b\]?/);
  if (ts) {
    time = ts[1];
    text = text.replace(ts[0], "");
  }
  text = text.replace(/^[\s:：""«»–—-]+/, "").replace(/[\s]+$/, "").trim();
  return { speaker, time, text };
}

function EvidenceCard({
  category,
  english,
  original,
  index,
}: {
  category: string;
  english: string;
  original?: string;
  index: number;
}) {
  const en = parseQuote(english);
  const ar = original ? parseQuote(original) : null;
  const speaker = ar?.speaker ?? en.speaker;
  const time = ar?.time ?? en.time;

  return (
    <div
      className="hairline rounded-xl bg-white p-4 animate-fadeUp"
      style={{ animationDelay: `${Math.min(index * 40, 320)}ms` }}
    >
      <div className="flex items-center gap-2 mb-2.5">
        {speaker && (
          <span
            className={`text-[11px] font-mono font-medium uppercase tracking-wide px-1.5 py-0.5 rounded ${
              speaker === "INSTRUCTOR" ? "bg-signal-soft text-signal-dim" : "bg-warn-soft text-warn"
            }`}
          >
            {speaker === "INSTRUCTOR" ? "Instructor" : "Student"}
          </span>
        )}
        {time && <span className="text-[11px] font-mono text-ink/40 tabular-nums">{time}</span>}
        <span className="text-[11px] font-mono uppercase tracking-wide text-ink/30 ml-auto">
          {CATEGORY_LABELS[category]}
        </span>
      </div>

      {ar && ar.text ? (
        <>
          <p dir="rtl" lang="ar" className="text-[17px] leading-loose text-ink mb-1.5">
            {ar.text}
          </p>
          <p className="text-sm leading-relaxed text-ink/55 pl-3 border-l-2 border-line">
            {en.text}
          </p>
        </>
      ) : (
        <p className="text-[15px] leading-relaxed text-ink/85">{en.text}</p>
      )}
    </div>
  );
}

export function ReportView({ report }: { report: Report }) {
  const tier = tierFor(report.overall_score);
  const cats = CATEGORY_ORDER.map((key) => ({ key, cat: report.categories[key] }))
    .filter((c): c is { key: string; cat: CategoryScore } => Boolean(c.cat));

  const hasEvidence = cats.some((c) => c.cat.evidence?.length);

  return (
    <div className="space-y-8">
      {/* Hero: the ring carries the number; verdict + summary sit beside it. */}
      <section className="hairline rounded-2xl bg-white p-6 sm:p-8 flex items-center gap-8 flex-wrap sm:flex-nowrap animate-fadeUp">
        <ScoreRing score={report.overall_score} />
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-widest text-ink/40 font-mono mb-2">Overall score</p>
          <p className={`font-display text-xl font-semibold ${tier.text}`}>{tier.label}</p>
          <p className="mt-3 text-ink/70 leading-relaxed">{report.summary}</p>
        </div>
      </section>

      {/* At a glance: every category score in one scan, before any scrolling. */}
      <section
        className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 animate-fadeUp"
        style={{ animationDelay: "60ms" }}
        aria-label="Category scores at a glance"
      >
        {cats.map(({ key, cat }) => {
          const t = catTier(cat.score);
          return (
            <a
              key={key}
              href={`#cat-${key}`}
              className="hairline rounded-xl bg-white p-3.5 hover:border-signal transition-colors group"
            >
              <div className="flex items-baseline justify-between mb-2">
                <span className="text-xs text-ink/55 leading-tight pr-1">{CATEGORY_LABELS[key]}</span>
                <span className={`font-display font-semibold tabular-nums ${t.text}`}>{cat.score}</span>
              </div>
              <div className="h-1.5 rounded-full bg-line overflow-hidden">
                <div
                  className={`h-full rounded-full ${t.bar} transition-all duration-700`}
                  style={{ width: `${cat.score * 10}%` }}
                />
              </div>
            </a>
          );
        })}
      </section>

      {/* Detailed category breakdown */}
      <section>
        <h2 className="font-display text-lg font-semibold mb-3">Category breakdown</h2>
        <div className="hairline rounded-2xl bg-white divide-y divide-line overflow-hidden">
          {cats.map(({ key, cat }) => {
            const t = catTier(cat.score);
            return (
              <div key={key} id={`cat-${key}`} className="p-5 flex flex-col sm:flex-row sm:items-center gap-4 scroll-mt-20">
                <div className="sm:w-44 shrink-0 flex items-center gap-3">
                  <span className={`inline-flex items-baseline gap-0.5 font-display font-semibold ${t.text}`}>
                    <span className="text-2xl tabular-nums">{cat.score}</span>
                    <span className="text-ink/30 text-sm">/10</span>
                  </span>
                  <span className="font-medium leading-tight">{CATEGORY_LABELS[key]}</span>
                </div>
                <div className="hidden sm:block">
                  <ScoreWaveform value={cat.score} seed={key} />
                </div>
                <p className="text-sm text-ink/70 flex-1 leading-relaxed">{cat.justification}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Strengths / Weaknesses */}
      <section className="grid sm:grid-cols-2 gap-5">
        <div className="hairline rounded-2xl bg-white p-6">
          <h3 className="font-display font-semibold text-signal-dim mb-3 flex items-center gap-2">
            <span className="h-1.5 w-1.5 rounded-full bg-signal" aria-hidden /> Strengths
          </h3>
          <ul className="space-y-2.5">
            {report.strengths.map((s, i) => (
              <li key={i} className="text-sm leading-relaxed pl-5 relative before:content-['+'] before:absolute before:left-0 before:top-0 before:text-signal before:font-mono before:font-medium">
                {s}
              </li>
            ))}
          </ul>
        </div>
        <div className="hairline rounded-2xl bg-white p-6">
          <h3 className="font-display font-semibold text-alert mb-3 flex items-center gap-2">
            <span className="h-1.5 w-1.5 rounded-full bg-alert" aria-hidden /> Weaknesses
          </h3>
          <ul className="space-y-2.5">
            {report.weaknesses.map((w, i) => (
              <li key={i} className="text-sm leading-relaxed pl-5 relative before:content-['–'] before:absolute before:left-0 before:top-0 before:text-alert before:font-mono before:font-medium">
                {w}
              </li>
            ))}
          </ul>
        </div>
      </section>

      {/* Recommendations — genuinely a sequence of actions, so numbered. */}
      <section className="rounded-2xl bg-ink text-paper p-6">
        <h3 className="font-display font-semibold mb-4">Recommendations for next session</h3>
        <ol className="space-y-3">
          {report.recommendations.map((r, i) => (
            <li key={i} className="text-sm leading-relaxed flex gap-3.5">
              <span className="font-mono text-paper/40 tabular-nums shrink-0 pt-px">{String(i + 1).padStart(2, "0")}</span>
              <span className="text-paper/90">{r}</span>
            </li>
          ))}
        </ol>
      </section>

      {/* Transcript evidence — bilingual when the session wasn't in English */}
      {hasEvidence && (
        <section>
          <h2 className="font-display text-lg font-semibold mb-3">Transcript evidence</h2>
          <div className="space-y-2.5">
            {cats.flatMap(({ key, cat }, ci) =>
              (cat.evidence || []).map((quote, i) => (
                <EvidenceCard
                  key={`${key}-${i}`}
                  category={key}
                  english={quote}
                  original={cat.evidence_original?.[i] || undefined}
                  index={ci * 2 + i}
                />
              ))
            )}
          </div>
        </section>
      )}
    </div>
  );
}
