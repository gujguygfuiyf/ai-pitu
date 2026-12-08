#!/usr/bin/env bash
# External smoke check after deploying AI P图 Atelier.
# Usage: bash deploy/verify-live.sh https://aipitu.9-205-31-168.sslip.io
set -euo pipefail

BASE="${1:-https://aipitu.9-205-31-168.sslip.io}"
BASE="${BASE%/}"
COOKIE_JAR="$(mktemp)"
trap 'rm -f "$COOKIE_JAR"' EXIT

echo "==> Checking $BASE"

check_200() {
  local path="$1"
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' "$BASE$path")"
  if [ "$code" != "200" ]; then
    echo "FAIL: GET $path returned HTTP $code (expected 200)" >&2
    exit 1
  fi
  echo "OK   GET $path -> 200"
}

check_200 "/"
check_200 "/api/health"
check_200 "/samples/morning-portrait.jpg"
check_200 "/alipay-icon-320.png"

echo "==> Health billing summary:"
curl -sS "$BASE/api/health" | python3 -m json.tool | grep -E '"ok"|"default_engine"|"ready"|"enabled"|"alipay_ready"|"sandbox"|"detail"' | head -n 12

# 1) Forged notify MUST return literal 'fail'
FORGED="$(curl -sS -X POST "$BASE/api/pay/alipay/notify" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'app_id=2026000000000000' \
  --data-urlencode 'out_trade_no=AP_FORGED_TEST' \
  --data-urlencode 'trade_no=2026120800000000000000000000' \
  --data-urlencode 'trade_status=TRADE_SUCCESS' \
  --data-urlencode 'total_amount=0.99' \
  --data-urlencode 'sign_type=RSA2' \
  --data-urlencode 'sign=Zm9yZ2Vk')"
if [ "$FORGED" != "fail" ]; then
  echo "FAIL: forged notify returned '$FORGED' (expected 'fail')" >&2
  exit 1
fi
echo "OK   POST /api/pay/alipay/notify (forged) -> 'fail'"

# 2) /api/billing/me sets cookie & returns 0 credits and 4 hardcoded packs
curl -sS -c "$COOKIE_JAR" "$BASE/api/billing/me" | python3 -c '
import json, sys
d = json.load(sys.stdin)
assert d["enabled"] is True, f"billing not enabled: {d}"
assert len(d["packs"]) == 4, f"expected 4 packs: {d}"
assert all(p["amount_fen"] <= 5000 for p in d["packs"]), "pack > 50 yuan!"
print("OK   GET /api/billing/me -> enabled=True alipay_ready=%s sandbox=%s credits=%s" % (d["alipay_ready"], d["sandbox"], d["credits"]))
'

# 3) Creating an order returns a POST form pointing to openapi.alipay.com (or sandbox if ALIPAY_SANDBOX=true)
ORDER_RESP="$(curl -sS -b "$COOKIE_JAR" -c "$COOKIE_JAR" -w '\n%{http_code}' -X POST "$BASE/api/pay/orders" \
  -H 'Content-Type: application/json' \
  -d '{"pack_id":"pack_1"}')"
HTTP_CODE="$(echo "$ORDER_RESP" | tail -n1)"
BODY="$(echo "$ORDER_RESP" | sed '$d')"
if [ "$HTTP_CODE" = "200" ]; then
  echo "$BODY" | python3 -c '
import json, sys
d = json.load(sys.stdin)
action = d["form"]["action"]
method = d["form"]["method"]
biz = json.loads(d["form"]["fields"]["biz_content"])
assert method == "POST", method
assert biz["product_code"] == "FAST_INSTANT_TRADE_PAY", biz
assert biz["total_amount"] == "0.99", biz
print("OK   POST /api/pay/orders -> method=%s action=%s out_trade_no=%s" % (method, action, d["order"]["out_trade_no"]))
if "openapi.alipay.com" not in action:
    print("WARN: form action is NOT production openapi.alipay.com (check ALIPAY_SANDBOX!)")
'
else
  echo "WARN POST /api/pay/orders -> HTTP $HTTP_CODE: $BODY"
fi

echo "==> All checks finished."
