"""
routers/orders.py : 注文一覧・詳細 API

【意図的な問題点】（Chapter1〜4 で順番に解決する）
  1. 全件取得後にアプリ側でフィルタリング（DB 側で絞り込まない）
  2. N+1 問題: 注文ごとに order_items を個別取得
  3. N+1 問題: 注文明細ごとに product 名を個別取得
  4. 日付フィルタなのに created_at インデックスなし
  5. Redis 未使用: ユーザー別注文サマリのキャッシュなし
"""

import logging
from datetime import datetime, date
from typing import Optional
from fastapi import APIRouter, HTTPException, Query, Request

logger = logging.getLogger("dojo_api.orders")
router = APIRouter()


@router.get("/")
def list_orders(
    request: Request,
    user_id: Optional[int] = Query(default=None, description="ユーザーIDでフィルタ"),
    status: Optional[str] = Query(default=None, description="ステータスでフィルタ"),
    date_from: Optional[date] = Query(default=None, description="開始日 (YYYY-MM-DD)"),
    date_to: Optional[date] = Query(default=None, description="終了日 (YYYY-MM-DD)"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
):
    """
    注文一覧取得 API

    BAD: orders を全件取得してからアプリ側でフィルタリング
      → 10万件の注文を全部 Python に読み込んでからフィルタ
      → メモリ使用量も爆発する

    BAD: ページネーションも OFFSET 方式
      → page=5000 なら 100,000 件スキャン後に20件返す
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        # BAD: WHERE 条件なしで全件取得！
        # user_id, status, date 全てのフィルタを無視して全件取得
        cur.execute("SELECT * FROM orders ORDER BY created_at DESC")
        all_orders = cur.fetchall()

        # BAD: Python 側でフィルタリング（DB でやるべき）
        filtered = []
        for order in all_orders:
            if user_id and order["user_id"] != user_id:
                continue
            if status and order["status"] != status:
                continue
            if date_from and order["created_at"].date() < date_from:
                continue
            if date_to and order["created_at"].date() > date_to:
                continue
            filtered.append(order)

        # BAD: Python 側でページネーション
        total = len(filtered)
        offset = (page - 1) * limit
        paginated = filtered[offset: offset + limit]

        result = []
        for order in paginated:
            # BAD: N+1 問題
            # 注文ごとに order_items を個別クエリで取得
            cur.execute(
                "SELECT * FROM order_items WHERE order_id = %s",
                (order["id"],),
            )
            items = cur.fetchall()

            # BAD: N+1 のさらにネスト
            # 明細ごとに product 名を個別クエリで取得
            item_details = []
            for item in items:
                cur.execute(
                    "SELECT name FROM products WHERE id = %s",
                    (item["product_id"],),
                )
                product = cur.fetchone()
                item_details.append({
                    "product_name": product["name"] if product else "不明",
                    "quantity": item["quantity"],
                    "unit_price": float(item["unit_price"]),
                })

            result.append({
                "id": order["id"],
                "user_id": order["user_id"],
                "status": order["status"],
                "total_amount": float(order["total_amount"]),
                "created_at": order["created_at"].isoformat(),
                "items": item_details,
            })

    logger.warning(
        f"list_orders: 全 {len(all_orders)} 件取得後に {total} 件にフィルタ "
        f"（page={page}）— これは非常に非効率！"
    )

    return {
        "items": result,
        "total": total,
        "page": page,
        "limit": limit,
        "pages": (total + limit - 1) // limit if total > 0 else 0,
    }


@router.get("/stats")
def order_stats(request: Request):
    """
    注文統計 API

    BAD: ステータス別件数をアプリ側で集計
      → 全件取得してから Python の dict で集計
      → GROUP BY を DB 側でやれば一発で済む
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        # BAD: 全件取得して Python 側で集計
        cur.execute("SELECT status, total_amount FROM orders")
        all_orders = cur.fetchall()

    # BAD: アプリ側で集計（GROUP BY でDB側に任せるべき）
    stats = {}
    for order in all_orders:
        s = order["status"]
        if s not in stats:
            stats[s] = {"count": 0, "total_amount": 0.0}
        stats[s]["count"] += 1
        stats[s]["total_amount"] += float(order["total_amount"])

    return {"stats": stats, "total_orders": len(all_orders)}


@router.get("/{order_id}")
def get_order(order_id: int, request: Request):
    """
    注文詳細取得 API

    BAD: キャッシュなし + N+1 問題
    """
    db_cursor = request.app.state.db_cursor

    with db_cursor() as cur:
        cur.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
        order = cur.fetchone()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        # BAD: ユーザー情報を個別クエリで取得
        cur.execute("SELECT name, email FROM users WHERE id = %s", (order["user_id"],))
        user = cur.fetchone()

        # BAD: order_items を個別クエリで取得
        cur.execute("SELECT * FROM order_items WHERE order_id = %s", (order_id,))
        items = cur.fetchall()

        item_details = []
        for item in items:
            # BAD: product 情報をさらに個別クエリで取得（N+1 のネスト）
            cur.execute(
                "SELECT name, price, category_id FROM products WHERE id = %s",
                (item["product_id"],),
            )
            product = cur.fetchone()

            if product:
                # BAD: category 情報もさらに個別クエリ（N+1 の 3層ネスト！）
                cur.execute(
                    "SELECT name FROM categories WHERE id = %s",
                    (product["category_id"],),
                )
                category = cur.fetchone()
            else:
                category = None

            item_details.append({
                "product_id": item["product_id"],
                "product_name": product["name"] if product else "不明",
                "category_name": category["name"] if category else "不明",
                "quantity": item["quantity"],
                "unit_price": float(item["unit_price"]),
                "subtotal": item["quantity"] * float(item["unit_price"]),
            })

    return {
        "id": order["id"],
        "user": {
            "id": order["user_id"],
            "name": user["name"] if user else "不明",
            "email": user["email"] if user else "不明",
        },
        "status": order["status"],
        "total_amount": float(order["total_amount"]),
        "created_at": order["created_at"].isoformat(),
        "items": item_details,
    }
