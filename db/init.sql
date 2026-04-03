-- ============================================================
-- init.sql : スキーマ定義
--
-- 【意図的な問題点】
--   - 外部キー列にインデックスが存在しない
--     → JOINやWHERE句でSeq Scanが多発
--   - テキスト検索用のインデックスなし
--   - 日付範囲検索用のインデックスなし
--   - statusカラムにインデックスなし
--
-- Chapter2 でこれらを学習者自身が発見・追加する
-- ============================================================

-- pg_stat_statements 拡張を有効化
-- （Chapter1 でクエリ統計を確認するために必要）
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- ────────────────────────────────────────────────────────────
-- categories
-- ────────────────────────────────────────────────────────────
CREATE TABLE categories (
    id         SERIAL PRIMARY KEY,
    name       VARCHAR(100) NOT NULL,
    parent_id  INTEGER REFERENCES categories(id)
    -- BAD: parent_id にインデックスなし
    --      サブカテゴリ取得クエリが遅くなる
);

-- ────────────────────────────────────────────────────────────
-- users
-- ────────────────────────────────────────────────────────────
CREATE TABLE users (
    id         SERIAL PRIMARY KEY,
    name       VARCHAR(100) NOT NULL,
    email      VARCHAR(255) UNIQUE NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

-- ────────────────────────────────────────────────────────────
-- products
-- ────────────────────────────────────────────────────────────
CREATE TABLE products (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    description TEXT,
    price       DECIMAL(10, 2) NOT NULL,
    category_id INTEGER REFERENCES categories(id),
    stock       INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
    -- BAD: category_id にインデックスなし
    --      → カテゴリ別商品一覧で全件スキャン
    -- BAD: price, created_at にインデックスなし
    --      → 価格絞り込み・新着順ソートが遅い
    -- BAD: name に全文検索インデックスなし
    --      → LIKE '%keyword%' で Seq Scan
);

-- ────────────────────────────────────────────────────────────
-- orders
-- ────────────────────────────────────────────────────────────
CREATE TABLE orders (
    id           SERIAL PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    status       VARCHAR(50) NOT NULL DEFAULT 'pending',
    total_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    created_at   TIMESTAMP NOT NULL DEFAULT NOW()
    -- BAD: user_id にインデックスなし
    --      → ユーザー別注文一覧が遅い
    -- BAD: status にインデックスなし
    --      → ステータス別集計が全件スキャン
    -- BAD: created_at にインデックスなし
    --      → 日付範囲検索が遅い
);

-- ────────────────────────────────────────────────────────────
-- order_items
-- ────────────────────────────────────────────────────────────
CREATE TABLE order_items (
    id         SERIAL PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL,
    unit_price DECIMAL(10, 2) NOT NULL
    -- BAD: order_id, product_id 両方にインデックスなし
    --      → 注文明細取得・商品別売上集計が遅い
);

-- ────────────────────────────────────────────────────────────
-- reviews
-- ────────────────────────────────────────────────────────────
CREATE TABLE reviews (
    id         SERIAL PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    user_id    INTEGER NOT NULL REFERENCES users(id),
    rating     INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment    TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
    -- BAD: product_id, user_id にインデックスなし
    --      → 商品別レビュー取得が全件スキャン
);

-- ============================================================
-- ビュー：ベンチマーク用（Chapter1 のクエリ確認に使用）
-- ============================================================
CREATE OR REPLACE VIEW v_product_summary AS
SELECT
    p.id,
    p.name,
    p.price,
    p.stock,
    c.name AS category_name,
    COUNT(r.id) AS review_count,
    AVG(r.rating) AS avg_rating
FROM products p
LEFT JOIN categories c ON c.id = p.category_id
LEFT JOIN reviews r ON r.product_id = p.id
GROUP BY p.id, p.name, p.price, p.stock, c.name;
