# Vercel이 /api/... 요청을 이 파일로 보낸다 (vercel.json의 rewrites).
# 서버 코드는 server/에 그대로 두고, 여기서는 그 FastAPI 앱(app)을 불러와 내보내기만 한다.
# Vercel에서는 요청마다 함수가 켜졌다 꺼질 수 있어서 메모리 캐시·하루 상한·요청 제한은 함수 인스턴스마다 따로 센다.
# 기록 파일(SQLite)은 남지 않으므로 Vercel 환경 변수에서 DB_PATH를 비워 끈다.
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

# Vercel에서 돌 때(VERCEL=1)의 기본값. 대시보드에 따로 넣지 않아도 되게 여기서 정한다. (넣으면 그 값이 먼저다)
#   DB_PATH 비움: 파일을 남길 수 없어 기록을 끈다 · COUNTDOWN·PRINT_BUSES 0: 터미널용 출력을 끈다
#   ALLOWED_HOSTS: vercel.app 주소만 받는다
if os.getenv("VERCEL"):
    os.environ.setdefault("DB_PATH", "")
    os.environ.setdefault("COUNTDOWN", "0")
    os.environ.setdefault("PRINT_BUSES", "0")
    os.environ.setdefault("ALLOWED_HOSTS", "*.vercel.app")

# 지하철 자료와 횡단보도 목록은 저장소에 넣지 않고(공공데이터 원본 파일), 배포할 때만 deploy-data/에 넣어 함께 올린다.
# 환경 변수로 따로 정하지 않았으면 그 폴더를 쓴다. (vercel.json의 includeFiles가 이 폴더를 함수에 싣는다)
DATA = os.path.join(ROOT, "deploy-data")
if not os.getenv("SUBWAY_DATA_DIR") and os.path.isdir(os.path.join(DATA, "subway")):
    os.environ["SUBWAY_DATA_DIR"] = os.path.join(DATA, "subway")
if not os.getenv("CROSSWALK_CSV") and os.path.isfile(os.path.join(DATA, "crosswalks.csv")):
    os.environ["CROSSWALK_CSV"] = os.path.join(DATA, "crosswalks.csv")

# 재 둔 신호 모양(measure_signals.py가 만든 signal_patterns.json). 서버는 이 파일을 현재 폴더 기준으로 찾는데,
# Vercel 함수의 현재 폴더는 server/가 아니라서 경로를 직접 알려 준다.
# 신호 교차로 목록(T Data 교차로 번호와 위치). 횡단보도마다 어느 교차로의 실시간 신호·재 둔 모양을 쓸지 정할 때 쓴다.
if not os.getenv("SIGNAL_INTERSECTIONS_CSV") and os.path.isfile(os.path.join(DATA, "cits_intersections.csv")):
    os.environ["SIGNAL_INTERSECTIONS_CSV"] = os.path.join(DATA, "cits_intersections.csv")
if not os.getenv("SIGNAL_STORE") and os.path.isfile(os.path.join(DATA, "signal_patterns.json")):
    os.environ["SIGNAL_STORE"] = os.path.join(DATA, "signal_patterns.json")

from main import app  # noqa: E402,F401
