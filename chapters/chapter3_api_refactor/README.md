# Chapter 3: APIリファクタ — N+1 問題の発見と解消

## このChapterのゴール

- アプリログと pg_stat_statements で N+1 問題を「見える化」できる
- JOIN / IN句 / サブクエリの使い分けを説明できる
- OFFSET ページネーションの問題点とカーソル方式への改善ができる
- アプリ側フィルタリングをDB側に移動できる

---

## Step 1: N+1 問題を見える化する

### ログでクエリ数を確認

```bash
# API コンテナのログをリアルタイムで見る
docker-compose logs -f api

# 別ターミナルで商品一覧を叩く
curl http://localhost:8000/api/products/?limit=20

# ログに SELECT が何回出るか数える
docker-compose logs api --tail=200 | grep "SELECT" | wc -l
```

### pg_stat_statements で確認

```sql
-- pg_stat_statements をリセット（クリーンな状態で計測）
SELECT pg_stat_statements_reset();

-- 商品一覧を1回叩く
-- → ブラウザで http://localhost:3000 を開いて商品一覧を表示

-- 発行されたクエリの種類と回数を確認
SELECT calls, left(query, 80) AS query
FROM pg_stat_statements
WHERE calls > 1
ORDER BY calls DESC;
-- → categories へのクエリが 20回、reviews が 20回出ているはず
```

---

## Step 2: 改善を実装する

`app/api/routers/products.py` を `after/products.py` を参考に改善してください。

### 改善のポイント

#### N+1 その1: カテゴリ名の取得

```python
# BAD: ループ内でクエリ
for product in products:
    cur.execute("SELECT name FROM categories WHERE id = %s", (product["category_id"],))
    category = cur.fetchone()

# GOOD: JOIN で一緒に取得
cur.execute("""
    SELECT p.id, p.name, p.price, p.stock, c.name AS category_name
    FROM products p
    LEFT JOIN categories c ON c.id = p.category_id
    LIMIT %s OFFSET %s
""", (limit, offset))
```

#### N+1 その2: レビュー統計の取得

```python
# BAD: ループ内でクエリ
for product in products:
    cur.execute("SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = %s", (product["id"],))

# GOOD: GROUP BY で集計
cur.execute("""
    SELECT
        p.id, p.name,
        COALESCE(AVG(r.rating), 0) AS avg_rating,
        COUNT(r.id) AS review_count
    FROM products p
    LEFT JOIN reviews r ON r.product_id = p.id
    GROUP BY p.id, p.name
    LIMIT %s
""", (limit,))
```

---

## Step 3: 注文一覧の改善

`app/api/routers/orders.py` も改善してください。

```python
# BAD: 全件取得してPythonでフィルタ
cur.execute("SELECT * FROM orders")
all_orders = cur.fetchall()
filtered = [o for o in all_orders if o["status"] == status]

# GOOD: DB側でフィルタ
params = []
where = []
if status:
    where.append("status = %s")
    params.append(status)
if user_id:
    where.append("user_id = %s")
    params.append(user_id)

where_sql = "WHERE " + " AND ".join(where) if where else ""
cur.execute(f"""
    SELECT id, user_id, status, total_amount, created_at
    FROM orders
    {where_sql}
    ORDER BY created_at DESC
    LIMIT %s OFFSET %s
""", params + [limit, offset])
```

---

## Step 4: 改善効果を確認する

```sql
-- pg_stat_statements をリセット
SELECT pg_stat_statements_reset();

-- 改善後の products.py で商品一覧を取得
-- curl http://localhost:8000/api/products/

-- クエリ数を確認
SELECT COUNT(*) FROM pg_stat_statements
WHERE query NOT LIKE '%pg_stat_statements%';
-- → 1〜2件になっているはず（改善前は 41件）
```

---

## 詳細解説

`explanation.md` に以下の内容をまとめています：
- N+1 問題の概念図
- JOIN vs IN句 vs 相関サブクエリの使い分け
- OFFSET vs カーソルページネーションの詳細比較
- 改善効果の数値比較

---

## 次のChapter

クエリを最適化しても、同じデータを何度もDBから取得するのは無駄です。  
**Chapter 4: Redisキャッシュ** で繰り返しアクセスをキャッシュしましょう。
