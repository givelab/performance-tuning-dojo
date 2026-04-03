"""
chapter3_api_refactor/after/products.py
改善後コード — N+1 解消・効率的なクエリ

主な改善点:
  1. JOIN でカテゴリ名を一緒に取得（N+1 その1を解消）
  2. LEFT JOIN + GROUP BY でレビュー統計を一緒に取得（N+1 その2を解消）
  3. SELECT * → 必要カラムのみ指定
  4. カーソルベースページネーション（OFFSET 問題の解消）
  5. 件数カウントを COUNT(*) OVER() で同一クエリに統合

結果:
  改善前: 42クエリ（20件表示）
  改善後: 1〜2クエリ（20件表示）
"""

import logging
from typing import Optional
from fastapi import APIRouter, Query, Request

logger = logging.getLogger("dojo_api.products")
router = APIRouter()


@router.get("/")
def list_products(
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    category_id: Optional[int] = Query(default=None),
    cursor: Optional[int] = Query(default=None, description="カーソルID（カーソルページネーション用）"),
):
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        # GOOD: JOIN で一度に全データを取得（N+1 を解消）
        # - LEFT JOIN categories → カテゴリ名を同じクエリで取得
        # - LEFT JOIN reviews → GROUP BY + AVG/COUNT でレビュー統計も取得
        # - SELECT で必要なカラムのみ指定（description は取得しない）
        # - COUNT(*) OVER() でページネーション用の総件数も同時取得

        params = []
        where_clauses = []

        if category_id:
            where_clauses.append("p.category_id = %s")
            params.append(category_id)

        # GOOD: カーソルベースページネーション
        # OFFSET 方式: 「先頭から N 件スキップ」→ N が大きいほど遅い
        # カーソル方式: 「前回の最後の ID 以降を取得」→ 常に高速
        if cursor:
            where_clauses.append("p.id < %s")
            params.append(cursor)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        # GOOD: 1クエリで商品 + カテゴリ + レビュー統計 + 総件数を取得
        query = f"""
            SELECT
                p.id,
                p.name,
                p.price,
                p.stock,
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
            LIMIT %s
        """
        params.append(limit)
        cur.execute(query, params)
        rows = cur.fetchall()

    if not rows:
        return {"items": [], "total": 0, "page": page, "limit": limit, "next_cursor": None}

    total = rows[0]["total_count"]
    items = [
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
    ]

    # GOOD: 次ページのカーソルとして最後のIDを返す
    next_cursor = rows[-1]["id"] if len(rows) == limit else None

    logger.info(f"list_products: {len(items)} 件取得（1クエリで完結）")

    return {
        "items": items,
        "total": total,
        "page": page,
        "limit": limit,
        "next_cursor": next_cursor,
        "pages": (total + limit - 1) // limit,
    }


@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    """
    GOOD: JOIN で全データを2クエリで取得
      - 商品 + カテゴリ名 + レビュー統計: 1クエリ
      - レビュー一覧（最新10件）: 1クエリ
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        # GOOD: 商品 + カテゴリを JOIN で1クエリで取得
        cur.execute("""
            SELECT
                p.id, p.name, p.description, p.price, p.stock, p.created_at,
                c.name AS category_name,
                COALESCE(AVG(r.rating), 0)::DECIMAL(3,2) AS avg_rating,
                COUNT(DISTINCT r.id) AS review_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN reviews r ON r.product_id = p.id
            WHERE p.id = %s
            GROUP BY p.id, p.name, p.description, p.price, p.stock, p.created_at, c.name
        """, (product_id,))
        product = cur.fetchone()

        if not product:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Product not found")

        # GOOD: レビュー最新10件のみ取得（全件取得してアプリ側スライスしない）
        cur.execute("""
            SELECT rating, comment, created_at
            FROM reviews
            WHERE product_id = %s
            ORDER BY created_at DESC
            LIMIT 10
        """, (product_id,))
        reviews = cur.fetchall()

    return {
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
                "created_at": r["created_at"].isoformat(),
            }
            for r in reviews
        ],
    }


@router.get("/search/")
def search_products(
    request: Request,
    q: str = Query(..., min_length=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
):
    """
    GOOD: pg_trgm を使った効率的な全文検索
    ※ Chapter2 で pg_trgm インデックスを追加していること前提

    改善前: LIKE '%keyword%' → Seq Scan（全件スキャン）
    改善後: similarity() → GIN インデックス使用

    事前準備（Chapter2 の solution.sql より）:
        CREATE EXTENSION pg_trgm;
        CREATE INDEX idx_products_name_trgm ON products USING GIN (name gin_trgm_ops);
    """
    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        # GOOD: JOIN で一緒にカテゴリ名も取得（N+1 回避）
        # pg_trgm の similarity で類似度スコアも返す
        cur.execute("""
            SELECT
                p.id, p.name, p.price, p.stock,
                c.name AS category_name,
                similarity(p.name, %s) AS score,
                COUNT(*) OVER() AS total_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.name ILIKE %s
            ORDER BY score DESC, p.id
            LIMIT %s OFFSET %s
        """, (q, f"%{q}%", limit, offset))
        rows = cur.fetchall()

    total = rows[0]["total_count"] if rows else 0

    return {
        "query": q,
        "items": [
            {
                "id": r["id"],
                "name": r["name"],
                "price": float(r["price"]),
                "stock": r["stock"],
                "category_name": r["category_name"],
                "score": float(r["score"]),
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "limit": limit,
    }
