# DB Performance Tuning Dojo

> 壊れた城を自分で直す。体験型 DB チューニング教材。

---

## このドージョについて

ECサイト風のWebシステムが**意図的に遅い状態**で構築されています。
あなたの仕事は、問題を発見し、改善し、数値で効果を確認することです。

```
改善前: 商品一覧 → 2秒以上  → 41クエリ発行
改善後: 商品一覧 → 50ms以下 → 1クエリで完結
```

---

## クイックスタート

```bash
# 1. 起動（初回は seed data 投入で 2〜3分かかります）
docker-compose up --build -d

# 2. 起動確認
docker-compose ps
curl http://localhost:8000/health

# 3. フロントエンドを開く
open http://localhost:3000

# 4. 遅さを体感する（応答時間を見てください）
```

**アクセス先**:
| サービス | URL |
|---------|-----|
| フロントエンド | http://localhost:3000 |
| API (Swagger UI) | http://localhost:8000/docs |
| PostgreSQL | localhost:5432 (user: `dojo`, pass: `dojo_pass`, db: `dojo_db`) |
| Redis | localhost:6379 |

---

## 学習ロードマップ

```
┌─────────────────────────────────────────────────────────────┐
│                                                             │
│   Ch.1  現状把握                Ch.2  インデックス設計        │
│   ┌──────────────┐              ┌──────────────────────┐   │
│   │ pg_stat_     │              │ 複合インデックス設計   │   │
│   │ statements で│──────────▶  │ カバリングインデックス  │   │
│   │ 遅いクエリ   │              │ カーディナリティ分析   │   │
│   │ を特定する   │              └──────────┬───────────┘   │
│   └──────────────┘                        │                │
│                                           ▼                │
│   Ch.4  Redisキャッシュ         Ch.3  APIリファクタ          │
│   ┌──────────────┐              ┌──────────────────────┐   │
│   │ Look-aside   │              │ N+1 問題の発見と解消  │   │
│   │ パターン実装 │◀──────────   │ JOIN/IN句の使い分け   │   │
│   │ TTL設計      │              │ カーソルページネーション│  │
│   │ キャッシュ   │              └──────────────────────┘   │
│   │ 無効化       │                                          │
│   └──────────────┘                                          │
│              │                                              │
│              ▼                                              │
│   Ch.5  総合ベンチマーク                                     │
│   ┌──────────────────────────────────────┐                 │
│   │ k6 負荷テスト → 改善前後の数値比較    │                 │
│   └──────────────────────────────────────┘                 │
└─────────────────────────────────────────────────────────────┘
```

---

## Chapter 一覧

### [Chapter 1: 現状把握](chapters/chapter1_slow_query/README.md)
> 遅いクエリを発見する

- `pg_stat_statements` でクエリ統計を確認
- `EXPLAIN ANALYZE` の出力を読む（Seq Scan vs Index Scan）
- N+1 問題をログで「見える化」する

### [Chapter 2: インデックス設計](chapters/chapter2_index/README.md)
> どの列に・なぜ・どんなインデックスを貼るか

- カーディナリティとインデックス効果の関係
- 複合インデックスの列順の考え方
- カバリングインデックス（Index Only Scan）
- インデックスのデメリット（書き込みコスト）

### [Chapter 3: APIリファクタ](chapters/chapter3_api_refactor/README.md)
> N+1 問題の根本解決

- N+1 問題を pg_stat_statements で数値化
- JOIN / IN句 / 相関サブクエリの使い分け
- OFFSET ページネーション → カーソルページネーション
- アプリ側フィルタ → DB 側フィルタへの移行

### [Chapter 4: Redisキャッシュ設計](chapters/chapter4_redis/README.md)
> 繰り返しアクセスをキャッシュで高速化

- Look-aside（Cache-aside）パターンの実装
- TTL 設計（更新頻度 × アクセス頻度のマトリクス）
- キャッシュ無効化のタイミングと実装
- `redis-cli info stats` でヒット率を確認

### [Chapter 5: 総合ベンチマーク](chapters/chapter5_benchmark/README.md)
> 改善効果を数値で証明する

- k6 で仮想ユーザー50人・60秒の負荷テスト
- p95/p99 レイテンシ・RPS・エラー率の比較
- 自動比較レポートの生成

---

## システム構成

```
docker-compose
├── nginx     :3000   フロントエンド（HTML + Vanilla JS）
├── api       :8000   FastAPI（Python 3.12）— 意図的な問題実装
├── postgres  :5432   PostgreSQL 16（pg_stat_statements 有効）
└── redis     :6379   Redis 7（初期は未使用）
```

### ドメイン設計（ECサイト風）

```
users (10,000件)
categories (50件)
products (50,000件) ── category_id → categories
orders (100,000件)  ── user_id → users
order_items (〜250,000件) ── order_id → orders, product_id → products
reviews (80,000件)  ── product_id → products, user_id → users
```

### 意図的な問題点（全て学習者が自分で直す）

| 問題 | 場所 | 改善Chapter |
|------|------|------------|
| 外部キーにインデックスなし | DB | Ch.2 |
| 日付・ステータス検索インデックスなし | DB | Ch.2 |
| 商品一覧で N+1（カテゴリ・レビューを個別取得）| API | Ch.3 |
| 注文一覧で全件取得後アプリ側フィルタ | API | Ch.3 |
| OFFSET ページネーション | API | Ch.3 |
| SELECT * で不要カラム取得 | API | Ch.3 |
| Redis を一切使っていない | API | Ch.4 |

---

## よく使うコマンド

```bash
# DB に接続
docker exec -it dojo_postgres psql -U dojo -d dojo_db

# API ログを見る
docker-compose logs -f api

# Redis を確認
docker exec -it dojo_redis redis-cli

# 進捗チェック（スコア表示）
chmod +x scripts/check_progress.sh && ./scripts/check_progress.sh

# DB をリセット（チューニング前に戻す）
chmod +x scripts/reset_db.sh && ./scripts/reset_db.sh

# 総合ベンチマーク実行
cd chapters/chapter5_benchmark && chmod +x compare_results.sh && ./compare_results.sh
```

---

## 学習完了後に言えること

- 「遅いクエリを `EXPLAIN ANALYZE` で特定できる」
- 「インデックスをどの列に・なぜ貼るかを説明できる」
- 「N+1 問題を自分のコードで発見・修正できる」
- 「Redis をいつ・どう使うかトレードオフで説明できる」
- 「改善の効果を p95/p99/RPS の数値で示すことができる」
