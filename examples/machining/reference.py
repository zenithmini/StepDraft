"""Generate a synthetic, text-searchable training sheet for sample.step.

Run 'python examples/machining/reference.py' with Playwright, Chromium and Noto Sans CJK TC.
The hole table is an independent fixture for matching STEP geometry to a drawing.
"""

import csv
import html
import shutil
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
KIND = {"plane": "平面", "hole": "孔"}
PROCESS = {"drill": "鑽孔", "ream": "鉸孔", "mill": "銑削", "grind": "研磨"}

# X, Y, diameter, process, type, cylinder length in mm.
BORES = [
    (13, 13, 9, "drill", "通孔", 18),
    (107, 13, 9, "drill", "通孔", 18),
    (20, 40, 8, "ream", "盲孔", 10),
    (60, 40, 24, "mill", "通孔", 14),
    (100, 40, 6, "drill", "盲孔", 8),
    (13, 67, 9, "drill", "通孔", 18),
    (107, 67, 9, "drill", "通孔", 18),
]


def document():
    with (HERE / "legend.csv").open(encoding="utf-8-sig", newline="") as src:
        rules = list(csv.DictReader(src))
    palette = {}
    legend = []
    for row in rules:
        kind, color, process = row["kind"], row["color"], row["process"]
        palette[kind, process] = color
        legend.append(f"""<tr>
          <td><span style="background:{color}"></span>{KIND[kind]}</td>
          <td class="num">{color}</td><td>{PROCESS[process]}</td>
          <td>{html.escape(row["note"])}</td></tr>""")
    holes = []
    circles = []
    for x, y, dia, process, kind, length in BORES:
        holes.append(f"""<tr>
          <td class="num">X{x}</td><td class="num">Y{y}</td><td class="num">Ø{dia}</td>
          <td>{PROCESS[process]}</td><td>{kind}</td><td class="num">{length}</td></tr>""")
        circles.append(
            f'<circle cx="{x}" cy="{80 - y}" r="{dia / 2}" '
            f'fill="white" stroke="{palette["hole", process]}" stroke-width="1.7"/>'
        )
    return f"""<!doctype html>
<html lang="zh-Hant"><meta charset="utf-8"><title>治具板加工說明｜教學範例</title>
<style>
@page {{ size:A4; margin:0 }}
* {{ box-sizing:border-box; print-color-adjust:exact }}
body {{ margin: 0; padding: 43px 48px 0; color:#142b41;
       font: 15px/1.5 "Noto Sans CJK TC",sans-serif }}
header,footer,.heading {{ display:flex; justify-content:space-between; align-items:center }}
header {{ border-top:5px solid #142b41; padding:23px 0 0 }}
h1 {{ font-size:33px; letter-spacing:1.1px; line-height:1.2; margin:9px 0 12px }}
small {{ font-size:14px; color:#107165; font-weight:bold; letter-spacing:1px }}
svg {{ width:167px }}
h2 {{ font-size:19px; margin:0; font-weight:bold }}
h2 b {{ color:#107165; font: bold 16px "DejaVu Sans Mono"; margin-right:13px }}
.heading {{ margin:28px 0 11px; align-items:baseline }}
aside {{ font-size:13px; color:#456079 }}
table {{ border-collapse:collapse; width:100%; text-align:left }}
th {{ background:#1c374d; color:white; font-size:14px; font-weight:500; padding:8px 13px }}
td {{ border-bottom:1px solid #d5e0e6; padding:9px 13px; font-weight:500 }}
tr:nth-of-type(even) td {{ background:#f4f7f9 }}
span {{ width:17px; height:17px; display:inline-block; margin-right:11px;
       border-radius:3px; vertical-align:-3px }}
.num {{ font: 15px "DejaVu Sans Mono",monospace }}
.legend td:last-child {{ width:49%; color:#304c62 }}
.holes th:last-child,.holes td:last-child {{ text-align:right }}
p {{ margin:16px 0 0; color:#375064; font-size:14px; line-height:1.85; }}
footer {{ margin-top:23px; padding-top:13px; border-top:2px solid #19364b; font-size:13px }}
footer b {{ color:#a3400f }}
</style>
<header>
  <div>
    <small>教學範例　/　01</small>
    <h1>治具板加工說明</h1>
    樣件編號　<strong>sample.step</strong>　　120 × 80 × 18 mm
  </div>
  <svg viewBox="-1 -1 122 82" xmlns="http://www.w3.org/2000/svg">
    <rect width="120" height="80" rx="6" fill="#fff2df" stroke="{palette["plane", "grind"]}" stroke-width="1.5"/>
    <rect x="34" y="20" width="52" height="40" rx="6" fill="#ccf2ec" stroke="{palette["plane", "mill"]}" />
    {"".join(circles)}
  </svg>
</header>
<div class="heading"><h2><b>01</b>面色與工法</h2><aside>依特徵種類和原始面色配對</aside></div>
<table class="legend">
  <thead><tr><th>特徵</th><th>色碼（sRGB）</th><th>工法</th><th>核對事項</th></tr></thead>
  <tbody>{"".join(legend)}</tbody>
</table>
<div class="heading"><h2><b>02</b>孔位與工法</h2><aside>俯視圖左下外框為原點，向右為 +X，向上為 +Y。單位 mm</aside></div>
<table class="holes">
  <thead><tr><th>中心 X</th><th>中心 Y</th><th>孔徑</th><th>工法</th><th>孔型</th><th>圓柱段長</th></tr></thead>
  <tbody>{"".join(holes)}</tbody>
</table>
<p>中央凹槽長 52、寬 40、深 4，內角 R6。中央通孔從槽底量至板底。<br>
兩個盲孔均從板頂面量至平底。未上色的面需另行核對，不能據此判定免加工。</p>
<footer><b>僅供辨識練習，未指定材質、公差及表面粗糙度，請勿投產。</b><strong>1 / 1</strong></footer>
</html>"""


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page()
        page.set_content(document())
        page.evaluate("document.fonts.ready")
        page.pdf(path=HERE / "reference.pdf", prefer_css_page_size=True, print_background=True)
        browser.close()
