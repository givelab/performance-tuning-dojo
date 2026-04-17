FROM postgres:16-alpine

# 01: スキーマ定義 (init.sql と同じ)
COPY init.sql /docker-entrypoint-initdb.d/01_init.sql

# 02: シードデータ投入
COPY seed.sql /docker-entrypoint-initdb.d/02_seed.sql

# 03: インデックス追加 (Chapter2 解決策)
# seed.sql の後に実行することでデータ投入済み状態にインデックスが作られる
COPY indexes.sql /docker-entrypoint-initdb.d/03_indexes.sql
