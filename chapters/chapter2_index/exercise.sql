-- ============================================================
-- exercise.sql : インデックス設計の演習
--
-- 手順:
--   1. EXPLAIN ANALYZE で現状のコストを確認
--   2. インデックスを追加
--   3. EXPLAIN ANALYZE で改善されたか確認
--   4. solution.sql と比較する
-- ============================================================

-- ────────────────────────────────────────────────────────────
-- 演習2-1: カテゴリ別商品一覧の改善
-- ────────────────────────────────────────────────────────────

-- 【BEFORE】実行計画を確認（Seq Scan が出るはず）
EXPLAIN ANALYZE
SELECT id, name, price, stock
FROM products
WHERE category_id = 3
ORDER BY price DESC;

-- TODO: products.category_id にインデックスを追加してください
-- CREATE INDEX ... ON products(category_id);

-- 【AFTER】インデックス追加後に再実行して比較
-- EXPLAIN ANALYZE
-- SELECT id, name, price, stock
-- FROM products
-- WHERE category_id = 3
-- ORDER BY price DESC;

-- ────────────────────────────────────────────────────────────
-- 演習2-2: 注文の日付範囲検索の改善
-- ────────────────────────────────────────────────────────────

-- 【BEFORE】直近30日の注文一覧（全件スキャン）
EXPLAIN ANALYZE
SELECT id, user_id, status, total_amount, created_at
FROM orders
WHERE created_at >= NOW() - INTERVAL '30 days'
ORDER BY created_at DESC
LIMIT 20;

-- TODO: orders.created_at にインデックスを追加してください

-- ────────────────────────────────────────────────────────────
-- 演習2-3: ユーザー別注文一覧の改善
-- ────────────────────────────────────────────────────────────

-- 【BEFORE】特定ユーザーの注文一覧
EXPLAIN ANALYZE
SELECT id, status, total_amount, created_at
FROM orders
WHERE user_id = 42
ORDER BY created_at DESC;

-- TODO: orders.user_id にインデックスを追加してください
-- ヒント: user_id + created_at の複合インデックスが有効な理由を考えてみよう

-- ────────────────────────────────────────────────────────────
-- 演習2-4: カバリングインデックスの実装
-- ────────────────────────────────────────────────────────────

-- 商品一覧では id, name, price, stock, category_id をよく取得する
-- これらをインデックスに含めると「Index Only Scan」になる

-- 【BEFORE】通常の Index Scan
EXPLAIN ANALYZE
SELECT id, name, price, stock
FROM products
WHERE category_id = 5
ORDER BY price;

-- TODO: INCLUDE 句を使ったカバリングインデックスを追加してください
-- CREATE INDEX ... ON products(category_id, price) INCLUDE (id, name, stock);

-- ────────────────────────────────────────────────────────────
-- 演習2-5: order_items の外部キーインデックス
-- ────────────────────────────────────────────────────────────

-- 【BEFORE】注文明細取得（order_id で検索）
EXPLAIN ANALYZE
SELECT order_id, product_id, quantity, unit_price
FROM order_items
WHERE order_id = 1000;

-- TODO: order_items.order_id にインデックスを追加してください

-- ────────────────────────────────────────────────────────────
-- 演習2-6: レビューのインデックス
-- ────────────────────────────────────────────────────────────

-- 【BEFORE】商品のレビュー統計取得
EXPLAIN ANALYZE
SELECT AVG(rating) AS avg_rating, COUNT(*) AS cnt
FROM reviews
WHERE product_id = 5000;

-- TODO: reviews.product_id にインデックスを追加してください

-- ────────────────────────────────────────────────────────────
-- 演習2-7: ステータス + 日付の複合インデックス
-- ────────────────────────────────────────────────────────────

-- 管理画面でよく使うクエリ：「特定ステータスの最新注文」
EXPLAIN ANALYZE
SELECT id, user_id, total_amount, created_at
FROM orders
WHERE status = 'pending'
ORDER BY created_at DESC
LIMIT 50;

-- TODO: どんな複合インデックスが最適か考えてみよう
-- ヒント: WHERE 句の列を先に、ORDER BY の列を後に

-- ────────────────────────────────────────────────────────────
-- 演習2-8: インデックスの効果を数値で確認
-- ────────────────────────────────────────────────────────────

-- インデックス追加後に以下で効果を確認
SELECT
    indexname,
    idx_scan   AS index_scans,
    idx_tup_read AS tuples_read,
    idx_tup_fetch AS tuples_fetched
FROM pg_stat_user_indexes
WHERE schemaname = 'public'
ORDER BY idx_scan DESC;

-- ────────────────────────────────────────────────────────────
-- 演習2-9: インデックスのデメリット確認（書き込みコスト）
-- ────────────────────────────────────────────────────────────

-- インデックス追加「前」に実行してINSERT時間を記録
EXPLAIN ANALYZE
INSERT INTO products (name, description, price, category_id, stock)
VALUES ('テスト商品', 'テスト', 9999, 1, 100);

-- インデックス追加「後」に実行して比較
-- → インデックスが増えるほど INSERT が遅くなることを確認
