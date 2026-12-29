"""건설e음(eum.cw.or.kr) 공개 일자리 화면을 하루 한 번 열어 건설 공고를 data/jobs.json 에 저장한다.

실제 브라우저(Playwright)로 로그인 없이 볼 수 있는 화면만 읽는다. 서버에 부담을 주지 않도록 쪽마다 쉰다.
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

# ── 조절할 수 있는 값 ──
FIRST_DAYS = 30        # 저장된 파일이 없을 때 가져올 기간
DAILY_DAYS = 3         # 매일 가져올 기간 (하루 실패해도 다음 날 채워지도록 겹치게)
KEEP_DAYS = 45         # 등록 후 이 날수가 지난 공고는 지운다
PAGE_ROWS = 100
MAX_PAGES = 70
PAUSE_MS = 500
OUT = Path(__file__).parent / "data" / "jobs.json"

PAGE_URL = "https://eum.cw.or.kr/web/job/WEBJOB110M00"
API_PATH = "/api/selectLhldyInfoUntySrch"
KST = dt.timezone(dt.timedelta(hours=9))

# 직종 이름은 앱의 JOB_TRADES 와 같아야 한다
TRADES = {
    "형틀목공": r"형틀|(?<!토)목공|목수",
    "철근": r"철근|철골",
    "보통인부": r"인부|조공|잡부|일용|현장 ?보조|양중",
    "비계": r"비계|시스템동바리|족장",
    "배관": r"배관|덕트",
    "전기": r"전기 ?공|전기 ?공사|전공|내선|외선|전기.{0,6}(시공|현장|기술|기사)|태양광.{0,8}(시공|설치|공무|현장)",
    "용접": r"용접|제관",
    "도장": r"도장 ?공|도장 ?공사|페인트",
    "미장": r"미장|견출",
    "타일": r"타일|석공",
    "조적": r"조적|벽돌",
    "방수": r"방수|코킹",
    "설비": r"설비.{0,6}(시공|공사|설치|기사|공무|현장)|기계설비|소방.{0,6}(공사|시공|설비|공무)|냉난방.{0,6}설치|에어컨.{0,6}설치",
    "토목": r"토목|토공|포장 ?공사|측량|상하수도",
    "굴착기": r"굴착기|굴삭기|포크레인|포클레인|중장비|로더|덤프",
    "크레인": r"크레인",
    "안전": r"(건설|현장|공사).{0,12}안전|안전.{0,10}(건설|현장|공사)|안전관리자",
    "현장관리": r"현장 ?(소장|관리|대리인|기사|직)|공무|공사 ?(관리|담당|팀)|시공 ?관리",
}
# 직종이 안 잡혀도 건설 공고로 보는 말
BUILD_TITLE = r"건설|건축|시공|인테리어|리모델링|철거|창호|샷시|판넬|패널|도배|조경|수장|지붕|유리 ?시공|공사 ?현장"
BUILD_COMPANY = r"건설|건축|토건|토목|건영|종합설비|이엔씨|E&C|ENC|인테리어|조경|기초공사|중기|철근|비계"
# 여러 업종에 흔한 직종은 회사가 건설 쪽일 때만 남긴다
NEEDS_COMPANY = {"용접", "안전", "도장", "크레인", "현장관리", "보통인부"}
EXCLUDE = (r"시설 ?관리|건물 ?관리|시설물 ?관리|관리원|관리인|경비|미화|청소|요양|간호|조리|지게차|대체인력|"
           r"경리|회계|총무|영업|마케팅|운전원|배송|택배|생산|조립|포장원|주차|학교|기숙사")


def classify(title: str, company: str) -> list[str] | None:
    """건설 공고면 직종 목록(없을 수 있음), 아니면 None"""
    if re.search(EXCLUDE, title):
        return None
    trades = [name for name, pattern in TRADES.items() if re.search(pattern, title)]
    builder = bool(re.search(BUILD_COMPANY, company, re.I))
    in_title = bool(re.search(BUILD_TITLE, title))
    if builder or in_title or any(t not in NEEDS_COMPANY for t in trades):
        return trades
    return None


def to_job(row: dict) -> dict | None:
    def v(key):
        return re.sub(r"\s+", " ", str(row.get(key) or "")).strip()

    title, company = v("rcrutTtl"), v("coNm").replace("（", "(")
    trades = classify(title, company)
    if not title or not v("joCertNo") or trades is None:
        return None
    url = v("rcrutInfoUrlAddr")
    return {
        "id": v("joCertNo"), "title": title, "company": company,
        "place": " ".join(x for x in (v("workArea1"), v("workArea2")) if x),
        "payType": v("wagesAmtSeCdNm"), "pay": v("wagesAmtCn"), "career": v("crrNm"),
        "contract": v("rcrutCtrtSeCdNm"), "regDate": v("frstRegYmd"), "dueDate": v("rcptDdlnYmd"),
        "url": url if url.startswith("https://") else "", "trades": trades,
    }


def fetch(days: int, today: dt.date) -> list[dict]:
    query = {
        "rcrtOcptCdList": "", "orderBy": "FRST_REG_YMD", "selectedOcpnObj": "", "searchObj": {},
        "dateFlag": "", "isCondition": "N", "recordCount": PAGE_ROWS,
        "periodFrom": (today - dt.timedelta(days=days)).strftime("%Y%m%d"),
        "periodTo": today.strftime("%Y%m%d"),
    }
    script = "async ([u, q]) => (await axios.post(u, q, {noLoading: 'Y'})).data._data_"
    rows: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul")
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_function("() => window.axios", timeout=30_000)
            for number in range(1, MAX_PAGES + 1):
                data = page.evaluate(script, [API_PATH, {**query, "pageNo": number}])
                part = data.get("csUxJoJbhntJobInfoUntyInqOutBVOList") or []
                rows += part
                if not part or len(rows) >= int(data.get("totalRecordCount") or 0):
                    break
                page.wait_for_timeout(PAUSE_MS)
        finally:
            browser.close()
    return rows


def alive(job: dict, today: dt.date) -> bool:
    due, limit = job["dueDate"], (today - dt.timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    if re.fullmatch(r"\d{8}", due) and due < today.strftime("%Y%m%d"):
        return False
    return job["regDate"] >= limit


def main() -> int:
    now = dt.datetime.now(KST)
    today = now.date()
    old = json.loads(OUT.read_text(encoding="utf-8"))["jobs"] if OUT.exists() else []
    rows = fetch(DAILY_DAYS if old else FIRST_DAYS, today)
    if not rows:
        print("공고를 하나도 받지 못했습니다. 기존 파일을 그대로 둡니다.")
        return 1
    merged = {job["id"]: job for job in old}
    merged.update({job["id"]: job for job in map(to_job, rows) if job})
    jobs = sorted((j for j in merged.values() if alive(j, today)), key=lambda j: (j["regDate"], j["id"]), reverse=True)
    OUT.parent.mkdir(exist_ok=True)
    lines = ",\n".join(json.dumps(j, ensure_ascii=False, separators=(",", ":")) for j in jobs)
    OUT.write_text(f'{{"updatedAt":"{now:%Y-%m-%d %H:%M}","count":{len(jobs)},"jobs":[\n{lines}\n]}}\n', encoding="utf-8")
    print(f"받은 공고 {len(rows)}건, 저장된 건설 공고 {len(jobs)}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
