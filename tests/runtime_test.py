import sys, json
from playwright.sync_api import sync_playwright
base = sys.argv[1]
with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-proxy-server"])
    page = br.new_context().new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)[:300])); page.on("console", lambda m: errs.append(m.text[:300]) if m.type == "error" else None)
    page.goto(base + "tests/runtime.html"); page.wait_for_function("window.ready === true", timeout=20000)
    r = page.evaluate("window.run()")
    exp = [1,2,3,4, 2,4,6,8, 3,6,9,12]
    ok = r["dims"] == [1,3,4] and r["data"] == exp
    print("OK " if ok else "NG ", "동봉한 ONNX wasm 실행기로 모델 추론", r, errs[:3])
    cached = page.evaluate("""async()=>{const out=[];for(const n of await caches.keys()){const c=await caches.open(n);for(const r of await c.keys()) out.push(n+' '+r.url.split('/').slice(-3).join('/'))}return out}""")
    print("브라우저 저장소에 보관된 모델 파일:", cached)
    ctx2 = page.context; ctx2.set_offline(True)
    r2 = page.evaluate("window.run()")
    ok2 = r2["data"] == exp
    print("OK " if ok2 else "NG ", "오프라인 재실행(보관된 모델 사용)")
    br.close(); sys.exit(0 if (ok and ok2) else 1)
