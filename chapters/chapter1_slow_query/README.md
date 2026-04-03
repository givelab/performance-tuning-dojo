# Chapter 1: 現状把握 — 遅いクエリを発見する

## このChapterのゴール

- `pg_stat_statements` でアプリ全体のクエリ統計を把握できる
- `EXPLAIN ANALYZE` の出力を読んで、ボトルネックを特定できる
- 「どこが遅いか」を**数値と実行計画**で説明できる

---

## 環境起動

```bash
# まず全サービスを起動
docker-compose up --build -d

# 起動確認（全て healthy になるまで待つ）
docker-compose ps

# フロントエンド: http://localhost:3000
# API:           http://localhost:8000/docs
# DB:            localhost:5432 (user: dojo, pass: dojo_pass, db: dojo_db)
```

---

## Step 1: まず触ってみる（遅さを体感する）

ブラウザで `http://localhost:3000` を開き、以下を試してください：

1. **商品一覧**ページを開く → 応答時間（右上）を確認
2. **注文一覧**タブを開く → さらに遅い？
3. **クエリ統計**タブを開く → 上位クエリを確認

> 💡 応答時間が 500ms〜数秒かかっているはず。なぜ遅いのかを次のステップで調べます。

---

## Step 2: pg_stat_statements でクエリ統計を確認

```bash
# PostgreSQL に接続
docker exec -it dojo_postgres psql -U dojo -d dojo_db
```

```sql
-- 上位10件の遅いクエリを確認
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

**確認ポイント**:
- `mean_ms` が高いクエリ → 1回の実行が遅い
- `calls` が異常に多いクエリ → N+1 の可能性

> `find_slow_queries.sql` に演習用クエリをまとめています。

---

## Step 3: EXPLAIN ANALYZE の読み方

`EXPLAIN ANALYZE` は「クエリをどう実行したか」を詳細に表示します。

```sql
EXPLAIN ANALYZE
SELECT id, name, price
FROM products
WHERE category_id = 1;
```

### 出力の読み方

```
Seq Scan on products  (cost=0.00..2720.00 rows=1068 width=52)
                       ^^^^^^^^^^^^^^^^^^^
                       推定コスト（左：初期コスト、右：総コスト）

  (actual time=0.032..15.234 rows=1068 loops=1)
   ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
   実際の実行時間（ms）

  Filter: (category_id = 1)
  Rows Removed by Filter: 48932
  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  48,932行をスキャンしてから捨てた！ → インデックスで改善できる
```

### 主要キーワード早見表

| キーワード | 意味 | 良い/悪い |
|-----------|------|---------|
| `Seq Scan` | テーブル全件スキャン | ⚠ 大量データでは遅い |
| `Index Scan` | インデックスを使ったスキャン | ✅ 効率的 |
| `Index Only Scan` | インデックスだけで完結 | ✅ 最速 |
| `Hash Join` | ハッシュを使った結合 | ✅ 大量データの結合に適切 |
| `Nested Loop` | ループで結合 | ⚠ 大量データでは遅い |
| `Rows Removed by Filter` | フィルタで捨てた行数 | ⚠ 大きいほど無駄 |
| `loops=20` | この操作が20回繰り返された | ⚠ N+1 の証拠 |

---

## Step 4: 演習問題

以下の演習に取り組んでください（`find_slow_queries.sql` を参照）：

### 演習1: どのAPIエンドポイントが最も遅いか特定する

1. ブラウザで商品一覧・注文一覧を5回ずつ開く
2. `pg_stat_statements` で `mean_ms` 上位5件を確認
3. それぞれ「なぜ遅いか」を一言で説明してみる

### 演習2: N+1 問題を自分の目で確認する

```bash
# API ログを確認（商品一覧1回のリクエストでクエリが何回発行されるか）
docker-compose logs api --tail=100 | grep "SELECT"
```

**問**: 商品20件を返すのに何回クエリが発行されましたか？

<details>
<summary>答えを確認</summary>

**41回**:
- 商品一覧: 1回
- カテゴリ名取得: 20回（商品1件につき1回）
- レビュー統計取得: 20回（商品1件につき1回）

理想は **1〜2回** で済むはず。
</details>

### 演習3: 注文一覧APIの問題を特定する

```sql
-- 注文一覧APIを叩いた後に実行
SELECT calls, total_exec_time, left(query,80)
FROM pg_stat_statements
WHERE query LIKE '%orders%'
ORDER BY total_exec_time DESC;
```

**問**: `SELECT * FROM orders` が全件返している証拠を探してください。

---

## 現在の問題点まとめ（Chapter1終了時点で理解できること）

| 問題 | 影響 | 改善Chapter |
|------|------|------------|
| `category_id` にインデックスなし | カテゴリ絞り込みが全件スキャン | Ch.2 |
| `orders.user_id` にインデックスなし | ユーザー別注文が全件スキャン | Ch.2 |
| 商品一覧でカテゴリ・レビューをN+1取得 | 20件表示 = 41クエリ | Ch.3 |
| 注文一覧で全件取得→アプリ側フィルタ | 毎回10万件をPythonに読み込む | Ch.3 |
| 全データをRedisキャッシュしていない | 同じリクエストでも毎回DB | Ch.4 |

→ **Chapter 2: インデックス設計** に進みましょう！
