// Team-facing pipeline status (the public page is /status). Two sections:
//   1. Scheduled scrapers - per-scrape_type freshness from scrape_runs
//      (added after the June 2026 outage where every scraper failed for
//      four weeks and nothing on this page showed it).
//   2. Ingest streams - per-table row counts + newest-event age for the
//      extension event stream.
// Both read server-side with the server key. The stream tables hold single
// listings and sellers, closed to the public key since 13 Oct 2026, so the
// public key's reads were refused for every signed-out visitor and seven of
// the nine streams showed an error. Only counts and the newest timestamp
// reach the page. scrape_runs has no public-read policy at all, so the
// scraper panel uses the admin client.
import Link from "next/link";
import { unstable_cache } from "next/cache";
import { Panel, SectionHeader, StatusPill } from "@/components/ui/Panel";
import { createPublicClient } from "@/lib/supabase/public";
import { createAdminClient } from "@/lib/supabase/admin";
import { fetchScraperHealth, type ScraperHealth } from "@/lib/status/scrapers";
import { fmtInt, fmtRelative } from "@/lib/format";

export const dynamic = "force-dynamic";

// Who writes a stream decides what "on time" means. The scheduled scrapers
// (GitHub Actions) read MorphMarket on weekdays, with a newest-listings check
// every other day, so a gap over a weekend is normal. The browser extension
// writes the event-only streams, and only while someone browses with it.
type Feed = "scrapers" | "extension";

type Stream = {
  table: string;
  timeCol: string;
  label: string;
  note: string;
  feed: Feed;
  // Older than this, the stream is stale. Scraper streams allow for the
  // weekend and for GitHub starting scheduled runs hours late.
  staleAfterHours: number;
};

const SCRAPER_STALE_HOURS = 80;

const STREAMS: Stream[] = [
  {
    table: "market_listings",
    timeCol: "last_seen_at",
    label: "Listings seen",
    note: "bumped by the weekday catalog walk, the newest-listings check and any extension listingSeen event",
    feed: "scrapers",
    staleAfterHours: SCRAPER_STALE_HOURS,
  },
  {
    table: "market_listings",
    timeCol: "first_seen_at",
    label: "New listings discovered",
    note: "a listing_id we hadn't seen before",
    feed: "scrapers",
    staleAfterHours: SCRAPER_STALE_HOURS,
  },
  {
    table: "price_drops",
    timeCol: "observed_at",
    label: "Price drops",
    note: "explicit old→new price deltas",
    feed: "scrapers",
    staleAfterHours: SCRAPER_STALE_HOURS,
  },
  {
    table: "listing_status_events",
    timeCol: "observed_at",
    label: "Status events",
    note: "sold / live / hold / removed / returned transitions; removals come from the sweep after a catalog walk that reached its last page",
    feed: "scrapers",
    staleAfterHours: SCRAPER_STALE_HOURS,
  },
  {
    table: "price_history",
    timeCol: "observed_at",
    label: "Price observations",
    note: "every price tick, whether changed or not",
    feed: "scrapers",
    staleAfterHours: SCRAPER_STALE_HOURS,
  },
  {
    table: "auction_results",
    timeCol: "closed_at",
    label: "Auction closes",
    note: "final price + bid count at auction end",
    feed: "extension",
    staleAfterHours: 24,
  },
  {
    table: "seller_snapshots",
    timeCol: "observed_at",
    label: "Seller snapshots",
    note: "periodic per-seller feedback / inventory metrics",
    feed: "extension",
    staleAfterHours: 24,
  },
  {
    table: "show_mentions",
    timeCol: "observed_at",
    label: "Show mentions",
    note: "expo / show references parsed from listing text",
    feed: "extension",
    staleAfterHours: 24,
  },
  {
    table: "cross_platform_listings",
    timeCol: "last_seen_at",
    label: "Cross-platform listings",
    note: "Feedle Air, Feedle KRW, TikisGeckos, Altitude Exotics. Not MorphMarket.",
    feed: "scrapers",
    staleAfterHours: 36,
  },
];

type StreamResult = {
  stream: Stream;
  total: number | null;
  last7d: number | null;
  newest: string | null;
  error: string | null;
};

function classify(
  newestIso: string | null,
  stream?: Stream,
): { status: "ready" | "busy" | "idle" | "info"; label: string; tone: string } {
  if (!newestIso) {
    if (stream?.feed === "extension") {
      return {
        status: "info",
        label: "Extension only",
        tone: "Only the browser extension sends these, and none have arrived",
      };
    }
    return { status: "idle", label: "No activity", tone: "No events yet" };
  }
  const ageMin = Math.max(0, (Date.now() - new Date(newestIso).getTime()) / 60000);
  if (ageMin < 15) return { status: "ready", label: "Live", tone: "Fresh (<15 min)" };
  const staleAfterHours = stream?.staleAfterHours ?? 24;
  if (ageMin < 60 * staleAfterHours) {
    return stream?.feed === "scrapers"
      ? { status: "ready", label: "On schedule", tone: "Within the scrapers' usual gap" }
      : { status: "busy", label: "Lagging", tone: "Quiet for a while" };
  }
  return { status: "idle", label: "Stale", tone: `No events in ${staleAfterHours} h+` };
}

async function fetchStreamResults(): Promise<StreamResult[]> {
  const supabase = createPublicClient();
  const sevenDaysAgo = new Date(Date.now() - 7 * 86400_000).toISOString();

  return Promise.all(
    STREAMS.map(async (stream): Promise<StreamResult> => {
      const [totalRes, weekRes, newestRes] = await Promise.all([
        supabase.from(stream.table).select("*", { count: "exact", head: true }),
        supabase
          .from(stream.table)
          .select("*", { count: "exact", head: true })
          .gte(stream.timeCol, sevenDaysAgo),
        supabase
          .from(stream.table)
          .select(stream.timeCol)
          .order(stream.timeCol, { ascending: false, nullsFirst: false })
          .limit(1),
      ]);

      const err =
        totalRes.error?.message ??
        weekRes.error?.message ??
        newestRes.error?.message ??
        null;
      const row = (newestRes.data ?? [])[0] as unknown as
        | Record<string, string | null>
        | undefined;
      return {
        stream,
        total: totalRes.count ?? null,
        last7d: weekRes.count ?? null,
        newest: row?.[stream.timeCol] ?? null,
        error: err,
      };
    }),
  );
}

// Nine exact counts on the big listing tables per load add up when a crawler
// or a reload hits this page, so the counts are kept for 5 minutes, the same
// as the market freshness numbers.
const getStreamResults = unstable_cache(
  fetchStreamResults,
  ["pipeline-stream-counts-v1"],
  { revalidate: 300, tags: ["market-freshness"] },
);

export default async function StatusPage() {
  let scrapers: ScraperHealth[] = [];
  let scrapersError: string | null = null;
  try {
    scrapers = await fetchScraperHealth(createAdminClient());
  } catch (e) {
    scrapersError = e instanceof Error ? e.message : "unavailable";
  }

  const results = await getStreamResults();

  const newestOverall =
    results
      .map((r) => r.newest)
      .filter((v): v is string => typeof v === "string" && v.length > 0)
      .sort()
      .pop() ?? null;

  const overall = classify(newestOverall);

  return (
    <div className="space-y-8">
      <section className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="mb-2 flex items-center gap-2">
            <span className="claude-star text-2xl leading-none">✷</span>
            <span className="font-mono text-[10px] uppercase tracking-[0.18em] text-ink-400">
              Ingest status
            </span>
          </div>
          <h1 className="text-3xl font-semibold tracking-tight text-ink-50">
            Is market data flowing?
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-ink-400">
            Two feeds keep this site fresh: the scheduled scrapers (GitHub
            Actions) and the browser extension&rsquo;s event stream. Both are
            tracked below from Supabase: the scrapers on every request, the
            streams at most 5 minutes old. If every
            stream says <span className="font-mono text-ink-300">Stale</span>{" "}
            or <span className="font-mono text-ink-300">No activity</span>,
            nothing is reaching the database. Admins: drill into{" "}
            <Link
              href="/admin/analytics"
              className="underline decoration-dotted hover:text-ink-100"
            >
              Analytics → Ingest audit
            </Link>{" "}
            for per-request detail.
          </p>
        </div>
        <div className="flex flex-col items-end gap-2">
          <StatusPill
            status={overall.status}
            label={`${overall.label} · ${fmtRelative(newestOverall)}`}
          />
          <span className="text-[11px] text-ink-500">{overall.tone}</span>
          <Link
            href="/upload"
            className="mt-1 rounded-md border border-ink-700 bg-ink-850 px-3 py-1.5 text-sm text-ink-200 hover:border-claude hover:text-ink-50"
          >
            Upload data
          </Link>
        </div>
      </section>

      <SectionHeader
        margin="mb-8"
        eyebrow="Scheduled scrapers"
        title="Are the GitHub Actions delivering rows?"
        description="One row per scrape type. A scraper is down when it has gone past its freshness threshold without a run that actually delivered data (failed and zero-row runs do not count)."
      />
      {scrapersError ? (
        <Panel>
          <p className="text-sm text-ink-400">
            Scraper health unavailable right now. Check{" "}
            <span className="font-mono">/data-admin/runs</span> for raw run
            history.
          </p>
        </Panel>
      ) : (
        <Panel padded={false}>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-ink-700/70 text-left">
                <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                  Scraper
                </th>
                <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                  Last run
                </th>
                <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                  Last healthy run
                </th>
                <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                  Status
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-ink-700/60">
              {scrapers.map((s) => (
                <tr key={s.scrapeType}>
                  <td className="px-4 py-3">
                    <div className="font-medium text-ink-100">{s.label}</div>
                    <div className="text-xs text-ink-500">
                      <span className="font-mono">{s.scrapeType}</span>
                      <span className="text-ink-600"> · </span>
                      {s.cadence} cadence
                    </div>
                    {s.state === "down" && s.lastError ? (
                      <div className="mt-0.5 max-w-md truncate text-xs text-danger">
                        {s.lastError}
                      </div>
                    ) : null}
                  </td>
                  <td className="px-4 py-3 font-mono text-[12px] text-ink-300">
                    {fmtRelative(s.lastRunAt)}
                    {s.lastRunStatus ? (
                      <span className="text-ink-500"> · {s.lastRunStatus}</span>
                    ) : null}
                  </td>
                  <td className="px-4 py-3 font-mono text-[12px] text-ink-300">
                    {fmtRelative(s.lastHealthyAt)}
                  </td>
                  <td className="px-4 py-3">
                    <StatusPill
                      status={s.state === "ok" ? "ready" : "idle"}
                      label={s.state === "ok" ? "Healthy" : "Down"}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}

      <SectionHeader
        margin="mb-8"
        eyebrow="Ingest streams"
        title="Is the extension writing to Supabase?"
        description="Counts and timestamps from Supabase, refreshed every 5 minutes."
      />
      <Panel padded={false}>
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-ink-700/70 text-left">
              <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                Stream
              </th>
              <th className="px-4 py-2.5 text-right font-mono text-[10px] uppercase tracking-wider text-ink-400">
                Last 7 d
              </th>
              <th className="px-4 py-2.5 text-right font-mono text-[10px] uppercase tracking-wider text-ink-400">
                Lifetime
              </th>
              <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                Newest
              </th>
              <th className="px-4 py-2.5 font-mono text-[10px] uppercase tracking-wider text-ink-400">
                Status
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-700/60">
            {results.map((r) => {
              const cls = classify(r.newest, r.stream);
              return (
                <tr key={`${r.stream.table}-${r.stream.timeCol}`}>
                  <td className="px-4 py-3">
                    <div className="font-medium text-ink-100">{r.stream.label}</div>
                    <div className="text-xs text-ink-500">
                      <span className="font-mono">{r.stream.table}</span>
                      <span className="text-ink-600"> · </span>
                      <span className="font-mono">{r.stream.timeCol}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-ink-400">{r.stream.note}</div>
                  </td>
                  <td className="px-4 py-3 text-right font-mono text-ink-200">
                    {r.last7d == null ? "no data" : fmtInt(r.last7d)}
                  </td>
                  <td className="px-4 py-3 text-right font-mono text-ink-300">
                    {r.total == null ? "no data" : fmtInt(r.total)}
                  </td>
                  <td className="px-4 py-3 font-mono text-[12px] text-ink-300">
                    {r.error ? (
                      <span className="text-danger">error: {r.error}</span>
                    ) : (
                      fmtRelative(r.newest)
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <StatusPill status={cls.status} label={cls.label} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Panel>

      <SectionHeader
        margin="mb-8"
        eyebrow="How to use this page"
        title="Reading the signal"
        description="What to look for, and what to do when it's off."
      />
      <div className="grid gap-3 md:grid-cols-3">
        <Panel title="Live / On schedule">
          <p className="text-sm text-ink-300">
            Live: the newest event landed less than 15 minutes ago. On
            schedule: a scraper stream updated within its usual gap (the
            catalog runs on weekdays, so up to 80 hours covers a weekend and
            a late GitHub start).
          </p>
        </Panel>
        <Panel title="Lagging / Extension only">
          <p className="text-sm text-ink-300">
            Lagging: an extension stream has been quiet for up to 24 hours,
            usually because nobody is browsing with it. Extension only: only
            the browser extension writes this stream, and nothing has
            arrived. That is expected while the extension is not in use.
          </p>
        </Panel>
        <Panel title="Stale / No activity">
          <p className="text-sm text-ink-300">
            Older than the stream&rsquo;s gap, or the table is empty. For a
            scraper stream, check the Scheduled scrapers panel above and the
            GitHub Actions runs. For the extension, check the{" "}
            <code>INGEST_API_KEY</code> env var, the extension&rsquo;s target
            host, and <code>/admin/analytics</code> → Ingest audit for 4xx /
            5xx responses.
          </p>
        </Panel>
      </div>
    </div>
  );
}
