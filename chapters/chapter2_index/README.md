# Chapter 2: インデックス設計

## このChapterのゴール

- カーディナリティを元にインデックスの効果を予測できる
- 複合インデックスの列順を理由込みで説明できる
- カバリングインデックスで Index Only Scan を実現できる
- インデックスの書き込みコストを理解したうえでトレードオフを判断できる

---

## 前提確認

Chapter 1 を完了して「どこが遅いか」を把握してから取り組んでください。

```bash
# 現在のインデックス状況を確認（ほぼなし）
docker exec -it dojo_postgres psql -U dojo -d dojo_db -c "
SELECT tablename, indexname FROM pg_indexes
WHERE schemaname = 'public'
ORDER BY tablename;"
```

---

## ハンズオン手順

### Step 1: ベースライン計測

インデックス追加前の実行時間を記録してください：

```sql
-- 計測1: カテゴリ別商品一覧
\timing on
SELECT id, name, price, stock FROM products WHERE category_id = 3 LIMIT 20;

-- 計測2: ユーザー別注文一覧
SELECT id, status, total_amount FROM orders WHERE user_id = 42 ORDER BY created_at DESC;

-- 計測3: 注文明細取得
SELECT * FROM order_items WHERE order_id = 5000;
```

### Step 2: 演習に取り組む

`exercise.sql` を開き、TODO コメントに従ってインデックスを追加してください。

**ルール**: 解答を見る前に必ず自分で考えること！

### Step 3: 解答と比較

`solution.sql` を確認し、自分の解答と比較してください。

### Step 4: 改善効果を確認

```sql
-- インデックス追加後に同じクエリを実行して比較
\timing on
SELECT id, name, price, stock FROM products WHERE category_id = 3 LIMIT 20;
-- → どのくらい速くなりましたか？
```

---

## 詳細解説

インデックス設計の判断軸については `explanation.md` を参照してください。

---

## 次のChapter

インデックスを貼っても N+1 問題は解決しません。  
**Chapter 3: APIリファクタ** でクエリ構造自体を改善しましょう。
