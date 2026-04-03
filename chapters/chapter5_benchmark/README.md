# Chapter 5: 総合ベンチマーク

## このChapterのゴール

- k6 でリアルな負荷テストを実行できる
- p95/p99 レイテンシ・RPS・エラー率を読み解ける
- 改善前後の数値を比較表で提示できる

---

## 事前準備

### k6 のインストール

```bash
# macOS
brew install k6

# Ubuntu/Debian
sudo snap install k6
# または
curl https://github.com/grafana/k6/releases/download/v0.54.0/k6-v0.54.0-linux-amd64.tar.gz -L | tar xvz
sudo mv k6-v0.54.0-linux-amd64/k6 /usr/local/bin/

# Windows (Chocolatey)
choco install k6

# Docker で実行する場合
docker run --rm -i --network host grafana/k6 run - <load_test.js
```

### API の起動確認

```bash
curl http://localhost:8000/health
# → {"api":"ok","db":"ok","redis":"ok"}
```

---

## 自動比較ツールを使う（推奨）

```bash
cd chapters/chapter5_benchmark
chmod +x compare_results.sh
./compare_results.sh
```

スクリプトが以下を自動で行います:
1. 改善前ロードテスト実行
2. 改善の適用を促す
3. 改善後ロードテスト実行
4. 比較レポートの生成

---

## 手動で実行する場合

### Step 1: 改善前テスト

```bash
# DBをリセット（インデックスなし・元のAPIコード）
cd ../../  # プロジェクトルートに移動
./scripts/reset_db.sh

# pg_stat_statements をリセット
docker exec -it dojo_postgres psql -U dojo -d dojo_db \
  -c "SELECT pg_stat_statements_reset();"

# Redis をフラッシュ
docker exec -it dojo_redis redis-cli FLUSHALL

# ロードテスト実行
k6 run --env STAGE=before \
       --out json=chapters/chapter5_benchmark/results/before_results.json \
       chapters/chapter5_benchmark/load_test.js
```

### Step 2: 改善を適用

```bash
# Chapter2: インデックス追加
docker exec -i dojo_postgres psql -U dojo -d dojo_db \
  < chapters/chapter2_index/solution.sql

# Chapter3: N+1解消
cp chapters/chapter3_api_refactor/after/products.py app/api/routers/products.py
# ※ FastAPI は --reload で自動リロードされます

# Chapter4: Redisキャッシュ追加
cp chapters/chapter4_redis/after/products.py app/api/routers/products.py
```

### Step 3: 改善後テスト

```bash
# Redis をフラッシュ（クリーンな状態で計測）
docker exec -it dojo_redis redis-cli FLUSHALL

k6 run --env STAGE=after \
       --out json=chapters/chapter5_benchmark/results/after_results.json \
       chapters/chapter5_benchmark/load_test.js
```

---

## 期待される改善効果

| メトリクス | 改善前（目安）| 改善後（目安）| 改善率 |
|-----------|-------------|-------------|--------|
| 商品一覧 p95 | 2,000ms | 50ms | **97%↓** |
| 商品詳細 p95 | 500ms | 10ms | **98%↓** |
| 注文一覧 p95 | 5,000ms+ | 100ms | **98%↓** |
| スループット (RPS) | 10 req/s | 500 req/s | **50倍↑** |
| エラー率 | 5%+ | 0% | **解消** |
| DBクエリ数（商品一覧）| 41回 | 1回 | **97%↓** |
| Redisキャッシュヒット率 | 0% | 90%+ | - |

---

## ロードテストの読み方

k6 の出力例：

```
     ✓ status is 200
     ✓ has items

     checks.........................: 99.85% ✓ 5991 ✗ 9
     data_received..................: 45 MB  751 kB/s
     http_req_duration..............: avg=42.3ms min=5.1ms med=28.2ms
                                      max=1.2s   p(90)=89.5ms p(95)=145ms
                                                               ↑
                                                     ここを見る: 95%のリクエストがこの時間以内
     http_reqs......................: 6000   100/s
                                               ↑
                                      スループット (RPS)
```

### 重要メトリクスの解説

| メトリクス | 意味 | 目標 |
|-----------|------|------|
| `p(95)` | 95%のリクエストがこの時間以内 | < 200ms |
| `p(99)` | 99%のリクエストがこの時間以内 | < 1000ms |
| `http_reqs rate` | スループット（RPS） | できるだけ高く |
| `http_req_failed rate` | エラー率 | < 1% |

---

## ボトルネックの特定方法

ロードテスト後に DB 統計を確認：

```sql
-- テスト中に発行されたクエリの統計
SELECT
    calls,
    round(mean_exec_time::numeric, 2) AS mean_ms,
    round(total_exec_time::numeric, 2) AS total_ms,
    left(query, 100)
FROM pg_stat_statements
WHERE query NOT LIKE '%pg_stat%'
ORDER BY total_exec_time DESC
LIMIT 10;
```

Redis のヒット率：

```bash
docker exec -it dojo_redis redis-cli info stats | grep keyspace
# keyspace_hits:4521
# keyspace_misses:479
# → ヒット率: 4521/(4521+479) = 90.4%
```

---

## 学習完了チェックリスト

このドージョを完走したら、以下を言えるようになっているはずです：

- [ ] `EXPLAIN ANALYZE` の `Seq Scan` と `Index Scan` の違いを説明できる
- [ ] 複合インデックスの列順を理由込みで設計できる
- [ ] カバリングインデックスが `Index Only Scan` になる条件を説明できる
- [ ] N+1 問題を pg_stat_statements のログで発見できる
- [ ] JOIN を使って N+1 を解消するクエリを書ける
- [ ] OFFSET ページネーションの問題とカーソル方式の利点を説明できる
- [ ] Redis Look-aside キャッシュを実装できる
- [ ] TTL をデータの更新頻度から設計できる
- [ ] キャッシュ無効化のタイミングを実装できる
- [ ] k6 でロードテストを実行し、改善効果を数値で示せる
