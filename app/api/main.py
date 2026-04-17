"""
main.py (TUNED): FastAPI エントリポイント — チューニング済み版

改善点:
  - Redis クライアントを起動時に初期化して app.state に保持
  - ルーターで redis_client を参照可能にする
"""

import os
import time
import logging
import psycopg2
import psycopg2.extras
import redis as redis_lib
from contextlib import contextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dojo_api_tuned")

app = FastAPI(
    title="Performance Tuning Dojo API [TUNED]",
    description="最適化済みECサイトAPI — インデックス・N+1解消・Redisキャッシュ適用済み",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── DB接続 ────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://dojo:dojo_pass@localhost:5432/dojo_db")

def get_db_connection():
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = False
    return conn

@contextmanager
def db_cursor():
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

app.state.db_cursor = db_cursor

# ── Redis クライアント初期化 ──────────────────────────────────
# GOOD: 起動時に一度だけ接続し、app.state で全ルーターから参照可能にする
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
try:
    _redis = redis_lib.from_url(REDIS_URL, decode_responses=True)
    _redis.ping()
    app.state.redis_client = _redis
    logger.info("Redis connected — caching ENABLED")
except Exception as e:
    app.state.redis_client = None
    logger.warning(f"Redis connection failed ({e}) — caching DISABLED")

# ── ミドルウェア：リクエスト時間計測 ──────────────────────────
@app.middleware("http")
async def log_request_duration(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    logger.info(
        f"{request.method} {request.url.path} "
        f"→ {response.status_code} ({duration_ms:.1f}ms)"
    )
    response.headers["X-Response-Time-Ms"] = f"{duration_ms:.1f}"
    return response

# ── ルーター登録 ──────────────────────────────────────────────
from routers import products, orders  # noqa: E402

app.include_router(products.router, prefix="/api/products", tags=["products"])
app.include_router(orders.router,   prefix="/api/orders",   tags=["orders"])

# ── ヘルスチェック ────────────────────────────────────────────
@app.get("/health", tags=["system"])
def health_check():
    status = {"api": "ok", "db": "unknown", "redis": "unknown"}
    try:
        with db_cursor() as cur:
            cur.execute("SELECT 1")
        status["db"] = "ok"
    except Exception as e:
        status["db"] = f"error: {e}"
    try:
        r = redis_lib.from_url(REDIS_URL)
        r.ping()
        status["redis"] = "ok"
    except Exception as e:
        status["redis"] = f"error: {e}"
    return status


@app.get("/api/stats", tags=["system"])
def query_stats():
    """pg_stat_statements から上位10件の遅いクエリを返す"""
    with db_cursor() as cur:
        cur.execute("""
            SELECT
                calls,
                round(total_exec_time::numeric, 2) AS total_ms,
                round(mean_exec_time::numeric, 2)  AS mean_ms,
                round(stddev_exec_time::numeric, 2) AS stddev_ms,
                rows,
                left(query, 120)                    AS query_preview
            FROM pg_stat_statements
            WHERE query NOT LIKE '%pg_stat_statements%'
            ORDER BY mean_exec_time DESC
            LIMIT 10
        """)
        return {"slow_queries": cur.fetchall()}
