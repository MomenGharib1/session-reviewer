"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

import {
  IN_PROGRESS,
  listSessions,
  SessionStatus,
  SessionStatusResponse,
  STATUS_LABELS,
} from "@/lib/api";

// Anything still in flight is worth re-checking; a page of finished sessions
// isn't. Polling stops entirely once nothing is in progress.
const POLL_INTERVAL_MS = 5000;

function StatusPill({ status }: { status: SessionStatus }) {
  const tone =
    status === "complete"
      ? "bg-signal-soft text-signal-dim"
      : status === "failed"
      ? "bg-alert-soft text-alert"
      : "bg-warn-soft text-warn";

  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${tone}`}>
      {IN_PROGRESS.includes(status) && (
        <span className="h-1.5 w-1.5 rounded-full bg-warn animate-pulse" aria-hidden />
      )}
      {STATUS_LABELS[status]}
    </span>
  );
}

function ScoreBadge({ score }: { score: number }) {
  const tone = score >= 80 ? "text-signal" : score >= 60 ? "text-warn" : "text-alert";
  return (
    <span className={`font-display text-2xl font-semibold tabular-nums ${tone}`}>
      {score}
      <span className="text-ink/30 text-sm font-normal">/100</span>
    </span>
  );
}

/** "12 Jul, 14:45" — short and unambiguous, no dependency on a date lib. */
function formatDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDuration(seconds: number | null): string {
  if (!seconds) return "—";
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

/**
 * The source URL is often a 700-character presigned S3 link. Showing the tail
 * is useless (it's all signature); the filename is the only part a human
 * recognises.
 */
function sourceLabel(url: string): string {
  try {
    const path = new URL(url).pathname;
    const name = path.split("/").filter(Boolean).pop();
    return name ? decodeURIComponent(name) : url;
  } catch {
    return url;
  }
}

export default function SessionsPage() {
  const [sessions, setSessions] = useState<SessionStatusResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function poll() {
      try {
        const data = await listSessions();
        if (cancelled) return;
        setSessions(data);
        setError(null);

        // Only keep polling while something is actually running.
        if (data.some((s) => IN_PROGRESS.includes(s.status))) {
          timer = setTimeout(poll, POLL_INTERVAL_MS);
        }
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Failed to load sessions.");
        timer = setTimeout(poll, POLL_INTERVAL_MS * 2);
      }
    }

    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  return (
    <main className="min-h-screen px-6 py-12 sm:py-16">
      <div className="max-w-3xl mx-auto">
        {/* "New review" lives in the global nav, so no duplicate action here. */}
        <div className="flex items-baseline gap-3 mb-8">
          <h1 className="font-display text-3xl font-semibold">Sessions</h1>
          {sessions && sessions.length > 0 && (
            <span className="font-mono text-sm text-ink/35 tabular-nums">{sessions.length}</span>
          )}
        </div>

        {error && (
          <p className="text-sm text-alert bg-alert-soft rounded-lg px-3 py-2 mb-6">{error}</p>
        )}

        {sessions === null && !error && (
          <div className="space-y-3" aria-hidden>
            {[0, 1, 2].map((i) => (
              <div key={i} className="hairline rounded-2xl bg-white p-5 animate-pulse">
                <div className="h-4 w-2/3 rounded bg-line mb-3" />
                <div className="h-3 w-1/3 rounded bg-line/70" />
              </div>
            ))}
          </div>
        )}

        {sessions?.length === 0 && (
          <div className="hairline rounded-2xl bg-white p-12 text-center animate-fadeUp">
            <p className="text-ink/70">No sessions yet</p>
            <p className="text-sm text-ink/40 mt-1">Reviews you run will show up here.</p>
            <Link
              href="/"
              className="inline-block mt-4 rounded-lg bg-ink text-paper text-sm font-medium px-4 py-2 hover:bg-signal-dim transition-colors"
            >
              Analyze a recording
            </Link>
          </div>
        )}

        <div className="space-y-3">
          {sessions?.map((s, i) => (
            <Link
              key={s.session_id}
              href={`/sessions/${s.session_id}`}
              className="block hairline rounded-2xl bg-white p-5 hover:border-signal hover:shadow-[0_1px_12px_-4px_rgba(20,23,28,0.15)] transition-all animate-fadeUp"
              style={{ animationDelay: `${Math.min(i * 40, 320)}ms` }}
            >
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-sm truncate" title={s.source_url}>
                    {sourceLabel(s.source_url)}
                  </p>
                  <div className="flex items-center flex-wrap gap-x-2 gap-y-1 text-xs text-ink/40 mt-1.5">
                    <span>{formatDate(s.created_at)}</span>
                    <span aria-hidden>·</span>
                    <span>{formatDuration(s.duration_seconds)}</span>
                    <span aria-hidden>·</span>
                    <span className="capitalize">{s.language}</span>
                  </div>
                  {s.status === "failed" && s.error_message && (
                    <p className="text-xs text-alert mt-2 line-clamp-2" title={s.error_message}>
                      {s.error_message}
                    </p>
                  )}
                </div>

                <div className="flex flex-col items-end gap-2 shrink-0">
                  {s.report ? <ScoreBadge score={s.report.overall_score} /> : null}
                  <StatusPill status={s.status} />
                </div>
              </div>
            </Link>
          ))}
        </div>
      </div>
    </main>
  );
}
