-- ============================================================
-- indexes.sql : Chapter2 解決策 — 全インデックス定義
--
-- 追加するインデックス一覧:
--   1. products.category_id        — カテゴリ別商品一覧の高速化
--   2. products.name (gin/trgm)    — LIKE検索の高速化
--   3. orders.user_id              — ユーザー別注文一覧
--   4. orders.status               — ステータス別集計
--   5. orders.created_at           — 日付範囲検索
--   6. orders(user_id, created_at) — 複合: ユーザー+日付の絞り込み
--   7. orders(status, created_at)  — 複合: ステータス+日付の絞り込み
--   8. order_items.order_id        — 注文明細取得
--   9. order_items.product_id      — 商品別売上集計
--  10. reviews.product_id          — 商品別レビュー取得 (N+1解消に必須)
--  11. reviews.user_id             — ユーザー別レビュー取得
--  12. categories.parent_id        — サブカテゴリ取得
-- ============================================================

-- pg_trgm 拡張 (LIKE検索の GIN インデックスに必要)
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ── products ──────────────────────────────────────────────────
-- カテゴリ別商品一覧で Seq Scan → Index Scan に改善
CREATE INDEX idx_products_category_id
    ON products(category_id);

-- LIKE '%keyword%' を GIN インデックスで高速化
-- pg_trgm が文字列をトライグラムに分解してインデックス化する
CREATE INDEX idx_products_name_trgm
    ON products USING gin(name gin_trgm_ops);

-- ── orders ────────────────────────────────────────────────────
-- ユーザー別注文一覧 (WHERE user_id = ?)
CREATE INDEX idx_orders_user_id
    ON orders(user_id);

-- ステータス別集計 (WHERE status = ?)
CREATE INDEX idx_orders_status
    ON orders(status);

-- 日付範囲検索 (WHERE created_at BETWEEN ? AND ?)
-- DESC にすることで ORDER BY created_at DESC も効率化
CREATE INDEX idx_orders_created_at
    ON orders(created_at DESC);

-- 複合インデックス: ユーザー+日付の絞り込み
-- (user_id = ? AND created_at >= ?) のような複合条件を1インデックスでカバー
-- 列順: 等値条件(user_id)を先頭に → 範囲条件(created_at)を後ろに
CREATE INDEX idx_orders_user_created
    ON orders(user_id, created_at DESC);

-- 複合インデックス: ステータス+日付の絞り込み
CREATE INDEX idx_orders_status_created
    ON orders(status, created_at DESC);

-- ── order_items ───────────────────────────────────────────────
-- 注文明細取得 (WHERE order_id = ?) — N+1解消の前提条件
CREATE INDEX idx_order_items_order_id
    ON order_items(order_id);

-- 商品別売上集計 (WHERE product_id = ?)
CREATE INDEX idx_order_items_product_id
    ON order_items(product_id);

-- ── reviews ───────────────────────────────────────────────────
-- 商品別レビュー取得 (WHERE product_id = ?) — N+1解消に必須
-- このインデックスがないと products 20件でレビューを20回 Seq Scan
CREATE INDEX idx_reviews_product_id
    ON reviews(product_id);

-- ユーザー別レビュー取得
CREATE INDEX idx_reviews_user_id
    ON reviews(user_id);

-- ── categories ────────────────────────────────────────────────
-- サブカテゴリ取得 (WHERE parent_id = ?)
CREATE INDEX idx_categories_parent_id
    ON categories(parent_id);
