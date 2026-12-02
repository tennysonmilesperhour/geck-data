import "server-only";

import { createClient } from "@supabase/supabase-js";
import { getPublicSupabaseEnv } from "./env";

const REQUEST_TIMEOUT_MS = 15_000;

// Cookie-free server client for page data. Unlike the session client, this
// does not opt a Server Component into request-time rendering, so callers can
// safely put results behind Next's Data Cache.
//
// Since 13 Oct 2026 the listing-level tables are closed to the public key
// (single listings and sellers are members-only), so on the server this uses
// the service key when it is set. This file is server-only; the key never
// reaches a browser. Pages decide what to show: public pages render
// aggregates, /listings and /sellers sit behind the members gate.
export function createPublicClient() {
  const config = getPublicSupabaseEnv();
  const serviceKey = process.env.SUPABASE_SERVICE_ROLE_KEY ?? process.env.SUPABASE_SERVICE_KEY;
  if (!config) {
    throw new Error(
      "Supabase public env vars not set. Expected a Supabase URL and publishable (or anon) key.",
    );
  }

  try {
    new URL(config.url);
  } catch {
    throw new Error(
      `NEXT_PUBLIC_SUPABASE_URL is not a valid URL. Got: ${JSON.stringify(config.url)}`,
    );
  }

  const key = serviceKey ?? config.key;
  return createClient(config.url, key, {
    // Every request is bounded. A read that never answers must fail (and fall
    // back) instead of holding a prerender worker past Next's 60 second limit,
    // and supabase-js 2.120 retries GETs with backoff, which stacks up when a
    // build renders dozens of pages at once. The data cache is the retry.
    db: { schema: config.schema, timeout: REQUEST_TIMEOUT_MS, retry: false },
    // This client only reads with a fixed key. Passing the key as the access
    // token skips the auth client (session lookup, auth listener) entirely.
    accessToken: async () => key,
  });
}
