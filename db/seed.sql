-- ============================================================
-- seed.sql : ダミーデータ投入
--
-- データ量:
--   categories  :    50 件
--   users       : 10,000 件
--   products    : 50,000 件
--   orders      :100,000 件
--   order_items :250,000 件（平均 2.5 件/注文）
--   reviews     : 80,000 件
--
-- generate_series + random() で高速生成
-- ============================================================

-- トランザクションでまとめて実行（高速化）
BEGIN;

-- ────────────────────────────────────────────────────────────
-- categories（50件：親10 + 子40）
-- ────────────────────────────────────────────────────────────
INSERT INTO categories (id, name, parent_id)
SELECT
    gs,
    CASE gs
        WHEN 1  THEN '電子機器'
        WHEN 2  THEN 'ファッション'
        WHEN 3  THEN '食品・飲料'
        WHEN 4  THEN '書籍・雑誌'
        WHEN 5  THEN 'スポーツ・アウトドア'
        WHEN 6  THEN '家具・インテリア'
        WHEN 7  THEN '美容・健康'
        WHEN 8  THEN 'おもちゃ・ホビー'
        WHEN 9  THEN 'ペット用品'
        WHEN 10 THEN 'カー用品'
        ELSE '子カテゴリ_' || gs
    END,
    CASE WHEN gs <= 10 THEN NULL
         ELSE (gs % 10) + 1
    END
FROM generate_series(1, 50) AS gs;

-- SEQUENCE を ID に合わせてリセット
SELECT setval('categories_id_seq', 50);

-- ────────────────────────────────────────────────────────────
-- users（10,000件）
-- ────────────────────────────────────────────────────────────
INSERT INTO users (name, email, created_at)
SELECT
    '利用者_' || gs,
    'user_' || gs || '@example.com',
    NOW() - (random() * INTERVAL '730 days')
FROM generate_series(1, 10000) AS gs;

-- ────────────────────────────────────────────────────────────
-- products（50,000件）
-- ────────────────────────────────────────────────────────────
INSERT INTO products (name, description, price, category_id, stock, created_at)
SELECT
    CASE (gs % 8)
        WHEN 0 THEN 'ワイヤレスイヤホン Pro_' || gs
        WHEN 1 THEN 'スマートウォッチ Ultra_' || gs
        WHEN 2 THEN 'ノートパソコン Slim_' || gs
        WHEN 3 THEN 'ランニングシューズ_' || gs
        WHEN 4 THEN 'ヨガマット Premium_' || gs
        WHEN 5 THEN 'コーヒーメーカー デラックス_' || gs
        WHEN 6 THEN 'ビジネスバッグ_' || gs
        ELSE 'プレミアム商品_' || gs
    END,
    '高品質な商品です。型番: SKU-' || LPAD(gs::TEXT, 6, '0') || '。詳細説明テキストが続きます。',
    (random() * 99000 + 1000)::DECIMAL(10,2),  -- 1,000〜100,000円
    (gs % 50) + 1,                               -- category_id 1〜50
    (random() * 500)::INTEGER,
    NOW() - (random() * INTERVAL '365 days')
FROM generate_series(1, 50000) AS gs;

-- ────────────────────────────────────────────────────────────
-- orders（100,000件）
-- ────────────────────────────────────────────────────────────
INSERT INTO orders (user_id, status, total_amount, created_at)
SELECT
    (random() * 9999 + 1)::INTEGER,    -- user_id 1〜10000
    CASE (gs % 5)
        WHEN 0 THEN 'pending'
        WHEN 1 THEN 'processing'
        WHEN 2 THEN 'shipped'
        WHEN 3 THEN 'delivered'
        ELSE 'cancelled'
    END,
    0,  -- total_amount は order_items 投入後に更新
    NOW() - (random() * INTERVAL '365 days')
FROM generate_series(1, 100000) AS gs;

-- ────────────────────────────────────────────────────────────
-- order_items（約250,000件：1注文あたり1〜5件）
-- ────────────────────────────────────────────────────────────
INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT
    o.id,
    (random() * 49999 + 1)::INTEGER,   -- product_id 1〜50000
    (random() * 4 + 1)::INTEGER,       -- quantity 1〜5
    p.price
FROM orders o
-- 1注文につきランダムで1〜5件の明細を生成
CROSS JOIN LATERAL (
    SELECT generate_series(1, (random() * 4 + 1)::INTEGER) AS item_no
) AS items
JOIN products p ON p.id = (random() * 49999 + 1)::INTEGER;

-- total_amount を order_items から集計して更新
-- GOOD: 相関サブクエリの代わりに GROUP BY + FROM句 JOIN で一括更新
-- 一時インデックスで UPDATE を高速化（後で本インデックスに置き換え）
CREATE INDEX idx_seed_tmp_oi_order_id ON order_items(order_id);

UPDATE orders o
SET total_amount = sub.total
FROM (
    SELECT order_id, COALESCE(SUM(quantity * unit_price), 0) AS total
    FROM order_items
    GROUP BY order_id
) sub
WHERE o.id = sub.order_id;

DROP INDEX idx_seed_tmp_oi_order_id;

-- ────────────────────────────────────────────────────────────
-- reviews（80,000件）
-- ────────────────────────────────────────────────────────────
INSERT INTO reviews (product_id, user_id, rating, comment, created_at)
SELECT
    (random() * 49999 + 1)::INTEGER,   -- product_id 1〜50000
    (random() * 9999 + 1)::INTEGER,    -- user_id 1〜10000
    (random() * 4 + 1)::INTEGER,       -- rating 1〜5
    CASE (gs % 5)
        WHEN 0 THEN '非常に満足しています。品質が高く、コスパも良いです。'
        WHEN 1 THEN '普通の商品です。可もなく不可もなし。'
        WHEN 2 THEN '思ったより良かったです。また購入したいと思います。'
        WHEN 3 THEN '少し期待外れでしたが、使えます。'
        ELSE '素晴らしい商品！友人にも勧めました。'
    END,
    NOW() - (random() * INTERVAL '365 days')
FROM generate_series(1, 80000) AS gs;

COMMIT;

-- ============================================================
-- 統計情報を更新（クエリプランナーが正確なコスト計算をできるよう）
-- ============================================================
ANALYZE;
