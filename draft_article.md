# レスポンスタイム97%削減を体で覚える——PostgreSQL × Redis × FastAPIで学ぶ、現場直結のパフォーマンスチューニング道場

---

## はじめに

合同会社GiveLab代表の角井です。官公庁・中小企業・スタートアップのシステム開発・運用改善を手がけており、「なぜか重い」「サーバー代が増え続けている」「ユーザーから遅いと言われる」といった**パフォーマンス・インフラ課題を、アーキテクチャ設計と実装の両面から解決する**のが私の専門領域です。

---

「クエリが遅いと言われているんですが、どこを直せばいいか分からなくて…」

現場で何度も聞いてきた相談です。

書籍でN+1問題やインデックスの理論を読んだことはある。でも**実際に「どのツールで診断し、どう直し、数値で改善を証明するか」という一連の体験が抜け落ちている**エンジニアが、非常に多い。

その「理論は知っている。でも現場で使えない」というギャップを埋めるために、今回ハンズオン教材「**Performance Tuning Dojo**」を作りました。

意図的に遅く設計したECサイト風システムを、5章構成で自分の手で診断・修正・計測していく実践型教材です。全て完走すると、こうなります:

```
商品一覧API:  p95レイテンシ 2,000ms → 50ms   （97%削減）
注文一覧API:  p95レイテンシ 5,000ms+ → 100ms  （98%削減）
スループット: 10 req/s → 500 req/s             （50倍）
DBクエリ数:   1リクエストで41本 → 1本          （97%削減）
```

これらは理想値ではなく、このハンズオンを完走した手で実際に計測できる数字です。

---

## このハンズオンで得られるスキル

- **`pg_stat_statements` + `EXPLAIN ANALYZE`** でスロークエリを特定・診断できる
- `Seq Scan` / `Index Scan` / `Index Only Scan` の違いを実行計画から読み解ける
- **カーディナリティを考慮した複合インデックス**の設計・実装ができる
- **カバリングインデックス**（INCLUDE句）で Index Only Scan を実現できる
- **N+1問題をログと `pg_stat_statements` で「見える化」**し、JOIN + GROUP BY で解消できる
- `OFFSET` ページネーションの限界と、**カーソルベースページネーション**への移行が理解・実装できる
- **Redis Look-aside（Cache-aside）パターン**を自分で実装し、TTL戦略を設計できる
- **k6 を使った負荷テスト**を設計し、p95/p99/RPS/エラー率を読んで改善効果を数値で示せる
- 「改善した気がする」ではなく、**「改善した証拠がある」と言える**エンジニアになれる

---

## システム構成・アーキテクチャの解説

```
ブラウザ（Vanilla JS）
    │
    ▼
Nginx（フロントエンド + リバースプロキシ）  :3000
    │
    ▼
FastAPI（Python 3.12）                     :8000
    │             │
    ▼             ▼
PostgreSQL 16   Redis 7 Alpine
（:5432）       （:6379）
```

全コンポーネントは **Docker Compose 1コマンドで起動**します。

| レイヤー | 技術 | 選定理由 |
|---|---|---|
| フロントエンド | HTML5 + Vanilla JS + Nginx | フレームワーク依存を排除。レスポンスタイムをUI上にリアルタイム表示するシンプルな構成 |
| バックエンドAPI | FastAPI 0.115 + Uvicorn | ホットリロード対応。`volumes` マウントでコード修正が即反映され、学習サイクルが速い |
| DBドライバ | psycopg2（同期） | 教育目的で同期ドライバを採用。N+1問題やブロッキングの問題が顕在化しやすい |
| データベース | PostgreSQL 16 | `pg_stat_statements` 拡張を有効化。全クエリの統計（呼び出し回数・平均実行時間・累計時間）をリアルタイムに収集 |
| キャッシュ | Redis 7 Alpine | Look-aside パターンの実装練習用。`redis-cli info stats` でヒット率を即確認できる |
| 負荷試験 | k6（Grafana製） | JavaScript で書けるシナリオベーステスト。SLO（Service Level Objective）の閾値設定まで学習できる |
| 自動化 | Bash Scripts | 進捗チェック・DB初期化・ベンチマーク比較の自動化ツール付属 |

### データ規模の設計思想

**本番環境に近い規模でないと、チューニングの効果が出ない。**

この教材では初期起動時に以下のシードデータを自動投入します:

| テーブル | レコード数 | 意図 |
|---|---|---|
| categories | 50件 | カーディナリティが低い（インデックスの限界を学ぶ） |
| users | 10,000件 | |
| **products** | **50,000件** | カテゴリ別絞り込みで Seq Scan が顕在化するスケール |
| **orders** | **100,000件** | 全件取得 + アプリ側フィルタの問題が如実に出るスケール |
| **order_items** | **約250,000件** | N+1 がネストする構造 |
| reviews | 80,000件 | 商品別レビュー統計の集計コストを体感 |

---

## 意図的に仕込まれた「性能の地雷」

このシステムには以下の問題が**学習者が自分で発見・修正するために**埋め込まれています。

| 問題 | 場所 | 修正Chapter |
|---|---|---|
| 外部キー列（`category_id`/`user_id`/`order_id`）に一切インデックスなし | DB | Ch.2 |
| 日付・ステータス検索用インデックスなし | DB | Ch.2 |
| 商品一覧でカテゴリ名・レビュー統計をループ内で個別クエリ（N+1×2） | API | Ch.3 |
| 注文一覧で10万件を全件取得してPython側でフィルタリング | API | Ch.3 |
| `SELECT *` による不要カラム（大きい `description` 含む）の全取得 | API | Ch.3 |
| `OFFSET` ページネーション（深いページほど全件スキャン） | API | Ch.3 |
| Redis を一切使用していない（同じリクエストを毎回DBに問い合わせ）| API | Ch.4 |

初期状態の商品一覧（20件表示）では、**1リクエストで41本のクエリが発行**されます。

```
商品一覧取得:             1本
カテゴリ名を1件ずつ取得: 20本（商品1件ごとに1本）
レビュー統計を1件ずつ取得: 20本（商品1件ごとに1本）
─────────────────────────
合計: 41本（理想は1〜2本）
```

---

## ハンズオンの進め方

### 環境構築（5分）

```bash
# 1. リポジトリをクローン
git clone https://github.com/givelab/performance-tuning-dojo.git
cd performance-tuning-dojo

# 2. 全サービスをビルド＆起動
#    （初回はseedデータ投入で2〜3分かかります）
docker-compose up --build -d

# 3. 起動確認
docker-compose ps
curl http://localhost:8000/health
# → {"api":"ok","db":"ok","redis":"ok"}
```

起動後にアクセスするURL:

| URL | 内容 |
|---|---|
| http://localhost:3000 | フロントエンド（応答時間がリアルタイム表示される）|
| http://localhost:8000/docs | FastAPI 自動生成の Swagger UI |
| localhost:5432 | PostgreSQL（user: `dojo` / pass: `dojo_pass` / db: `dojo_db`）|
| localhost:6379 | Redis |

---

### Chapter 1：現状把握——遅いクエリを発見する

まず何も直さず「遅さを体感」するところから始めます。`http://localhost:3000` を開き、商品一覧や注文一覧の応答時間を確認してください。数秒かかっているはずです。

**Step 1: `pg_stat_statements` でクエリ統計を確認**

```bash
docker exec -it dojo_postgres psql -U dojo -d dojo_db
```

```sql
-- 上位10件のスロークエリを確認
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

`calls` が異常に多いクエリを見つけたら、それがN+1の証拠です。`mean_ms` が高いクエリがボトルネック候補です。

**Step 2: `EXPLAIN ANALYZE` の読み方**

```sql
-- カテゴリ別商品一覧の実行計画を確認
EXPLAIN ANALYZE
SELECT id, name, price, stock
FROM products
WHERE category_id = 1;
```

出力のポイント:

```
Seq Scan on products  (cost=0.00..2720.00 rows=1068 width=52)
                                  ^^^^^^^^
                       全件スキャン（50,000行を全部なめる）

  Filter: (category_id = 1)
  Rows Removed by Filter: 48932
  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  48,932行をスキャンしてから捨てた！
  → インデックスを貼れば改善できる
```

`chapters/chapter1_slow_query/find_slow_queries.sql` に演習用SQL集（12問）をまとめています。実行計画キーワード早見表は同ディレクトリの `hints.md` に収録しています。

| キーワード | 意味 | 評価 |
|---|---|---|
| `Seq Scan` | テーブル全件スキャン | ⚠ 大量データでは遅い |
| `Index Scan` | インデックスを使ったスキャン | ✅ 効率的 |
| `Index Only Scan` | インデックスだけで完結 | ✅ 最速 |
| `Rows Removed by Filter` | フィルタで捨てた行数 | ⚠ 大きいほど無駄 |
| `loops=20` | この操作が20回繰り返された | ⚠ N+1 の証拠 |

---

### Chapter 2：インデックス設計

「どの列に、なぜ、どんなインデックスを貼るか」を自分で考えます。`chapters/chapter2_index/exercise.sql` の TODO コメントに従ってインデックスを実装し、`solution.sql` と比較する形式（全7問）です。

**ベースラインを計測してからインデックスを追加する:**

```bash
docker exec -it dojo_postgres psql -U dojo -d dojo_db

\timing on
SELECT id, name, price, stock FROM products WHERE category_id = 3 LIMIT 20;
-- → インデックスなし: 数百ms〜1秒以上

-- ↓ 自分でインデックスを追加した後

SELECT id, name, price, stock FROM products WHERE category_id = 3 LIMIT 20;
-- → インデックスあり: 数ms
```

**解答例（`solution.sql` より抜粋）:**

```sql
-- 演習2-1: カテゴリ別商品一覧
-- カーディナリティ: 50カテゴリ / 50,000商品 = 約1,000件/カテゴリ
-- Seq Scan → Index Scan に変わり大幅改善
CREATE INDEX idx_products_category_id ON products(category_id);

-- 演習2-3: ユーザー別注文一覧（複合インデックス）
-- WHERE user_id = ? ORDER BY created_at DESC というパターンに完全対応
-- ポイント: 等値条件(=)の列を先に置く、範囲・ソート条件は後ろ
CREATE INDEX idx_orders_user_id_created_at ON orders(user_id, created_at DESC);

-- 演習2-4: カバリングインデックス（Index Only Scan を狙う）
-- INCLUDE でクエリに必要な全カラムをインデックスに含める
-- → Heap Fetch（テーブル本体へのアクセス）が不要になる
CREATE INDEX idx_products_category_covering
    ON products(category_id, price)
    INCLUDE (id, name, stock);
```

カバリングインデックス適用後の `EXPLAIN ANALYZE` に **`Index Only Scan`** が表示されれば成功です。

---

### Chapter 3：APIリファクタ——N+1問題の根本解決

`app/api/routers/products.py` に意図的に埋め込まれた問題を修正します。

**改善前（N+1問題）:**

```python
# routers/products.py（初期状態）
for product in products:          # 20件ループ
    # N+1 その1: カテゴリ名を1件ずつ個別クエリ
    cur.execute(
        "SELECT name FROM categories WHERE id = %s",
        (product["category_id"],)  # ← 20回クエリが走る
    )
    # N+1 その2: レビュー統計も1件ずつ個別クエリ
    cur.execute(
        "SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id = %s",
        (product["id"],)           # ← さらに20回
    )
# 合計: 1 + 20 + 20 = 41クエリ
```

**改善後（`chapters/chapter3_api_refactor/after/products.py`）:**

```python
# GOOD: JOIN + GROUP BY で1クエリに統合
cur.execute("""
    SELECT
        p.id, p.name, p.price, p.stock,
        c.name AS category_name,
        COALESCE(AVG(r.rating), 0)::DECIMAL(3,2) AS avg_rating,
        COUNT(DISTINCT r.id) AS review_count,
        COUNT(*) OVER() AS total_count  -- ページネーション用の総件数も同時取得
    FROM products p
    LEFT JOIN categories c ON c.id = p.category_id
    LEFT JOIN reviews r ON r.product_id = p.id
    GROUP BY p.id, p.name, p.price, p.stock, c.name
    ORDER BY p.id DESC
    LIMIT %s
""", (limit,))
# → 41クエリ → 1クエリ
```

注文一覧の「全件取得→アプリ側フィルタ」問題も同様に修正します:

```python
# BAD: 10万件をPythonに全部読み込んでからフィルタ
cur.execute("SELECT * FROM orders")   # 100,000件!
all_orders = cur.fetchall()
filtered = [o for o in all_orders if o["status"] == status]  # Python側でフィルタ

# GOOD: DB側でWHERE句を動的に構築して絞り込む
where_clauses, params = [], []
if user_id:
    where_clauses.append("user_id = %s"); params.append(user_id)
if status:
    where_clauses.append("status = %s"); params.append(status)
where_sql = "WHERE " + " AND ".join(where_clauses) if where_clauses else ""
cur.execute(f"SELECT ... FROM orders {where_sql} LIMIT %s", params + [limit])
```

さらに **OFFSETページネーション → カーソルベースページネーション**への移行も実装します。OFFSETは「先頭からN件スキャンして捨てる」方式なので、`page=1000` なら20,000行スキャンしてから20件を返します。カーソル方式（前回の最後のID以降を取得）は常に一定の速さです。

---

### Chapter 4：Redis キャッシュ設計

Look-aside（Cache-aside）パターンを自分で実装します。

**実装の骨格（`chapters/chapter4_redis/after/products.py` より）:**

```python
CACHE_TTL_PRODUCT_DETAIL = 300   # 5分（商品詳細）
CACHE_TTL_PRODUCT_LIST   = 60    # 1分（商品一覧）
CACHE_TTL_CATEGORIES     = 3600  # 1時間（カテゴリ）

@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    cache_key = f"product:{product_id}"

    # Step1: キャッシュを確認
    cached = redis_client.get(cache_key)
    if cached:
        return json.loads(cached)          # ヒット → DBアクセスなし

    # Step2: DBから取得（キャッシュミス時のみ）
    result = ...  # JOINクエリで取得

    # Step3: キャッシュに保存（TTL: 5分）
    redis_client.setex(cache_key, CACHE_TTL_PRODUCT_DETAIL,
                       json.dumps(result, ensure_ascii=False))
    return result
```

**TTL設計の考え方:**

| データ | TTL | 理由 |
|---|---|---|
| 商品詳細 | 5分 | 価格・在庫は頻繁には変わらない |
| 商品一覧 | 1分 | 新着商品が追加される可能性あり |
| カテゴリ | 1時間 | マスターデータでほぼ変化しない |

キャッシュ無効化（在庫更新時に `redis_client.delete(cache_key)` でキャッシュを削除し、次のリクエスト時に最新値で再作成させる）まで実装します。UPDATEでなくDELETEを使う理由（整合性保証の容易さ）も、コードのコメントで解説しています。

```bash
# ヒット率をリアルタイムで確認
docker exec -it dojo_redis redis-cli info stats | grep keyspace
# keyspace_hits:4521
# keyspace_misses:479
# → ヒット率: 90.4%
```

---

### Chapter 5：総合ベンチマーク——改善効果を数値で証明する

**「改善した気がする」では現場では通用しない。数値で語れ。**

k6（Grafana製の負荷テストツール）を使い、仮想ユーザー50人 × 60秒の負荷テストを改善前後で実行します。

```bash
# k6 インストール (macOS)
brew install k6

# 自動比較レポートを生成
cd chapters/chapter5_benchmark
chmod +x compare_results.sh
./compare_results.sh
```

`load_test.js` のテストシナリオ設計:
- 仮想ユーザー 0人→50人にランプアップ（10秒）→ 50人を30秒維持 → ランプダウン
- 商品一覧（40%）・商品詳細（35%）・注文一覧（20%）・検索（5%）の混合アクセス
- 人気商品（8件）へ80%のアクセスが集中する設計（Redis キャッシュのヒット率が上がる）
- **SLO閾値設定済み**（`p(95)<500`、エラー率 `rate<0.01` 等）

**期待される改善数値:**

| メトリクス | 改善前 | 改善後 | 改善率 |
|---|---|---|---|
| 商品一覧 p95 | 2,000ms | 50ms | **97%↓** |
| 商品詳細 p95 | 500ms | 10ms | **98%↓** |
| 注文一覧 p95 | 5,000ms+ | 100ms | **98%↓** |
| スループット (RPS) | 10 req/s | 500 req/s | **50倍↑** |
| DBクエリ数（商品一覧） | 41本 | 1本 | **97%↓** |
| Redisキャッシュヒット率 | 0% | 90%+ | — |
| エラー率 | 5%+ | 0% | **解消** |

---

### 進捗チェックスクリプト

「自分のチューニングが正しいか」を自動検証するスクリプトが付属しています:

```bash
chmod +x scripts/check_progress.sh
./scripts/check_progress.sh
```

インデックスの存在確認・N+1の解消確認・Redisキャッシュのヒット確認を自動判定し、**100点満点でスコア表示**します。90点以上で「🏆 EXCELLENT!」のメッセージが出れば完走です。

---

## 【有料エリア / 応援エリア】

ここから先は、現場でより深く応用するための内容をまとめています。

**有料コンテンツの内容（予定）:**

- **本番PostgreSQLのチューニング実践**
  - `shared_buffers` / `work_mem` / `effective_cache_size` の設定指針
  - `autovacuum` の挙動とデッドタプルが引き起こす性能劣化の対処
  - `pg_stat_bgwriter` を使った I/O 監視

- **インデックス設計の応用**
  - 部分インデックス（WHERE句付きINDEX）でディスク使用量を削減する手法
  - 不要インデックスの発見（`pg_stat_user_indexes` の `idx_scan=0` を探す）
  - `pg_trgm` GIN インデックスによる全文検索の本番投入手順

- **Redisの本番運用**
  - キャッシュスタンピード（同時多発ミス）の対策（Mutex Lock パターン）
  - `maxmemory-policy` の選択（LRU / LFU の使い分け）
  - Redis Cluster 構成とフェイルオーバー設計

- **本番環境でのベンチマーク設計**
  - k6 Grafana Cloud での継続的な性能監視
  - Slow Query Log のアラート設定と対応フロー
  - APM（Application Performance Monitoring）ツールとの連携

支援いただいた方には、上記内容を追加チャプターとして提供予定です。引き続きの教材開発・品質向上の原動力になります。

---

## 終わりに

「遅いクエリを直した」「インデックスを貼った」——それを**根拠のある数値で示せる**かどうかが、現場エンジニアとしての信頼性を左右します。

`EXPLAIN ANALYZE` を読む習慣、`pg_stat_statements` でボトルネックを可視化する習慣、k6 で改善効果を定量化する習慣——この3つを身につけるだけで、パフォーマンス問題への向き合い方が根本から変わります。

97%削減という数字は、難しい手法の積み重ねではありません。**「当たり前の地雷を一つひとつ丁寧に踏み外す」**ことの積み重ねです。ぜひ手を動かして、その感覚を体に刻んでください。

リポジトリはこちら → **[github.com/givelab/performance-tuning-dojo](https://github.com/givelab/performance-tuning-dojo)**

---

## 著者について・法人向け技術支援のご案内

**合同会社GiveLab 代表 角井（Kakui）**

官公庁・中小企業・スタートアップを対象に、以下の技術支援・コンサルティングを行っています:

- **パフォーマンスチューニング** ——「重い」の根本原因を診断し、改善計画から実装まで一気通貫で支援
- **インフラ設計・運用改善** ——クラウドコスト最適化、可用性設計、監視体制の構築
- **AI/LLM導入** ——社内業務の自動化・問い合わせシステムの構築とAPIコスト設計
- **技術顧問・CTO支援** ——アーキテクチャレビュー、技術選定、開発プロセス改善

「システムが遅い原因を特定・改善したい」「インフラ費用を削減したい」「AI導入の費用対効果を事前に試算したい」といったご相談は、気軽にお声がけください。

> お仕事のご相談・お問い合わせ：[GiveLab 公式サイト](https://givelab.com)
