"""
routers/products.py (TUNED): 最適化済み商品 API

【改善点】
  Ch.2 インデックス:
    - idx_products_category_id  → カテゴリ絞り込みが Seq Scan → Index Scan
    - idx_products_name_trgm    → LIKE 検索が GIN インデックスを使用

  Ch.3 N+1解消:
    - list_products: 41クエリ → 1クエリ (LEFT JOIN + GROUP BY + COUNT OVER)
    - get_product:   3クエリ → 2クエリ (JOIN + DB側集計、レビューはLIMIT付き)

  Ch.4 Redis Look-aside キャッシュ:
    - 商品詳細: TTL 300秒 (5分)
    - 商品一覧: TTL 60秒  (1分)
"""

import json
import logging
from fastapi import APIRouter, HTTPException, Query, Request

logger = logging.getLogger("dojo_api_tuned.products")
router = APIRouter()

CACHE_TTL_LIST   = 60    # 商品一覧: 1分
CACHE_TTL_DETAIL = 300   # 商品詳細: 5分


@router.get("/")
def list_products(
    request: Request,
    page: int = Query(default=1, ge=1, description="ページ番号"),
    limit: int = Query(default=20, ge=1, le=100, description="1ページあたりの件数"),
    category_id: int = Query(default=None, description="カテゴリIDでフィルタ"),
):
    """
    GOOD: 1クエリで商品・カテゴリ・レビュー集計を一括取得
    ─────────────────────────────────────────────────────────
    改善前: 20件取得で 41クエリ
      1 (商品一覧) + 20 (カテゴリ N+1) + 20 (レビュー N+1) = 41

    改善後: 1クエリで完結
      LEFT JOIN categories  → カテゴリ名をJOINで取得
      LEFT JOIN reviews     → レビューを結合
      GROUP BY              → AVG(rating), COUNT(DISTINCT r.id) をDB側で集計
      COUNT(*) OVER()       → ページネーション総数を追加クエリなしで取得

    + Redis Look-aside キャッシュ (TTL 60s)
    """
    db_cursor = request.app.state.db_cursor
    redis     = request.app.state.redis_client
    offset    = (page - 1) * limit

    cache_key = f"tuned:products:list:p={page}:l={limit}:c={category_id}"

    # ── キャッシュチェック ─────────────────────────────────────
    if redis:
        cached = redis.get(cache_key)
        if cached:
            logger.info(f"list_products: cache HIT ({cache_key})")
            return json.loads(cached)

    # ── DB クエリ (1本のみ) ────────────────────────────────────
    with db_cursor() as cur:
        params = []
        where  = ""
        if category_id:
            where = "WHERE p.category_id = %s"
            params.append(category_id)

        cur.execute(f"""
            SELECT
                p.id,
                p.name,
                p.price,
                p.stock,
                c.name                      AS category_name,
                COALESCE(AVG(r.rating), 0)  AS avg_rating,
                COUNT(DISTINCT r.id)        AS review_count,
                COUNT(*) OVER()             AS total_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN reviews     r ON r.product_id = p.id
            {where}
            GROUP BY p.id, p.name, p.price, p.stock, c.name
            ORDER BY p.id
            LIMIT %s OFFSET %s
        """, params + [limit, offset])
        rows = cur.fetchall()

    if not rows:
        result = {"items": [], "total": 0, "page": page, "limit": limit, "pages": 0}
    else:
        total  = rows[0]["total_count"]
        result = {
            "items": [
                {
                    "id":            r["id"],
                    "name":          r["name"],
                    "price":         float(r["price"]),
                    "stock":         r["stock"],
                    "category_name": r["category_name"],
                    "avg_rating":    float(r["avg_rating"]) if r["avg_rating"] else None,
                    "review_count":  r["review_count"],
                }
                for r in rows
            ],
            "total": total,
            "page":  page,
            "limit": limit,
            "pages": (total + limit - 1) // limit,
        }

    # ── キャッシュ書き込み ─────────────────────────────────────
    if redis:
        redis.setex(cache_key, CACHE_TTL_LIST, json.dumps(result))
        logger.info(f"list_products: cache SET ({cache_key}, TTL={CACHE_TTL_LIST}s)")

    logger.info(f"list_products: {len(result['items'])} 件取得 (page={page}, 1クエリ完了)")
    return result


@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    """
    GOOD: Redis Look-aside キャッシュ + JOIN で2クエリ化
    ─────────────────────────────────────────────────────────
    改善前:
      - SELECT * FROM products             (全カラム取得)
      - SELECT name FROM categories        (N+1 個別クエリ)
      - SELECT ... FROM reviews WHERE ...  (全件取得後Pythonで集計)
      合計: 3クエリ + Python側でAvg計算 + 全レビュー読み込み

    改善後:
      - 1クエリ: JOIN + DB側でAVG/COUNT集計
      - 1クエリ: 最新10件のレビューだけ取得 (LIMIT 10)
      合計: 2クエリ (+ キャッシュヒット時は0クエリ)
    """
    db_cursor = request.app.state.db_cursor
    redis     = request.app.state.redis_client

    cache_key = f"tuned:product:{product_id}"

    # ── キャッシュチェック ─────────────────────────────────────
    if redis:
        cached = redis.get(cache_key)
        if cached:
            logger.info(f"get_product: cache HIT (product_id={product_id})")
            return json.loads(cached)

    # ── DB クエリ ─────────────────────────────────────────────
    with db_cursor() as cur:
        # GOOD: JOIN でカテゴリ取得 + AVG/COUNT を DB 側に委譲
        cur.execute("""
            SELECT
                p.id, p.name, p.description, p.price, p.stock,
                c.name                     AS category_name,
                COALESCE(AVG(r.rating), 0) AS avg_rating,
                COUNT(r.id)                AS review_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN reviews     r ON r.product_id = p.id
            WHERE p.id = %s
            GROUP BY p.id, p.name, p.description, p.price, p.stock, c.name
        """, (product_id,))
        product = cur.fetchone()

        if not product:
            raise HTTPException(status_code=404, detail="Product not found")

        # GOOD: LIMIT 10 を SQL 側に付与 — 全件フェッチしない
        cur.execute("""
            SELECT rating, comment, created_at
            FROM reviews
            WHERE product_id = %s
            ORDER BY created_at DESC
            LIMIT 10
        """, (product_id,))
        reviews = cur.fetchall()

    result = {
        "id":            product["id"],
        "name":          product["name"],
        "description":   product["description"],
        "price":         float(product["price"]),
        "stock":         product["stock"],
        "category_name": product["category_name"],
        "avg_rating":    float(product["avg_rating"]) if product["avg_rating"] else None,
        "review_count":  product["review_count"],
        "reviews": [
            {
                "rating":     r["rating"],
                "comment":    r["comment"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in reviews
        ],
    }

    # ── キャッシュ書き込み ─────────────────────────────────────
    if redis:
        redis.setex(cache_key, CACHE_TTL_DETAIL, json.dumps(result))
        logger.info(f"get_product: cache SET (product_id={product_id}, TTL={CACHE_TTL_DETAIL}s)")

    return result


@router.get("/search/")
def search_products(
    request: Request,
    q: str  = Query(..., min_length=1, description="検索キーワード"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
):
    """
    GOOD: pg_trgm GIN インデックスを利用した高速 LIKE 検索
    ─────────────────────────────────────────────────────────
    改善前: LIKE '%keyword%' で 50,000件 Seq Scan
    改善後: idx_products_name_trgm (GIN) でインデックス検索
      → pg_trgm がトライグラムに分解して前後ワイルドカードでも高速化

    + COUNT(*) OVER() で件数カウントを追加クエリなしに取得
    """
    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        cur.execute("""
            SELECT
                p.id, p.name, p.price, p.stock,
                c.name         AS category_name,
                COUNT(*) OVER() AS total_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.name ILIKE %s
            ORDER BY p.id
            LIMIT %s OFFSET %s
        """, (f"%{q}%", limit, offset))
        rows = cur.fetchall()

    total = rows[0]["total_count"] if rows else 0
    return {
        "query": q,
        "items": [
            {
                "id":            r["id"],
                "name":          r["name"],
                "price":         float(r["price"]),
                "stock":         r["stock"],
                "category_name": r["category_name"],
            }
            for r in rows
        ],
        "total": total,
        "page":  page,
        "limit": limit,
    }
