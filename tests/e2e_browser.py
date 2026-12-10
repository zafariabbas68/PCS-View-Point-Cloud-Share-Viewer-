"""Browser end-to-end test: drives the real UI in headless Chromium. Run: python tests/e2e_browser.py"""
import json, socket, sys, tempfile, threading, time
from pathlib import Path
import numpy as np, uvicorn
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pcsview.api import create_app
from pcsview.cloud import PointCloud
from pcsview.config import Settings
from pcsview.io.las import write_las
from tests.synth import cone_on_ground

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
tmp = Path(tempfile.mkdtemp())
srv = uvicorn.Server(uvicorn.Config(create_app(Settings(data_dir=tmp / "d")), host="127.0.0.1", port=port, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start(); time.sleep(1.0)

pts = cone_on_ground(10, 5, lambda x, y: 100.0 + 0 * x, outer=30) + np.array([500000.0, 4500000.0, 0])
las = tmp / "stockpile.las"; write_las(las, PointCloud(pts))
EXACT = np.pi * 100 * 5 / 3
errors, checks = [], []
def check(name, ok, detail=""):
    checks.append((name, ok, detail)); print(("PASS " if ok else "FAIL ") + name, detail)

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--enable-webgl"])
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"http://127.0.0.1:{port}/"); pg.wait_for_selector("#drop")
    check("empty state shown", pg.is_visible("#empty"))
    pg.set_input_files("#file", str(las))
    pg.wait_for_selector("#dsList li", timeout=20000); pg.wait_for_function("window.pcsState.viewer.n > 0", timeout=20000)
    check("dataset loaded in viewer", pg.evaluate("window.pcsState.viewer.n") > 1000, str(pg.evaluate("window.pcsState.viewer.n")))
    check("WebGL context available", pg.evaluate("window.pcsState.viewer.ok"))
    pg.evaluate("window.pcsState.viewer.topView()"); pg.wait_for_timeout(400)
    # the canvas must contain rendered (non-background) pixels
    nonbg = pg.evaluate("""() => { const v = window.pcsState.viewer, c = document.createElement('canvas'); c.width = v.cv.width; c.height = v.cv.height;
        const x = c.getContext('2d'); x.drawImage(v.cv, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data; let n = 0;
        for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - 23) + Math.abs(d[i+1] - 26) + Math.abs(d[i+2] - 31) > 40) n++; return n; }""")
    check("3D view draws points", nonbg > 2000, f"{nonbg} px")
    pg.screenshot(path=str(OUT / "01_loaded.png"))
    pg.click("#runQA"); pg.wait_for_selector("#outQA table", timeout=20000)
    check("QA shows results", "Nominal spacing" in pg.inner_text("#outQA"))
    pg.click('#tabs [data-tab="ground"]'); pg.fill("#gDh", "0.5"); pg.click("#runGround"); pg.wait_for_selector("#outGround table", timeout=20000)
    check("ground classified", "Ground points" in pg.inner_text("#outGround"))
    pg.wait_for_function("window.pcsState.viewer.mode === 'class'", timeout=10000)
    check("view switches to classification colours", True)
    pg.click('#tabs [data-tab="volume"]'); pg.click("#pickBoundary")
    # click 8 vertices around the pile in the 3D view (octagon radius 12.5)
    for k in range(8):
        a = k * np.pi / 4 + 0.2
        xy = pg.evaluate("""([x,y]) => { const v = window.pcsState.viewer, q = v.project([x, y, 100]), r = v.cv.getBoundingClientRect(), d = window.devicePixelRatio || 1; return [r.left + q[0] / d, r.top + q[1] / d]; }""", [500000 + 12.5 * np.cos(a), 4500000 + 12.5 * np.sin(a)])
        pg.mouse.click(xy[0], xy[1]); pg.wait_for_timeout(80)
    nb = pg.evaluate("window.pcsState.boundary.length")
    check("boundary vertices picked by clicking points", nb == 8, str(nb))
    pg.click("#pickBoundary"); pg.select_option("#vBase", "plane"); pg.select_option("#vSrc", "all")
    pg.click("#runVolume"); pg.wait_for_selector("#outVolume table", timeout=30000)
    txt = pg.inner_text("#outVolume"); pg.screenshot(path=str(OUT / "02_volume.png"))
    val = float(txt.split("Volume above base")[1].split()[0].replace(",", ""))
    check("volume matches analytic cone volume (<2%)", abs(val / EXACT - 1) < 0.02, f"{val:.1f} vs {EXACT:.1f} ({100 * (val / EXACT - 1):+.2f}%)")
    check("report link present", "Open report" in txt)
    pg.click('#tabs [data-tab="cutfill"]'); pg.fill("#cElev", "100"); pg.click("#runCut"); pg.wait_for_selector("#outCut canvas", timeout=30000)
    t2 = pg.inner_text("#outCut"); cut = float(t2.split("Cut (remove)")[1].split()[0].replace(",", ""))
    check("cut/fill vs level 100 (<1%)", abs(cut / EXACT - 1) < 0.01, f"{cut:.1f}")
    pg.click('#tabs [data-tab="contours"]'); pg.fill("#kInt", "1"); pg.click("#runContours"); pg.wait_for_selector("#outContours table", timeout=30000)
    check("contours generated + export links", "Download DXF" in pg.inner_text("#outContours"))
    pg.wait_for_timeout(300); pg.screenshot(path=str(OUT / "03_contours.png"))
    pg.click('#tabs [data-tab="sections"]'); pg.click("#pickAlign")
    for x in (-18, 18):
        xy = pg.evaluate("""([x,y]) => { const v = window.pcsState.viewer, q = v.project([x, y, 100]), r = v.cv.getBoundingClientRect(), d = window.devicePixelRatio || 1; return [r.left + q[0] / d, r.top + q[1] / d]; }""", [500000 + x, 4500000.0])
        pg.mouse.click(xy[0], xy[1]); pg.wait_for_timeout(80)
    pg.click("#pickAlign")
    check("alignment picked", pg.evaluate("window.pcsState.align.length") == 2)
    pg.click("#runProfile"); pg.wait_for_selector("#outSections table", timeout=20000)
    check("profile chart drawn", pg.is_visible("#chProfile"))
    pg.locator("details summary").click(); pg.fill("#sVert", "0, 100\n40, 100"); pg.click("#runSections"); pg.wait_for_selector("#chSection:not([hidden])", timeout=30000)
    check("earthworks + section chart", "Total cut" in pg.inner_text("#outSections") and pg.is_visible("#chMass"))
    pg.screenshot(path=str(OUT / "04_sections.png"))
    pg.click('#tabs [data-tab="road"]'); pg.click("#runRoad"); pg.wait_for_selector("#outRoad table")
    check("road calc: R_min at 80 km/h", "251.9" in pg.inner_text("#outRoad") or "252" in pg.inner_text("#outRoad"), pg.inner_text("#outRoad").split("\n")[0])
    with pg.expect_download() as dl:
        pg.click('#tabs [data-tab="export"]'); pg.click('[data-export="las"]')
    check("LAS download works", dl.value.suggested_filename.endswith(".las"))
    pg.screenshot(path=str(OUT / "05_export.png"))
    b.close()
srv.should_exit = True
check("no browser console/page errors", not errors, "; ".join(errors[:3]))
fails = [c for c in checks if not c[1]]
print(f"\n{len(checks) - len(fails)}/{len(checks)} browser checks passed"); sys.exit(1 if fails else 0)
