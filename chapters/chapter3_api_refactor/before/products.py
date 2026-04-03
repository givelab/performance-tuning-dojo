"""
chapter3_api_refactor/before/products.py
改善前コード — N+1 問題・非効率クエリの実例

このファイルは app/api/routers/products.py と同じ内容です。
Chapter3 の学習用に「問題コード」として保存しています。
"""

import logging
from fastapi import APIRouter, Query, Request

logger = logging.getLogger("dojo_api.products")
router = APIRouter()


@router.get("/")
def list_products(
    request: Request,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    category_id: int = Query(default=None),
):
    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        # BAD: SELECT * — description(大量テキスト)まで取得
        if category_id:
            cur.execute(
                "SELECT * FROM products WHERE category_id = %s LIMIT %s OFFSET %s",
                (category_id, limit, offset),
            )
        else:
            cur.execute(
                "SELECT * FROM products LIMIT %s OFFSET %s",
                (limit, offset),
            )
        products = cur.fetchall()

        result = []
        for product in products:
            # BAD: N+1 問題 その1
            # 商品ごとにカテゴリ名を個別クエリで取得
            # 20件 × 1クエリ = 20クエリが余分に発行される
            cur.execute(
                "SELECT name FROM categories WHERE id = %s",
                (product["category_id"],),
            )
            category = cur.fetchone()

            # BAD: N+1 問題 その2
            # 商品ごとにレビュー統計を個別クエリで取得
            # さらに 20クエリが追加される
            cur.execute(
                "SELECT AVG(rating) as avg_rating, COUNT(*) as count "
                "FROM reviews WHERE product_id = %s",
                (product["id"],),
            )
            review_stats = cur.fetchone()

            result.append({
                "id": product["id"],
                "name": product["name"],
                "price": float(product["price"]),
                "stock": product["stock"],
                "category_name": category["name"] if category else None,
                "avg_rating": float(review_stats["avg_rating"]) if review_stats["avg_rating"] else None,
                "review_count": review_stats["count"],
            })

        if category_id:
            cur.execute(
                "SELECT COUNT(*) FROM products WHERE category_id = %s",
                (category_id,),
            )
        else:
            cur.execute("SELECT COUNT(*) FROM products")
        total = cur.fetchone()["count"]

    return {
        "items": result,
        "total": total,
        "page": page,
        "limit": limit,
        "pages": (total + limit - 1) // limit,
    }

# 問題の整理:
# 20件の商品一覧 = 1(商品一覧) + 20(カテゴリ) + 20(レビュー) + 1(COUNT) = 42クエリ
# これが N+1 問題
