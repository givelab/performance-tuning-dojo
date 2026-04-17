"""
routers/orders.py (TUNED): 最適化済み注文 API

【改善点】
  Ch.2 インデックス:
    - idx_orders_user_id          → ユーザー別注文が Seq Scan → Index Scan
    - idx_orders_status           → ステータス絞り込み高速化
    - idx_orders_created_at       → 日付範囲検索高速化
    - idx_orders_user_created     → 複合絞り込み (user + date)
    - idx_order_items_order_id    → 注文明細取得高速化

  Ch.3 N+1解消 + Python側フィルタ廃止:
    - list_orders: 全件Python取得 → SQL WHERE/LIMIT + 2クエリ構成
      (orders 1本 + items一括 1本 = 合計2クエリ、どんな件数でも固定)
    - order_stats: Python集計 → GROUP BY でDB側に委譲
    - get_order:   4クエリ (3層N+1) → 2クエリ (JOIN)

  Ch.4 Redis キャッシュ:
    - order_stats: TTL 300秒 (変化が少ない統計データ)
    - get_order:   TTL 60秒  (注文詳細)
"""

import json
import logging
from datetime import date
from typing import Optional
from fastapi import APIRouter, HTTPException, Query, Request

logger = logging.getLogger("dojo_api_tuned.orders")
router = APIRouter()

CACHE_TTL_STATS  = 300   # 統計: 5分
CACHE_TTL_DETAIL = 60    # 注文詳細: 1分


@router.get("/")
def list_orders(
    request: Request,
    user_id:   Optional[int]  = Query(default=None, description="ユーザーIDでフィルタ"),
    status:    Optional[str]  = Query(default=None, description="ステータスでフィルタ"),
    date_from: Optional[date] = Query(default=None, description="開始日 (YYYY-MM-DD)"),
    date_to:   Optional[date] = Query(default=None, description="終了日 (YYYY-MM-DD)"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
):
    """
    GOOD: WHERE条件を SQL 側で処理 + N+1解消 (合計2クエリ)
    ─────────────────────────────────────────────────────────
    改善前:
      1. SELECT * FROM orders                          (100,000行全件取得)
      2. Python でフィルタ・ページネーション
      3. 注文ごとに SELECT * FROM order_items          (N+1)
      4. 明細ごとに SELECT name FROM products          (N+1 ネスト)
      → ワーストケース: 1 + 20 + 60 = 81クエリ以上

    改善後:
      1. SQL に WHERE/LIMIT/OFFSET → 必要分だけ取得
         COUNT(*) OVER() で総数も同時取得
      2. 取得した order_ids を ANY() で一括取得 (items + products JOIN)
      → 常に 2クエリ固定
    """
    db_cursor = request.app.state.db_cursor
    offset    = (page - 1) * limit

    with db_cursor() as cur:
        # ── GOOD: WHERE条件を SQL 側に移動 ─────────────────────
        conditions = []
        params     = []
        if user_id:
            conditions.append("o.user_id = %s")
            params.append(user_id)
        if status:
            conditions.append("o.status = %s")
            params.append(status)
        if date_from:
            conditions.append("o.created_at >= %s")
            params.append(date_from)
        if date_to:
            conditions.append("o.created_at < %s")
            params.append(date_to)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""

        # クエリ①: 注文一覧 (LIMIT付き + 総数をウィンドウ関数で同時取得)
        cur.execute(f"""
            SELECT
                o.id, o.user_id, o.status, o.total_amount, o.created_at,
                COUNT(*) OVER() AS total_count
            FROM orders o
            {where}
            ORDER BY o.created_at DESC
            LIMIT %s OFFSET %s
        """, params + [limit, offset])
        orders = cur.fetchall()

        if not orders:
            return {"items": [], "total": 0, "page": page, "limit": limit, "pages": 0}

        total     = orders[0]["total_count"]
        order_ids = [o["id"] for o in orders]

        # クエリ②: 全注文分の明細を ANY() で一括取得 — N+1解消
        # ANY(%s) に配列を渡すことで WHERE order_id IN (...) と同等
        cur.execute("""
            SELECT
                oi.order_id, oi.quantity, oi.unit_price,
                p.name AS product_name
            FROM order_items oi
            JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id = ANY(%s)
        """, (order_ids,))
        all_items = cur.fetchall()

    # Python側でグループ化 (DBから届いたデータを整理するだけ)
    items_by_order: dict = {}
    for item in all_items:
        oid = item["order_id"]
        items_by_order.setdefault(oid, []).append({
            "product_name": item["product_name"],
            "quantity":     item["quantity"],
            "unit_price":   float(item["unit_price"]),
        })

    result_items = [
        {
            "id":           o["id"],
            "user_id":      o["user_id"],
            "status":       o["status"],
            "total_amount": float(o["total_amount"]),
            "created_at":   o["created_at"].isoformat(),
            "items":        items_by_order.get(o["id"], []),
        }
        for o in orders
    ]

    logger.info(
        f"list_orders: {len(result_items)} 件取得 (total={total}, page={page}, 2クエリ完了)"
    )

    return {
        "items": result_items,
        "total": total,
        "page":  page,
        "limit": limit,
        "pages": (total + limit - 1) // limit,
    }


@router.get("/stats")
def order_stats(request: Request):
    """
    GOOD: GROUP BY を DB 側に委譲 + Redis キャッシュ
    ─────────────────────────────────────────────────────────
    改善前: SELECT * FROM orders (100,000行) → Python dict で集計
    改善後: GROUP BY status → DB が1クエリで集計して返す
    + キャッシュ (TTL 5分): 統計は頻繁に変わらないのでキャッシュ効果大
    """
    db_cursor = request.app.state.db_cursor
    redis     = request.app.state.redis_client

    cache_key = "tuned:order:stats"
    if redis:
        cached = redis.get(cache_key)
        if cached:
            logger.info("order_stats: cache HIT")
            return json.loads(cached)

    with db_cursor() as cur:
        # GOOD: GROUP BY でDB側に集計
        cur.execute("""
            SELECT
                status,
                COUNT(*)          AS count,
                SUM(total_amount) AS total_amount
            FROM orders
            GROUP BY status
            ORDER BY status
        """)
        rows = cur.fetchall()

    stats = {
        r["status"]: {
            "count":        r["count"],
            "total_amount": float(r["total_amount"]),
        }
        for r in rows
    }
    total_orders = sum(r["count"] for r in rows)
    result = {"stats": stats, "total_orders": total_orders}

    if redis:
        redis.setex(cache_key, CACHE_TTL_STATS, json.dumps(result))
        logger.info(f"order_stats: cache SET (TTL={CACHE_TTL_STATS}s)")

    return result


@router.get("/{order_id}")
def get_order(order_id: int, request: Request):
    """
    GOOD: JOIN で 3層N+1 → 2クエリ化 + Redis キャッシュ
    ─────────────────────────────────────────────────────────
    改善前: 1注文5明細の場合
      1. SELECT * FROM orders WHERE id=?
      2. SELECT name,email FROM users WHERE id=?
      3. SELECT * FROM order_items WHERE order_id=?
      4. SELECT name FROM products WHERE id=?  × 5  (N+1)
      5. SELECT name FROM categories WHERE id=?× 5  (N+1 ネスト)
      合計: 13クエリ

    改善後:
      1. orders JOIN users (注文+ユーザー情報)
      2. order_items JOIN products JOIN categories (明細+商品+カテゴリ一括)
      合計: 2クエリ (+ キャッシュヒット時は0クエリ)
    """
    db_cursor = request.app.state.db_cursor
    redis     = request.app.state.redis_client

    cache_key = f"tuned:order:{order_id}"
    if redis:
        cached = redis.get(cache_key)
        if cached:
            logger.info(f"get_order: cache HIT (order_id={order_id})")
            return json.loads(cached)

    with db_cursor() as cur:
        # クエリ①: orders + users を JOIN で一括取得
        cur.execute("""
            SELECT
                o.id, o.status, o.total_amount, o.created_at,
                u.id    AS user_id,
                u.name  AS user_name,
                u.email AS user_email
            FROM orders o
            JOIN users u ON u.id = o.user_id
            WHERE o.id = %s
        """, (order_id,))
        order = cur.fetchone()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        # クエリ②: order_items + products + categories を JOIN で一括取得
        cur.execute("""
            SELECT
                oi.product_id, oi.quantity, oi.unit_price,
                p.name  AS product_name,
                c.name  AS category_name
            FROM order_items oi
            JOIN products p   ON p.id = oi.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE oi.order_id = %s
        """, (order_id,))
        items = cur.fetchall()

    result = {
        "id": order["id"],
        "user": {
            "id":    order["user_id"],
            "name":  order["user_name"],
            "email": order["user_email"],
        },
        "status":       order["status"],
        "total_amount": float(order["total_amount"]),
        "created_at":   order["created_at"].isoformat(),
        "items": [
            {
                "product_id":    item["product_id"],
                "product_name":  item["product_name"],
                "category_name": item["category_name"],
                "quantity":      item["quantity"],
                "unit_price":    float(item["unit_price"]),
                "subtotal":      item["quantity"] * float(item["unit_price"]),
            }
            for item in items
        ],
    }

    if redis:
        redis.setex(cache_key, CACHE_TTL_DETAIL, json.dumps(result))
        logger.info(f"get_order: cache SET (order_id={order_id}, TTL={CACHE_TTL_DETAIL}s)")

    return result
