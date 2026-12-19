-- ============================================================================
-- Geck Data 0058: inferred sales only count listings that are still gone.
--
-- v_sold_reconciled (migration 0045) treats every listings.sold_at stamp as
-- an inferred sale. mark_unseen_listings_inactive writes that stamp during a
-- complete catalog walk, then a later walk can see the listing again and set
-- is_active back to true without clearing sold_at.
--
-- On 2026-11-02 one sweep stamped sold_at on 5,384 listings; 5,017 of those
-- were live again by 2026-11-28, so the inferred pool was mixing current
-- asks into "sold" numbers. This tightens pool B to is_active = false and
-- clears leftover sold_at on listings that are live again.
--
-- Column list is unchanged so CREATE OR REPLACE VIEW stays compatible with
-- dependents (fair-price, temperature, sold_activity_weekly, combo rollups).
-- ============================================================================

create or replace view public.v_sold_reconciled as
-- Pool A: sold transitions the pipeline actually observed.
select
  ml.id,
  ml.seller_id,
  ml.title,
  ml.price,
  ml.price_usd_equivalent,
  ml.maturity,
  ml.sex,
  ml.cached_traits,
  ml.first_seen_at,
  lse.observed_at as sold_at,
  'captured_event'::text as sold_basis,
  lse.source as sold_source,
  ml.is_group_lot,
  case
    when ml.first_seen_at is null then null
    when lse.observed_at - ml.first_seen_at < interval '1 hour' then null
    else round(extract(epoch from (lse.observed_at - ml.first_seen_at)) / 86400.0)::int
  end as days_to_sell
from public.market_listings ml
join public.listing_status_events lse
  on lse.listing_id = ml.id and lse.status = 'sold'
union all
-- Pool B: listings the catalog walk stopped seeing, inferred sold.
-- Only rows that have not come back for sale. A leftover sold_at on an
-- active listing is a bookkeeping error, not a sale.
select
  ml.id,
  ml.seller_id,
  ml.title,
  ml.price,
  ml.price_usd_equivalent,
  ml.maturity,
  ml.sex,
  ml.cached_traits,
  ml.first_seen_at,
  l.sold_at,
  'inferred_unseen'::text as sold_basis,
  'scraper'::text as sold_source,
  ml.is_group_lot,
  case
    when ml.first_seen_at is null then null
    when l.sold_at - ml.first_seen_at < interval '1 hour' then null
    else round(extract(epoch from (l.sold_at - ml.first_seen_at)) / 86400.0)::int
  end as days_to_sell
from public.listings l
join public.market_listings ml on ml.id = 'mm_' || l.listing_id
where l.sold_at is not null
  and l.is_active = false
  and not exists (
    select 1 from public.listing_status_events e
    where e.listing_id = ml.id and e.status = 'sold'
  );

comment on view public.v_sold_reconciled is
  'Both sold pools with explicit provenance. sold_basis = captured_event (the pipeline saw the transition) or inferred_unseen (the catalog walk stopped seeing the listing and it has not come back, so a sale is inferred). Prices are last observed asks in both cases, never negotiated prices. days_to_sell is null when first_seen and sold were stamped in the same import.';

-- Live listings that were later re-seen should not keep a sold_at stamp.
-- 5,233 such rows existed when this was written (5,017 from the 2026-11-02
-- sweep). The catalog recrawl will also start sending sold_at = null on
-- every live upsert, so this is the one-time cleanup.
update public.listings
set sold_at = null
where is_active = true
  and sold_at is not null;
