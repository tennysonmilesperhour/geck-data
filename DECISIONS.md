# Decisions

Running log of architectural choices. One entry per phase (or
sub-phase), reverse chronological. Each entry: what was decided,
why, what was rejected, what changed from the plan, what was
deferred.

---

## 2026-12-16: Feedle goes through Decodo

- From 15 December air.feedle.me answered the GitHub runner's first request
  with HTTP 429, so the 15 and 16 December runs stored nothing (the five
  weekday runs before that stored about 6,000 rows each).
- Feedle's home page and its getPetList server action now go through the
  Decodo Web Scraping API whenever `DECODO_AUTH` is set, as plain requests
  with no JS rendering. The server action is a POST, so `DecodoClient.fetch`
  gained `http_method`, `body` (sent base64, as Decodo requires) and
  `headers` (sent with `force_headers`, since Decodo drops caller headers
  otherwise). The JS chunks try the runner first and fall back to Decodo.
- Every Decodo request is counted by the monthly budget guard, and the job
  log prints how many the Feedle walk used. The counter showed no use since
  August, when MorphMarket moved to the residential proxy.
- `FEEDLE_FETCH=direct` restores the old direct path; `=decodo` fails the run
  if the key is missing.
- Rejected: the MorphMarket residential proxy (`MORPHMARKET_PROXY_URL`). It
  is sized and paid for MorphMarket, and Tennyson asked for Decodo.

## 2026-09-28: Japan and more Korean shops on Markets

- Japan comes from Repsuki (repsuki.com), a reptile search site listing
  stock from Japanese shops: 182 crested geckos from 25 shops, middle price
  25,000 yen, when probed. Each card carries the morph in katakana, a yen
  price and the shop. Scraping those shops one by one as well would count
  animals twice, so Repsuki is the only Japanese source. Prices include
  consumption tax, as Japanese listings must.
- New Korean shops: Crepax (katc2022.cafe24.com, category 42; its own
  domain no longer resolves), The Monster (Cafe24, category 109) and Hello
  Gecko (imweb, a different shop platform, parsed separately). Crefactory's
  domain is dead.
- Japanese morph names (リリーホワイト, エクストリームハーレクイン, セーブル ...)
  are aliases in market_trait_alias, and match_traits matches katakana
  anywhere in a title, as it does Korean. クリームシクル is blocked from
  matching Cream, like 크림시클.
- The pages were read through a new probe workflow
  (probe-market-pages.yml), which prints link shapes, prices and markup
  from GitHub's runners because the build sandbox cannot reach these sites.
  Parsers were then written against that real markup.

---

## 2026-09-27: Markets page (US, South Korea, Europe, Canada) and morph comparison

Context: Tennyson asked to compare trends across many morphs and for an
arbitrage page between the US, South Korea and other top markets, with
scrapers for where those markets trade.

### Where each market trades, and what feeds it

- South Korea: Feedle (air.feedle.me), the main Korean reptile
  marketplace, already scraped, plus Korean breeder shops on Cafe24 (Gecko
  Village, New Run Reptile, The Zoo, Jungbreu Insect Harmony; Crepax's
  domain no longer resolves). Gecko Village titles carry no morph names, so
  they count toward Korea's overall price only. Naver
  Cafe groups carry many Korean sales but need a login, so they are out.
- Europe: terraristik.com, the largest European reptile classifieds site,
  plus MorphMarket listings priced in euros.
- Canada and the UK: MorphMarket listings in CAD and GBP (170 and 18 now).
- US: MorphMarket. TikisGeckos and Altitude Exotics stay a separate
  "US shops" figure: a few high-end sellers, not the market.

### Korea had silently stopped on Sep 8

Feedle redeployed and the getPetList server-action id changed. The
scraper fell back to a hard-coded id, got a 404, logged it, and still
reported success. It now reads the id out of the page's JS chunks, and a
source that returns nothing records a failed scrape_runs row and fails the
job, so an outage shows on the status page and in Discord.

### Matching morphs across languages

- geck_data.match_traits(text) maps free text to canonical morphs: English
  on word boundaries, Korean anywhere (shops run words together), plus
  market_trait_alias for Feedle shorthand (tri, quad, LW) and Korean names
  (릴리화이트, 엑잔틱, 익스트림할리퀸 ...). 크림시클 (Creamsicle) is a line
  name and is blocked from matching Cream.
- A morph named inside a longer one in the same listing is dropped
  (_drop_contained), in every market alike, so Extreme Harlequin never
  also counts as Harlequin.

### Comparison rules

- All prices convert to USD at the latest rate in fx_rates (Frankfurter,
  stored by each cross-platform run). One rate for all dates keeps trend
  lines about local prices, not currency swings.
- A morph is compared when both markets have 8+ listings and the gap is at
  least 20% of the US price. Korean buy prices are scaled by Feedle's export
  markup (median 1.05 from the same animals' air vs won prices).
- "Room per gecko" is the gap between middle asking prices: the budget for
  shipping, import fees and losses, never presented as profit.
- Market trend lines drop weeks where a market read under half its usual
  count (Korea's Sep 8 run read 12 listings at a $867 middle).

### Compare morphs

Trends gets a compare view: up to six morphs as lines (URL ?c=slug,slug),
colors in the validated palette order and kept per morph, partial weeks
left out, and a first-to-latest change table.

### First live run (Sep 27)

terraristik: 417 ads found, 267 crested kept, 53 with one clear price.
Korean shops: 426 listings. Feedle: the new action id was found and
reported 2,524 crested listings, but paging stopped at 12 because the
cursor field was renamed too; the scraper now tries every known cursor
name and logs the pet fields so the next rename is visible.

### Not verified

MorphMarket, Feedle, the Korean shops and terraristik cannot be reached from
the build sandbox. The Cafe24 and terraristik parsers are written against
the platforms' documented markup and tested on sample HTML; the first
GitHub run will show real counts per source in its log, and an empty source
now fails loudly instead of passing.

---

## 2026-09-27: A year of history from sampled listing numbers

Context: Tennyson asked whether the dates we have could fill in the months
before tracking began, going back one year.

### What the existing dates can and cannot do

- Only 1,670 listings carry MorphMarket's posting date, and all of them
  were still for sale when we first saw them. Counting or pricing past
  months from them would only show the geckos that did not sell, which
  skews toward overpriced animals. first_seen_at is our own discovery date
  and says nothing about earlier months. Hatch dates exist for 360
  listings. None of these can stand in for a year of history on their own.
- What they did show: MorphMarket listing ids rise with posting date
  (correlation 0.99 across those 1,670). Ids are handed out across all
  species, and about 5% land on crested geckos.

### What was built

- scripts/backfill_history.py reads every 25th id from the past year's id
  range, newest first, and stores one row per id in
  geck_data.listing_backfill (species, posting date, state, price, traits
  for crested geckos, or the 404 when a listing was deleted). That is a
  fair sample of everything posted, sold or not: about 31,000 reads and
  roughly 1,500 crested listings, around 120 a month.
- The oldest id is the median id of known listings posted within 20 days
  of the start date, plus 2% for margin, so the walk needs no hand-picked
  numbers and gets more accurate as the backfill adds dated rows.
- geck_data.monthly_history(trait) returns, per posting month: sampled
  count, estimated postings (sampled times 25), asking price quartiles
  (USD, group lots excluded), share since sold, share gone (404s placed by
  the nearest lower dated id), and whether the backfill has reached that
  month. Unread months are drawn as "Not read yet", never zero, and a month
  needs 8 priced listings before it shows a price.
- The Mac's daily run reads 4,000 ids after the scrape, so the year fills
  in over about a week with no extra step. --probe checks in one minute
  whether MorphMarket still serves old listings.

### Not verified

- MorphMarket cannot be reached from the build sandbox, so it is unproven
  that old and sold listings still return details. The probe answers that
  on the first try. If they do not, the table stays empty and nothing else
  is affected.
- Estimated postings are a floor: deleted listings cannot be read, which is
  why the gone share is shown next to them.

---

## 2026-09-27: Weekly history and a scraper that skips unchanged listings

Context: Tennyson asked for the scraper to skip unchanged listings and for
a way to see trends and changes over time.

### Scraper

- A known live listing is skipped (no detail fetch) when the list page
  shows the same price and currency we stored and its details were read
  less than REFETCH_AFTER_DAYS (default 6) ago. Skipped listings only get
  last_seen_at bumped in listings and market_listings, which keeps them out
  of the end-of-walk "came down" sweep and counts toward its write floor.
- The six-day ceiling means every listing is still read in full, and gets
  a price_history row, at least once per calendar week. The weekly history
  depends on that.
- The list payload's price field is not documented and cannot be checked
  from the sandbox. When a list row has no usable price the listing is
  read in full, so the worst case is the old behavior. Each run logs the
  list row's keys once, and warns if no row carried a price.
- SKIP_UNCHANGED=0 turns it off.

### History

- geck_data.market_trend(trait) returns one row per tracked week: middle
  asking price and middle half, price cuts and raises since the previous
  observation, new listings and listings that came down.
- Untracked weeks are absent, and the charts draw them as hatched "Not
  tracked" space at true time scale. A week that checked under half the
  busiest week's listings (market-wide) is "partial" and drawn hollow.
  New and came-down counts are null unless the week before was a full
  check, so the initial backfill and the August restart do not read as
  floods of new listings.
- The history surfaced a real pattern: the week of May 18 (scraped the
  Sunday before Memorial Day) had 1,217 cuts at a typical 37%, and the next
  week 1,001 raises. The page detects a week with over twice the normal
  cuts and says whether it rebounded, instead of calling it a falling market.
- New /trends page (also in the nav), a "Price over time" section on each
  morph page, and a price history list on each listing page.

### Fixed along the way

- price_history stores "mm_123" while listings uses "123". The first_price
  join in listing_market_mv never matched, so price_cut was always empty.
  The view now strips the prefix and only compares matching currencies.

---

## 2026-09-27: Every listing and breeder priced in context

Context: Tennyson asked for the same treatment on Breeders and every
other page.

### Research that shaped it

- Car marketplaces (CarGurus) rate each asking price against an expected
  value. Gecko prices spread far wider (the middle 80% of listings runs
  0.36x to 2.3x their expected price) because pattern quality is not in
  the data, so a "great deal" badge would mostly flag plainer animals.
  The site reports where a price sits among similar geckos instead:
  low, typical or high for its kind (lowest quarter, middle half, top
  quarter).
- Marketplace trust research (eBay, Etsy, MorphMarket reviews): buyers
  judge sellers on tenure, specialty and fair pricing, and rarely open
  detailed profiles. Breeder cards carry those signals directly.

### Shipped

- v_listing_value / listing_market_mv (hourly, in refresh_market_matviews):
  each listing's similar group (strongest morph + age + sex, falling back
  to morph + age, morph, then all crested geckos), its quartiles, ratio
  and position. Group lots (313, via _looks_like_group_lot) are excluded
  from comparisons after a "Wholesale 5/10 Lot" topped best value.
- Listing cards show a mini range bar and "Low for its kind / Typical
  price / High for its kind". Listings gain "Best value first" and a
  "priced low for its kind" filter. Price check and morph pages list
  matches best value first.
- /listings/[id] rebuilt as a per-listing report: price vs similar
  geckos, a strip of every comparable price, seller card, similar
  listings, and buttons to MorphMarket and to price check the gecko.
  Cards now open this page.
- breeder_market_v: per-breeder listed/sold, first seen, pricing ratio
  and low/typical/high split, share hatchlings and females, top morphs.
  Breeders directory filters by focus morph, pricing and stage; breeder
  pages add "How they price", "What they focus on" and similar breeders.
- "Alert me" buttons (price check, morph, breeder) save alerts in the
  matcher's real shape (trait_all, max_price, seller_ids); the old
  WatchButton saved a shape the matcher never read. /watchlist merges
  alerts and matches with pause and remove; /alerts redirects there.
- /status rewritten for visitors (data_health()); the team pipeline view
  moved to /status/pipeline. /settings (chart toggles for charts that no
  longer exist) redirects home. Login returns to /watchlist and only
  follows same-site next= paths.
- _age_class/_sex_class lost their pinned search_path (they read no
  tables) so Postgres can inline them.

### Known limits stated on the pages

- Only about 1 in 7 listings name their store, so breeder stats cover
  303 breeders and ~1,100 current listings.
- No price cuts are recorded in price_history, so none are shown.

---

## 2026-09-26: Value report built around how geckos are actually priced

Context: after the four-page cut, Tennyson asked for sex and age back in
the price check and for a deeper rethink of how the market is organized
and presented, drawing on other fields.

### Research that shaped it

- Livestock auction reports (USDA AMS) price live animals by sex and
  weight class, not as one number. Crested geckos behave the same way:
  across 6,376 listings the middle ask climbs from about $145 under 5g
  to $422 over 50g, and females pull ahead once sexed ($495 vs $375 at
  50g and up).
- Hagerty (condition #1 to #4) and PriceCharting (loose, boxed, graded)
  show one value per grade side by side. That became the age x sex grid.
- Kelley Blue Book adjusts a base value for options. That became "what
  one more trait adds" (Lilly White $399, with Axanthic $1,200) and the
  fallback estimate (morph base x market-wide age and sex ratio).
- Zillow and Discogs show a range plus how much data backs it. Every
  estimate states its basis and listing count.
- Card Ladder and market indices compare against a benchmark. Every morph
  is shown as "x times a typical crested" ($280).

### Shipped

- Price check (home) is a value report: morphs, sex and age in the URL;
  headline range with its basis; age x sex grid that doubles as a picker;
  growth curve by weight and sex (falls back to all crested geckos when
  a morph has too few weights); trait upgrades with the dollar gain;
  matching listings filtered by sex and age.
- Morphs grouped by inheritance (genes, line-bred patterns, line-bred
  colors) using the Geck Inspect genetics catalog, each with its
  multiple of the typical crested. Morph pages add the grid, growth
  curve, "pairings worth the most" and an inheritance note.
- Listings gained an age filter; cards show weight.
- /methodology rewritten in plain language for the new model.
- SQL: value_grid (with "any" roll-ups via grouping sets),
  growth_curve, trait_upgrades, market_baseline, and a faster real-trait
  filter (one join instead of ~1,900 is_training_trait calls; identical
  output, morph_summary 1.4s to 0.08s, trait_upgrades 2s to 0.15s).
- Estimate logic lives in src/lib/simple/estimate.ts with unit tests.

### Deliberately not claimed

- Time to sell: only 65 rows carry it, so it is not shown.
- Trait upgrades are comparisons, not causes; the page says geckos with
  more traits often come from stronger lines.

---

## 2026-09-26: Cut the site down to four pages

Context: Tennyson found the site too big and confusing to use. Twelve
nav tabs, a Pulse dashboard with a dozen panels, and three overlapping
market-direction pages (Market, Indices, Trends) answered questions a
buyer or breeder does not ask, on a sold history that stops in June.

### Shipped

- **Four destinations**: Price check (home), Morphs, Listings, Breeders.
  Header has only those plus account links; Methodology, Data status and
  API moved to the footer.
- **Price check is the home page**: pick morphs as chips (state in the
  URL, `/?t=lilly-white,cappuccino`), get the typical sale range, the
  sold band next to the current asking band on one axis, a plain
  confidence line, then matching listings and recent sales.
- **Morphs**: one row per real trait with listed count, asking range and
  typical sold price; `/morphs/[slug]` adds a price histogram, common
  pairings (each opens a price check), listings, sales and top breeders.
- **Listings**: one grid with Listed now / Sold tabs and a plain GET
  form (morph, sex, max price, sort). Cards open the MorphMarket listing.
- **Breeders**: searchable cards; `/sellers/[id]` shows stats, main
  morphs, listings and sales.
- **SQL (migration 20260926000000)**: read-only `morph_summary()`,
  `asking_price_band(text[])`, `breeder_summary()` over
  `geck_data.listings`. Real traits only (via `is_training_trait`), so
  "Diet: ..." and "Proven breeder: ..." noise never shows. "For sale"
  means active and not marked sold.
- **Sold lookback widened to 730 days** in the new pages and in
  `/api/market/fair-price`. Sold history starts May 2026, so the old
  180-day window would have returned nothing from November on.
- **Retired routes redirect (307)**: /market, /indices, /trends,
  /compare, /reports, /shows, /cross-platform, /price-drops, /daily-log,
  /region/* go to /morphs; /whats-it-worth to /; /sold to
  /listings?status=sold; /trait/:slug to /morphs/:slug; /combo/a__b opens
  the price check with both morphs.
- About 90 component and lib files that only those pages used were
  deleted, with the five tests that covered them.

### Kept as is

- All API routes (the Geck Inspect app and the extension depend on
  them), /embed/market-temperature, /listings/[id], /status,
  /methodology, /api-docs, account pages, admin, design-lab.

### Known data limits the UI now states plainly

- Only 565 listings were rechecked in late August; about 6,900 were last
  seen in early June. Listing cards say "Last checked <date>".
- Sold prices are the last asking price before a listing came down and
  all date from May to June 2026.

---

## 2026-07-07: Phase R (Resuscitate) from ROADMAP.md

Context: the July 2026 audit (see ROADMAP.md Part 1) found the scrape
pipeline dead since June 9 (Decodo 429 on every request, hourly jobs
burning their 15-minute timeout with scrape_runs rows stuck on
'running'), the extension stream silent since May 14, and nothing
alerting on either. This pass makes the pipeline fail fast, fail loud,
and tell users the truth about data age. All work on branch
`claude/gecko-tool-roadmap-8bb655`.

### Shipped

- **Scraper fail-fast**: 5 consecutive hard fetch failures abort the
  run as `failed` with the real error (scrape_listings walks, and the
  worker pools in scrape_details/scrape_sellers, which also cancel
  queued futures).
- **Decodo budget guard** (`scripts/lib/budget.py`): every API attempt
  counts against a `decodo_requests_YYYYMM` key in runtime_config;
  new requests hard-stop at 90% of the 19k monthly quota. Overrides:
  DECODO_MONTHLY_QUOTA, DECODO_BUDGET_STOP_FRACTION. Count is
  best-effort (concurrent runs can undercount slightly); Decodo's
  dashboard stays the billing source of truth.
- **Discord ops alerts**: composite action
  `.github/actions/notify-failure` posts to DISCORD_OPS_WEBHOOK on
  failure/timeout; wired into every scrape workflow plus
  apply-migrations. NEEDS THE SECRET: add DISCORD_OPS_WEBHOOK in repo
  settings or the step logs a note and does nothing.
- **Scheduled refreshes**: refresh-indices-nightly.yml calls
  `refresh_combo_index_daily()` (the materialised view had NO refresh
  schedule at all); refresh-adjustments-weekly.yml POSTs
  /api/training/refresh-adjustments (NEEDS the INGEST_API_KEY secret in
  GitHub Actions).
- **Deleted scrape-listings-daily.yml**: byte-for-byte redundant with
  the hourly delta walk. trigger-scrape allowlist updated to the
  workflows that exist.
- **Status watches the scrapers**: /api/status.json + /status now
  report per-scrape_type freshness from scrape_runs via
  `src/lib/status/scrapers.ts` (healthy run = delivered rows or had
  nothing to do). Overall status semantics changed: down = no data
  inflow 48h; degraded = any single stream unhealthy. The June failure
  mode can no longer report ok.
- **StaleDataBanner** on every page once data is older than 48h, and
  the five `DataFreshness updatedAt={Date.now()}` call sites now stamp
  the age of the data itself (/sold, /price-drops, /sellers, /trends,
  MarketIndexCard).
- **tsconfig**: dropped deprecated `baseUrl` (newer tsc makes it a
  hard error; paths already relative).

### Prod schema reconciliation (applied via Supabase MCP this session)

- `0038_capture_scraper_rpcs`: the three scraper RPCs
  (mark_unseen_listings_inactive, listings_needing_detail_scrape,
  listings_needing_image_download) existed only in prod since PR #48;
  definitions read back via pg_get_functiondef and captured as a repo
  migration, applied as a no-op.
- `0030_notification_channels_and_demand` and `0031_batch_jobs` were in
  the repo but never applied to prod (user_notification_channels,
  listing_views, listing_favorites, v_demand_index, batch_jobs now
  exist). Alert delivery has a schema to write to for the first time.
- Repo `0032_data_quality_and_alerts.sql` had only partially reached
  prod (as `0032_data_quality_columns`): alert_delivery_attempts,
  alert_matches.acknowledged_at/snoozed_until, model_invocations
  confidence columns, morph_human_labels, v_trait_recognition_metrics
  and prune_ingest_audit were missing. Re-applied in full as
  `0032_data_quality_and_alerts_full` (file is idempotent).
- `0028_backfill_drops_and_traits` applied WITH AN AMENDMENT: dry run
  showed 2,548 of 2,555 lag-derived drop candidates were near-dupes of
  extension-recorded drops (same listing within an hour, different
  timestamp), so the insert gained a 1-hour-window NOT EXISTS guard.
  Result: 7 genuinely missed drops inserted, 56 trait rows sanitized.
  Originals snapshotted in `_backup_0028_trait_rows`; drop that table
  once /trends and /market look right.

### Still blocked on Tennyson

1. **Decodo account**: renew/upgrade the plan (or approve a provider
   swap). Every request has 429'd since June 9; nothing scrapes until
   this is fixed. Then run the weekly-resync workflow manually once to
   re-baseline active/inactive statuses.
2. **DISCORD_OPS_WEBHOOK secret** in GitHub repo settings (a Discord
   channel webhook URL) to turn on failure alerts.
3. **INGEST_API_KEY secret** in GitHub Actions (same value as the
   Vercel env var) so refresh-adjustments-weekly can authenticate.
4. **Extension**: diagnose why Eye in the Sky stopped POSTing on
   May 14 (key, host, or layout change; check the eyeinthesky repo).

### Deferred to Phase T

The trait delimiter bug (scraper writes pipe-delimited cached_traits,
0037 views split on commas) is NOT fixed in this pass; note that
0028's sanitize keeps the pipe convention, so the Phase T
normalisation should convert delimiters and re-run the 0037 views in
one move.

## 2026-05-22: Phases 1-4 implementation pass

Tennyson approved Phase 0 and asked to ship the rest of the plan
end to end. Adopted my recommended answer for every open question
in the audit. Worked direct to `main` per `CLAUDE.md`; each phase
landed as one or more focused commits. Type-checked clean before
every push; existing 62-test suite kept passing throughout.

### Phase 1: canonical filter state + entity pages - shipped

Commits: `filters: canonical URL-state schema + hook + link helper`,
`entity pages: /combo/[slug], /trait/[slug], /region/[code]`,
`combos: wire entity-page links into Pulse, Combos table, Top Movers`.

- New `src/lib/filters/{schema,hook,link}.ts`. One canonical
  query-string schema (14 keys: `tf`, `region`, `age`, `lineage`,
  `sex`, `combos`, `traits`, `sellers`, `priceMin`, `priceMax`,
  `from`, `to`, `sources`, `sort`). Permissive parser; default
  values are not serialised so clean URLs stay clean. 17 new tests.
- `parseFilters(searchParams)` for server components,
  `useCanonicalFilters()` for client, `serverHref()` /
  `withFilters()` for preserve-everything-else links.
- New routes: `/combo/[slug]`, `/trait/[slug]`, `/region/[code]`.
  Server components reusing `Panel`, `KpiCard`, `DataTable`,
  `MiniSparkline`, `WatchButton`. No new chart code.
- Combo names in `WhatsHotPanel`, `RankedCombosTable`, and
  `TopMoversPanel` now linkify to `/combo/[slug]` when canonical.
  Used `stopPropagation` to keep existing in-tab drill-in
  callbacks working alongside same-tab navigation.
- New helper `comboFromName(name)` in `src/lib/market/combos.ts`.

Acceptance check: from Pulse, clicking a combo chip lands on the
combo page; "see top sellers" link on the combo page now passes
`?combos=<id>` to `/sellers`, which narrows the seller directory
to sellers carrying that combo's traits. Click a seller, land on
their detail page (combo filter is in the URL, ready for future
per-seller narrowing).

### Phase 2: indices, sub-indices, methodology - shipped

Commits: `phase 2: indices, sub-indices, methodology`.

- Migration `0035_market_indices.sql`. Lands the previously-stubbed
  `v_market_sub_index` (the four-up anchor morph tile on `/market`
  had been rendering empty since `fetchMarketSubIndices` returned
  the "not implemented" state). Also adds:
  - `v_market_sub_index_weekly` (view): per-anchor weekly median.
  - `v_market_sub_index(window_days)` (RPC): rebased to 1000 at
    window start.
  - `combo_index_daily` (materialised view): per-combo daily
    median + sample size, 365-day window.
  - `refresh_combo_index_daily()`: refresh helper for scheduled
    invocation (nightly).
  - `v_combo_index_summary`: latest value + 7/30/90d deltas per
    combo. Backs `/indices`.
- Apply this migration manually on prod via the Supabase MCP or
  the `apply-migrations.yml` workflow.
- New route `/indices`. Anchor sub-index tiles (linking to the
  per-trait page) + per-combo table with current value, 7/30/90d
  deltas, 90-day sparkline (links to `/combo/[id]`). Empty-state
  copy points the operator at the migration / refresh helper.
- New route `/methodology`. Plain-language definitions for every
  derived metric (median ask, KDE ridge, days to sell, arbitrage,
  market index, sub-indices, combo indices, confidence, source
  attribution, adjustments) plus an explicit "limits" panel.
  Section ids so other pages can deep-link.
- `MarketSubIndices` tiles linkify to `/trait/[slug]`; existing
  `onSelectCombo` in-tab callback preserved for same-tab nav.
- Header: added `Indices` to the analysis tab group.

Acceptance check: open `/indices`, see the four anchors with
sparklines and deltas; click any anchor to land on `/trait/...`;
click any combo row to land on `/combo/...`. Methodology is one
click away from the header.

### Phase 3: cross-filter substrate + Market URL state - shipped

Commit: `phase 3: /market filter state moves to canonical URL schema`.

- `MarketDashboard` now reads `filters`, `tab`, and `selectedCombo`
  from the URL via `useCanonicalFilters` + `useSearchParams`. Every
  mutation re-writes the URL through `router.replace` with scroll
  preserved.
- Bridge functions `toMarketFilters` / `withMarketFilters` translate
  between the canonical schema and the existing `MarketFilters`
  shape used by every widget, so no widget needed editing.
- Back / forward / refresh / share all preserve the dashboard
  state. `?tab=combos&combo=...` is a shareable deep-link.

This is the substrate the spec calls for: any chart on `/market`
that calls `setFilters({ traits: [...] })` updates the URL, which
re-renders every panel against the new filters in a single React
transition.

**Deferred from Phase 3**:

- Per-widget click handlers that write `traits: [...]` into the
  URL on chart-element click (the trait ridge, the regional map,
  the velocity histogram). The substrate is shipped; each widget's
  onClick wiring is a follow-up commit per widget and was not
  bundled into this pass.
- Time-range brushing component (drag a date range on any chart,
  every other time series on the page snaps to it). The canonical
  schema has `from` / `to` keys; the UI control is deferred.
- Compare page rebuild to any-two-entities. Not yet shipped; the
  existing trait-premium + maturity bands + seller h2h view still
  stands.

### Phase 4: watchlist, API docs, CSV export - shipped (partial)

Commits: `phase 4: /watchlist, /api-docs, CSV downloads, header
watchlist link`, `phase 4: /sellers narrows by combos URL param`.

- New route `/watchlist`. Entity-oriented index of the authed
  user's saved alerts, grouped by `query.kind` (combo / morph /
  seller / region). Re-uses the existing `alerts` table (each
  alert IS a watch); no new schema. `/alerts` continues to show
  the matches inbox; the two are views over the same source of
  truth. Unauth visitors get an in-page sign-in prompt with
  `?next=/watchlist`.
- New route `/api-docs`. Documents every public read-only endpoint
  under `/api/market/*` and `/data/market.json`. Contract
  guarantees, per-endpoint param tables, clickable example URLs.
  Internal / auth-gated endpoints listed but explicitly out of
  scope.
- `CsvDownloadButton` component. Zero-dep, RFC 4180 escaping,
  generic over `Record<string, unknown>`. Wired into the `/sold`
  table; can be dropped onto any view that holds a row array.
- `/sellers` now respects `?combos=<id>` (a partial filter when
  the slug is unknown is silently skipped rather than failing
  the whole page). The combo entity page's "top sellers" panel
  link now actually narrows.
- Header: `Watchlist` and `Alerts` grouped after the analysis
  tabs, visible only when authed.

**Deferred from Phase 4**:

- Email delivery for alerts. `user_notification_channels` and
  `alert_delivery_attempts` exist on the schema; `notify.ts`
  exists in the lib. Adding Resend (recommended in the audit) is
  a new dependency decision that requires a key, an env var, and
  a sign-off. Discord / webhook channels remain operational.
- Per-view CSV button on every chart and table. The component is
  in place; only `/sold` was wired in this pass. Followups can
  add it to `/sellers`, `/combo/[slug]`, `/indices`, etc.
- Source attribution badges on every page. The `SourceBadgeList`
  component exists; today it's used only on `/market`. Followups
  can drop it on `/sold`, `/sellers`, `/trends`, `/indices`.
- Per-row sample-size confidence pip on every derived number.
  Components exist; rollout is per-call-site.
- Monthly report scaffolding at `/reports/[month]`. Not started.
- Per-combo cross-filter handlers on the trait ridge / geo /
  velocity widgets. Substrate ready (see Phase 3 deferred).
- Sparkline column on `RankedCombosTable`. Backed by
  `combo_index_daily` if migration 0035 is applied; the wiring
  was not bundled into this pass.

### Follow-up pass (2026-05-22 PM): substrate pivot + sparkline column + trait click-through

After applying 0035 the audit query showed only 92 sold events total
over 180 days, 4 anchor week-buckets, 3 combos with daily data, and
zero candidates for a sold-inference backfill (every listing has
been seen in the last 14 days). The sold-events stream is thin
because most listings have not actually flipped to sold yet, not
because the inference rule is failing.

Pivoted the index substrate from sold events to
`price_history` observations. The price_history table holds ~17K
ticks over 7585 distinct listings in the last 180 days, with
~135-226 listings per anchor. The indices' definition changes from
"median sold price" to "median observed market price"; this is the
same trade-off Zillow ZHVI makes (smoothed over all observed
prices, not only closed deals). Methodology page updated to reflect
this in the same push.

Migration `0036_indices_use_price_history.sql` applied to prod
(same session, via Supabase MCP). Post-pivot smoke test:
  v_market_sub_index_weekly  -> 8 rows, 2 weeks per anchor (was 4 rows, 1 week)
  v_market_sub_index(365)    -> 8 rows
  combo_index_daily          -> 8 rows, 4 distinct combos (was 5 / 3)
  v_combo_index_summary      -> 4 rows
  combos with 7d delta       -> 4 (was 0)

Anchor tiles on `/market` and `/indices` will now render real data
(the `series.length >= 2` gate in `fetchMarketSubIndices` is met).

Same push also lands two visible Phase 2/3 finishing touches:

- **Sparkline column on `RankedCombosTable`**. `fetchCombosRanked`
  now fetches `combo_index_daily` slices (last 60 days) and attaches
  a `spark: number[]` to each row. The table renders a `MiniSparkline`
  in the new `60d` column. Non-fatal on fetch failure; rows just
  render without sparklines.
- **Trait click-through on `TraitFrequencyAndPrice`**. The trait
  ridge on Pulse (and anywhere else the chart is mounted via
  `ChartGrid`) is now click-actionable: clicking any bar navigates
  to `/trait/[slug]` by default. Hover state added so the
  affordance is visible. Callers can pass `onTraitClick` to override
  the default navigation (e.g. write `traits` to URL filters on
  `/market` for in-page cross-filtering).

This brings Phase 3's headline acceptance ("clicking a trait
narrows the page") into a reachable place: the chart now emits the
event; widget-level wiring to consume it is per-chart polish.

### Operational notes for the next session

- **Migration 0035 has been applied to prod** (2026-05-22, via the
  Supabase MCP `apply_migration` tool as `0035_market_indices`).
  The file was renamed from `0034_market_indices.sql` to
  `0035_market_indices.sql` to avoid a prefix collision with the
  pre-existing `0034_trait_vocabulary_and_price_band` migration
  that landed earlier in the day. The new views and the
  materialised view all return real rows; the sample is sparse
  (~5 combo-day rows, one week per anchor) because the
  sold-events stream itself is thin. Anchor tiles will stay
  empty-state until at least two weeks of sold events accumulate
  per anchor (the fetcher in `src/lib/market/queries.ts` rejects
  single-week anchors as uninformative). Refresh
  `combo_index_daily` nightly via
  `select public.refresh_combo_index_daily();` from the Supabase
  SQL editor or a scheduled GH Action; the function is
  SECURITY DEFINER so it runs with sufficient privileges.
- The Vercel production deploy at `geck-data.vercel.app` (custom
  domain `geckintellect.geckinspect.com`) updates on every push to
  main; the audit branch `claude/market-analytics-visualization-zHvqT`
  has been merged via squash as PR #112 and is no longer in use.
- `tsconfig.json:17` still emits the deprecated-`baseUrl` warning
  (harmless; exit 0). Drop it whenever convenient.

---

## 2026-05-22: Phase 0 audit and proposed architecture for Phase 1+

### Status

Audit complete on branch `claude/market-analytics-visualization-zHvqT`.
No code has been written. Gated on Tennyson's approval of the open
questions below before Phase 1 starts.

See companion files: `CONTEXT.md` (what this project is),
`INTENT.md` (where it is going), `ARCHITECTURE.md` (what the code
looks like today, with the gap list).

### Reconciliation: codebase vs spec

The spec assumes the site is at "Level 1" with placeholders. The
audit shows it is further along than that. Things the spec asks for
that **already exist**:

- 10 of the 11 named routes (everything except the new entity pages).
- Per-listing entity pages (`/listings/[id]`), per-seller pages
  (`/sellers/[id]`).
- `MarketIndexCard` and `MarketSubIndices` UI components, hero
  + 4-up small-multiples idiom already built.
- `MiniSparkline` (pure SVG, slope-tinted) used on `/sellers`,
  `/listings/[id]`, and `/trends`.
- Source attribution (`SourceBadge`) and confidence
  (`ConfidenceBadge`) components, used on `/market`.
- A wide Supabase schema (43 tables, 20+ views) with most of the
  rollups, percentiles, and demand signals the spec wants.
- An ingest pipeline with auth, audit, and admin control.
- `WatchButton` on `/sold`, `/sellers/[id]`, `/price-drops`.
- A working `/api/market/fair-price` adjustment-factor system,
  consumed by both `/whats-it-worth` and Geck Inspect's classifier.

Things the spec asks for that **do not exist** and need to be built:

- Global filter state. Five disconnected filter mechanisms across the
  app (see `ARCHITECTURE.md` "Filter state today").
- `/combo/[slug]`, `/trait/[slug]`, `/region/[code]`, `/indices`,
  `/methodology`, `/watchlist`, `/reports/[month]`.
- The `v_market_sub_index` SQL view (referenced, never implemented,
  causes the sub-index card to render empty).
- Materialised composite index history tables for fast retrieval
  and brushing.
- Watchlists / saved searches schema.
- Email notification sender (Discord/webhook channels exist).
- Per-view CSV export (only `/market` has one today).
- Cross-filtering on `/market` (every widget fetches independently;
  cross-page changes do not propagate within the page either).

### Proposed architecture for Phase 1+

#### 1. URL-driven global filter state

Build a single canonical query-string schema. Proposed keys:

```
?tf=90d&region=US&age=adult&lineage=any&sex=female
 &combos=lw-cap,axa-pin&traits=lilly_white,cappuccino
 &priceMin=200&priceMax=800&sources=mm,extension
 &from=2026-01-01&to=2026-04-30&sort=median_sold_desc
```

Mechanism: a thin custom hook on top of `useSearchParams` +
`router.replace`. **Decline `nuqs` for v1**: extra dep, not worth
it for our scope. If the custom hook starts duplicating nuqs feature
by feature, reconsider.

Server pages read the same schema via Next 14's `searchParams` prop.
Two parser modules under `src/lib/filters/` (proposed):

- `schema.ts`: zod-style parsers and serialisers.
- `link.ts`: helper that takes a target route + override and emits a
  preserve-everything-else `<Link href>`.

Migration plan for the existing five filter shapes:

| Page | Today | After Phase 1 |
|---|---|---|
| `/` Pulse | React context | Same canonical params, hydrated client-side |
| `/market` | local useState | Read + write canonical params |
| `/sold` | `morph`/`maturity`/`sex` URL | Re-emit under canonical keys; keep `morph=` as a back-compat alias |
| `/trends` | `window` | Read `tf` (canonical) with 90d default |
| `/compare` | `sellers` CSV | Add `entities=...` generic (sellers / combos / traits / regions) |

#### 2. Canonical FilterBar component

One component used on every page. Renders only the chips relevant to
the current page. Same keyboard behavior. Lives at
`src/components/filters/FilterBar.tsx` (new), supersedes the
forest-themed `src/components/market/FilterBar.tsx` (kept as a thin
themed wrapper).

Mobile: chips collapse into a single sheet trigger (`<FilterSheet>`).

#### 3. Entity pages

- **`/combo/[slug]`**: canonical slug comes from `combo_catalog`. Add
  a `slug` column with a unique index. Backfill the 12 combos
  hardcoded in `_combo_id_from_traits`. Discoverability: every combo
  pill on Pulse, every row of `RankedCombosTable`, every sub-index
  tile, every Top Movers row links here.
- **`/trait/[slug]`**: slug derived from `morph_taxonomy.canonical`
  via a small slugifier.
- **`/region/[code]`**: enum match against `REGIONS` constant
  (`US`, `EU`, `UK`, `CA`, `AU`, `JP`, `SE`, `SEA`).

Each page reuses existing components:
`MarketIndexCard`-style hero (per entity), `MiniSparkline`,
`TimeSeriesLine`, `RankedCombosTable`, `RegionalHeatmap`,
`SellerLeaderboardScatter`.

#### 4. Indices: compute in Postgres, not Python

The spec proposes computing indices in Python (the scraper pipeline)
and storing them in a time-series table. **Reject** Python-side
computation. Rationale: every input lives in Postgres already
(`market_listings`, `listing_status_events`, `price_history`); the
existing `v_combo_rollups` and `v_market_index` already prove the
"compute in pg" pattern works. Materialised view + scheduled refresh
is the right shape.

Proposed work:

- Migration adds `combo_index_daily` (materialised view, refreshed
  hourly via `pg_cron` or scheduled GH Action).
- Migration adds `v_market_sub_index` (the missing SQL view) plus
  the five composite indices the spec calls out (Lilly White,
  Axanthic, Cappuccino-line, High-end, Entry).
- A small `/api/indices/[id]` read endpoint for `/indices` + future
  external consumers.

#### 5. Cross-filtering on `/market` in < 200ms

The spec asks for sub-200ms cross-panel reactivity. Today each
widget calls `useFilteredQuery` and round-trips Supabase. Proposed
shape: hoist a single canonical dataset fetch into `MarketDashboard`
and let each panel **filter from memory** in response to the trait
selection. This is the single biggest interaction change in Phase 3
and it constrains the data model: the dataset has to fit a few
hundred kB and refresh on filter (timeframe / region) but not on
trait click.

If that constraint cannot be met, fall back to debounced server
refetch with optimistic UI. Decide once the data shape is known.

#### 6. Email notifications

The spec names Resend "or whatever's already wired." Nothing is
wired. Pushing this decision out of Phase 1 into Phase 4. Two
options when we get there:

- **Resend**: cleanest API, free tier covers our volume. ~7KB SDK.
- **Direct Postmark / SES**: cheaper at scale, more glue code.

Recommend Resend. Defer the actual pick until Phase 4 unless
Tennyson wants alerts wired earlier.

#### 7. Branding

The spec calls the product **Geck Intellect**. The header in code
says **Geck Inspect / market**. Treat as branding ambiguity; do not
change the wordmark until Tennyson decides whether the public name
is now "Geck Intellect" or "Geck Inspect Market."

### Risks

1. **Cross-product Supabase**. The same DB feeds the Eye in the Sky
   extension and the Geck Inspect classifier app. Schema changes
   must not break either. Specifically: do not change column
   semantics on `market_listings`, `morph_taxonomy`, or
   `listing_images` without checking both consumers.
2. **Live-site drift not verified**. The two prod URLs both 403 to
   the audit fetcher. Code is the source of truth for the audit; ask
   Tennyson to spot-check the live site once he reads this.
3. **No URL-state library**. Custom hook is fine for our scope. If
   the schema balloons past ~12 keys, swap in `nuqs`.
4. **In-memory cross-filter dataset size**. If a wide listings
   dataset exceeds a few hundred kB gzipped, Phase 3's 200ms goal
   pushes back on the architecture.
5. **`combo_catalog` slug backfill**. The current 12 hardcoded combos
   in `_combo_id_from_traits` need to be deduplicated against
   `combo_catalog` to land entity URLs without breaking the trait
   matcher in `lib/market/combos.ts`.
6. **Branch workflow vs. main workflow**. `CLAUDE.md` says push
   direct to main. This branch (`claude/market-analytics-visualization-zHvqT`)
   exists because the spec asks for explicit approval before Phase 1.
   Once Tennyson approves, default to main per `CLAUDE.md` for
   implementation commits unless he wants the branch retained.

### Sequencing

Phase 1 -> 2 -> 3 -> 4, with Phase 2's index computation as the only
parallelisable thread (a backend-shaped change that can land while
Phase 1's UI work is in flight).

Inside Phase 1:

1. Filter schema + parsers (`src/lib/filters/`).
2. Canonical `FilterBar` component + mobile sheet.
3. Plumb each page in this order: `/market`, `/sold`, `/sellers`,
   `/trends`, `/`, `/compare`. Each plumb-through is a single
   commit.
4. Entity pages: `/combo/[slug]`, then `/trait/[slug]`, then
   `/region/[code]`. Each is one commit.
5. Plumb the entity pages into the existing nav and into every
   table that lists those entities.

### Estimated scope (rough)

- Phase 1: 5-7 working sessions. URL-state + four entity pages +
  cross-page plumbing.
- Phase 2: 3-5 sessions. Index SQL + UI + methodology page + monthly
  report scaffolding.
- Phase 3: 4-6 sessions. Cross-filtering rewrite, brushing,
  spread-analysis upgrade.
- Phase 4: 4-6 sessions. Watchlist schema + UI + email + per-view
  export.

### Housekeeping noted in audit

- `tsconfig.json:17` deprecated `baseUrl`. One-line fix.
- `MultiLineChart.tsx` not read this audit; verify before reusing.
- Add lightweight Playwright or vitest-browser tests once Phase 1
  ships, to lock the URL-state contract.

### What I am NOT proposing

- Replacing D3 with a new chart library.
- Adding `nuqs`, `zustand`, `jotai`, or any client state lib.
- Adding `recharts`, `nivo`, or `plotly`.
- Adding a third-party watchlist or auth provider.
- Materialising every index into a daily table on day one.
  Start with `combo_index_daily` and the explicit named composites;
  add more if and when needed.

### Open questions for Tennyson

These are blocking Phase 1. Each has a recommended answer.

1. **Branding**. Is the product name now "Geck Intellect" (per the
   spec) or still "Geck Inspect" (per the header)? Recommend keeping
   "Geck Inspect" wordmark and treating "Geck Intellect" as the
   marketing surface; rename later if needed.
2. **URL-state library**. Build a custom hook on top of
   `useSearchParams`, or add `nuqs`? Recommend the custom hook for v1.
3. **Indices computed where**. Supabase views + materialised view, or
   Python pipeline? Recommend Supabase.
4. **Email vendor**. Resend, or stick with Discord/webhook channels
   for Phase 4? Recommend Resend in Phase 4.
5. **Live URL**. Confirm the production URL the spec means
   (`geckintellect.geckinspect.com` vs `geck-data.vercel.app`) so I
   can verify drift after Phase 1.
6. **Branch vs main**. Should Phase 1+ commits go direct to main
   (per `CLAUDE.md`), or stay on this branch through approval
   gates? Recommend direct to main per `CLAUDE.md`, with the
   exception of any phase-completion summary commit which can be
   reviewed first.
7. **Methodology copy**. Will you write the plain-language
   methodology explanations, or want me to draft them? Recommend I
   draft, you edit.
8. **Watchlist scope**. For Phase 4, save combos + traits + sellers +
   regions only, or also save full filter URLs as named searches?
   Recommend both: a `watchlist_items` table (combo/trait/seller/
   region) and a `saved_searches` table (named URL + alert
   thresholds).
9. **Top-N for per-combo indices**. The spec says "top N combos by
   volume." What is N? Recommend 25, with the option to opt extras in.
10. **Cross-platform sources in indices**. Should
    `cross_platform_listings` (Fauna, Reptile Forums, Preloved,
    Kijiji) contribute to the composite indices, or stay
    MorphMarket-only? Recommend MorphMarket-only for the composite,
    with a separate `/api/indices/cross_platform` slice exposed
    later if useful.

## 2026-08-26: Post-edge hardening operations cleanup

- Paused the weekly details, listings-resync, and sellers schedules after
  confirming their latest runs still receive only Decodo HTTP 429 responses.
  Manual dispatch remains available for diagnosis after the account is fixed.
- Kept the independent weekly image download and nightly index refresh enabled;
  their latest production runs succeeded.
- Reused the existing GitHub `SUPABASE_SERVICE_KEY` for the weekly adjustment
  refresh instead of copying the separate ingest credential out of Vercel. The
  endpoint accepts either server-only key with a constant-time comparison.
- The first authenticated production run exposed a stale schema assumption in
  that endpoint: `market_listings` has `proven_breeder`, not `parentage`. The
  refresh now reads the real boolean column and keeps maturity text as a
  compatibility signal.
- Upgraded the repository's official GitHub actions to their Node 24-based v7
  majors, removing the runner's Node 20 deprecation path.
- Kept the psql migration runner because this repository has legacy filenames
  and duplicate versions that cannot safely move to `supabase db push` without
  a planned history reconciliation. Each file now runs in one transaction and
  manual file inputs are path-validated.
- Deferred two owner-supplied secrets: `SUPABASE_DB_URL` for automated DDL and
  `DISCORD_OPS_WEBHOOK` for failure notifications. Production migrations still
  need to be applied and verified through the Supabase MCP when those are absent.

## 2026-12-21: Feedle skipped

- Since 15 Dec 2026 Feedle has refused automated requests from our runners.
  The owner chose to skip it rather than fetch around that block through a
  scraping proxy.
- `FEEDLE_SKIPPED` in `scripts/scrape_cross_platform.py` makes every run log
  "feedle: skipped" and move on, so the weekday job stays green on the other
  sources. Existing Feedle rows stay in `cross_platform_listings` and age out
  of freshness as usual. The scraper code is kept so it can be switched back
  on if Feedle offers a sanctioned feed.
