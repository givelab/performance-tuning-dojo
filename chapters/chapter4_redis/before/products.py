"""
chapter4_redis/before/products.py
改善前コード — Redis を使っていない状態

Chapter3 の after/products.py から続く。
N+1 は解消済みだが、同じリクエストが来るたびにDBに問い合わせる。
"""

import logging
from typing import Optional
from fastapi import APIRouter, Query, Request

logger = logging.getLogger("dojo_api.products")
router = APIRouter()


@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    """
    BAD: キャッシュなし

    この商品詳細 API は:
    - 同じ product_id のリクエストが毎秒100回来ても
    - 毎回DBに問い合わせる
    - 商品データは滅多に変わらないのに！

    Chapter4 で Redis Look-aside キャッシュを実装する
    """
    db_cursor = request.app.state.db_cursor

    # BAD: キャッシュチェックなし → 毎回DB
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
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Product not found")

        cur.execute("""
            SELECT rating, comment, created_at FROM reviews
            WHERE product_id = %s
            ORDER BY created_at DESC LIMIT 10
        """, (product_id,))
        reviews = cur.fetchall()

    # BAD: レスポンスを組み立てるたびにDBアクセスが発生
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
