#!/usr/bin/env bash
# ============================================================
# reset_db.sh : DBをチューニング前の初期状態に戻す
#
# 使い方:
#   chmod +x scripts/reset_db.sh
#   ./scripts/reset_db.sh
#
# 何をするか:
#   1. PostgreSQL コンテナを再作成（ボリューム削除）
#   2. init.sql → seed.sql を再実行
#   3. インデックスなし・初期APIコードの状態に戻す
#
# 注意:
#   - DB のデータが全て削除されます
#   - app/api/routers/*.py は元に戻しません（手動でgit checkoutしてください）
# ============================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; BOLD='\033[1m'; RESET='\033[0m'

log()  { echo -e "${BLUE}[INFO]${RESET} $*"; }
ok()   { echo -e "${GREEN}[OK]${RESET}   $*"; }
warn() { echo -e "${YELLOW}[WARN]${RESET} $*"; }

echo ""
echo -e "${BOLD}========================================${RESET}"
echo -e "${BOLD}  DB リセット（チューニング前の状態へ）  ${RESET}"
echo -e "${BOLD}========================================${RESET}"
echo ""

warn "⚠ この操作は DB の全データを削除して再作成します"
warn "⚠ app/api/routers/*.py のコードは変更しません"
echo ""
read -p "本当にリセットしますか？ [y/N] " -n 1 -r
echo ""
[[ $REPLY =~ ^[Yy]$ ]] || { log "キャンセルしました"; exit 0; }

cd "${PROJECT_ROOT}"

# Step1: PostgreSQL ボリュームを削除して再作成
log "Step1: PostgreSQL コンテナとボリュームを停止・削除..."
docker-compose stop postgres redis
docker-compose rm -f postgres

# ボリュームを削除（データをリセット）
docker volume rm "$(basename "${PROJECT_ROOT}")_postgres_data" 2>/dev/null || \
  docker volume rm performance-tuning-dojo2_postgres_data 2>/dev/null || \
  docker volume rm performance-tuning-dojo_postgres_data 2>/dev/null || \
  warn "ボリューム名が見つかりません。手動で確認してください: docker volume ls"

# Step2: PostgreSQL を再起動（init.sql + seed.sql が自動実行される）
log "Step2: PostgreSQL を再起動中（init.sql + seed.sql を再実行）..."
docker-compose up -d postgres

log "PostgreSQL の起動を待っています..."
until docker-compose exec postgres pg_isready -U dojo -d dojo_db > /dev/null 2>&1; do
  echo -n "."
  sleep 2
done
echo ""
ok "PostgreSQL が起動しました"

# Step3: Redis もリセット
log "Step3: Redis を再起動..."
docker-compose up -d redis

# Step4: API も再起動（コードの変更を反映）
log "Step4: API サービスを再起動..."
docker-compose restart api

# Step5: 状態確認
log "Step5: データ件数を確認..."
sleep 3

docker-compose exec postgres psql -U dojo -d dojo_db -c "
SELECT
    tablename,
    n_live_tup AS rows
FROM pg_stat_user_tables
WHERE schemaname = 'public'
ORDER BY n_live_tup DESC;
" 2>/dev/null || warn "テーブル統計がまだ更新されていません（しばらく待ってから確認してください）"

log "インデックス状況を確認（ほぼなし = 正常）..."
docker-compose exec postgres psql -U dojo -d dojo_db -c "
SELECT tablename, COUNT(*) AS index_count
FROM pg_indexes
WHERE schemaname = 'public'
GROUP BY tablename
ORDER BY tablename;
"

echo ""
ok "DB リセット完了！"
echo ""
echo "次のステップ:"
echo "  1. API コードを元に戻す場合:"
echo "     git checkout app/api/routers/"
echo ""
echo "  2. フロントエンドで確認:"
echo "     http://localhost:3000"
echo ""
echo "  3. Chapter 1 からやり直す:"
echo "     cat chapters/chapter1_slow_query/README.md"
