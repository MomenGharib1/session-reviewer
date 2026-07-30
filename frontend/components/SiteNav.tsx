"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

/**
 * Global nav.
 *
 * Exists because the sessions list was otherwise unreachable: nothing linked
 * to /sessions, so you could only get to a session by already knowing its
 * UUID — which is exactly the problem the list page was built to solve.
 */
export function SiteNav() {
  const pathname = usePathname();
  const onSessions = pathname?.startsWith("/sessions");

  return (
    <header className="sticky top-0 z-10 bg-paper/85 backdrop-blur-sm border-b border-line">
      <nav className="max-w-3xl mx-auto px-6 h-14 flex items-center justify-between">
        <Link href="/" className="font-display font-semibold tracking-tight hover:text-signal transition-colors">
          Session Reviewer
        </Link>

        <div className="flex items-center gap-5 text-sm">
          <Link
            href="/sessions"
            className={`transition-colors ${
              onSessions ? "text-ink font-medium" : "text-ink/50 hover:text-ink"
            }`}
          >
            Sessions
          </Link>
          <Link
            href="/"
            className={`rounded-lg px-3 py-1.5 transition-colors ${
              pathname === "/"
                ? "bg-ink/5 text-ink/40"
                : "bg-ink text-paper hover:bg-signal-dim"
            }`}
          >
            New review
          </Link>
        </div>
      </nav>
    </header>
  );
}
