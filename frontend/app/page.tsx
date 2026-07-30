"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { createSession } from "@/lib/api";
import { ScoreWaveformDecorative } from "@/components/ScoreWaveform";

export default function HomePage() {
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [language, setLanguage] = useState("auto");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    if (!url.trim()) {
      setError("Paste a recording URL to get started.");
      return;
    }

    setSubmitting(true);
    try {
      const { session_id } = await createSession(url.trim(), language);
      router.push(`/sessions/${session_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong submitting the session.");
      setSubmitting(false);
    }
  }

  const languageHint =
    language === "arabic"
      ? "Arabic sessions use a dialect-tuned model — more accurate on Egyptian Arabic and code-switching, and a little slower."
      : language === "auto"
      ? "We'll detect the language from the audio."
      : "Fast, high-accuracy transcription for English sessions.";

  return (
    <main className="min-h-screen flex flex-col items-center px-6">
      <div className="w-full max-w-2xl pt-20 sm:pt-24 pb-16 animate-fadeUp">
        <ScoreWaveformDecorative />

        <h1 className="font-display text-4xl sm:text-5xl font-semibold mt-6 leading-[1.08] text-balance">
          Turn a recording into a QA report in minutes.
        </h1>
        <p className="mt-4 text-ink/60 max-w-md leading-relaxed">
          Paste a session link. We&apos;ll transcribe it, score it against your teaching
          rubric, and hand back a report — no manual review needed.
        </p>

        <form onSubmit={handleSubmit} className="mt-9 hairline rounded-2xl bg-white p-6 space-y-5">
          <div>
            <label htmlFor="url" className="block text-sm font-medium mb-1.5">
              Recording URL
            </label>
            <input
              id="url"
              type="text"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://.../recording.mp4"
              className="w-full rounded-lg hairline px-4 py-2.5 font-mono text-sm placeholder:text-ink/30 focus:border-signal focus:ring-2 focus:ring-signal-soft outline-none transition-all"
              disabled={submitting}
              autoComplete="off"
              spellCheck={false}
            />
            <p className="mt-1.5 text-xs text-ink/40">
              Direct file link, Google Drive share link, or a pre-signed storage URL.
            </p>
          </div>

          <div>
            <label htmlFor="language" className="block text-sm font-medium mb-1.5">
              Session language
            </label>
            <select
              id="language"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-full rounded-lg hairline px-4 py-2.5 text-sm bg-white focus:border-signal focus:ring-2 focus:ring-signal-soft outline-none transition-all"
              disabled={submitting}
            >
              <option value="auto">Auto-detect</option>
              <option value="english">English</option>
              <option value="arabic">Arabic</option>
            </select>
            <p className="mt-1.5 text-xs text-ink/40 leading-relaxed">{languageHint}</p>
          </div>

          {error && (
            <p className="text-sm text-alert bg-alert-soft rounded-lg px-3 py-2 animate-fadeUp">{error}</p>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-ink text-paper font-medium py-3 hover:bg-signal-dim active:scale-[0.99] transition-all disabled:opacity-50 disabled:cursor-not-allowed disabled:active:scale-100"
          >
            {submitting ? "Submitting…" : "Analyze session"}
          </button>
        </form>

        <p className="mt-4 text-center text-xs text-ink/35">
          Reports come back in English, whatever language the session was taught in.
        </p>
      </div>
    </main>
  );
}
