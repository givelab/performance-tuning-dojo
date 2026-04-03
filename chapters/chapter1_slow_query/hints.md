# Chapter 1 ヒント集

## ヒント1: EXPLAIN ANALYZE の読み方

```
Seq Scan on products  (cost=0.00..2845.00 rows=50000 width=... actual time=0.01..18.5 rows=50000 loops=1)
  Filter: (category_id = 1)
  Rows Removed by Filter: 48932
```

### 見るべきポイント

| キーワード | 意味 |
|-----------|------|
| `Seq Scan` | **全行スキャン**。インデックスが使われていない証拠 |
| `Index Scan` | インデックスを使った効率的なスキャン |
| `Index Only Scan` | インデックスだけで完結（テーブルアクセス不要）|
| `cost=0.00..2845.00` | 推定コスト（右側が総コスト）|
| `actual time=0.01..18.5` | 実際の実行時間（ms）|
| `rows=50000` | 推定行数 |
| `Rows Removed by Filter: 48932` | **フィルタで捨てた行数** → これが大きいほど無駄が多い |
| `loops=1` | この操作が何回繰り返されたか（N+1で大きくなる） |

---

## ヒント2: N+1 問題の見つけ方

ログに同じようなクエリが大量に出ていたら N+1 の証拠：

```
[INFO] SELECT name FROM categories WHERE id = 1
[INFO] SELECT name FROM categories WHERE id = 2
[INFO] SELECT name FROM categories WHERE id = 1  ← 同じ ID が何度も！
[INFO] SELECT name FROM categories WHERE id = 5
...（20回繰り返し）
```

`pg_stat_statements` で確認：

```sql
SELECT calls, mean_exec_time, query
FROM pg_stat_statements
WHERE query LIKE '%categories%'
ORDER BY calls DESC;
-- calls が商品件数に比例して増えていたら N+1
```

---

## ヒント3: どのクエリが問題か特定する

商品一覧 API (`GET /api/products/`) を1回叩いた後に：

```sql
-- 呼び出し回数が多いクエリを探す
SELECT calls, round(mean_exec_time::numeric,2) AS mean_ms, left(query,80)
FROM pg_stat_statements
WHERE calls > 5
ORDER BY calls DESC
LIMIT 20;
```

→ `calls` が 20 前後のクエリが N+1 の犯人

---

## ヒント4: 注文一覧の問題を確認する

```sql
-- orders テーブルの件数を確認
SELECT COUNT(*) FROM orders;
-- → 100,000 件！

-- API が返しているデータ量を確認
-- ブラウザの開発ツール → Network タブ → orders API のレスポンスサイズ
-- → 数MB のデータが転送されているはず
```

---

## ヒント5: インデックスの有無を確認する

```sql
-- 外部キー列にインデックスがないことを確認
SELECT
    tc.table_name,
    kcu.column_name,
    (
        SELECT COUNT(*)
        FROM pg_indexes
        WHERE tablename = tc.table_name
          AND indexdef LIKE '%' || kcu.column_name || '%'
    ) AS index_count
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON tc.constraint_name = kcu.constraint_name
WHERE tc.constraint_type = 'FOREIGN KEY'
  AND tc.table_schema = 'public';

-- → index_count = 0 が問題のある列
```
