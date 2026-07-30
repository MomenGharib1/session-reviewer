"use client";

import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { getSession, SessionStatus, SessionStatusResponse } from "@/lib/api";
import { ReportView } from "@/components/ReportView";

const STAGES: { key: SessionStatus; label: string; blurb: string }[] = [
  { key: "queued", label: "Queued", blurb: "Waiting for a worker to pick this up." },
  { key: "downloading", label: "Downloading", blurb: "Fetching the recording and pulling the audio." },
  {
    key: "transcribing",
    label: "Transcribing",
    blurb: "Turning speech into text. This is the long one — a full-length session can take a while.",
  },
  { key: "analyzing", label: "Analyzing", blurb: "Scoring the session against the teaching rubric." },
  { key: "complete", label: "Done", blurb: "Report ready." },
];

const POLL_INTERVAL_MS = 4000;

function sourceLabel(url: string): string {
  try {
    const name = new URL(url).pathname.split("/").filter(Boolean).pop();
    return name ? decodeURIComponent(name) : url;
  } catch {
    return url;
  }
}

function formatDuration(seconds: number | null): string | null {
  if (!seconds) return null;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h ${m % 60}m`;
}

function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
}

function MetaBar({ data }: { data: SessionStatusResponse }) {
  const dur = formatDuration(data.duration_seconds);
  const created = new Date(data.created_at).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
  return (
    <div className="flex items-center flex-wrap gap-x-3 gap-y-1 mb-6 text-xs text-ink/45">
      <span className="font-mono text-ink/70 truncate max-w-full" title={data.source_url}>
        {sourceLabel(data.source_url)}
      </span>
      <span aria-hidden>·</span>
      <span className="capitalize">{data.language}</span>
      {dur && (
        <>
          <span aria-hidden>·</span>
          <span>{dur}</span>
        </>
      )}
      <span aria-hidden>·</span>
      <span>{created}</span>
    </div>
  );
}

function Progress({ data }: { data: SessionStatusResponse }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  const currentIndex = STAGES.findIndex((s) => s.key === data.status);
  const current = STAGES[currentIndex] ?? STAGES[0];
  const elapsed = now - new Date(data.created_at).getTime();

  return (
    <div className="hairline rounded-2xl bg-white p-6 sm:p-8 animate-fadeUp">
      <div className="flex items-start justify-between gap-4 mb-1">
        <h1 className="font-display text-2xl font-semibold">Reviewing this session…</h1>
        <span className="font-mono text-sm text-ink/40 tabular-nums shrink-0 pt-1.5">
          {formatElapsed(elapsed)}
        </span>
      </div>
      <p className="text-ink/50 text-sm mb-8">
        Runs in the background — you can close this tab and come back later.
      </p>

      <div className="flex items-stretch gap-1.5 mb-5">
        {STAGES.map((stage, i) => {
          const isDone = i < currentIndex || data.status === "complete";
          const isCurrent = i === currentIndex && data.status !== "complete";
          return (
            <div key={stage.key} className="flex-1">
              <div
                className={`h-1.5 w-full rounded-full transition-colors duration-500 ${
                  isDone ? "bg-signal" : isCurrent ? "bg-warn animate-pulse" : "bg-line"
                }`}
              />
              <span
                className={`block mt-2 text-[11px] font-mono transition-colors ${
                  isCurrent ? "text-ink font-medium" : isDone ? "text-signal-dim" : "text-ink/35"
                }`}
              >
                {stage.label}
              </span>
            </div>
          );
        })}
      </div>

      <div className="flex items-start gap-2.5 rounded-xl bg-paper/70 p-3.5">
        <span className="mt-1.5 h-1.5 w-1.5 rounded-full bg-warn animate-pulse shrink-0" aria-hidden />
        <p className="text-sm text-ink/70 leading-relaxed">{current.blurb}</p>
      </div>
    </div>
  );
}

export default function SessionPage() {
  const params = useParams<{ id: string }>();
  const [data, setData] = useState<SessionStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function poll() {
      try {
        const result = await getSession(params.id);
        if (cancelled) return;
        setData(result);
        if (result.status === "complete" || result.status === "failed") {
          if (intervalRef.current) clearInterval(intervalRef.current);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load session.");
      }
    }

    poll();
    intervalRef.current = setInterval(poll, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [params.id]);

  if (error) {
    return (
      <main className="min-h-screen flex items-center justify-center px-6">
        <div className="hairline rounded-2xl bg-alert-soft text-alert p-6 max-w-md text-center">
          <p className="font-medium">Couldn&apos;t load this session</p>
          <p className="text-sm mt-1">{error}</p>
          <Link href="/sessions" className="inline-block mt-4 text-sm underline underline-offset-2">
            Back to sessions
          </Link>
        </div>
      </main>
    );
  }

  if (!data) {
    return (
      <main className="min-h-screen flex items-center justify-center">
        <p className="font-mono text-sm text-ink/40 animate-pulse">Loading…</p>
      </main>
    );
  }

  return (
    <main className="min-h-screen px-6 py-12 sm:py-16">
      <div className="max-w-3xl mx-auto">
        <MetaBar data={data} />

        {data.status === "failed" ? (
          <div className="hairline rounded-2xl bg-alert-soft text-alert p-6 animate-fadeUp">
            <p className="font-display font-semibold">This session failed to process</p>
            <p className="text-sm mt-2 font-mono leading-relaxed break-words">
              {data.error_message || "Unknown error"}
            </p>
            <Link href="/" className="inline-block mt-4 text-sm text-alert underline underline-offset-2">
              Try another recording
            </Link>
          </div>
        ) : data.status !== "complete" ? (
          <Progress data={data} />
        ) : data.report ? (
          <ReportView report={data.report} />
        ) : null}
      </div>
    </main>
  );
}
