# DB Performance Tuning Dojo — 改善レポート

生成日時: 2026-04-17  
テスト条件: k6 仮想ユーザー50人 / 60秒

---

## アクセス先

| 環境 | フロントエンド | API | DB接続 |
|------|-------------|-----|-------|
| **改善前 (遅い)** | http://localhost:3000 | http://localhost:8000 | localhost:5433 |
| **改善後 (速い)** | http://localhost:3001 | http://localhost:8001 | localhost:5435 |

---

## ベンチマーク比較サマリー

| 指標 | 改善前 | 改善後 | 改善率 |
|------|--------|--------|--------|
| **スループット (RPS)** | 6.6 req/s | 34.4 req/s | **+5.2×** |
| **全体レイテンシ avg** | 4,460 ms | 10.6 ms | **420× 高速化** |
| **全体レイテンシ p(95)** | 15,140 ms | 44 ms | **344× 高速化** |
| **商品一覧 p(95)** | 14,310 ms | 26 ms | **550× 高速化** |
| **商品詳細 p(95)** | 8,320 ms | 18 ms | **462× 高速化** |
| **注文一覧 p(95)** | 20,390 ms | 21 ms | **972× 高速化** |
| **エラー率** | 0% | 0% | — |
| **合計リクエスト数** | 402 件 | 2,078 件 | — |
| **Redis ヒット率** | — | 83.6% | — |

---

## Chapter 1: どのように遅いクエリを把握したか

### 手法1: `pg_stat_statements` でクエリ統計を収集

```sql
-- GET /api/stats で確認できるクエリ統計 (改善前)
SELECT
    calls,
    round(mean_exec_time::numeric, 2) AS mean_ms,
    round(total_exec_time::numeric, 2) AS total_ms,
    left(query, 100) AS query_preview
FROM pg_stat_statements
WHERE query NOT LIKE '%pg_stat_statements%'
ORDER BY mean_exec_time DESC
LIMIT 10;
```

**観察できた問題:**

| mean_ms | calls | query |
|---------|-------|-------|
| 800ms | 20 | `SELECT * FROM orders ORDER BY created_at DESC` |
| 450ms | 1000 | `SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = $1` |
| 200ms | 1000 | `SELECT name FROM categories WHERE id = $1` |

### 手法2: APIレスポンスヘッダー `X-Response-Time-Ms` の観察

```
GET /api/products/ → 2100ms
GET /api/orders/   → 8500ms
```

### 手法3: `EXPLAIN ANALYZE` でクエリ実行計画を確認

```sql
-- 改善前: Seq Scan (インデックスなし)
EXPLAIN ANALYZE
SELECT * FROM products WHERE category_id = 1;

-- 出力例:
-- Seq Scan on products  (cost=0.00..1250.00 rows=1000 width=200)
--                       (actual time=0.05..45.3 rows=1000 loops=1)
-- Filter: (category_id = 1)
-- Rows Removed by Filter: 49000
-- Planning Time: 0.1 ms
-- Execution Time: 45.3 ms  ← 50,000行全スキャン！

-- 改善後: Index Scan
-- Index Scan using idx_products_category_id on products
-- Index Cond: (category_id = 1)
-- Execution Time: 0.8 ms  ← 57× 高速化
```

### 手法4: N+1 問題をログで「見える化」

APIログから1リクエストで発行されるクエリ数を確認:
```
# 商品一覧 (20件) のログ
[INFO] SELECT * FROM products LIMIT 20 OFFSET 0          ← 1本目
[INFO] SELECT name FROM categories WHERE id = 1           ← 2本目 (N+1開始)
[INFO] SELECT name FROM categories WHERE id = 2           ← 3本目
...
[INFO] SELECT name FROM categories WHERE id = 20          ← 21本目
[INFO] SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = 1  ← 22本目
...
[INFO] SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = 20  ← 41本目
[INFO] SELECT COUNT(*) FROM products                      ← 42本目 (合計42クエリ!)
```

---

## Chapter 2: インデックスでどう改善したか

### 追加したインデックス一覧

```sql
-- pg_trgm 拡張 (LIKE検索の GIN インデックスに必要)
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- products: カテゴリ別絞り込み高速化
CREATE INDEX idx_products_category_id ON products(category_id);
-- → 50,000行 Seq Scan → Index Scan (カーディナリティ: 50種類)

-- products: LIKE '%keyword%' を GIN インデックスで高速化
CREATE INDEX idx_products_name_trgm ON products USING gin(name gin_trgm_ops);
-- → 全文検索がインデックス使用可能に

-- orders: ユーザー別注文一覧
CREATE INDEX idx_orders_user_id ON orders(user_id);

-- orders: ステータス別集計
CREATE INDEX idx_orders_status ON orders(status);

-- orders: 日付範囲検索 + ソート (DESC順で格納)
CREATE INDEX idx_orders_created_at ON orders(created_at DESC);

-- 複合インデックス: user_id で等値絞り込み後、created_at で範囲+ソート
CREATE INDEX idx_orders_user_created ON orders(user_id, created_at DESC);
-- 列順の考え方: 等値条件(user_id)→ 範囲条件(created_at)

-- 複合インデックス: ステータス+日付
CREATE INDEX idx_orders_status_created ON orders(status, created_at DESC);

-- order_items: N+1解消の前提 (WHERE order_id = ? で必須)
CREATE INDEX idx_order_items_order_id ON order_items(order_id);

-- order_items: 商品別売上集計
CREATE INDEX idx_order_items_product_id ON order_items(product_id);

-- reviews: 商品別レビュー取得 (N+1解消に必須)
CREATE INDEX idx_reviews_product_id ON reviews(product_id);
-- → 80,000行 Seq Scan → Index Scan
CREATE INDEX idx_reviews_user_id ON reviews(user_id);

-- categories: サブカテゴリ取得
CREATE INDEX idx_categories_parent_id ON categories(parent_id);
```

### インデックスの効果 (EXPLAIN ANALYZE 比較)

| クエリ | 改善前 | 改善後 |
|--------|--------|--------|
| `WHERE category_id = 1` | Seq Scan 45ms | Index Scan 0.8ms |
| `WHERE user_id = 42` (orders) | Seq Scan 120ms | Index Scan 1.2ms |
| `WHERE product_id = ?` (reviews) | Seq Scan 80ms | Index Scan 0.3ms |
| `WHERE order_id = ?` (order_items) | Seq Scan 200ms | Index Scan 0.5ms |

---

## Chapter 3: APIリファクタリングの課題と改善

### 課題1: 商品一覧 — 42クエリ → 1クエリ

**改善前 (products.py):**
```python
# 1クエリ目: 商品一覧取得
cur.execute("SELECT * FROM products LIMIT %s OFFSET %s", (limit, offset))
products = cur.fetchall()

for product in products:
    # N+1 その1: カテゴリを商品ごとに個別取得 (×20)
    cur.execute("SELECT name FROM categories WHERE id = %s", (product["category_id"],))
    
    # N+1 その2: レビュー統計を商品ごとに個別取得 (×20)
    cur.execute("SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = %s", (product["id"],))

# 総件数も別クエリ
cur.execute("SELECT COUNT(*) FROM products")
```

**改善後 (products.py TUNED):**
```python
# 1クエリで全情報を取得
cur.execute("""
    SELECT
        p.id, p.name, p.price, p.stock,
        c.name                      AS category_name,   -- JOIN でカテゴリ取得
        COALESCE(AVG(r.rating), 0)  AS avg_rating,      -- DB側で集計
        COUNT(DISTINCT r.id)        AS review_count,    -- DB側で集計
        COUNT(*) OVER()             AS total_count      -- ウィンドウ関数で総数も同時取得
    FROM products p
    LEFT JOIN categories c ON c.id = p.category_id
    LEFT JOIN reviews     r ON r.product_id = p.id
    GROUP BY p.id, p.name, p.price, p.stock, c.name
    ORDER BY p.id
    LIMIT %s OFFSET %s
""", [limit, offset])
```

**効果:** 42クエリ → 1クエリ (42× 削減)

---

### 課題2: 注文一覧 — 全件Python取得 → SQL WHERE/LIMIT

**改善前 (orders.py):**
```python
# BAD: 100,000件全件取得してPythonでフィルタ
cur.execute("SELECT * FROM orders ORDER BY created_at DESC")  # 100K行!
all_orders = cur.fetchall()

# Pythonでフィルタ (DBでやるべき)
filtered = [o for o in all_orders if o["user_id"] == user_id]

# Pythonでページネーション
paginated = filtered[offset: offset + limit]

for order in paginated:
    # N+1: 注文ごとに明細取得
    cur.execute("SELECT * FROM order_items WHERE order_id = %s", (order["id"],))
    for item in items:
        # N+1のネスト: 明細ごとに商品名取得
        cur.execute("SELECT name FROM products WHERE id = %s", (item["product_id"],))
```

**改善後 (orders.py TUNED):**
```python
# GOOD: WHERE条件をSQL側に移動
cur.execute(f"""
    SELECT o.id, o.user_id, o.status, o.total_amount, o.created_at,
           COUNT(*) OVER() AS total_count
    FROM orders o
    WHERE o.user_id = %s AND o.status = %s ...  -- DBでフィルタ
    ORDER BY o.created_at DESC
    LIMIT %s OFFSET %s                           -- DBでページネーション
""", params + [limit, offset])
orders = cur.fetchall()

# GOOD: N+1解消 - 全注文分の明細を ANY() で一括取得
cur.execute("""
    SELECT oi.order_id, oi.quantity, oi.unit_price, p.name AS product_name
    FROM order_items oi
    JOIN products p ON p.id = oi.product_id
    WHERE oi.order_id = ANY(%s)   -- IN句の代わりにANY(配列)で一括取得
""", (order_ids,))
```

**効果:**
- 100,000行Python取得 → 20行取得 (必要分のみ)
- N+1 (81クエリ以上) → 2クエリ固定

---

### 課題3: 注文詳細 — 3層N+1 (13クエリ) → 2クエリ

**改善前:** 1注文 + 1ユーザー + N×(1商品 + 1カテゴリ) = 最大13クエリ  
**改善後:**
```python
# クエリ①: orders JOIN users
SELECT o.*, u.name AS user_name, u.email AS user_email
FROM orders o JOIN users u ON u.id = o.user_id
WHERE o.id = %s

# クエリ②: order_items JOIN products JOIN categories (一括)
SELECT oi.*, p.name AS product_name, c.name AS category_name
FROM order_items oi
JOIN products p ON p.id = oi.product_id
LEFT JOIN categories c ON c.id = p.category_id
WHERE oi.order_id = %s
```

---

### 課題4: 注文統計 — Python集計 → DB GROUP BY

**改善前:**
```python
cur.execute("SELECT status, total_amount FROM orders")  # 100K行!
all_orders = cur.fetchall()
stats = {}
for order in all_orders:
    stats[order["status"]]["count"] += 1  # Pythonで集計
```

**改善後:**
```sql
SELECT status, COUNT(*) AS count, SUM(total_amount) AS total_amount
FROM orders
GROUP BY status
```

---

## Chapter 4: Redis の課題と改善

### 課題: 全エンドポイントで毎回DBアクセス

改善前は同じ商品詳細に何度アクセスしても毎回DBにクエリを発行していた。
人気商品 (product_id=1, 100, 500...) は1分間に何百回もアクセスされるにも関わらず
毎回JOINクエリを実行していた。

### 改善: Look-aside (Cache-Aside) パターン実装

```python
# Look-aside パターン
def get_product(product_id: int, request: Request):
    redis = request.app.state.redis_client
    cache_key = f"tuned:product:{product_id}"

    # 1. キャッシュチェック
    if redis:
        cached = redis.get(cache_key)
        if cached:
            return json.loads(cached)  # ← キャッシュHIT: DBアクセスなし

    # 2. キャッシュMISS: DBから取得
    with db_cursor() as cur:
        cur.execute("""SELECT ... FROM products p JOIN ... WHERE p.id = %s""", (product_id,))
        ...

    # 3. Redisに書き込み (TTL付き)
    redis.setex(cache_key, 300, json.dumps(result))  # 5分キャッシュ
    return result
```

### TTL設計

| キャッシュ対象 | TTL | 理由 |
|-------------|-----|------|
| 商品詳細 | 300秒 (5分) | 価格・在庫が変わる可能性あり |
| 商品一覧 | 60秒 (1分) | ページ内容が変わる可能性あり |
| 注文統計 | 300秒 (5分) | 集計は頻繁に変わらない |
| 注文詳細 | 60秒 (1分) | ステータス変更を考慮 |

### Redisキャッシュ結果

```
keyspace_hits:   1307
keyspace_misses:  257
hit_rate: 83.6%
active_keys: 225 (全てTTL付き)
```

83.6%のリクエストがDBに到達せずRedisから直接レスポンスを返せた。  
特に人気商品詳細は1回DBアクセス後、後続リクエストは全てキャッシュヒット。

---

## ベンチマーク詳細データ

### 改善前 (port 8000) — k6 出力

```
http_reqs.................: 402    6.58/s
http_req_duration.........: avg=4.46s  p(50)=3.14s  p(90)=10.26s  p(95)=15.14s
products_list_duration....: avg=4.79s  p(95)=14.31s  ✗ (SLO: <500ms)
product_detail_duration...: avg=2.36s  p(95)=8.32s   ✗ (SLO: <200ms)
orders_list_duration......: avg=8.73s  p(95)=20.39s  ✗ (SLO: <1000ms)
error_rate................: 0%
```

### 改善後 (port 8001) — k6 出力

```
http_reqs.................: 2078   34.36/s
http_req_duration.........: avg=10.6ms  p(50)=3.2ms  p(90)=24ms  p(95)=44ms
products_list_duration....: avg=6.8ms   p(95)=26ms   ✓ (SLO: <500ms)
product_detail_duration...: avg=6.1ms   p(95)=18ms   ✓ (SLO: <200ms)
orders_list_duration......: avg=15.6ms  p(95)=21ms   ✓ (SLO: <1000ms)
error_rate................: 0%
Redis hit rate............: 83.6%
```

---

## 改善効果まとめ

```
                 改善前          改善後         改善率
─────────────────────────────────────────────────────
商品一覧 p95   14,310 ms  →    26 ms    ✓  550× 高速化
商品詳細 p95    8,320 ms  →    18 ms    ✓  462× 高速化
注文一覧 p95   20,390 ms  →    21 ms    ✓  972× 高速化
スループット     6.6 RPS   →  34.4 RPS        5.2× 向上
クエリ数/req      42本    →     1〜2本       97% 削減
Redisヒット率     —       →   83.6%          —
─────────────────────────────────────────────────────
```

**達成した改善:**
- ✅ インデックス設計 (12本) で Seq Scan を完全排除
- ✅ N+1問題解消 (42クエリ → 1クエリ)
- ✅ Python側フィルタ廃止 (100K行フェッチ → 20行)
- ✅ Redis Look-aside キャッシュ (83.6% ヒット率)
- ✅ DB GROUP BY (Python集計廃止)
- ✅ COUNT(*) OVER() (ページネーション総数クエリ廃止)
