import type { MetadataRoute } from "next";

const SITE_URL = (
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://geck-data.vercel.app"
).replace(/\/$/, "");

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: [
        "/admin",
        "/alerts",
        // Members only since 13 Oct 2026 (single listings, photos, sellers).
        "/listings",
        "/sellers",
        "/design-lab",
        "/data/market.json",
        "/api/",
        "/data-admin",
        "/upload",
        "/watchlist",
        // Team page (1 Dec 2026): every visit reads row counts from the big
        // listing tables, and it is no use in a search index.
        "/status/pipeline",
        // TEMPORARY (2026-09-15): emergency brake on the Supabase Disk IO
        // budget. /combo and /trait are combinatorial page spaces, and their
        // internal links carry filter state, so a crawler walks thousands of
        // distinct URLs. Every one of those was a full set of uncached market
        // queries, which drained the IO budget over six days.
        //
        // Page-level caching and a database-side precompute landed with this
        // change, so once the budget has recovered, narrow this to the
        // filtered variants and let the canonical pages back into the index:
        //   "/combo/*?*", "/trait/*?*"
        // A per-URL cache only helps repeat hits, so blocking the filter
        // permutations is what actually bounds a one-pass crawl. Leaving the
        // blanket rule below in place will deindex these pages entirely.
        "/combo",
        "/trait",
        // 2026-09-29: the same crawl pattern on the pages that read their
        // query string. In three hours 16,007 of 18,111 listing reads were
        // for a URL requested only once (every mix of trait, sex, age, price,
        // sort and page), and the value report drove about 32,500 calls a
        // day into each price function. Bursts timed out at the database.
        // The plain pages stay crawlable and in the sitemap; only their
        // filtered variants are blocked.
        "/?",
        "/trends?",
        "/markets?",
      ],
    },
    sitemap: `${SITE_URL}/sitemap.xml`,
  };
}
