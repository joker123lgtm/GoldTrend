CREATE TABLE IF NOT EXISTS receipts(
 key TEXT, hash TEXT, url TEXT, received TEXT, cutoff TEXT,
 PRIMARY KEY(key,hash,cutoff));
CREATE TABLE IF NOT EXISTS failures(batch TEXT,key TEXT,error TEXT, PRIMARY KEY(batch,key));
CREATE TABLE IF NOT EXISTS instruments(symbol TEXT PRIMARY KEY, family TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS quotes(
 symbol TEXT, t TEXT, provider TEXT, o REAL, h REAL, l REAL, c REAL, shares INTEGER,
 received TEXT, hash TEXT, PRIMARY KEY(symbol,t,provider,hash));
CREATE INDEX IF NOT EXISTS quotes_by_source ON quotes(provider,symbol,t,received);
CREATE TABLE IF NOT EXISTS macro(series TEXT, day TEXT, value REAL, received TEXT, hash TEXT,
 PRIMARY KEY(series,day,hash));
CREATE TABLE IF NOT EXISTS events(symbol TEXT, day TEXT, kind TEXT, detail TEXT,
 source TEXT, hash TEXT, received TEXT, PRIMARY KEY(symbol,day,kind,hash));
CREATE TABLE IF NOT EXISTS paper(
 account TEXT, day TEXT, mode TEXT, recorded TEXT, first_seen TEXT, digest TEXT,
 raw TEXT, PRIMARY KEY(account,day,digest));
CREATE TABLE IF NOT EXISTS frozen(name TEXT PRIMARY KEY, hash TEXT, first_seen TEXT);
CREATE TABLE IF NOT EXISTS issues(source TEXT, t TEXT, reason TEXT, hash TEXT,
 PRIMARY KEY(source,t,reason,hash));

DROP VIEW IF EXISTS latest_quotes;
CREATE VIEW latest_quotes AS SELECT * FROM (
 SELECT *,row_number() OVER(PARTITION BY symbol,t,provider ORDER BY received DESC,hash) AS rn
 FROM quotes) WHERE rn=1;

-- Count each date once. No automatic choice between conflicting prices.
DROP VIEW IF EXISTS daily;
CREATE VIEW daily AS
 WITH q AS (SELECT * FROM latest_quotes WHERE provider IN ('sina','tencent'))
 SELECT symbol,t AS day,count(*) AS sources,
 CASE WHEN max(max(o)-min(o),max(h)-min(h),max(l)-min(l),max(c)-min(c))>0.000500001
 THEN 'conflict' WHEN min(shares)<=0 THEN 'no_volume'
 WHEN count(*)=1 THEN 'single' ELSE 'matched' END AS price_check,
 CASE WHEN count(*)=2 THEN max(shares)-min(shares) END AS volume_gap,
 CASE WHEN count(*)=2 AND max(max(o)-min(o),max(h)-min(h),max(l)-min(l),max(c)-min(c))<=0.000500001
 AND min(shares)>0 THEN min(c) END AS matched_close,
 CASE WHEN max(o)-min(o)<=0.000500001 THEN min(o) END AS daily_open
 FROM q GROUP BY symbol,t;

DROP VIEW IF EXISTS event_keys;
CREATE VIEW event_keys AS SELECT symbol,day,kind,count(DISTINCT detail) AS versions
 FROM events GROUP BY symbol,day,kind;

DROP VIEW IF EXISTS forward_check;
CREATE VIEW forward_check AS
 WITH x AS (SELECT day,mode,recorded,first_seen,raw,
 json_extract(raw,'$.plan') AS plan,json_extract(raw,'$.used') AS used,
 json_extract(raw,'$.nextday') AS nextday,count(*) OVER(PARTITION BY day) AS versions
 FROM paper WHERE account='PAIR'),
 y AS (SELECT *,lag(plan) OVER w AS prior,lag(nextday) OVER w AS expected,
 lag(first_seen) OVER w AS captured,lag(versions) OVER w AS old_versions,
 lag(recorded) OVER w AS generated FROM x WINDOW w AS (ORDER BY day,first_seen))
 SELECT day,mode,recorded,captured,versions,
 CASE WHEN versions=1 AND old_versions=1 AND mode='ON_TIME'
 AND expected=day AND prior=used AND date(recorded,'+8 hours')=day
 AND datetime(generated,'+8 hours')<day||' 09:15:00'
 AND datetime(captured,'+8 hours')<day||' 09:15:00'
 THEN 1 ELSE 0 END AS witnessed,
 CASE WHEN used IS NOT NULL THEN json_extract(used,'$.A')<>json_extract(used,'$.B') END AS different_orders,
 json_extract(raw,'$.state.A.q')<>json_extract(raw,'$.state.B.q') AS different_positions
 FROM y;

DROP VIEW IF EXISTS fed_cycles;
CREATE VIEW fed_cycles AS
 WITH changes AS (
 SELECT day,CASE WHEN CAST(json_extract(min(detail),'$[0]') AS REAL)>0 THEN 'increase'
 WHEN CAST(json_extract(min(detail),'$[1]') AS REAL)>0 THEN 'decrease' END AS direction
 FROM events WHERE kind='fed_table' GROUP BY day HAVING count(DISTINCT detail)=1),
 flags AS (SELECT *, lag(direction) OVER(ORDER BY day) IS NOT direction AS changed
 FROM changes WHERE direction IS NOT NULL)
 SELECT day,direction,sum(changed) OVER(ORDER BY day) AS episode FROM flags;

DROP VIEW IF EXISTS opening;
CREATE VIEW opening AS
 WITH bars AS (
 SELECT symbol,substr(t,1,10) day,substr(t,12) slot,o,shares,
 row_number() OVER(PARTITION BY symbol,substr(t,1,10) ORDER BY t) seq
 FROM latest_quotes WHERE provider='minutes'),
 -- Each rolling response can cut off the start of its earliest trading day.
 -- An earlier bar in another snapshot removes that specific boundary risk.
 edges AS (SELECT symbol,min(t) first_t FROM quotes
 WHERE provider='minutes' GROUP BY symbol,hash)
 SELECT symbol,day,min(slot) first_slot,
 max(CASE WHEN slot='09:35:00' THEN o END) bar0935,
 max(CASE WHEN slot='09:35:00' THEN shares END) volume0935,
 count(*) slots,max(CASE WHEN seq=1 THEN o END) first_open,
 max(CASE WHEN seq=1 THEN shares END) first_volume,
 min(slot)>'09:35:00' AND (symbol,day||' '||min(slot)) IN (SELECT symbol,first_t FROM edges) window_start
 FROM bars GROUP BY symbol,day;

-- Coverage starts at each instrument's first intraday observation. Daily-only
-- dates after that point must not disappear when a minute feed goes missing.
DROP VIEW IF EXISTS opening_coverage;
CREATE VIEW opening_coverage AS
 WITH intraday AS MATERIALIZED (SELECT * FROM opening),
 prices AS MATERIALIZED (SELECT symbol,day,daily_open,price_check FROM daily),
 bounds AS (SELECT symbol,min(day) first_day FROM intraday GROUP BY symbol),
 dates AS (SELECT symbol,day FROM prices JOIN bounds USING(symbol) WHERE day>=first_day
           UNION SELECT symbol,day FROM intraday),
 observed AS (
 SELECT d.symbol,d.day,m.first_slot,m.first_open,m.first_volume,m.slots,
 p.daily_open,p.price_check,m.bar0935,m.volume0935,coalesce(m.window_start,0) window_start,
 EXISTS(SELECT 1 FROM events e WHERE e.symbol=d.symbol AND e.day=d.day AND e.kind='halt') halt_notice,
 CASE WHEN NOT m.window_start AND p.price_check IN ('matched','single') AND m.first_volume>0
 THEN abs(m.first_open-p.daily_open)<=0.000500001 END price_match
 FROM dates d LEFT JOIN intraday m USING(symbol,day) LEFT JOIN prices p USING(symbol,day))
 SELECT symbol,day,first_slot,CASE
 WHEN first_slot IS NULL THEN 'missing_minutes'
 WHEN window_start THEN 'window_start_uncertain'
 WHEN price_check IS NULL THEN 'missing_daily'
 WHEN price_check='conflict' THEN 'daily_conflict'
 WHEN price_check='no_volume' THEN 'no_daily_volume'
 WHEN first_volume<=0 THEN 'no_first_volume'
 WHEN price_match=0 THEN 'opening_price_gap'
 WHEN halt_notice THEN 'halt_review'
 WHEN first_slot<>'09:35:00' THEN 'late_open_review'
 ELSE 'proxy_only' END status,
 first_open,first_volume,slots,daily_open,price_check,price_match,halt_notice,window_start,bar0935,volume0935
 FROM observed;

DROP VIEW IF EXISTS ledger_days;
CREATE VIEW ledger_days AS
 WITH v AS (SELECT account,day,count(*) versions FROM paper GROUP BY account,day)
 SELECT *,lag(versions) OVER(PARTITION BY account ORDER BY day) previous_versions FROM v;

DROP VIEW IF EXISTS fills_check;
CREATE VIEW fills_check AS
 WITH ledger AS MATERIALIZED (
 SELECT p.*,coalesce(v.previous_versions,1)>1 prior_conflict
 FROM paper p JOIN ledger_days v USING(account,day) WHERE v.versions=1),
 orders AS (
 SELECT p.day,p.mode,k.value account,json_extract(d.value,'$[0]') symbol,
 json_extract(d.value,'$[1]') requested,json_extract(d.value,'$[2]') filled,
 json_extract(d.value,'$[3]') simulated_open,p.prior_conflict
 FROM ledger p,json_each('["A","B"]') k,json_each(p.raw,'$.state.'||k.value||'.deals') d
 WHERE p.account='PAIR'
 UNION ALL SELECT day,mode,'V50','518880',NULL,json_extract(raw,'$.quantity'),json_extract(raw,'$.opening'),prior_conflict
 FROM ledger WHERE account='V50' AND json_extract(raw,'$.quantity')<>0)
 SELECT a.day,a.mode,a.account,a.symbol,a.requested,a.filled,a.simulated_open,b.first_slot,b.volume0935,CASE
 WHEN a.prior_conflict THEN 'prior_ledger_conflict'
 WHEN a.filled=0 THEN 'not_filled'
 WHEN a.filled IS NULL OR a.simulated_open IS NULL OR a.simulated_open<=0
   OR (a.account<>'V50' AND (a.requested IS NULL OR a.filled*a.requested<=0 OR abs(a.filled)>abs(a.requested)))
 THEN 'invalid_fill'
 WHEN EXISTS(SELECT 1 FROM events e WHERE e.symbol=a.symbol AND e.day=a.day AND e.kind='halt')
 THEN 'halt_review'
 WHEN b.first_slot IS NULL THEN 'missing_opening_evidence'
 WHEN b.status<>'proxy_only' THEN b.status
 WHEN abs(b.first_open-a.simulated_open)>.000500001 THEN 'opening_price_gap'
 WHEN abs(a.filled)>b.first_volume THEN 'volume_exceeded'
 ELSE 'proxy_only' END status,b.first_open,b.first_volume,b.status opening_status,
 CASE WHEN a.filled<>0 AND NOT b.window_start AND b.first_volume>0 THEN
 abs(b.first_open-a.simulated_open)<=0.000500001 END fill_price_match,
 CASE WHEN a.filled<>0 AND NOT b.window_start AND b.first_volume>0 THEN
 abs(a.filled)>b.first_volume END volume_exceeded
 FROM orders a LEFT JOIN opening_coverage b USING(symbol,day);
