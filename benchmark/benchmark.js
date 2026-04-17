/**
 * benchmark.js : before/after 比較用 k6 ロードテスト
 *
 * 使い方:
 *   # 改善前 (port 8000)
 *   k6 run --env BASE_URL=http://localhost:8000 --env STAGE=before \
 *          --out json=before.json benchmark.js
 *
 *   # 改善後 (port 8001)
 *   k6 run --env BASE_URL=http://localhost:8001 --env STAGE=after \
 *          --out json=after.json benchmark.js
 */

import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Rate } from "k6/metrics";

const productsListDuration  = new Trend("products_list_duration",  true);
const productDetailDuration = new Trend("product_detail_duration", true);
const ordersListDuration    = new Trend("orders_list_duration",    true);
const errorRate             = new Rate("error_rate");

export const options = {
  stages: [
    { duration: "10s", target: 10 },
    { duration: "10s", target: 50 },
    { duration: "30s", target: 50 },
    { duration: "10s", target: 0  },
  ],
  thresholds: {
    http_req_duration:      ["p(99)<5000"],
    error_rate:             ["rate<0.05"],
    products_list_duration: ["p(95)<5000"],
    product_detail_duration:["p(95)<2000"],
    orders_list_duration:   ["p(95)<10000"],
  },
};

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const STAGE    = __ENV.STAGE    || "unknown";

const POPULAR_IDS  = [1, 100, 500, 1000, 5000, 10000, 20000, 30000];
const CATEGORY_IDS = [1, 2, 3, 5, 10, 15, 20];
const USER_IDS     = [1, 42, 100, 500, 1000];

export default function () {
  const r = Math.random();
  if      (r < 0.40) testProductsList();
  else if (r < 0.75) testProductDetail();
  else if (r < 0.95) testOrdersList();
  else               testProductSearch();
  sleep(0.5 + Math.random());
}

function testProductsList() {
  const page = Math.floor(Math.random() * 10) + 1;
  const cat  = CATEGORY_IDS[Math.floor(Math.random() * CATEGORY_IDS.length)];
  const url  = Math.random() > 0.5
    ? `${BASE_URL}/api/products/?page=${page}&limit=20&category_id=${cat}`
    : `${BASE_URL}/api/products/?page=${page}&limit=20`;

  const res = http.get(url, { tags: { endpoint: "products_list", stage: STAGE } });
  productsListDuration.add(res.timings.duration);
  const ok = check(res, {
    "status 200":  (r) => r.status === 200,
    "has items":   (r) => { try { return JSON.parse(r.body).items.length > 0; } catch { return false; } },
  });
  errorRate.add(!ok);
}

function testProductDetail() {
  const id  = Math.random() < 0.8
    ? POPULAR_IDS[Math.floor(Math.random() * POPULAR_IDS.length)]
    : Math.floor(Math.random() * 50000) + 1;
  const res = http.get(`${BASE_URL}/api/products/${id}`, { tags: { endpoint: "product_detail", stage: STAGE } });
  productDetailDuration.add(res.timings.duration);
  const ok = check(res, { "status 200 or 404": (r) => r.status === 200 || r.status === 404 });
  errorRate.add(!ok);
}

function testOrdersList() {
  const uid  = USER_IDS[Math.floor(Math.random() * USER_IDS.length)];
  const res  = http.get(`${BASE_URL}/api/orders/?user_id=${uid}&limit=20`, { tags: { endpoint: "orders_list", stage: STAGE } });
  ordersListDuration.add(res.timings.duration);
  const ok = check(res, { "status 200": (r) => r.status === 200 });
  errorRate.add(!ok);
}

function testProductSearch() {
  const kws = ["シューズ", "パソコン", "ウォッチ", "バッグ", "Pro_"];
  const q   = kws[Math.floor(Math.random() * kws.length)];
  const res = http.get(`${BASE_URL}/api/products/search/?q=${encodeURIComponent(q)}&limit=20`, { tags: { endpoint: "product_search", stage: STAGE } });
  const ok  = check(res, { "status 200": (r) => r.status === 200 });
  errorRate.add(!ok);
}

export function setup() {
  console.log(`\n=== Load Test Start ===`);
  console.log(`Stage: ${STAGE}`);
  console.log(`Target: ${BASE_URL}`);
}
