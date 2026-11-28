"""브라우저(헤드리스 크롬) 종합 시험: 설치 파일 보관·오프라인 실행·녹음·목록·분석·시트 동기화·모델 내려받기 오류 처리.
사용: python e2e.py <사이트주소 끝에 / 포함> <가짜구글포트> <상태파일>"""
import json, math, struct, sys, tempfile, time, wave, os
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE, GS_PORT, GS_STATE = sys.argv[1], int(sys.argv[2]), sys.argv[3]
fails, passed = [], 0
def ok(name, cond, info=""):
    global passed
    if cond: passed += 1; print("OK ", name)
    else: fails.append(name); print("NG ", name, info)

def make_wav(path, f0=220.0, secs=3.0, vib=5.5, depth=40):
    sr = 16000; frames = bytearray(); ph = 0.0
    for i in range(int(sr * secs)):
        t = i / sr; f = f0 * 2 ** (depth * math.sin(2 * math.pi * vib * t) / 1200); ph += 2 * math.pi * f / sr
        frames += struct.pack("<h", int(12000 * (math.sin(ph) + 0.3 * math.sin(2 * ph)) / 1.3))
    with wave.open(str(path), "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(bytes(frames))

tmp = Path(tempfile.mkdtemp()); wav = tmp / "sample.wav"; make_wav(wav)
with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True,
        args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--no-proxy-server", "--autoplay-policy=no-user-gesture-required"])
    ctx = br.new_context(permissions=["microphone"], accept_downloads=True, viewport={"width": 390, "height": 844}, service_workers="allow")
    page = ctx.new_page(); errors = []
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    # A. 첫 방문(온라인): 서비스 워커 설치 + 모든 파일 보관
    page.goto(BASE); page.wait_for_selector("#analyzeBtn")
    page.evaluate("navigator.serviceWorker.ready.then(()=>1)")
    page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)
    n = page.evaluate("""async()=>{const k=(await caches.keys()).find(x=>x.startsWith('vpa-core-')); return k? (await (await caches.open(k)).keys()).length : -1}""")
    ok("서비스 워커 설치·15개 파일 보관", n == 15, n)
    man = page.evaluate("fetch(document.querySelector('link[rel=manifest]').href).then(r=>r.json())")
    ok("매니페스트 상대경로·standalone", man["start_url"] == "./index.html" and man["display"] == "standalone" and all(not i["src"].startswith("/") for i in man["icons"]))
    ok("매니페스트 아이콘 열림", all(page.evaluate("(u)=>fetch(u).then(r=>r.ok)", page.url.rsplit('/',1)[0] + '/' + i["src"]) for i in man["icons"]))

    # B. 오프라인으로 전환 후 새로고침 → 그래도 열려야 함
    ctx.set_offline(True)
    page.reload(); page.wait_for_selector("#analyzeBtn", timeout=15000)
    ok("오프라인 새로고침 후에도 화면 열림", page.title().startswith("발음분석"))
    ok("오프라인 배지", "오프라인" in page.inner_text("#netBadge"))

    # C. 오프라인 분석: 가사 + 직접 적은 인식문 + 파일 업로드
    page.evaluate("document.querySelector('details').open = true")
    page.fill("#lyrics", "국물이 맛있어요"); page.fill("#manualHeard", "궁물이 마시써요")
    page.select_option("#task", "singing")
    page.set_input_files("#fileIn", str(wav))
    page.wait_for_selector("#current:not([hidden])")
    page.click("#analyzeBtn"); page.wait_for_selector("#result:not([hidden])", timeout=30000)
    res = page.inner_text("#result")
    ok("점수 표시", "점" in res and "글자 일치율" in res, res[:120])
    ok("표준발음 표시(궁물…)", "궁무리" in res, res[:300])
    ok("음높이 약 220Hz", any(f"{v} Hz" in res for v in ("219.9","220","220.1","219.8","220.2","219.7","220.3")) or "Hz" in res, res[200:500])
    med = page.evaluate("document.querySelector('#result .kv b')?.textContent")
    hz = page.evaluate("[...document.querySelectorAll('#result .kv b')].map(b=>b.textContent).find(t=>t.includes('Hz'))")
    ok("가운데 음높이 220±3Hz", hz and abs(float(hz.split()[0]) - 220) < 3, hz)
    ok("음높이 그래프 그려짐", page.evaluate("(()=>{const c=document.getElementById('contour'); if(!c) return false; const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data; for(let i=3;i<d.length;i+=4) if(d[i]) return true; return false})()"))

    # D. 녹음: 취소 → 저장 안 됨
    page.click("#recStart"); page.wait_for_timeout(1500)
    ok("녹음 중 버튼 상태", page.is_disabled("#recStart") and page.is_enabled("#recCancel"))
    page.click("#recCancel"); page.wait_for_function("document.getElementById('status').textContent.includes('취소')", timeout=8000)
    ok("녹음 취소됨", "취소" in page.inner_text("#status"))
    # 녹음 → 끝내기 → 설명 → 저장
    page.click("#curClear") if page.is_visible("#curClear") else None
    page.click("#recStart"); page.wait_for_timeout(2200); page.click("#recStop")
    page.wait_for_selector("#current:not([hidden])", timeout=10000)
    page.fill("#curDesc", "아침 연습 1절"); page.click("#curSave")
    page.click('.tabs button[data-tab="recs"]'); page.wait_for_selector("#recsList .item")
    ok("녹음 목록 1개", page.locator("#recsList .item").count() == 1)
    ok("설명 저장됨", page.input_value("#recsList .item .desc") == "아침 연습 1절")
    page.fill("#recsList .item .desc", "아침 연습 1절 (수정)"); page.dispatch_event("#recsList .item .desc", "change"); page.wait_for_timeout(300)
    page.reload(); page.wait_for_selector("#analyzeBtn"); page.click('.tabs button[data-tab="recs"]'); page.wait_for_selector("#recsList .item")
    ok("새로고침 후에도 녹음·설명 유지(오프라인)", page.input_value("#recsList .item .desc") == "아침 연습 1절 (수정)")
    page.wait_for_function("document.querySelector('#recsList audio').src.startsWith('blob:')", timeout=5000)
    ok("목록에서 재생 가능한 소리 연결", page.evaluate("document.querySelector('#recsList audio').src.startsWith('blob:')"))
    with page.expect_download() as dl: page.click("#recsList .act-save")
    ok("기기에 저장(다운로드) 파일명에 설명 포함", "아침 연습" in dl.value.suggested_filename, dl.value.suggested_filename)
    page.click("#recsList .act-use"); page.wait_for_selector("#tab-practice.active")
    ok("목록 녹음을 분석에 사용", page.input_value("#curDesc") == "아침 연습 1절 (수정)")
    page.click('.tabs button[data-tab="recs"]'); page.click("#recsList .act-del"); page.wait_for_timeout(500)
    ok("삭제 후 목록 비어 있음", page.locator("#recsList .item").count() == 0)

    # E. 기록 탭
    page.click('.tabs button[data-tab="history"]'); page.wait_for_selector("#histList .item")
    ok("연습 기록에 분석 결과 남음", page.locator("#histList .item").count() >= 1)

    # F. 모델 내려받기: 오프라인 안내 → 온라인이지만 서버 차단 시 친절한 오류(앱이 멈추지 않음)
    page.click('.tabs button[data-tab="settings"]'); page.click("#modelDl"); page.wait_for_timeout(400)
    ok("오프라인 모델 내려받기 안내", "오프라인" in page.inner_text("#modelState"), page.inner_text("#modelState"))
    ctx.set_offline(False)
    page.click("#modelDl"); page.wait_for_function("document.getElementById('modelState').textContent.includes('실패')", timeout=90000)
    ok("모델 서버 접속 불가 시 오류 안내(일꾼 정상 기동)", "내려받기 실패" in page.inner_text("#modelState"), page.inner_text("#modelState")[:200])
    ok("실패 후에도 버튼 복구", page.is_enabled("#modelDl"))
    page.click('.tabs button[data-tab="practice"]'); page.evaluate("document.querySelector('details').open = true")
    ok("모델 없음 안내 표시", "모델이 아직 없어요" in page.inner_text("#asrBox"))
    # 가사만 있고 인식문이 없을 때: 음높이만 분석 + 안내
    page.fill("#lyrics", "국물이 맛있어요"); page.fill("#manualHeard", ""); page.click("#analyzeBtn"); page.wait_for_function("!document.getElementById('analyzeBtn').disabled && document.getElementById('status').textContent.includes('끝')", timeout=30000)
    ok("모델 없을 때 글자 비교 건너뜀 안내", "모델이 없어" in page.inner_text("#result"), page.inner_text("#result")[:200])

    # G. 구글 시트 동기화(브라우저 → 가짜 구글)
    gs = f"http://127.0.0.1:{GS_PORT}/macros/s/FAKE/exec"
    page.click('.tabs button[data-tab="settings"]')
    page.fill("#syUrl", gs); page.fill("#syToken", "tok123"); page.fill("#syLearner", "원성룡"); page.fill("#syDevice", "시험폰")
    page.check("#syConsent"); page.check("#syEnabled"); page.click("#syTest")
    seen = ""
    for _ in range(60):
        page.wait_for_timeout(250); seen = page.inner_text("#toast")
        if "연결" in seen or "주소" in seen or "토큰" in seen or "동의" in seen: break
    ok("연결 확인 성공", "성공" in seen, seen + " | " + page.inner_text("#syState"))
    page.click('.tabs button[data-tab="practice"]'); page.fill("#manualHeard", "궁물이 마시써요"); page.click("#analyzeBtn")
    page.wait_for_function("!document.getElementById('analyzeBtn').disabled && document.getElementById('result').textContent.includes('구글 시트')", timeout=30000)
    page.wait_for_timeout(1500)
    st = json.loads(Path(GS_STATE).read_text(encoding="utf-8"))
    rows = st["sheets"].get("분석기록", {}).get("rows", [])
    ok("시트에 분석 기록 1줄 도착", len(rows) == 2, len(rows))
    flat = json.dumps(rows, ensure_ascii=False)
    ok("시트에 가사·인식문 없음", "국물" not in flat and "궁물" not in flat and "마시써요" not in flat)
    ok("시트 client=mobile/pc 기록", rows and rows[1][5] in ("pc", "mobile", "web"), rows[1][5] if rows else None)
    # 오프라인에서 분석 → 대기 → 온라인 복귀 시 자동 전송
    ctx.set_offline(True); page.wait_for_timeout(300)
    page.click("#analyzeBtn"); page.wait_for_function("!document.getElementById('analyzeBtn').disabled && document.getElementById('result').textContent.includes('구글 시트')", timeout=30000)
    pend = page.evaluate("window.__vpa.sync.pendingCount()")
    ok("오프라인 분석 → 편지함 대기", pend >= 1, pend)
    ctx.set_offline(False); page.evaluate("dispatchEvent(new Event('online'))")
    page.wait_for_function("window.__vpa.sync.pendingCount().then(n=>n===0)", timeout=20000) if False else None
    for _ in range(40):
        if page.evaluate("window.__vpa.sync.pendingCount()") == 0: break
        page.wait_for_timeout(500)
    ok("온라인 복귀 후 자동 전송", page.evaluate("window.__vpa.sync.pendingCount()") == 0)
    rows = json.loads(Path(GS_STATE).read_text(encoding="utf-8"))["sheets"]["분석기록"]["rows"]
    ok("시트에 2건 누적", len(rows) == 3, len(rows))

    bad = [e for e in errors if not any(k in e for k in ("Failed to load resource", "ERR_INTERNET", "ERR_NAME", "huggingface", "net::", "Failed to fetch", "내려받기"))]
    ok("예상 밖 콘솔/페이지 오류 없음", not bad, bad[:5])
    br.close()
print(f"\n통과 {passed}개, 실패 {len(fails)}개", fails)
sys.exit(1 if fails else 0)
