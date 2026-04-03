# Chapter 3: APIリファクタ 深掘り解説

## N+1 問題とは何か

### 概念図

```
【改善前: N+1 問題あり】
┌─────────────────────────────────────────┐
│ リクエスト: GET /api/products/?limit=20  │
└───────────────────┬─────────────────────┘
                    │
         ┌──────────▼──────────┐
         │ クエリ①              │
         │ SELECT * FROM       │
         │ products LIMIT 20   │ → 20件取得
         └──────────┬──────────┘
                    │
    ┌───────────────▼───────────────────────┐
    │ for product in products:              │
    │   ┌────────────────────────────────┐  │
    │   │ クエリ② (×20回)               │  │
    │   │ SELECT name FROM categories   │  │
    │   │ WHERE id = {product.cat_id}   │  │
    │   └────────────────────────────────┘  │
    │   ┌────────────────────────────────┐  │
    │   │ クエリ③ (×20回)               │  │
    │   │ SELECT AVG(rating) FROM       │  │
    │   │ reviews WHERE product_id = N  │  │
    │   └────────────────────────────────┘  │
    └───────────────────────────────────────┘

合計: 1 + 20 + 20 = 41クエリ ← N+1 問題！
```

```
【改善後: JOIN で1クエリ】
┌─────────────────────────────────────────┐
│ リクエスト: GET /api/products/?limit=20  │
└───────────────────┬─────────────────────┘
                    │
         ┌──────────▼──────────────────────┐
         │ クエリ①（これだけ）              │
         │ SELECT p.*, c.name,             │
         │        AVG(r.rating), COUNT(r)  │
         │ FROM products p                 │
         │ LEFT JOIN categories c ON ...   │
         │ LEFT JOIN reviews r ON ...      │
         │ GROUP BY p.id, c.name           │
         │ LIMIT 20                        │
         └─────────────────────────────────┘

合計: 1クエリ ← 41クエリ → 1クエリ！
```

---

## JOIN パターンの比較

### パターン1: JOIN（推奨）

```sql
SELECT p.id, p.name, c.name AS category_name
FROM products p
LEFT JOIN categories c ON c.id = p.category_id
WHERE p.category_id = 3
LIMIT 20;
```

**メリット**: DBで全て処理。1往復で完結。  
**デメリット**: JOIN条件を間違えると結果が崩れる（カーテシアン積に注意）

### パターン2: IN 句でバッチ取得

```sql
-- まず商品IDを取得
product_ids = [1, 2, 3, ..., 20]

-- 次にカテゴリを一括取得
SELECT id, name FROM categories
WHERE id = ANY(%s);
-- → Python側でIDをキーにしたdictにマッピング
```

**メリット**: シンプルで理解しやすい  
**デメリット**: 2クエリ必要。ID数が多いとIN句が巨大になる

### パターン3: サブクエリ

```sql
SELECT
    p.id,
    p.name,
    (SELECT name FROM categories WHERE id = p.category_id) AS category_name
FROM products p
LIMIT 20;
-- → これも N+1 と同等！相関サブクエリは基本NG
```

**注意**: 相関サブクエリは N+1 と同じ問題を引き起こす

---

## OFFSET ページネーション vs カーソルページネーション

### OFFSET の問題

```sql
-- page=1: 先頭から20件
SELECT * FROM products ORDER BY id LIMIT 20 OFFSET 0;

-- page=1000: 先頭から20,000件スキャン → 20件返す
SELECT * FROM products ORDER BY id LIMIT 20 OFFSET 19980;
```

**問題点**:
- ページ番号が増えるほどスキャン量が増加（O(N)）
- データが追加・削除されると同じ行が重複したり欠落したりする

### カーソルページネーション

```sql
-- 初回: 最初の20件を取得
SELECT * FROM products ORDER BY id DESC LIMIT 20;
-- → 最後のID: 50000 をクライアントに返す

-- 次ページ: 前回の最後のID以降を取得
SELECT * FROM products WHERE id < 50000 ORDER BY id DESC LIMIT 20;
-- → 最後のID: 49980 をクライアントに返す
```

**メリット**:
- インデックスで `id < N` を効率的に検索
- 常に一定速度（O(1)）
- データの追加・削除に強い

**デメリット**:
- ページ番号での直接ジャンプができない
- ソート順がユニークな値でないと重複が発生する可能性

---

## 注文一覧の改善ポイント

### 改善前の問題

```python
# BAD: 全件取得してPythonでフィルタ
cur.execute("SELECT * FROM orders ORDER BY created_at DESC")
all_orders = cur.fetchall()  # 10万件を全部メモリに!

# BAD: Pythonでフィルタリング
filtered = [o for o in all_orders if o["user_id"] == user_id]
```

### 改善後

```python
# GOOD: WHERE句でDBが絞り込む
cur.execute("""
    SELECT
        o.id, o.status, o.total_amount, o.created_at,
        COUNT(oi.id) AS item_count
    FROM orders o
    LEFT JOIN order_items oi ON oi.order_id = o.id
    WHERE o.user_id = %s
    GROUP BY o.id, o.status, o.total_amount, o.created_at
    ORDER BY o.created_at DESC
    LIMIT %s OFFSET %s
""", (user_id, limit, offset))
```

**効果**: 10万件 → 数件のみ取得（インデックス使用時）

---

## 改善効果の数値比較

| 指標 | 改善前 | 改善後 |
|------|--------|--------|
| クエリ数（商品一覧20件）| 41回 | 1回 |
| 応答時間（推定）| 500ms〜2s | 20〜50ms |
| 転送データ量（注文一覧）| 数十MB | 数KB |
| メモリ使用量（注文一覧）| 100万件分 | ページ分のみ |
