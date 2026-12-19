import Link from "next/link";
import { Search, RefreshCw, Filter } from "lucide-react";
import { fetchLandingStats } from "@/lib/queries";
import { PLATFORMS } from "@/lib/types";
import { HeroSearch } from "@/components/hero-search";

export const dynamic = "force-dynamic";

function formatLastScrape(iso: string | null): string {
  if (!iso) return "recently";
  const date = new Date(iso);
  const now = new Date();
  const diffMins = Math.floor((now.getTime() - date.getTime()) / 60000);
  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${Math.floor(diffHours / 24)}d ago`;
}

const steps = [
  {
    icon: RefreshCw,
    title: "Jobs come straight from the company",
    body:
      "A scheduled pipeline crawls Greenhouse, Lever, Ashby, Workable, SmartRecruiters, and 5 more applicant-tracking platforms directly, plus the YC and WeWorkRemotely boards — no syndication feeds, no stale reposts. New postings are picked up every day.",
  },
  {
    icon: Search,
    title: "Search the way you'd describe it out loud",
    body:
      "Each job's title, company, and location is converted into a vector embedding and stored in Postgres with pgvector. That's what powers the search bar: search “AI infra engineer” and get postings that match the meaning, not just the exact words.",
  },
  {
    icon: Filter,
    title: "Dead listings disappear on their own",
    body:
      "Every posting is checked against Canadian locations and remote eligibility, then automatically expired once the listing goes quiet — so the board stays a list of jobs you can actually apply to, not an archive.",
  },
];

export default async function LandingPage() {
  const { totalJobs, lastScrape } = await fetchLandingStats();

  return (
    <main>
      {/* Hero */}
      <section style={{ padding: "80px 24px 64px" }}>
        <div style={{ maxWidth: 780, margin: "0 auto", textAlign: "center" }}>
          <h1
            style={{
              fontSize: 48,
              fontWeight: 700,
              color: "var(--text-heading)",
              lineHeight: 1.15,
              letterSpacing: "-0.02em",
              marginBottom: 20,
              textWrap: "balance",
            }}
          >
            Every job in Canada, straight from the source — searched by meaning, not keywords.
          </h1>
          <p
            style={{
              fontSize: 18,
              color: "var(--text-body)",
              lineHeight: 1.7,
              maxWidth: 620,
              margin: "0 auto 32px",
            }}
          >
            JobHunter scrapes company career pages directly — Greenhouse, Lever, Ashby, and 9 other
            hiring platforms — every single day. No aggregator in the middle, no stale reposts.
            Describe the job you want the way you'd say it to a person, and search every live
            posting. Try it below.
          </p>

          <div style={{ marginBottom: 12 }}>
            <HeroSearch />
          </div>

          <p
            style={{
              fontSize: 14,
              color: "var(--text-body-subtle)",
              marginBottom: 24,
            }}
          >
            Free — no account, no email, no paywall.
          </p>

          {totalJobs > 0 ? (
            <Link href="/jobs" className="btn-secondary" style={{ padding: "10px 18px", fontSize: 14, marginBottom: 40 }}>
              Browse all {totalJobs.toLocaleString()} open positions
            </Link>
          ) : (
            <Link href="/jobs" className="btn-secondary" style={{ padding: "10px 18px", fontSize: 14, marginBottom: 40 }}>
              Browse open positions
            </Link>
          )}

          {/* Live stat strip */}
          <div
            className="flex flex-wrap items-center justify-center"
            style={{ gap: "8px 32px", fontSize: 14, color: "var(--text-body-subtle)", marginTop: 40 }}
          >
            {totalJobs > 0 && (
              <>
                <span>
                  <strong style={{ color: "var(--text-heading)", fontWeight: 600 }}>
                    {totalJobs.toLocaleString()}
                  </strong>{" "}
                  live postings
                </span>
                <span aria-hidden style={{ color: "var(--border-default-strong)" }}>
                  &middot;
                </span>
              </>
            )}
            <span>
              <strong style={{ color: "var(--text-heading)", fontWeight: 600 }}>
                {PLATFORMS.length}
              </strong>{" "}
              hiring platforms
            </span>
            <span aria-hidden style={{ color: "var(--border-default-strong)" }}>
              &middot;
            </span>
            <span>Last scraped {formatLastScrape(lastScrape)}</span>
          </div>
        </div>
      </section>

      {/* How it works */}
      <section style={{ padding: "40px 24px 80px", background: "var(--bg-neutral-secondary-soft)" }}>
        <div style={{ maxWidth: 1000, margin: "0 auto" }}>
          <h2
            style={{
              fontSize: 14,
              fontWeight: 600,
              color: "var(--text-fg-brand)",
              textTransform: "uppercase",
              letterSpacing: "0.06em",
              textAlign: "center",
              marginBottom: 12,
            }}
          >
            How it works
          </h2>
          <p
            style={{
              fontSize: 26,
              fontWeight: 600,
              color: "var(--text-heading)",
              textAlign: "center",
              marginBottom: 48,
            }}
          >
            No aggregator in the middle. Company pages, scraped directly.
          </p>

          <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 24 }}>
            {steps.map((step) => (
              <div
                key={step.title}
                style={{
                  background: "var(--bg-neutral-primary-soft)",
                  border: "1px solid var(--border-default)",
                  borderRadius: 12,
                  padding: 28,
                  boxShadow: "var(--shadow-xs)",
                }}
              >
                <div
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    width: 40,
                    height: 40,
                    borderRadius: 10,
                    background: "var(--bg-brand-softer)",
                    marginBottom: 16,
                  }}
                >
                  <step.icon size={20} color="var(--text-fg-brand)" />
                </div>
                <h3
                  style={{
                    fontSize: 17,
                    fontWeight: 600,
                    color: "var(--text-heading)",
                    marginBottom: 8,
                  }}
                >
                  {step.title}
                </h3>
                <p style={{ fontSize: 15, color: "var(--text-body)", lineHeight: 1.65 }}>
                  {step.body}
                </p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Sources */}
      <section style={{ padding: "80px 24px" }}>
        <div style={{ maxWidth: 780, margin: "0 auto", textAlign: "center" }}>
          <h2
            style={{
              fontSize: 26,
              fontWeight: 600,
              color: "var(--text-heading)",
              marginBottom: 12,
            }}
          >
            Scraped directly from {PLATFORMS.length} applicant-tracking systems
          </h2>
          <p style={{ fontSize: 16, color: "var(--text-body)", marginBottom: 32 }}>
            If a company posts through one of these, JobHunter sees it — usually the same day.
          </p>
          <div
            className="grid"
            style={{
              gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))",
              gap: 10,
            }}
          >
            {PLATFORMS.map((p) => (
              <span
                key={p.value}
                style={{
                  padding: "8px 16px",
                  fontSize: 14,
                  fontWeight: 500,
                  borderRadius: 8,
                  background: "var(--bg-neutral-secondary-medium)",
                  border: "1px solid var(--border-default)",
                  color: "var(--text-heading)",
                }}
              >
                {p.label}
              </span>
            ))}
          </div>
        </div>
      </section>

      {/* Final CTA */}
      <section
        style={{
          padding: "64px 24px 96px",
          borderTop: "1px solid var(--border-default)",
        }}
      >
        <div style={{ maxWidth: 620, margin: "0 auto", textAlign: "center" }}>
          <h2
            style={{
              fontSize: 26,
              fontWeight: 600,
              color: "var(--text-heading)",
              marginBottom: 12,
            }}
          >
            Or skip the search and see everything
          </h2>
          <p style={{ fontSize: 16, color: "var(--text-body)", marginBottom: 28 }}>
            Every live posting across all {PLATFORMS.length} sources — filter by location and
            radius, company, platform, and how recently it was posted.
          </p>
          <Link href="/jobs" className="btn-primary" style={{ padding: "14px 28px", fontSize: 16 }}>
            Open the job board
          </Link>
        </div>
      </section>
    </main>
  );
}
