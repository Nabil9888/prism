#!/usr/bin/env python3
import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

def fetch(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "PrismHealthCheck/1"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
        return response.status, dict(response.headers), body

def check_site(base_url, max_trend_age_hours, min_pages):
    results = []
    # index.html
    try:
        status, headers, body = fetch(base_url.rstrip("/") + "/index.html")
        results.append(("index.html", status == 200, f"HTTP {status}"))
    except Exception as exc:
        results.append(("index.html", False, str(exc)))
    # prism-index.json
    try:
        status, headers, body = fetch(base_url.rstrip("/") + "/prism-index.json")
        data = json.loads(body.decode("utf-8"))
        pages = int(data.get("doc_count") or len(data.get("docs") or []))
        ok = status == 200 and pages >= min_pages
        results.append(("prism-index.json", ok, f"HTTP {status}, pages={pages}"))
    except Exception as exc:
        results.append(("prism-index.json", False, str(exc)))
    # trends
    for name in ("global.json", "BD.json", "GB.json"):
        url = base_url.rstrip("/") + "/trends/" + name
        try:
            status, headers, body = fetch(url)
            data = json.loads(body.decode("utf-8"))
            topics = data.get("topics") if isinstance(data, dict) else None
            updated_at = data.get("updated_at") if isinstance(data, dict) else None
            fresh = True
            if updated_at:
                try:
                    parsed = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
                    fresh = (datetime.now(timezone.utc) - parsed).total_seconds() / 3600.0 <= max_trend_age_hours
                except ValueError:
                    fresh = False
            ok = status == 200 and isinstance(topics, list) and len(topics) > 0 and fresh
            results.append((f"trends/{name}", ok, f"HTTP {status}, topics={len(topics) if isinstance(topics, list) else 0}, fresh={fresh}"))
        except Exception as exc:
            results.append((f"trends/{name}", False, str(exc)))
    return results

def check_worker(worker_url, timeout):
    results = []
    if not worker_url:
        return results
    try:
        status, headers, body = fetch(worker_url.rstrip("/") + "/health", timeout=timeout)
        data = json.loads(body.decode("utf-8"))
        cors = headers.get("Access-Control-Allow-Origin")
        ok = status == 200 and data.get("status") == "ok" and cors is not None
        results.append(("worker /health", ok, f"HTTP {status}, status={data.get('status')}, cors={cors}"))
    except Exception as exc:
        results.append(("worker /health", False, str(exc)))
    return results

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "https://nabil9888.github.io/prism/"))
    parser.add_argument("--worker-url", default=os.environ.get("WORKER_URL", ""))
    parser.add_argument("--max-trend-age-hours", type=float, default=36.0)
    parser.add_argument("--min-pages", type=int, default=100)
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    all_results = []
    all_results.extend(check_site(args.base_url, args.max_trend_age_hours, args.min_pages))
    all_results.extend(check_worker(args.worker_url, args.timeout))

    failed = [r for r in all_results if not r[1]]
    summary = {"ok": len(failed) == 0, "checks": [{"name": r[0], "passed": r[1], "detail": r[2]} for r in all_results]}
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        for r in all_results:
            print(f"{'PASS' if r[1] else 'FAIL'} {r[0]}: {r[2]}")
        print("OVERALL:", "PASS" if not failed else "FAIL")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()