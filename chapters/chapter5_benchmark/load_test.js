/**
 * load_test.js : k6 ロードテストスクリプト
 *
 * 使い方:
 *   # k6 インストール（まだの場合）
 *   # https://k6.io/docs/getting-started/installation/
 *
 *   # 基本実行（改善前）
 *   k6 run --env STAGE=before load_test.js
 *
 *   # 改善後
 *   k6 run --env STAGE=after load_test.js
 *
 *   # JSON 出力（compare_results.sh で使用）
 *   k6 run --env STAGE=before --out json=before_results.json load_test.js
 *   k6 run --env STAGE=after  --out json=after_results.json  load_test.js
 *
 * テストシナリオ:
 *   - 仮想ユーザー: 50人
 *   - 実行時間: 60秒
 *   - シナリオ: 商品一覧・商品詳細・注文一覧を混合アクセス
 */

import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

// ── カスタムメトリクス ─────────────────────────────────────
const productsListDuration = new Trend("products_list_duration");
const productDetailDuration = new Trend("product_detail_duration");
const ordersListDuration = new Trend("orders_list_duration");
const errorRate = new Rate("error_rate");

// ── テスト設定 ────────────────────────────────────────────
export const options = {
  // 負荷シナリオ: 0人 → 50人にランプアップ → 50人維持 → 0人にランプダウン
  stages: [
    { duration: "10s", target: 10 },  // ランプアップ: 0→10人
    { duration: "10s", target: 50 },  // ランプアップ: 10→50人
    { duration: "30s", target: 50 },  // 安定負荷: 50人維持
    { duration: "10s", target: 0  },  // ランプダウン
  ],

  // SLO（Service Level Objective）のしきい値
  thresholds: {
    // 99%のリクエストが1秒以内に完了すること
    http_req_duration: ["p(99)<1000"],
    // エラー率が1%未満であること
    error_rate: ["rate<0.01"],
    // 商品一覧は p95 が500ms以内
    products_list_duration: ["p(95)<500"],
    // 商品詳細は p95 が200ms以内
    product_detail_duration: ["p(95)<200"],
    // 注文一覧は p95 が1000ms以内
    orders_list_duration: ["p(95)<1000"],
  },
};

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const STAGE = __ENV.STAGE || "unknown";

// ── テストデータ ──────────────────────────────────────────
// よくアクセスされる商品ID（人気商品を模倣）
const POPULAR_PRODUCT_IDS = [1, 100, 500, 1000, 5000, 10000, 20000, 30000];
// アクセスが少ない商品ID（ロングテール）
const LONG_TAIL_PRODUCT_IDS = Array.from(
  { length: 100 },
  (_, i) => Math.floor(Math.random() * 50000) + 1
);

const CATEGORY_IDS = [1, 2, 3, 5, 10, 15, 20];
const USER_IDS = [1, 42, 100, 500, 1000];

// ── メインシナリオ ────────────────────────────────────────
export default function () {
  const scenario = Math.random();

  if (scenario < 0.40) {
    // 40%: 商品一覧（最も多いアクセスパターン）
    testProductsList();
  } else if (scenario < 0.35) {
    // 35%: 商品詳細（人気商品に集中するキャッシュ効果を確認）
    testProductDetail();
  } else if (scenario < 0.20) {
    // 20%: 注文一覧
    testOrdersList();
  } else {
    // 5%: 商品検索
    testProductSearch();
  }

  // ユーザーの思考時間をシミュレート（0.5〜1.5秒）
  sleep(0.5 + Math.random());
}

// ── 商品一覧テスト ────────────────────────────────────────
function testProductsList() {
  const page = Math.floor(Math.random() * 10) + 1;
  const cat = CATEGORY_IDS[Math.floor(Math.random() * CATEGORY_IDS.length)];
  const withCategory = Math.random() > 0.5;

  const url = withCategory
    ? `${BASE_URL}/api/products/?page=${page}&limit=20&category_id=${cat}`
    : `${BASE_URL}/api/products/?page=${page}&limit=20`;

  const res = http.get(url, {
    tags: { endpoint: "products_list", stage: STAGE },
  });

  productsListDuration.add(res.timings.duration);

  const ok = check(res, {
    "status is 200": (r) => r.status === 200,
    "has items": (r) => {
      try {
        return JSON.parse(r.body).items.length > 0;
      } catch {
        return false;
      }
    },
  });

  errorRate.add(!ok);
}

// ── 商品詳細テスト ────────────────────────────────────────
function testProductDetail() {
  // 80%の確率で人気商品にアクセス（キャッシュヒット率を上げる）
  const ids = Math.random() < 0.8
    ? POPULAR_PRODUCT_IDS
    : LONG_TAIL_PRODUCT_IDS;
  const product_id = ids[Math.floor(Math.random() * ids.length)];

  const res = http.get(`${BASE_URL}/api/products/${product_id}`, {
    tags: { endpoint: "product_detail", stage: STAGE },
  });

  productDetailDuration.add(res.timings.duration);

  const ok = check(res, {
    "status is 200 or 404": (r) => r.status === 200 || r.status === 404,
    "response time < 500ms": (r) => r.timings.duration < 500,
  });

  errorRate.add(!ok);
}

// ── 注文一覧テスト ────────────────────────────────────────
function testOrdersList() {
  const user_id = USER_IDS[Math.floor(Math.random() * USER_IDS.length)];
  const statuses = ["pending", "shipped", "delivered", ""];
  const status = statuses[Math.floor(Math.random() * statuses.length)];

  let url = `${BASE_URL}/api/orders/?user_id=${user_id}&limit=20`;
  if (status) url += `&status=${status}`;

  const res = http.get(url, {
    tags: { endpoint: "orders_list", stage: STAGE },
  });

  ordersListDuration.add(res.timings.duration);

  const ok = check(res, {
    "status is 200": (r) => r.status === 200,
  });

  errorRate.add(!ok);
}

// ── 商品検索テスト ────────────────────────────────────────
function testProductSearch() {
  const keywords = ["シューズ", "パソコン", "ウォッチ", "バッグ", "Pro_"];
  const q = keywords[Math.floor(Math.random() * keywords.length)];

  const res = http.get(
    `${BASE_URL}/api/products/search/?q=${encodeURIComponent(q)}&limit=20`,
    { tags: { endpoint: "product_search", stage: STAGE } }
  );

  const ok = check(res, {
    "status is 200": (r) => r.status === 200,
  });

  errorRate.add(!ok);
}

// ── テスト開始・終了時のログ ──────────────────────────────
export function setup() {
  console.log(`\n=== Load Test Start ===`);
  console.log(`Stage: ${STAGE}`);
  console.log(`Target: ${BASE_URL}`);
  console.log(`VUs: 50, Duration: ~60s\n`);
}

export function teardown(data) {
  console.log(`\n=== Load Test Complete ===`);
  console.log(`Check results above for p95/p99 latencies and error rates\n`);
}
