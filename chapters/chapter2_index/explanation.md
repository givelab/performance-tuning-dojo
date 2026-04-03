# インデックス設計の深掘り解説

## なぜそのインデックスか？ — 判断フレームワーク

### 1. カーディナリティとインデックス効果の関係

**カーディナリティ** = そのカラムに存在するユニーク値の数

```
高カーディナリティ: user_id (10,000種類)  → インデックス効果◎
中カーディナリティ: category_id (50種類)  → インデックス効果○
低カーディナリティ: status (5種類)        → 単独では効果△
```

なぜカーディナリティが重要か？

```
status = 'pending' で絞り込むと:
  全件: 100,000件
  絞り込み後: 約20,000件（1/5）

→ 20,000件をインデックス経由で取得するより
  全件スキャンの方が速い場合もある！（閾値は約5〜10%）
```

PostgreSQL のクエリプランナーは統計情報からこれを自動判断します。

---

### 2. 複合インデックスの列順の決め方

#### 鉄則: **等値条件(=) → 範囲条件(>, <, BETWEEN) → ソート(ORDER BY)**

```sql
-- クエリ例
SELECT * FROM orders
WHERE user_id = 42          -- 等値条件
  AND status = 'shipped'    -- 等値条件
  AND created_at > '2024-01-01'  -- 範囲条件
ORDER BY created_at DESC;

-- 最適なインデックス
CREATE INDEX ON orders(user_id, status, created_at DESC);
--                      ↑等値      ↑等値   ↑範囲+ソート
```

#### なぜこの順番か？

インデックスはソート済みのBTreeで保存されます：

```
user_id=42, status='delivered', created_at=2024-12-31
user_id=42, status='delivered', created_at=2024-12-30  ← ここから
user_id=42, status='shipped',   created_at=2024-11-15
user_id=42, status='shipped',   created_at=2024-11-10  ← ここまで
user_id=43, status='pending',   created_at=2024-12-01
```

最初の列で大きく絞り込み、次の列でさらに絞り込む。  
途中に範囲条件が入ると、その後の列は**ソートには使えない**。

---

### 3. カバリングインデックス（Index Only Scan）

通常のインデックスは「どの行か」を示すポインタのみを持ちます。

```
通常の Index Scan:
  1. インデックスで条件に合う行のポインタを取得
  2. テーブル本体（Heap）にアクセスして実際のデータを取得  ← I/O発生

Index Only Scan（カバリングインデックス）:
  1. インデックスだけで必要なデータを取得
  2. テーブル本体へのアクセス不要  ← I/O削減！
```

実装方法:

```sql
-- INCLUDE 句で「読み取るカラム」をインデックスに追加
CREATE INDEX idx_products_category_covering
    ON products(category_id, price)        -- 検索・ソート条件
    INCLUDE (id, name, stock);             -- SELECT で取得するカラム

-- このクエリが Index Only Scan になる
SELECT id, name, price, stock
FROM products
WHERE category_id = 5
ORDER BY price;
```

**注意**: INCLUDE の列は WHERE や ORDER BY には使えない

---

### 4. インデックスのデメリット（トレードオフ）

インデックスはタダではありません：

| 操作 | インデックスなし | インデックスあり |
|------|--------------|--------------|
| SELECT (条件付き) | 遅い（Seq Scan）| 速い（Index Scan）|
| INSERT | 速い | 遅い（インデックス更新コスト）|
| UPDATE | 速い | 遅い（インデックス更新コスト）|
| DELETE | 速い | 遅い（インデックス更新コスト）|
| ディスク使用量 | 少ない | 多い |

**実際に確認してみよう**:

```sql
-- インデックスなしの INSERT 時間を計測
EXPLAIN ANALYZE
INSERT INTO products (name, description, price, category_id, stock)
VALUES ('test', 'test', 100, 1, 10);

-- インデックス追加後に同じクエリを実行して比較
```

---

### 5. インデックスの膨張（Bloat）

PostgreSQL では UPDATE/DELETE でもインデックスに「死んだエントリ」が残ります。

```sql
-- インデックスの膨張を確認
SELECT
    indexrelname,
    pg_size_pretty(pg_relation_size(indexrelid)) AS index_size,
    idx_scan,
    idx_tup_read
FROM pg_stat_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC;
```

定期的な `VACUUM ANALYZE` が重要です。

---

## このシステムでの判断まとめ

| インデックス | 理由 | 期待効果 |
|-------------|------|---------|
| `products(category_id)` | カテゴリ別一覧の主要アクセスパターン | Seq Scan → Index Scan |
| `products(category_id, price) INCLUDE(id,name,stock)` | 商品一覧の完全カバリング | Index Only Scan |
| `orders(user_id, created_at DESC)` | ユーザー別注文一覧 + 日付ソート | Nested Loop 排除 |
| `orders(status, created_at DESC)` | ステータス別管理クエリ | フィルタ効率化 |
| `orders(created_at DESC)` | 全体の時系列集計 | 範囲検索高速化 |
| `order_items(order_id)` | 外部キー・結合で必須 | Hash Join → Index Scan |
| `order_items(product_id)` | 商品別売上集計で使用 | 集計クエリ高速化 |
| `reviews(product_id)` | 商品詳細のレビュー統計 | N+1 解消後も必要 |
