# Chapter 4: Redis キャッシュ設計 深掘り解説

## キャッシュ戦略の全体像

```
┌──────────────┐       ┌──────────────┐       ┌──────────────┐
│   クライアント  │──────▶│     API      │──────▶│    Redis     │
└──────────────┘       └──────┬───────┘       └──────────────┘
                              │  (キャッシュミス時のみ)
                              ▼
                       ┌──────────────┐
                       │  PostgreSQL  │
                       └──────────────┘
```

---

## 1. Look-aside（Cache-aside）パターン

このシステムで採用しているパターン。

```python
def get_product(product_id):
    # Step1: キャッシュを確認
    cached = redis.get(f"product:{product_id}")
    if cached:
        return json.loads(cached)  # キャッシュヒット

    # Step2: DB から取得（キャッシュミス時のみ）
    product = db.query("SELECT ... WHERE id = %s", product_id)

    # Step3: キャッシュに保存
    redis.setex(f"product:{product_id}", TTL=300, value=json.dumps(product))

    return product
```

**メリット**:
- 実装がシンプル
- DBが落ちてもキャッシュからある程度サービス継続可能
- 読み取りが多いワークロードに最適

**デメリット**:
- 初回アクセスは必ずDB（コールドスタート）
- キャッシュとDBの不整合期間（TTLまで）が発生しうる

---

## 2. Write-through パターン

書き込み時にDBとキャッシュを同時に更新する。

```python
def update_product(product_id, data):
    # DBを更新
    db.update("UPDATE products SET ... WHERE id = %s", product_id)

    # キャッシュも同時に更新
    new_data = db.get_product(product_id)
    redis.setex(f"product:{product_id}", TTL=300, json.dumps(new_data))
```

**メリット**:
- キャッシュが常に最新（不整合なし）
- 読み取りは常にキャッシュから高速に取得

**デメリット**:
- 書き込み時にDB + Redis の2回操作が必要
- 書き込みが少ないデータには過剰
- 障害時の整合性が複雑

---

## 3. Write-behind（Write-back）パターン

書き込みをキャッシュに行い、非同期でDBに反映する。

```
Client → Redis（即時書き込み） → ... 非同期 ... → PostgreSQL
```

**メリット**: 書き込み応答が最速  
**デメリット**: データロスリスクあり（Redisがクラッシュした場合）  
**適用例**: カート情報、セッション、ページビューカウンター

---

## TTL 設計の考え方

### データの鮮度とアクセス頻度のマトリクス

```
             │  更新頻度 低      │  更新頻度 高
─────────────┼──────────────────┼──────────────────
アクセス頻度 高 │  長いTTL推奨     │  短いTTLまたは
             │  例: カテゴリ(1h) │  キャッシュ不向き
             │  商品詳細(5min)   │  例: 在庫数(10s)
─────────────┼──────────────────┼──────────────────
アクセス頻度 低 │  キャッシュ不要   │  キャッシュ不要
             │  （コスト対効果低）│
```

### このシステムのTTL設定理由

| データ | TTL | 理由 |
|--------|-----|------|
| 商品詳細 | 5分 | 価格・説明はほぼ変わらない。在庫は許容範囲 |
| 商品一覧 | 1分 | 新着商品追加を素早く反映したい |
| カテゴリ | 1時間 | ほぼ変化しない |
| 注文情報 | キャッシュしない | ユーザーごとに異なり更新頻度も高い |

---

## キャッシュキー設計

### 命名規則

```
{entity}:{id}                    # 単一エンティティ
{entity}:list:param1=v1:param2=v2  # 一覧（パラメータ付き）
{entity}:stats                   # 集計値
```

**例**:
```
product:1234
product:1234:reviews
products:list:page=1:limit=20:cat=all
products:list:page=1:limit=20:cat=3
order:stats:user=42
```

### キー設計のポイント

1. **衝突を避ける**: prefix で名前空間を分ける
2. **読み取り可能**: `redis-cli keys *` で一覧したときに意味が分かる
3. **一括削除しやすい**: パターン削除できる構造にする

---

## キャッシュヒット率の確認

```bash
# Redis の統計情報を確認
docker exec -it dojo_redis redis-cli info stats | grep hit

# 出力例:
# keyspace_hits:1523      ← キャッシュヒット数
# keyspace_misses:47      ← キャッシュミス数

# ヒット率の計算
# ヒット率 = hits / (hits + misses) × 100
# = 1523 / (1523 + 47) × 100 ≈ 97%
```

**目安**:
- 90%以上: 優秀
- 70-90%: 改善の余地あり（TTL見直し、キャッシュ対象の拡大）
- 70%未満: キャッシュ効果が薄い（設計を見直す）

---

## キャッシュスタンピード（Thundering Herd）問題

TTL切れ直後に大量リクエストが来ると、全て DB に流れる問題。

```python
# 対策1: TTL にランダムなジッターを加える
import random
ttl = 300 + random.randint(-30, 30)  # 270〜330秒
redis.setex(key, ttl, value)

# 対策2: 確率的早期更新（Probabilistic Early Expiration）
# TTL の残り時間が少ないとき、確率的に早めに更新
```

---

## Redisをキャッシュ以外で使う

このシステムでの応用例：

```python
# レート制限（API の過剰アクセス防止）
def check_rate_limit(user_id: int) -> bool:
    key = f"rate_limit:{user_id}"
    count = redis.incr(key)
    if count == 1:
        redis.expire(key, 60)  # 1分間
    return count <= 100  # 1分間に100回まで

# 分散ロック（在庫の二重購入防止）
def reserve_stock(product_id: int) -> bool:
    lock_key = f"lock:product:{product_id}"
    acquired = redis.set(lock_key, 1, ex=10, nx=True)  # NX: 存在しない場合のみ
    return acquired is not None
```
