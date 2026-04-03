#!/usr/bin/env bash
# ============================================================
# check_progress.sh : 現在の状態をスコア表示
#
# 使い方:
#   chmod +x scripts/check_progress.sh
#   ./scripts/check_progress.sh
#
# 各Chapterの完了状態を自動検出してスコアを表示します
# ============================================================

set -euo pipefail

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; BOLD='\033[1m'; CYAN='\033[0;36m'; RESET='\033[0m'

SCORE=0
MAX_SCORE=100

pass() { echo -e "  ${GREEN}✓ PASS${RESET} $*"; SCORE=$((SCORE + $1)); }
fail() { echo -e "  ${RED}✗ FAIL${RESET} $*"; }
info() { echo -e "  ${BLUE}ℹ INFO${RESET} $*"; }

check_db() {
  docker-compose exec -T postgres psql -U dojo -d dojo_db -t -A -c "$1" 2>/dev/null || echo ""
}

check_api() {
  curl -sf "http://localhost:8000$1" 2>/dev/null || echo ""
}

echo ""
echo -e "${BOLD}╔══════════════════════════════════════════════╗${RESET}"
echo -e "${BOLD}║   DB Performance Tuning Dojo — 進捗チェック   ║${RESET}"
echo -e "${BOLD}╚══════════════════════════════════════════════╝${RESET}"
echo ""

# ────────────────────────────────────────────────────────────
echo -e "${CYAN}━━━ Chapter 1: 環境確認 ━━━${RESET}"
# ────────────────────────────────────────────────────────────

# API が起動しているか
api_health=$(check_api "/health")
if echo "$api_health" | grep -q '"api":"ok"'; then
  pass 5 "API が起動しています"
else
  fail "API が起動していません (docker-compose up -d)"
fi

# DB が起動しているか
db_ok=$(check_db "SELECT 1" | head -1)
if [[ "$db_ok" == "1" ]]; then
  pass 5 "PostgreSQL が起動しています"
else
  fail "PostgreSQL が起動していません"
fi

# pg_stat_statements が有効か
pg_stat=$(check_db "SELECT COUNT(*) FROM pg_stat_statements LIMIT 1")
if [[ -n "$pg_stat" ]]; then
  pass 5 "pg_stat_statements が有効です"
else
  fail "pg_stat_statements が無効です"
fi

# データが投入されているか
product_count=$(check_db "SELECT COUNT(*) FROM products")
order_count=$(check_db "SELECT COUNT(*) FROM orders")
if [[ "${product_count:-0}" -gt 10000 ]]; then
  pass 5 "データ投入済み (products: ${product_count}, orders: ${order_count})"
else
  fail "データが少なすぎます (products: ${product_count:-0}件)"
fi

echo ""

# ────────────────────────────────────────────────────────────
echo -e "${CYAN}━━━ Chapter 2: インデックス設計 ━━━${RESET}"
# ────────────────────────────────────────────────────────────

# 必須インデックスの存在確認
check_index() {
  local table="$1"
  local col="$2"
  local result
  result=$(check_db "
    SELECT COUNT(*) FROM pg_indexes
    WHERE schemaname='public'
      AND tablename='${table}'
      AND indexdef LIKE '%${col}%'
  ")
  echo "${result:-0}"
}

idx_cat=$(check_index "products" "category_id")
if [[ "${idx_cat:-0}" -gt 0 ]]; then
  pass 10 "products.category_id にインデックスあり"
else
  fail "products.category_id にインデックスなし (exercise.sql を参照)"
fi

idx_order_user=$(check_index "orders" "user_id")
if [[ "${idx_order_user:-0}" -gt 0 ]]; then
  pass 10 "orders.user_id にインデックスあり"
else
  fail "orders.user_id にインデックスなし"
fi

idx_order_created=$(check_index "orders" "created_at")
if [[ "${idx_order_created:-0}" -gt 0 ]]; then
  pass 5 "orders.created_at にインデックスあり"
else
  fail "orders.created_at にインデックスなし"
fi

idx_oi_order=$(check_index "order_items" "order_id")
if [[ "${idx_oi_order:-0}" -gt 0 ]]; then
  pass 5 "order_items.order_id にインデックスあり"
else
  fail "order_items.order_id にインデックスなし"
fi

idx_rev_prod=$(check_index "reviews" "product_id")
if [[ "${idx_rev_prod:-0}" -gt 0 ]]; then
  pass 5 "reviews.product_id にインデックスあり"
else
  fail "reviews.product_id にインデックスなし"
fi

echo ""

# ────────────────────────────────────────────────────────────
echo -e "${CYAN}━━━ Chapter 3: APIリファクタ ━━━${RESET}"
# ────────────────────────────────────────────────────────────

# pg_stat_statements をリセットしてAPIを1回叩く
check_db "SELECT pg_stat_statements_reset()" > /dev/null 2>&1 || true
check_api "/api/products/?limit=20" > /dev/null 2>&1 || true
sleep 1

# 商品一覧で発行されるクエリ数を確認
query_count=$(check_db "
  SELECT COUNT(*) FROM pg_stat_statements
  WHERE query NOT LIKE '%pg_stat_statements%'
    AND query NOT LIKE '%COMMIT%'
    AND query NOT LIKE '%BEGIN%'
    AND query NOT LIKE '%reset%'
" | tr -d ' ')

info "商品一覧1回のリクエストで発行されたクエリ種類: ${query_count:-?}種"

if [[ "${query_count:-99}" -le 3 ]]; then
  pass 10 "N+1 解消済み (クエリ種類数: ${query_count})"
elif [[ "${query_count:-99}" -le 10 ]]; then
  fail "N+1 が残っている可能性 (クエリ種類: ${query_count})"
else
  fail "N+1 未解消 (クエリ種類: ${query_count} — 多すぎます)"
fi

# カテゴリを JOIN で取得しているか
join_check=$(check_db "
  SELECT COUNT(*) FROM pg_stat_statements
  WHERE query LIKE '%JOIN categories%'
" | tr -d ' ')

if [[ "${join_check:-0}" -gt 0 ]]; then
  pass 5 "カテゴリを JOIN で取得しています"
else
  fail "カテゴリを JOIN せず個別取得している可能性があります"
fi

echo ""

# ────────────────────────────────────────────────────────────
echo -e "${CYAN}━━━ Chapter 4: Redis キャッシュ ━━━${RESET}"
# ────────────────────────────────────────────────────────────

# Redis が起動しているか
redis_ping=$(docker exec dojo_redis redis-cli ping 2>/dev/null || echo "")
if [[ "$redis_ping" == "PONG" ]]; then
  pass 5 "Redis が起動しています"
else
  fail "Redis が起動していません"
fi

# 商品詳細を2回叩いてキャッシュが機能しているか確認
check_api "/api/products/1000" > /dev/null 2>&1 || true
check_api "/api/products/1000" > /dev/null 2>&1 || true
sleep 1

redis_hits=$(docker exec dojo_redis redis-cli info stats 2>/dev/null | grep keyspace_hits | cut -d: -f2 | tr -d '\r')
redis_misses=$(docker exec dojo_redis redis-cli info stats 2>/dev/null | grep keyspace_misses | cut -d: -f2 | tr -d '\r')
redis_keys=$(docker exec dojo_redis redis-cli dbsize 2>/dev/null || echo 0)

info "Redis キー数: ${redis_keys}, ヒット: ${redis_hits:-0}, ミス: ${redis_misses:-0}"

if [[ "${redis_keys:-0}" -gt 0 ]]; then
  pass 10 "Redis にキャッシュが保存されています (${redis_keys} keys)"
else
  fail "Redis にキャッシュが保存されていません (Chapter4 を完了してください)"
fi

hits="${redis_hits:-0}"; misses="${redis_misses:-0}"
total=$((hits + misses))
if [[ "$total" -gt 0 && "$hits" -gt 0 ]]; then
  hit_rate=$((hits * 100 / total))
  if [[ "$hit_rate" -ge 50 ]]; then
    pass 5 "キャッシュヒット率: ${hit_rate}%"
  else
    fail "キャッシュヒット率が低い: ${hit_rate}%"
  fi
fi

echo ""

# ────────────────────────────────────────────────────────────
echo -e "${CYAN}━━━ 最終スコア ━━━${RESET}"
# ────────────────────────────────────────────────────────────

PERCENT=$((SCORE * 100 / MAX_SCORE))

echo ""
echo -e "${BOLD}スコア: ${SCORE} / ${MAX_SCORE} 点 (${PERCENT}%)${RESET}"
echo ""

if [[ "$PERCENT" -ge 90 ]]; then
  echo -e "${GREEN}${BOLD}🏆 EXCELLENT! 全Chapterをマスターしました！${RESET}"
  echo "  Chapter 5 のベンチマークで改善効果を数値で確認してみましょう"
elif [[ "$PERCENT" -ge 70 ]]; then
  echo -e "${YELLOW}${BOLD}👍 GOOD! もう少しで完成です${RESET}"
  echo "  上記の FAIL 項目に取り組んでみましょう"
elif [[ "$PERCENT" -ge 50 ]]; then
  echo -e "${BLUE}${BOLD}📚 LEARNING... 着実に進んでいます${RESET}"
  echo "  Chapter 2（インデックス）と Chapter 3（N+1解消）に集中しましょう"
else
  echo -e "${RED}${BOLD}🔰 START! まずは環境を起動しましょう${RESET}"
  echo "  docker-compose up --build -d"
  echo "  cat chapters/chapter1_slow_query/README.md"
fi

echo ""
