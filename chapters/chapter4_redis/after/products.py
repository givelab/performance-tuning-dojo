"""
chapter4_redis/after/products.py
改善後コード — Redis Look-aside キャッシュ実装

キャッシュ戦略: Look-aside（Cache-aside）パターン
  1. キャッシュを確認
  2. ヒット → キャッシュから返す
  3. ミス → DBから取得 → キャッシュに保存 → 返す

TTL 設計:
  - 商品詳細: 5分（価格・在庫は頻繁に変わらない）
  - 商品一覧: 1分（新着商品が追加される可能性）
  - カテゴリ: 1時間（ほぼ変化しない）

キャッシュ無効化:
  - 商品更新時に該当キーを DELETE
  - 在庫変動時は TTL を短めに設定してもよい
"""

import os
import json
import logging
from typing import Optional
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query, Request
import redis

logger = logging.getLogger("dojo_api.products")
router = APIRouter()

# ── Redis クライアント初期化 ────────────────────────────────
# decode_responses=True で byte → str を自動変換
redis_client = redis.from_url(
    os.getenv("REDIS_URL", "redis://redis:6379/0"),
    decode_responses=True,
)

# ── キャッシュ設定 ──────────────────────────────────────────
CACHE_TTL_PRODUCT_DETAIL = 300   # 5分（商品詳細）
CACHE_TTL_PRODUCT_LIST   = 60    # 1分（商品一覧）
CACHE_TTL_CATEGORIES     = 3600  # 1時間（カテゴリ）


def _make_product_key(product_id: int) -> str:
    """商品詳細のキャッシュキーを生成"""
    return f"product:{product_id}"


def _make_list_key(page: int, limit: int, category_id: Optional[int]) -> str:
    """商品一覧のキャッシュキーを生成"""
    cat = category_id or "all"
    return f"products:list:page={page}:limit={limit}:cat={cat}"


# ────────────────────────────────────────────────────────────
# 商品詳細取得（Look-aside キャッシュ）
# ────────────────────────────────────────────────────────────

@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    """
    GOOD: Look-aside キャッシュパターン

    フロー:
      1. Redis に product:{id} キーが存在するか確認
      2. ヒット → JSON デシリアライズして即返す（DB アクセスなし）
      3. ミス  → DB からデータ取得 → Redis に保存（TTL: 5分） → 返す

    効果:
      - 同一商品への連続アクセス: DB 1回 → Redis から高速返却
      - 50並列で同じ商品にアクセスしても DB への問い合わせは 1回のみ
    """
    cache_key = _make_product_key(product_id)

    # GOOD: Step1 - キャッシュを確認
    cached = redis_client.get(cache_key)
    if cached:
        logger.info(f"CACHE HIT: {cache_key}")
        return json.loads(cached)

    logger.info(f"CACHE MISS: {cache_key} → DBから取得")

    # GOOD: Step2 - DB から取得（キャッシュミス時のみ）
    db_cursor = request.app.state.db_cursor
    with db_cursor() as cur:
        cur.execute("""
            SELECT
                p.id, p.name, p.description, p.price, p.stock,
                c.name AS category_name,
                COALESCE(AVG(r.rating), 0)::DECIMAL(3,2) AS avg_rating,
                COUNT(DISTINCT r.id) AS review_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN reviews r ON r.product_id = p.id
            WHERE p.id = %s
            GROUP BY p.id, p.name, p.description, p.price, p.stock, c.name
        """, (product_id,))
        product = cur.fetchone()

        if not product:
            raise HTTPException(status_code=404, detail="Product not found")

        cur.execute("""
            SELECT rating, comment, created_at FROM reviews
            WHERE product_id = %s
            ORDER BY created_at DESC LIMIT 10
        """, (product_id,))
        reviews = cur.fetchall()

    result = {
        "id": product["id"],
        "name": product["name"],
        "description": product["description"],
        "price": float(product["price"]),
        "stock": product["stock"],
        "category_name": product["category_name"],
        "avg_rating": float(product["avg_rating"]) if product["avg_rating"] else None,
        "review_count": product["review_count"],
        "reviews": [
            {
                "rating": r["rating"],
                "comment": r["comment"],
                "created_at": r["created_at"].isoformat()
                    if isinstance(r["created_at"], datetime) else r["created_at"],
            }
            for r in reviews
        ],
    }

    # GOOD: Step3 - キャッシュに保存（TTL: 5分）
    redis_client.setex(
        cache_key,
        CACHE_TTL_PRODUCT_DETAIL,
        json.dumps(result, ensure_ascii=False),
    )
    logger.info(f"CACHE SET: {cache_key} (TTL: {CACHE_TTL_PRODUCT_DETAIL}s)")

    return result


# ────────────────────────────────────────────────────────────
# 商品一覧取得（Look-aside キャッシュ）
# ────────────────────────────────────────────────────────────

@router.get("/")
def list_products(
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    category_id: Optional[int] = Query(default=None),
):
    """
    GOOD: 商品一覧もキャッシュ（TTL: 1分）

    TTL を短め（1分）にしている理由:
      - 商品一覧は新着商品が追加されることがある
      - 詳細より鮮度が重要
      - ただし毎回 DB に叩くよりははるかに速い

    キャッシュキー設計:
      products:list:page=1:limit=20:cat=all
      → ページ・件数・カテゴリの組み合わせでユニーク
    """
    cache_key = _make_list_key(page, limit, category_id)

    # GOOD: キャッシュ確認
    cached = redis_client.get(cache_key)
    if cached:
        logger.info(f"CACHE HIT: {cache_key}")
        return json.loads(cached)

    logger.info(f"CACHE MISS: {cache_key} → DBから取得")

    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        params = []
        where_sql = ""
        if category_id:
            where_sql = "WHERE p.category_id = %s"
            params.append(category_id)

        cur.execute(f"""
            SELECT
                p.id, p.name, p.price, p.stock,
                c.name AS category_name,
                COALESCE(AVG(r.rating), 0)::DECIMAL(3,2) AS avg_rating,
                COUNT(DISTINCT r.id) AS review_count,
                COUNT(*) OVER() AS total_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN reviews r ON r.product_id = p.id
            {where_sql}
            GROUP BY p.id, p.name, p.price, p.stock, c.name
            ORDER BY p.id DESC
            LIMIT %s OFFSET %s
        """, params + [limit, offset])
        rows = cur.fetchall()

    if not rows:
        result = {"items": [], "total": 0, "page": page, "limit": limit, "pages": 0}
    else:
        total = rows[0]["total_count"]
        result = {
            "items": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "price": float(r["price"]),
                    "stock": r["stock"],
                    "category_name": r["category_name"],
                    "avg_rating": float(r["avg_rating"]) if r["avg_rating"] else None,
                    "review_count": r["review_count"],
                }
                for r in rows
            ],
            "total": total,
            "page": page,
            "limit": limit,
            "pages": (total + limit - 1) // limit,
        }

    # GOOD: キャッシュに保存（TTL: 1分）
    redis_client.setex(
        cache_key,
        CACHE_TTL_PRODUCT_LIST,
        json.dumps(result, ensure_ascii=False),
    )

    return result


# ────────────────────────────────────────────────────────────
# 商品更新時のキャッシュ無効化
# ────────────────────────────────────────────────────────────

@router.put("/{product_id}/stock")
def update_stock(product_id: int, stock: int, request: Request):
    """
    GOOD: 在庫更新時にキャッシュを削除（Write-through の一部）

    キャッシュ無効化のタイミング:
      - 書き込み後にキャッシュを DELETE する（Invalidation パターン）
      - 次のリクエスト時に新しい値でキャッシュが再作成される

    なぜ UPDATE しないで DELETE するか:
      - キャッシュの更新（SET）と DB の更新を同時に行うと
        失敗時の整合性が複雑になる
      - DELETE なら「次のリクエスト時に最新を取得」で確実
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        cur.execute(
            "UPDATE products SET stock = %s WHERE id = %s RETURNING id",
            (stock, product_id),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Product not found")

    # GOOD: DB更新後にキャッシュを削除
    cache_key = _make_product_key(product_id)
    deleted = redis_client.delete(cache_key)
    logger.info(f"CACHE INVALIDATE: {cache_key} (deleted={deleted})")

    # GOOD: 一覧キャッシュも削除（在庫情報が含まれるため）
    # パターン: products:list:* を一括削除
    list_keys = redis_client.keys("products:list:*")
    if list_keys:
        redis_client.delete(*list_keys)
        logger.info(f"CACHE INVALIDATE: {len(list_keys)} list keys deleted")

    return {"product_id": product_id, "new_stock": stock, "cache_invalidated": True}
