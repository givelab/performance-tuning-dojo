# Chapter 4: Redis キャッシュ設計

## このChapterのゴール

- Look-aside パターンを自分で実装できる
- TTL をデータの更新頻度とアクセス頻度から設計できる
- キャッシュ無効化のタイミングと方法を説明できる
- `redis-cli info` でヒット率を確認できる

---

## 前提確認

Chapter 2（インデックス追加）と Chapter 3（N+1解消）が完了していること。

```bash
# Redis が起動していることを確認
docker exec -it dojo_redis redis-cli ping
# → PONG が返ればOK

# 現在のキャッシュ状況を確認（まだ空のはず）
docker exec -it dojo_redis redis-cli keys "*"
```

---

## Step 1: キャッシュなしの状態で計測

```bash
# 同じ商品詳細を10回連続でアクセス
for i in {1..10}; do
  time curl -s http://localhost:8000/api/products/1000 > /dev/null
done
```

→ 毎回同じ時間がかかる（DBに毎回アクセス）

---

## Step 2: Look-aside キャッシュを実装する

`app/api/routers/products.py` の `get_product` 関数に以下を追加：

```python
import redis as redis_lib
import json, os

redis_client = redis_lib.from_url(
    os.getenv("REDIS_URL", "redis://redis:6379/0"),
    decode_responses=True
)

@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    cache_key = f"product:{product_id}"

    # 1. キャッシュを確認
    cached = redis_client.get(cache_key)
    if cached:
        return json.loads(cached)  # ヒット

    # 2. DBから取得（ミス時のみ）
    ... （既存のDB処理）

    # 3. キャッシュに保存（TTL: 5分）
    redis_client.setex(cache_key, 300, json.dumps(result))
    return result
```

完成例は `after/products.py` を参照してください。

---

## Step 3: 改善効果を確認

```bash
# キャッシュ実装後に同じ商品を10回アクセス
for i in {1..10}; do
  time curl -s http://localhost:8000/api/products/1000 > /dev/null
done
# → 2回目以降が大幅に速くなるはず
```

```bash
# Redis にキャッシュが保存されたか確認
docker exec -it dojo_redis redis-cli keys "product:*"

# キャッシュの内容を確認
docker exec -it dojo_redis redis-cli get "product:1000"

# TTL を確認
docker exec -it dojo_redis redis-cli ttl "product:1000"
```

---

## Step 4: ヒット率を確認する

```bash
# 統計情報を確認
docker exec -it dojo_redis redis-cli info stats | grep -E "keyspace_(hits|misses)"

# 例:
# keyspace_hits:45
# keyspace_misses:5
# → ヒット率: 45 / (45+5) = 90%
```

---

## Step 5: キャッシュ無効化を実装する

商品が更新されたとき、古いキャッシュを削除しなければなりません。

```python
@router.put("/{product_id}/stock")
def update_stock(product_id: int, stock: int, request: Request):
    # DB更新
    ...

    # キャッシュ削除
    redis_client.delete(f"product:{product_id}")
    return {"ok": True}
```

**動作確認**:
```bash
# まず商品を取得（キャッシュに保存される）
curl http://localhost:8000/api/products/1000

# 在庫を更新（キャッシュが削除される）
curl -X PUT "http://localhost:8000/api/products/1000/stock?stock=999"

# 再度取得（キャッシュミス → DBから取得）
curl http://localhost:8000/api/products/1000
```

---

## Step 6: Write-through vs Look-aside の判断

| シナリオ | 推奨パターン |
|----------|-------------|
| 読み取りが多く書き込みが少ない | Look-aside |
| 常に最新データが必要 | Write-through |
| 書き込みレイテンシを最小化したい | Write-behind（注意が必要）|
| ユーザーセッション | Look-aside（TTL短め）|

---

## 詳細解説

- キャッシュ戦略パターンの比較 → `explanation.md`
- TTL設計のマトリクス → `explanation.md`
- キャッシュスタンピード対策 → `explanation.md`

---

## 次のChapter

全ての改善（インデックス + N+1解消 + Redisキャッシュ）を組み合わせ、  
**Chapter 5: ベンチマーク** で改善前後の数値を比較しましょう！
