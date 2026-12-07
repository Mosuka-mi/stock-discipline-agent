"""生成股票名称表 data/stock_names.json（名称 → 6 位代码）。

用途：services/entity.py 用它识别问题里的 A 股标的，实现「库外标的不硬凑」。
数据源：新浪行情中心 A 股列表（免 key）。全量约 5500 只，产出约 130KB。

用法（在 backend 目录下）：
    python evals/build_stock_names.py
    python evals/build_stock_names.py --out data/stock_names.json

什么时候重跑：新股上市较多时（每月一次足够）。名称表缺失时实体识别自动关闭，
检索退回「不做标的约束」的旧行为，不会报错。
"""
import argparse
import json
import os
import sys
import time
import urllib.request

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

BASE = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node=hs_a&symbol=&_s_r_a=page"
)
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
MAX_PAGES = 90
PAGE_SIZE = 100
RETRIES = 3


def fetch_page(page: int) -> list[dict]:
    last_err: Exception | None = None
    for attempt in range(1, RETRIES + 1):
        try:
            req = urllib.request.Request(BASE.format(page=page), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore") or "[]")
        except Exception as e:  # 网络抖动重试，避免整张表缺页
            last_err = e
            print(f"  page {page} 第 {attempt} 次失败: {type(e).__name__}: {e}")
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"page {page} 抓取失败: {last_err}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(BACKEND, "data", "stock_names.json"))
    args = parser.parse_args()

    pairs: dict[str, str] = {}
    for page in range(1, MAX_PAGES + 1):
        items = fetch_page(page)
        if not items:
            break
        for it in items:
            code = (it.get("code") or "").strip()
            name = (it.get("name") or "").strip()
            if len(code) == 6 and name:
                pairs[name] = code
        print(f"page {page}: +{len(items)} → total {len(pairs)}")
        if len(items) < PAGE_SIZE:
            break
        time.sleep(0.3)

    if len(pairs) < 1000:
        raise SystemExit(f"抓到的股票数异常（{len(pairs)}），拒绝覆盖旧文件")

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(pairs, f, ensure_ascii=False, separators=(",", ":"))

    print(f"已写入 {args.out}，共 {len(pairs)} 只，{os.path.getsize(args.out) / 1024:.1f} KB")


if __name__ == "__main__":
    main()
