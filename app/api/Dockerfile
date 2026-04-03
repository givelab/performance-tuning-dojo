FROM python:3.12-slim

WORKDIR /app

# 依存ライブラリを先にコピーしてキャッシュを活用
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# アプリケーションコードをコピー
# （docker-compose では volume mount されるので開発時は不要だが
#   本番相当のビルドに対応するため記載）
COPY . .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
