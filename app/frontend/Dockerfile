FROM nginx:1.25-alpine

# カスタム nginx 設定（API への proxy）
COPY nginx.conf /etc/nginx/conf.d/default.conf

# 静的ファイル
COPY index.html /usr/share/nginx/html/index.html
