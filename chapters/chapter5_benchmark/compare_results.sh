#!/usr/bin/env bash
# ============================================================
# compare_results.sh : 改善前後のベンチマーク比較スクリプト
#
# 使い方:
#   chmod +x compare_results.sh
#   ./compare_results.sh
#
# 前提:
#   - k6 がインストール済み (https://k6.io)
#   - docker-compose が起動済み
#   - BASE_URL が設定済み（デフォルト: http://localhost:8000）
# ============================================================

set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESULTS_DIR="${SCRIPT_DIR}/results"
mkdir -p "${RESULTS_DIR}"

# ── 色付き出力 ────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; BOLD='\033[1m'; RESET='\033[0m'

log()  { echo -e "${BLUE}[INFO]${RESET} $*"; }
ok()   { echo -e "${GREEN}[OK]${RESET}   $*"; }
warn() { echo -e "${YELLOW}[WARN]${RESET} $*"; }
err()  { echo -e "${RED}[ERR]${RESET}  $*"; }

# ── 前提チェック ──────────────────────────────────────────
check_prerequisites() {
  log "前提チェック中..."

  if ! command -v k6 &>/dev/null; then
    err "k6 が見つかりません"
    echo "  インストール: https://k6.io/docs/getting-started/installation/"
    echo "  Mac:   brew install k6"
    echo "  Linux: snap install k6"
    exit 1
  fi

  if ! curl -sf "${BASE_URL}/health" > /dev/null 2>&1; then
    err "API が応答していません: ${BASE_URL}/health"
    echo "  docker-compose up -d で起動してください"
    exit 1
  fi

  ok "前提チェック完了"
}

# ── pg_stat_statements のリセット ─────────────────────────
reset_pg_stats() {
  log "pg_stat_statements をリセット..."
  docker exec dojo_postgres psql -U dojo -d dojo_db \
    -c "SELECT pg_stat_statements_reset();" > /dev/null 2>&1 || true
}

# ── Redis のフラッシュ（キャッシュを空にする）────────────
flush_redis() {
  log "Redis キャッシュをフラッシュ..."
  docker exec dojo_redis redis-cli FLUSHALL > /dev/null 2>&1 || true
}

# ── ロードテストの実行 ────────────────────────────────────
run_load_test() {
  local stage="$1"
  local output_file="${RESULTS_DIR}/${stage}_results.json"
  local summary_file="${RESULTS_DIR}/${stage}_summary.txt"

  log "ロードテスト実行中: STAGE=${stage}"
  echo "  仮想ユーザー: 50人"
  echo "  実行時間: 60秒"
  echo "  出力先: ${output_file}"
  echo ""

  k6 run \
    --env STAGE="${stage}" \
    --env BASE_URL="${BASE_URL}" \
    --out "json=${output_file}" \
    --summary-export "${summary_file}" \
    "${SCRIPT_DIR}/load_test.js" 2>&1 | tee "${RESULTS_DIR}/${stage}_log.txt"

  ok "ロードテスト完了: ${stage}"
}

# ── DB クエリ統計の収集 ───────────────────────────────────
collect_db_stats() {
  local stage="$1"
  local stats_file="${RESULTS_DIR}/${stage}_db_stats.txt"

  log "DB クエリ統計を収集中..."

  docker exec dojo_postgres psql -U dojo -d dojo_db -c "
SELECT
    calls,
    round(mean_exec_time::numeric, 2) AS mean_ms,
    round(total_exec_time::numeric, 2) AS total_ms,
    rows,
    left(query, 80) AS query_preview
FROM pg_stat_statements
WHERE query NOT LIKE '%pg_stat_statements%'
  AND query NOT LIKE '%COMMIT%'
ORDER BY total_exec_time DESC
LIMIT 20;
" > "${stats_file}" 2>&1

  ok "DB 統計保存: ${stats_file}"
}

# ── Redis キャッシュ統計の収集 ────────────────────────────
collect_redis_stats() {
  local stage="$1"
  local stats_file="${RESULTS_DIR}/${stage}_redis_stats.txt"

  docker exec dojo_redis redis-cli info stats | \
    grep -E "keyspace_(hits|misses)|total_commands|total_connections" \
    > "${stats_file}" 2>&1 || echo "Redis 統計なし" > "${stats_file}"

  ok "Redis 統計保存: ${stats_file}"
}

# ── JSON から p95/p99/RPS を抽出 ─────────────────────────
extract_metric() {
  local file="$1"
  local metric="$2"
  local stat="$3"

  if [[ ! -f "$file" ]]; then
    echo "N/A"
    return
  fi

  python3 - <<EOF 2>/dev/null || echo "N/A"
import json

data = []
with open("$file") as f:
    for line in f:
        try:
            obj = json.loads(line)
            if obj.get("type") == "Point" and obj.get("metric") == "$metric":
                data.append(obj["data"]["value"])
        except:
            pass

if not data:
    # summary_export から読む
    import json
    try:
        with open("${RESULTS_DIR}/$1".replace("_results.json","_summary.txt")) as f:
            summary = json.load(f)
        val = summary.get("metrics", {}).get("$metric", {}).get("values", {}).get("$stat")
        if val:
            print(f"{val:.1f}")
        else:
            print("N/A")
    except:
        print("N/A")
else:
    data.sort()
    n = len(data)
    if "$stat" == "p(95)":
        print(f"{data[int(n*0.95)]:.1f}")
    elif "$stat" == "p(99)":
        print(f"{data[int(n*0.99)]:.1f}")
    elif "$stat" == "avg":
        print(f"{sum(data)/n:.1f}")
    elif "$stat" == "min":
        print(f"{min(data):.1f}")
    elif "$stat" == "max":
        print(f"{max(data):.1f}")
    else:
        print(f"{data[int(n*0.5)]:.1f}")
EOF
}

# ── 比較レポートの生成 ────────────────────────────────────
generate_report() {
  local before_summary="${RESULTS_DIR}/before_summary.txt"
  local after_summary="${RESULTS_DIR}/after_summary.txt"
  local report_file="${RESULTS_DIR}/comparison_report.txt"

  log "比較レポートを生成中..."

  # Python で summary ファイルからメトリクスを抽出
  python3 - <<'PYEOF' > "${report_file}" 2>/dev/null
import json, os, sys

results_dir = os.environ.get("RESULTS_DIR", "results")

def load_summary(stage):
    path = os.path.join(results_dir, f"{stage}_summary.txt")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        try:
            return json.load(f)
        except:
            return {}

before = load_summary("before")
after  = load_summary("after")

def get_val(data, metric, stat):
    try:
        return data["metrics"][metric]["values"][stat]
    except:
        return None

def fmt(val, unit="ms"):
    if val is None:
        return "N/A"
    if unit == "ms":
        return f"{val:.1f}ms"
    if unit == "rps":
        return f"{val:.1f} req/s"
    if unit == "pct":
        return f"{val*100:.2f}%"
    return f"{val:.2f}"

def improvement(before_val, after_val, lower_is_better=True):
    if before_val is None or after_val is None or before_val == 0:
        return "N/A"
    ratio = after_val / before_val
    if lower_is_better:
        pct = (1 - ratio) * 100
        arrow = "↓" if pct > 0 else "↑"
        return f"{arrow} {abs(pct):.0f}% {'改善' if pct > 0 else '悪化'}"
    else:
        pct = (ratio - 1) * 100
        arrow = "↑" if pct > 0 else "↓"
        return f"{arrow} {abs(pct):.0f}% {'改善' if pct > 0 else '悪化'}"

metrics = [
    ("http_req_duration", "p(95)", "ms", True,  "全体 p95 レイテンシ"),
    ("http_req_duration", "p(99)", "ms", True,  "全体 p99 レイテンシ"),
    ("http_req_duration", "avg",   "ms", True,  "全体 平均レイテンシ"),
    ("http_reqs",         "rate",  "rps", False, "スループット (RPS)"),
    ("http_req_failed",   "rate",  "pct", True,  "エラー率"),
    ("products_list_duration", "p(95)", "ms", True, "商品一覧 p95"),
    ("product_detail_duration","p(95)", "ms", True, "商品詳細 p95"),
    ("orders_list_duration",   "p(95)", "ms", True, "注文一覧 p95"),
]

sep = "=" * 80
print(sep)
print("  DB Performance Tuning Dojo — ベンチマーク比較レポート")
print(sep)
print(f"{'メトリクス':<30} {'改善前':>12} {'改善後':>12} {'変化':>20}")
print("-" * 80)

for metric, stat, unit, lib, label in metrics:
    b = get_val(before, metric, stat)
    a = get_val(after,  metric, stat)
    imp = improvement(b, a, lib)
    print(f"  {label:<28} {fmt(b, unit):>12} {fmt(a, unit):>12} {imp:>20}")

print(sep)
print("\n【Redis キャッシュヒット率】")
for stage in ["before", "after"]:
    stats_file = os.path.join(results_dir, f"{stage}_redis_stats.txt")
    if os.path.exists(stats_file):
        with open(stats_file) as f:
            print(f"  {stage}: {f.read().strip()}")

print("\n【学習まとめ】")
print("  Ch.2 インデックス追加  : Seq Scan → Index Scan")
print("  Ch.3 N+1 解消          : 41クエリ → 1クエリ（商品一覧）")
print("  Ch.4 Redis キャッシュ  : DB毎回 → キャッシュ90%+ ヒット")
print(sep)
PYEOF

  cat "${report_file}"
  ok "レポート保存: ${report_file}"
}

# ── メイン処理 ────────────────────────────────────────────
main() {
  echo ""
  echo -e "${BOLD}========================================${RESET}"
  echo -e "${BOLD}  DB Performance Tuning Dojo            ${RESET}"
  echo -e "${BOLD}  ベンチマーク比較ツール                 ${RESET}"
  echo -e "${BOLD}========================================${RESET}"
  echo ""

  check_prerequisites

  # ── 改善前テスト ──
  echo ""
  echo -e "${YELLOW}━━━ PHASE 1: 改善前ベンチマーク ━━━${RESET}"
  warn "⚠  app/api/routers/ が元の（遅い）状態であることを確認してください"
  warn "⚠  reset_db.sh でDBをリセットしている場合はインデックスなし状態です"
  echo ""
  read -p "改善前テストを開始しますか？ [y/N] " -n 1 -r
  echo ""
  [[ $REPLY =~ ^[Yy]$ ]] || { log "スキップ"; }

  if [[ $REPLY =~ ^[Yy]$ ]]; then
    flush_redis
    reset_pg_stats
    run_load_test "before"
    collect_db_stats "before"
    collect_redis_stats "before"
  fi

  # ── 改善を適用するよう促す ──
  echo ""
  echo -e "${YELLOW}━━━ PHASE 2: 改善を適用してください ━━━${RESET}"
  echo ""
  echo "以下を適用してから次のテストに進んでください:"
  echo "  1. Chapter 2: solution.sql のインデックスを適用"
  echo "     docker exec -it dojo_postgres psql -U dojo -d dojo_db"
  echo "     \\i /path/to/chapters/chapter2_index/solution.sql"
  echo ""
  echo "  2. Chapter 3: after/products.py を app/api/routers/products.py にコピー"
  echo "     cp chapters/chapter3_api_refactor/after/products.py app/api/routers/products.py"
  echo ""
  echo "  3. Chapter 4: after/products.py をさらに上書き"
  echo "     cp chapters/chapter4_redis/after/products.py app/api/routers/products.py"
  echo ""
  read -p "改善を適用しましたか？改善後テストを開始しますか？ [y/N] " -n 1 -r
  echo ""
  [[ $REPLY =~ ^[Yy]$ ]] || { log "テスト終了"; exit 0; }

  # ── 改善後テスト ──
  echo ""
  echo -e "${GREEN}━━━ PHASE 3: 改善後ベンチマーク ━━━${RESET}"
  flush_redis
  reset_pg_stats
  run_load_test "after"
  collect_db_stats "after"
  collect_redis_stats "after"

  # ── レポート生成 ──
  echo ""
  echo -e "${BOLD}━━━ PHASE 4: 比較レポート ━━━${RESET}"
  RESULTS_DIR="${RESULTS_DIR}" generate_report

  echo ""
  ok "全てのベンチマークが完了しました！"
  echo "  結果ファイル: ${RESULTS_DIR}/"
}

main "$@"
