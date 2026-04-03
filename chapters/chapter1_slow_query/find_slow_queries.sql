-- ============================================================
-- find_slow_queries.sql : 遅いクエリを発見する演習用SQL集
--
-- 使い方:
--   docker exec -it dojo_postgres psql -U dojo -d dojo_db
--   \i /path/to/find_slow_queries.sql  または
--   各クエリをコピペして実行
-- ============================================================

-- ────────────────────────────────────────────────────────────
-- Step 1: pg_stat_statements で遅いクエリを特定
-- ────────────────────────────────────────────────────────────

-- 【演習1-1】平均実行時間が長い上位10クエリを確認
-- ※ まず API を何度か叩いてから実行してください
SELECT
    calls,
    round(mean_exec_time::numeric, 2)  AS mean_ms,
    round(total_exec_time::numeric, 2) AS total_ms,
    rows,
    left(query, 100) AS query_preview
FROM pg_stat_statements
WHERE query NOT LIKE '%pg_stat_statements%'
  AND query NOT LIKE '%COMMIT%'
  AND query NOT LIKE '%BEGIN%'
ORDER BY mean_exec_time DESC
LIMIT 10;

-- ────────────────────────────────────────────────────────────
-- Step 2: EXPLAIN ANALYZE で実行計画を確認
-- ────────────────────────────────────────────────────────────

-- 【演習1-2】商品一覧クエリの実行計画を確認
-- → Seq Scan が出ているはず（インデックスなし）
EXPLAIN ANALYZE
SELECT id, name, price, stock, category_id
FROM products
LIMIT 20 OFFSET 0;

-- 【演習1-3】カテゴリ別絞り込み（カテゴリID=1）の実行計画
-- → category_id にインデックスがないため Seq Scan
EXPLAIN ANALYZE
SELECT id, name, price, stock
FROM products
WHERE category_id = 1;

-- 【演習1-4】カテゴリ名を個別取得（N+1 の再現）
-- → products が 20件なら、このクエリが 20回発行される
EXPLAIN ANALYZE
SELECT name FROM categories WHERE id = 5;

-- 【演習1-5】レビュー平均の個別取得（N+1 の再現）
-- → products が 20件なら、このクエリも 20回発行される
EXPLAIN ANALYZE
SELECT AVG(rating) AS avg_rating, COUNT(*) AS count
FROM reviews
WHERE product_id = 1000;

-- 【演習1-6】注文一覧クエリ（全件取得の問題）
-- → 10万件が全部返ってくる！
EXPLAIN ANALYZE
SELECT * FROM orders ORDER BY created_at DESC;

-- ────────────────────────────────────────────────────────────
-- Step 3: 実行計画のキーワードを読む
-- ────────────────────────────────────────────────────────────

-- 【演習1-7】結合クエリの実行計画（JOINがどう最適化されるか）
EXPLAIN ANALYZE
SELECT
    p.id, p.name, p.price,
    c.name AS category_name
FROM products p
LEFT JOIN categories c ON c.id = p.category_id
WHERE p.category_id = 3
LIMIT 20;

-- 【演習1-8】LIKE 検索の実行計画（インデックス未使用の確認）
-- → "Filter: (name ~~ '%シューズ%')" で Seq Scan になっているはず
EXPLAIN ANALYZE
SELECT id, name, price
FROM products
WHERE name LIKE '%シューズ%'
LIMIT 20;

-- 【演習1-9】日付範囲検索の実行計画
-- → created_at にインデックスがないため全件スキャン
EXPLAIN ANALYZE
SELECT id, user_id, status, total_amount
FROM orders
WHERE created_at >= NOW() - INTERVAL '30 days'
ORDER BY created_at DESC;

-- ────────────────────────────────────────────────────────────
-- Step 4: テーブル統計情報の確認
-- ────────────────────────────────────────────────────────────

-- 【演習1-10】各テーブルの行数と推定コストを確認
SELECT
    schemaname,
    tablename,
    n_live_tup AS live_rows,
    n_dead_tup AS dead_rows,
    last_vacuum,
    last_analyze
FROM pg_stat_user_tables
ORDER BY n_live_tup DESC;

-- 【演習1-11】現在のインデックス一覧（ほぼない状態を確認）
SELECT
    tablename,
    indexname,
    indexdef
FROM pg_indexes
WHERE schemaname = 'public'
ORDER BY tablename, indexname;

-- ────────────────────────────────────────────────────────────
-- Step 5: バッファキャッシュのヒット率確認
-- ────────────────────────────────────────────────────────────

-- 【演習1-12】キャッシュヒット率（低いほど I/O が多い）
SELECT
    relname,
    heap_blks_read  AS disk_reads,
    heap_blks_hit   AS cache_hits,
    round(
        heap_blks_hit::numeric /
        NULLIF(heap_blks_hit + heap_blks_read, 0) * 100,
        2
    ) AS cache_hit_ratio_pct
FROM pg_statio_user_tables
ORDER BY heap_blks_read DESC;
