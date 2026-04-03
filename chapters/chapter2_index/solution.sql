-- ============================================================
-- solution.sql : インデックス設計の解答例
--
-- 先に exercise.sql で自分でインデックスを考えてから
-- この解答を確認してください！
-- ============================================================

-- ────────────────────────────────────────────────────────────
-- 解答2-1: products.category_id
-- ────────────────────────────────────────────────────────────
-- 理由: カテゴリ別商品一覧は最も頻繁なクエリパターン
--       カーディナリティ: 50カテゴリ / 50,000商品 = 約1000件/カテゴリ
--       Seq Scan → Index Scan に変わり大幅改善
CREATE INDEX idx_products_category_id ON products(category_id);

-- ────────────────────────────────────────────────────────────
-- 解答2-2: orders.created_at
-- ────────────────────────────────────────────────────────────
-- 理由: 日付範囲検索・日付降順ソートに使用
--       BTreeインデックスは範囲検索とORDER BYに対応
CREATE INDEX idx_orders_created_at ON orders(created_at DESC);

-- ────────────────────────────────────────────────────────────
-- 解答2-3: orders の複合インデックス（user_id + created_at）
-- ────────────────────────────────────────────────────────────
-- 理由:
--   WHERE user_id = ? ORDER BY created_at DESC
--   というパターンに完全対応する複合インデックス
--
--   なぜ user_id を先にするのか？
--   → 等値条件(=)は最初に置く（高カーディナリティの列を優先）
--   → created_at は範囲/ソートなので後ろに置く
--
--   user_id のみのインデックスと比べると:
--   - user_id のみ: Index Scan → Seq Scan for Sort（追加ソート発生）
--   - 複合: Index Scan のみで ORDER BY も解決（ソートなし）
CREATE INDEX idx_orders_user_id_created_at ON orders(user_id, created_at DESC);

-- ────────────────────────────────────────────────────────────
-- 解答2-4: カバリングインデックス（商品一覧用）
-- ────────────────────────────────────────────────────────────
-- 理由:
--   SELECT id, name, price, stock FROM products WHERE category_id = ?
--   このクエリは「テーブル本体へのアクセス（Heap Fetch）」が不要になる
--   INCLUDE でクエリに必要な全カラムをインデックスに含める
--   → Index Only Scan が可能になり I/O が激減
--
--   注意: INCLUDE の列は WHERE/ORDER BY には使えない
--         検索・ソート条件の列は通常の列として追加すること
CREATE INDEX idx_products_category_covering
    ON products(category_id, price)
    INCLUDE (id, name, stock);

-- ────────────────────────────────────────────────────────────
-- 解答2-5: order_items.order_id
-- ────────────────────────────────────────────────────────────
-- 理由:
--   外部キー列には必ずインデックスを貼る（PostgreSQL は自動では貼らない！）
--   ORDER BY なしでも、ON DELETE CASCADE 等の制約チェックでも使われる
CREATE INDEX idx_order_items_order_id ON order_items(order_id);

-- product_id も検索・集計で頻繁に使用する
CREATE INDEX idx_order_items_product_id ON order_items(product_id);

-- ────────────────────────────────────────────────────────────
-- 解答2-6: reviews.product_id
-- ────────────────────────────────────────────────────────────
-- 理由: 商品詳細でレビュー統計・一覧を取得する際に必須
CREATE INDEX idx_reviews_product_id ON reviews(product_id);

-- user_id も「ユーザーのレビュー一覧」で使用
CREATE INDEX idx_reviews_user_id ON reviews(user_id);

-- ────────────────────────────────────────────────────────────
-- 解答2-7: orders の複合インデックス（status + created_at）
-- ────────────────────────────────────────────────────────────
-- 理由:
--   WHERE status = 'pending' ORDER BY created_at DESC
--   status（カーディナリティ低: 5種類）を先にするのは例外的な判断
--
--   通常はカーディナリティが高い列を先にするが、
--   ここでは status が等値条件で created_at がソート条件なので
--   この順序が最適（status で絞り込み → created_at でソート不要）
--
--   もし created_at を先にすると:
--   → 全期間の注文がインデックス順に並んでいるが
--     status フィルタで多くを捨てることになり非効率
CREATE INDEX idx_orders_status_created_at ON orders(status, created_at DESC);

-- ────────────────────────────────────────────────────────────
-- その他（有用なインデックス）
-- ────────────────────────────────────────────────────────────

-- categories の親カテゴリ検索用
CREATE INDEX idx_categories_parent_id ON categories(parent_id);

-- ────────────────────────────────────────────────────────────
-- インデックス追加後の効果確認
-- ────────────────────────────────────────────────────────────

-- 全インデックス一覧を確認
SELECT tablename, indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
ORDER BY tablename, indexname;

-- ANALYZE でクエリプランナーの統計情報を更新
ANALYZE;

-- カバリングインデックスの効果を確認
-- → "Index Only Scan" が表示されれば成功！
EXPLAIN ANALYZE
SELECT id, name, price, stock
FROM products
WHERE category_id = 5
ORDER BY price;
