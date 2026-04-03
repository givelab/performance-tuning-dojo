"""
main.py : FastAPI アプリケーションのエントリポイント

起動方法:
    uvicorn main:app --host 0.0.0.0 --port 8000 --reload

API ドキュメント:
    http://localhost:8000/docs  （Swagger UI）
    http://localhost:8000/redoc （ReDoc）
"""

import os
import time
import logging
import psycopg2
import psycopg2.extras
from contextlib import contextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

# ── ロギング設定 ──────────────────────────────────────────────
# Chapter1: APIレイヤーでもクエリ実行時間を記録する
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dojo_api")

# ── アプリ初期化 ──────────────────────────────────────────────
app = FastAPI(
    title="Performance Tuning Dojo API",
    description="わざと遅い実装のECサイトAPI。チューニングしてみよう！",
    version="1.0.0",
)

# CORS（フロントエンドから呼び出せるように）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── DB接続 ────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://dojo:dojo_pass@localhost:5432/dojo_db")

def get_db_connection():
    """
    DB接続を返す。
    本来は接続プールを使うべきだが、チューニング体験のために
    シンプルな実装にしている。
    """
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = False
    return conn

@contextmanager
def db_cursor():
    """DB カーソルをコンテキストマネージャとして提供"""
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

# DB接続をアプリの state に保持（routers から参照できるよう）
app.state.db_cursor = db_cursor

# ── ミドルウェア：リクエスト時間計測 ──────────────────────────
@app.middleware("http")
async def log_request_duration(request: Request, call_next):
    """
    Chapter1 学習ポイント:
    APIレイヤーでリクエスト時間を計測することで、
    どのエンドポイントが遅いかを特定できる。
    """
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
    """DB・Redis の疎通確認"""
    import redis as redis_client

    status = {"api": "ok", "db": "unknown", "redis": "unknown"}

    # DB チェック
    try:
        with db_cursor() as cur:
            cur.execute("SELECT 1")
        status["db"] = "ok"
    except Exception as e:
        status["db"] = f"error: {e}"

    # Redis チェック
    try:
        r = redis_client.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0")
        )
        r.ping()
        status["redis"] = "ok"
    except Exception as e:
        status["redis"] = f"error: {e}"

    return status


@app.get("/api/stats", tags=["system"])
def query_stats():
    """
    Chapter1 学習ポイント:
    pg_stat_statements から上位10件の遅いクエリを返す。
    実際の EXPLAIN ANALYZE と組み合わせて使う。
    """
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
