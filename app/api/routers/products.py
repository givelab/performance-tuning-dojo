"""
routers/products.py : 商品一覧・詳細 API

【意図的な問題点】（Chapter1〜4 で順番に解決する）
  1. N+1 問題: 商品一覧ループ内でカテゴリを1件ずつ取得
  2. N+1 問題: 商品ごとにレビュー平均を個別クエリで取得
  3. OFFSET ページネーション: 深いページほど遅くなる
  4. Redis 未使用: 毎回DBに問い合わせている
  5. SELECT *: 不要なカラムも全件取得
"""

import time
import logging
from fastapi import APIRouter, HTTPException, Query, Request

logger = logging.getLogger("dojo_api.products")
router = APIRouter()


@router.get("/")
def list_products(
    request: Request,
    page: int = Query(default=1, ge=1, description="ページ番号"),
    limit: int = Query(default=20, ge=1, le=100, description="1ページあたりの件数"),
    category_id: int = Query(default=None, description="カテゴリIDでフィルタ"),
):
    """
    商品一覧取得 API

    BAD: N+1 問題あり
      - 商品をループして、カテゴリ名を1件ずつ個別クエリで取得
      - 商品をループして、レビュー平均を1件ずつ個別クエリで取得
      → 20件の商品一覧 = 1(商品) + 20(カテゴリ) + 20(レビュー) = 41クエリ!

    BAD: OFFSET ページネーション
      - page=1000 なら 20,000 行スキャンしてから20件返す
    """
    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        # BAD: SELECT * で不要なカラムも取得（descriptionが大きい）
        if category_id:
            cur.execute(
                "SELECT * FROM products WHERE category_id = %s LIMIT %s OFFSET %s",
                (category_id, limit, offset),
            )
        else:
            # BAD: インデックスなしで全件スキャン
            cur.execute(
                "SELECT * FROM products LIMIT %s OFFSET %s",
                (limit, offset),
            )
        products = cur.fetchall()

        result = []
        for product in products:
            # BAD: N+1 問題 その1
            # 商品ごとにカテゴリ名を個別クエリで取得
            # products が 20件なら、このクエリが 20回実行される！
            cur.execute(
                "SELECT name FROM categories WHERE id = %s",
                (product["category_id"],),
            )
            category = cur.fetchone()
            category_name = category["name"] if category else None

            # BAD: N+1 問題 その2
            # 商品ごとにレビュー平均を個別クエリで取得
            # さらに 20回のクエリが追加される！
            cur.execute(
                "SELECT AVG(rating) as avg_rating, COUNT(*) as count FROM reviews WHERE product_id = %s",
                (product["id"],),
            )
            review_stats = cur.fetchone()

            result.append({
                "id": product["id"],
                "name": product["name"],
                "price": float(product["price"]),
                "stock": product["stock"],
                "category_name": category_name,
                "avg_rating": float(review_stats["avg_rating"]) if review_stats["avg_rating"] else None,
                "review_count": review_stats["count"],
            })

        # BAD: 件数カウントも別クエリ（カバリングインデックスで改善できる）
        if category_id:
            cur.execute(
                "SELECT COUNT(*) FROM products WHERE category_id = %s",
                (category_id,),
            )
        else:
            cur.execute("SELECT COUNT(*) FROM products")
        total = cur.fetchone()["count"]

    logger.info(f"list_products: {len(result)} 件取得（page={page}, offset={offset}）")

    return {
        "items": result,
        "total": total,
        "page": page,
        "limit": limit,
        "pages": (total + limit - 1) // limit,
    }


@router.get("/{product_id}")
def get_product(product_id: int, request: Request):
    """
    商品詳細取得 API

    BAD: キャッシュなし
      - 同じ商品 ID へのリクエストが多くても毎回 DB にアクセス
      - Chapter4 で Redis Look-aside キャッシュを実装して改善する
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        # BAD: SELECT * で description（大きいテキスト）も取得
        cur.execute("SELECT * FROM products WHERE id = %s", (product_id,))
        product = cur.fetchone()

        if not product:
            raise HTTPException(status_code=404, detail="Product not found")

        # BAD: N+1 の個別クエリ（詳細でも別クエリ）
        cur.execute("SELECT name FROM categories WHERE id = %s", (product["category_id"],))
        category = cur.fetchone()

        # BAD: レビュー全件取得してアプリ側で集計
        # → DB に集計させれば1クエリで済む
        cur.execute(
            "SELECT rating, comment, created_at FROM reviews WHERE product_id = %s ORDER BY created_at DESC",
            (product_id,),
        )
        reviews = cur.fetchall()

        # BAD: アプリ側で集計（DB の AVG を使えば良い）
        avg_rating = sum(r["rating"] for r in reviews) / len(reviews) if reviews else None

    return {
        "id": product["id"],
        "name": product["name"],
        "description": product["description"],
        "price": float(product["price"]),
        "stock": product["stock"],
        "category_name": category["name"] if category else None,
        "avg_rating": avg_rating,
        "reviews": [
            {
                "rating": r["rating"],
                "comment": r["comment"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in reviews[:10]  # 先頭10件のみ返す（が全件取得している）
        ],
    }


@router.get("/search/")
def search_products(
    request: Request,
    q: str = Query(..., min_length=1, description="検索キーワード"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
):
    """
    商品名検索 API

    BAD: LIKE '%keyword%' で前後ワイルドカード
      → インデックスが使えず全件 Seq Scan
      → 50,000件の products を全部スキャン

    Chapter2 で pg_trgm インデックスを使った改善を学習
    """
    db_cursor = request.app.state.db_cursor
    offset = (page - 1) * limit

    with db_cursor() as cur:
        # BAD: 前後ワイルドカードの LIKE はインデックス不使用
        cur.execute(
            """
            SELECT p.id, p.name, p.price, p.stock, c.name AS category_name
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.name LIKE %s
            LIMIT %s OFFSET %s
            """,
            (f"%{q}%", limit, offset),
        )
        items = cur.fetchall()

        cur.execute(
            "SELECT COUNT(*) FROM products WHERE name LIKE %s",
            (f"%{q}%",),
        )
        total = cur.fetchone()["count"]

    return {
        "query": q,
        "items": [dict(i) for i in items],
        "total": total,
        "page": page,
        "limit": limit,
    }
