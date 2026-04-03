FROM postgres:16-alpine

# init.sql → スキーマ定義（インデックスなし・意図的な問題あり）
# seed.sql → ダミーデータ投入（10万件以上）
# PostgreSQL は /docker-entrypoint-initdb.d/ 内のファイルを
# アルファベット順に自動実行する
COPY init.sql /docker-entrypoint-initdb.d/01_init.sql
COPY seed.sql /docker-entrypoint-initdb.d/02_seed.sql
