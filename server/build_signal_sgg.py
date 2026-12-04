"""신호 교차로 번호 → 구 코드 목록(deploy-data/cits_sgg.csv)을 만든다 (2026-12-03).

    .venv/Scripts/python server/build_signal_sgg.py <교차로_시군구매칭코드.xlsx> deploy-data/cits_sgg.csv

T Data 실시간 신호(v2xSignalPhaseTimingFusionCurrentInfo)는 구 코드(sggCd)로 부르면 그 구의 교차로가 한 번에 온다.
(2026-12-03 시험: 11080 한 번에 64곳 가운데 63곳) 시 전체(코드 없이·"11")로는 부를 수 없다.
그래서 교차로마다 어느 구인지 알아야 한다. 원본은 T Data 공지 "V2X 신호정보 실시간 Open API 신규 서비스 안내
(시군구코드 추가)"의 첨부. SGG_CD 99999는 서울 밖이라 구 코드로 부를 수 없다 → 넣지 않는다.
"""
import csv
import sys

from build_crosswalks import read_xlsx


def main(xlsx: str, out_csv: str) -> None:
    rows = read_xlsx(xlsx)
    head = next(i for i, r in enumerate(rows) if r and "ITST_ID" in r)
    at_id, at_sgg = rows[head].index("ITST_ID"), rows[head].index("SGG_CD")
    pairs = [(str(r[at_id]).strip(), str(r[at_sgg]).strip()) for r in rows[head + 1:]
             if len(r) > max(at_id, at_sgg) and r[at_id] and r[at_sgg] and str(r[at_sgg]).strip() != "99999"]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["itstId", "sggCd"])
        w.writerows(pairs)
    print(f"{len(pairs)}곳 → {out_csv}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
