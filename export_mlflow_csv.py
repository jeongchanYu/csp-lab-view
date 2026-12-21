"""MLflow의 한 experiment에서 지정한 런들의 전체 지표를 CSV로 저장합니다.

아래 설정을 수정하고 python export_mlflow_csv.py 실행. 추가 패키지 불필요.
서버에서는 실험 조회, 런 검색, 지표 이력 조회만 수행합니다.
"""
import base64
import csv
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ===== 설정 =====
TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
EXPERIMENT_NAME = "실험 이름"
RUN_NAMES = [
    "baseline",
    "model_v2",
]
OUTPUT_DIR = Path(__file__).resolve().parent / "mlflow_csv"
TIMEOUT = 30
# ================


def query(endpoint, **params):
    url = TRACKING_URI.rstrip("/") + "/api/2.0/mlflow/" + endpoint
    if endpoint == "runs/search":  # MLflow의 런 검색은 읽기 전용 POST 요청
        req = Request(url, data=json.dumps(params).encode(),
                      headers={"Content-Type": "application/json"})
    elif endpoint in ("experiments/get-by-name", "metrics/get-history"):
        req = Request(url + "?" + urlencode(params))
    else:
        raise ValueError(endpoint)
    # MLflow Basic 인증은 사용자명과 비밀번호가 모두 필요합니다.
    username = os.getenv("MLFLOW_TRACKING_USERNAME")
    password = os.getenv("MLFLOW_TRACKING_PASSWORD")
    if username or password:
        if not username or not password:
            raise RuntimeError("MLFLOW_TRACKING_USERNAME과 MLFLOW_TRACKING_PASSWORD를 모두 설정하세요.")
        credentials = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        req.add_unredirected_header("Authorization", "Basic " + credentials)
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("HTTP 401 인증 실패. MLFLOW_TRACKING_USERNAME과 MLFLOW_TRACKING_PASSWORD를 확인하세요.") from exc
        if exc.code == 403:
            raise RuntimeError("HTTP 403 접근 거부. MLflow 실험 및 런 조회 권한을 확인하세요.") from exc
        raise RuntimeError(f"{endpoint} HTTP {exc.code} {exc.read(500).decode(errors='replace')}") from exc


def pages(endpoint, field, **params):
    while True:
        page = query(endpoint, **params)
        yield from page.get(field, [])
        token = page.get("next_page_token")
        if not token:
            return
        if token == params.get("page_token"):
            raise RuntimeError("서버가 같은 페이지를 반복해서 반환했습니다.")
        params["page_token"] = token


def find_runs():
    experiment = query("experiments/get-by-name", experiment_name=EXPERIMENT_NAME)["experiment"]
    matches = {name: [] for name in RUN_NAMES}
    for run in pages("runs/search", "runs", experiment_ids=[experiment["experiment_id"]],
                     run_view_type="ACTIVE_ONLY", max_results=100):
        info = run["info"]
        tags = {t["key"]: t.get("value", "") for t in run.get("data", {}).get("tags", [])}
        name = info.get("run_name") or tags.get("mlflow.runName")
        if name in matches:
            matches[name].append(run)
    return matches


def export_run(run, filename):
    info = run["info"]
    run_id = info.get("run_id") or info["run_uuid"]
    keys = list(dict.fromkeys(m["key"] for m in run.get("data", {}).get("metrics", [])))
    rows = {}
    for key in keys:
        for metric in pages("metrics/get-history", "metrics", run_id=run_id,
                            metric_key=key, max_results=1000):
            # CycleSE의 log_metric(..., step=epoch). 중복 기록은 최신 시각 우선.
            row = rows.setdefault(int(metric.get("step", 0)), {})
            timestamp = int(metric.get("timestamp", 0))
            if key not in row or timestamp >= row[key][0]:
                row[key] = (timestamp, metric.get("value", 0))
    if not rows:
        print(f"[건너뜀] {filename} 지표 없음")
        return

    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", filename).strip(" .")[:160] or "run"
    if re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", stem):
        stem = "_" + stem
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # 이전에 내보낸 CSV도 덮어쓰지 않습니다.
    counter = 1
    while True:
        suffix = "" if counter == 1 else f"_{counter}"
        path = OUTPUT_DIR / f"{stem}{suffix}.csv"
        try:
            stream = path.open("x", newline="", encoding="utf-8-sig")
            break
        except FileExistsError:
            counter += 1
    with stream:
        writer = csv.writer(stream)
        writer.writerow(["epoch", *keys])
        for epoch, row in sorted(rows.items()):
            writer.writerow([epoch, *(row[k][1] if k in row else "" for k in keys)])
    print(f"[저장] {path} ({len(rows)} epochs, {len(keys)} metrics)")


def main():
    if not RUN_NAMES or isinstance(RUN_NAMES, str) or EXPERIMENT_NAME == "실험 이름":
        raise SystemExit("파일 상단의 EXPERIMENT_NAME과 RUN_NAMES를 설정하세요.")
    failed = False
    for name, runs in find_runs().items():
        if not runs:
            print(f"[찾을 수 없음] {name}")
            failed = True
        for run in runs:
            info = run["info"]
            run_id = info.get("run_id") or info["run_uuid"]
            filename = name if len(runs) == 1 else f"{name[:120]}__{run_id}"
            try:
                export_run(run, filename)
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"[실패] {name} ({run_id}) {exc}")
                failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (URLError, TimeoutError, RuntimeError, ValueError) as error:
        raise SystemExit(f"MLflow 조회 실패. TRACKING_URI와 실험 이름을 확인하세요. {error}")
