# StepDraft｜STEP 轉分層加工圖

StepDraft 讀取單一實體的 STEP 或 STP，在本機計算第三角法三視圖、等角參考圖、外形尺寸與孔位表。下載可編輯的 DXF、分層 PDF 或包含孔表的 ZIP。另裝 GNU LibreDWG 後，可產生經回讀檢查的 DWG。

**開發試用版**　圖面標示 REVIEW，發行前需由工程師核對尺寸、基準、公差和製程要求。程式採用 JIS 常用標註，尚未驗證完整合規性。

![StepDraft 使用合成板件 MP-120 顯示 7 個孔位、三視圖和孔位表](docs/stepdraft.png)

## 第一次試用

使用 GitHub 的 **Code → Download ZIP**，將檔案全部解壓縮到本機可寫入的資料夾。建議安裝 [Python 3.15 最新穩定修補版](https://www.python.org/downloads/)（一般 64 位元版），依作業系統雙擊下列檔案。舊版使用者可繼續使用 Python 3.12 至 3.14。首次啟動會下載 CAD 套件，請將新版解壓縮到新的資料夾並保留舊版工作檔。用戶端只監聽本機，出圖不需雲端 AI 或 API 金鑰。

|工作|[Windows 10／11 x64](Windows快速開始.txt)|[macOS](Mac快速開始.txt)|
|---|---|---|
|本機出圖、學習尺寸樣式|`start_windows.bat`|`start_mac.command`|
|PDM 示範或正式連線|`connect_pdm.bat`|`connect_pdm.command`|
|用 300 件合成零件試訓練外形分類器|`train_windows.bat`|`train_mac.command`|
|用公司核准的 AI 複核文字摘要|手動複製摘要|手動複製或選用 `connect_ai.command`|

先核對隨附的 [MP-120](examples/MP-120/MP-120.pdf) 是否為 120 × 80 × 16 mm、7 個孔位。下載後請保留原始 STEP 及複核所需的圖面，按 Ctrl+C 停止本機服務。公司若限制未簽署腳本，請由資訊人員檢查來源與部署。

## CP-PDM 發行圖配對

啟動 PDM，將網址留白並按 Enter 或 Return 可進入隔離的示範庫。「PDM 資料庫 → 掃描配對」應找到 4 組，其中 2 組可以分析，另 2 組分別缺圖或版次不同。

程式透過 CP-PDM 文件 API 讀取同專案、同圖號與同發行版的單件模型與工程圖。只在選擇後下載圖檔，不會回寫 PDM。工程師可核准樣式、匯出數值特徵 JSONL，也能從只有 3D 的發行模型產生加工圖初稿。詳細權限、比對規則及限制請見 [PDM 快速開始](CP-PDM快速開始.txt)。

## 製圖學習和資料保護

- 本機分類器協助辨識外形和選向，尺寸由 STEP 幾何計算。同類零件可套用經人工核准的尺寸字高和 ACI 色號。各電腦的本機資料庫獨立，沒有自動同步或雲端模型微調。
- [雲端 AI 與製圖學習](雲端AI與製圖學習.txt) 說明如何複核文字摘要。使用外部服務前請核對內容和公司授權，原圖、訓練資料和內網設定均應留在核准的環境中。
- 儲存庫只附合成範例。請勿將公司圖檔、資料庫、匯出的 JSONL、登入憑證或含專案資訊的畫面傳到 GitHub，包括問題回報和工作流程紀錄。請將實際資料放在專案目錄以外，提交前檢查檔案清單。

## 直接操作

1. 進入 StepDraft 頁面。初次顯示的 MP-120 是隨附的設計範例。
2. 按「選擇或拖曳 STEP 檔」匯入單一零件。網頁上限為 40 MiB，處理上限為 180 秒。組立件請先分開匯出。
3. 預設「自動選向」讓板面朝上、軸件沿 X。若要沿用模型中的 XYZ 方向，請選「原始軸向」。兩種模式都會將零件的外形最小座標移到原點。
4. 用滾輪放大、拖曳平移。核對外形、孔位、孔深和提示後下載。選 ZIP 可同時取得圖面、孔表及幾何紀錄。

程式在完成或失敗後清除該次工作的暫存目錄。本機版預設只監聽本機，可在安裝完成後離線使用。請只開啟來源可信的模型。

## JIS 標註設定與分層

此版以 [JIS B 0001:2019 機械製図](https://webdesk.jsa.or.jp/books/W11M0090/index/?bunsyo_id=JIS+B+0001%3A2019) 中的圖框、線型、字高、第三角法、比例和尺寸表示為依據。相關條文包括第 5.2、6、7、8.3、9、11.4、11.5.4 及 11.7 節。線型另參考 [JIS Z 8312](https://webdesk.jsa.or.jp/books/W11M0090/index/?bunsyo_id=JIS+Z+8312%3A1999) 和 [JIS Z 8321](https://kikakurui.com/z8/Z8321-2000-01.html)。

- A3 橫向圖框四周各留 10 mm，標題欄含第三角法圖記、日期和比例。預設尺寸字高 3.5 mm，垂直尺寸由右側讀取，以小數點表示小數。投影圖比例依建議序列選擇。
- 同一節距線或節圓上的同規格孔，以「數量 × 直徑」表示。盲孔另標圓柱部深度，通孔不標深度。平底沉孔在符合孔徑、開口及相接條件時，列出底孔、沉孔直徑和沉入深度。圖面空間不足、背面盲孔或不確定的孔型，改由孔表提供可量測的資料。
- 藍色尺寸使用 CAD 原生 DIMENSION，橙色孔註使用可編輯文字、線段和實心箭頭，深度及沉孔符號以線段繪製，避免缺字。孔註與孔表不會跟著後續 CAD 手動修改自行更新。請改完 STEP 後重新出圖。
- 括號內為參考尺寸。核對孔距時以未加括號的孔位座標為準。標題欄的公司和核准欄預留空白，需按實際圖號、公司及簽核流程填入。工具未自動審核所有 JIS 條文。

按預覽工具列的「圖層」可逐項切換，也可「只看輪廓」或「全部顯示」。下載的 DWG、DXF 會保留各圖層，PDF 可用支援圖層的閱讀器開關。以下為預設值，可從「製圖學習」調整 DIM 圖層色號。名稱與顏色是本工具的約定，CAD 採 ACI 色號，網頁及 PDF 採適合白底的列印色。只列出圖面內有使用的預覽圖層。

|CAD 圖層|用途|線型|線寬 mm|ACI|
|---|---|---|---:|---:|
|PROFILE|正投影可見輪廓|粗實線|0.50|7|
|HIDDEN|隱藏輪廓|細虛線|0.25|8|
|CENTER|中心線、軸線|細單點長畫線|0.25|4|
|DIM|線性尺寸、圓角及尺寸輔助線|細實線|0.25|150|
|HOLE-CALL|孔徑、深度及引線|細實線|0.25|30|
|HOLE-ID|孔位編號|細實線|0.25|3|
|ISO|等角參考圖|實線|0.35|9|
|FRAME|圖框|粗實線|0.50|252|
|TABLE|孔位與外徑表|細實線|0.25|163|
|TEXT|視圖名稱、標題欄及第三角法符號|實線及圖記軸線|0.25|142|
|NOTE|製圖備註與核准欄|細實線|0.25|94|

## 核對範例

開啟 [MP-120 原始檔](examples/MP-120.step)、[PDF](examples/MP-120/MP-120.pdf)、[DXF](examples/MP-120/MP-120.dxf)、[DWG](examples/MP-120/MP-120.dwg) 或 [CSV](examples/MP-120/MP-120.csv)。這是 120 × 80 × 16 mm、四角 R8 的測試板。

|孔號|孔中心 X, Y（mm）|規格|
|---|---|---|
|H01、H02、H06、H07|(12, 12)、(108, 12)、(12, 68)、(108, 68)|4 × Ø9 通孔|
|H03、H05|(32, 40)、(88, 40)|2 × Ø6 盲孔，自 +Z 面深 10 mm|
|H04|(60, 40)|Ø32 通孔|

MP-120 含有 4×⌀9、2×⌀6 ↧10、⌀32 與 4×R8 標註。另一個範例 [CB-240](examples/CB-240/CB-240.pdf) 示範「4×⌀9 ⌴⌀14 ↧6」，即四個直徑 9 mm 的通孔，各有直徑 14 mm、深 6 mm 的平底沉孔。可下載 [CB-240 圖檔包](examples/CB-240/CB-240.zip) 和 [原始 STEP](examples/CB-240.step)。

MP-120 的 DXF 有 8 個原生尺寸物件。DWG 經過轉回 DXF 核對圖元與量測值，另以 GDAL 的 CAD 讀取器開啟。未在 AutoCAD 實機測試。若電腦缺少指定字型，CAD 顯示可能略有差異。

## 讀圖與孔表

- 圖面為 A3 橫式、第三角法、毫米。請用 PDF 的「實際大小」列印。DXF 模型空間的三視圖保持 1:1，圖框依列印比例調整。等角圖標示 REF，僅作外觀參考。請以標註與模型為準。
- 上視圖從 +Z 看，正視圖從 −Y 看，右視圖從 +X 看。孔表座標相對於選向後零件外接長方體的 X、Y、Z 最小值。這是計算原點，實際裝夾基準仍待指定。
- 圖面中的 PROFILE、HIDDEN、CENTER、DIM、HOLE-ID、ISO 分別是可見線、隱藏線、中心線、尺寸、孔號及等角圖圖層。等角圖、圖框和尺寸均屬製圖內容，請勿直接將整張圖當作切割路徑。
- 圖框採用英文及英數圖號以相容舊版 DWG。原始檔名會保留在 JSON。圖上尺寸最多顯示到小數點後 3 位，這是顯示精度，沒有指定加工公差。

|孔軸|U|V|對應位置|
|---|---|---|---|
|Z|X|Y|上視圖|
|Y|X|Z|正視圖|
|X|Y|Z|右視圖|

|欄位或代碼|讀法|
|---|---|
|ID|同軸同位置的各段共用一個孔號。辨識孔數按孔位計算。|
|SIDE|正負號表示圓柱段可從哪一側進入，無正負號表示兩側可通，問號表示待確認。|
|DIA、DEPTH|以毫米表示直徑和直圓柱壁長。盲孔數值不包括鑽尖長度。|
|THRU、BLIND|分別表示通孔與已辨識的平底盲孔。|
|S、BORE|階梯孔每一段分列。完整軸向起訖值可查 CSV 的 low、high。|
|CHECK|可能含沉頭、倒角或其他非平面開口，需核對原模型。|
|OUTER DIA|同心外圓的直徑及軸向範圍。完整辨識結果見 JSON 的 outer_sections。|

## 安裝、測試和批次轉圖

主程式、PDM 連線、樣本管理與網頁服務可直接使用 Python 3.15。由於 [CadQuery 的 Open CASCADE 套件](https://pypi.org/project/cadquery-ocp/7.9.3.1.1/) 要求 Python 低於 3.15，幾何解析、圖檔讀寫與試訓練由獨立的 `.venv` 執行。

- Windows x64、Apple Silicon Mac 和 Linux 使用 3.15 啟動時，會優先尋找 3.14。Intel Mac 使用 3.13。既有相容的 `.venv` 可繼續使用。
- 找不到適用版本時，啟動程式會以暫存環境安裝 [uv](https://docs.astral.sh/uv/concepts/python-versions/)，將 CAD 專用 Python 下載到專案內的 `.venv-python`。不會更換系統預設 Python。公司網路若不允許下載，可請資訊人員事先安裝相容版本及設定核准的 pip 套件來源。
- `requirements.txt` 是 CAD 執行環境的套件清單。請透過啟動腳本安裝，在終端機可看到主程式及 CAD 各自的版本。初次完成安裝後，本機轉圖可離線使用。請勿搬移或跨電腦複製虛擬環境。

以下指令可在專案根目錄手動測試。參數 `--check` 會轉換合成板件、回讀 DXF 並測試 PDM 離線配對，不啟動瀏覽器、不使用既有核准紀錄。批次轉圖加上 `--use-library` 可套用已核准的本機樣式。每個來源都有獨立的子目錄，同名時自動加序號。

### Windows 命令提示字元

```bat
start_windows.bat --check
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe convert.py examples\MP-120.step -o drawings
```

### macOS 與 Linux 終端機

```sh
python3.15 -I -X utf8 -u setup_stepdraft.py --check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python convert.py examples/MP-120.step -o drawings
```

### DWG 選配工具

預設提供 DXF、PDF、SVG、CSV 和 JSON。另裝 [GNU LibreDWG](https://www.gnu.org/software/libredwg/) 後，將 `LIBREDWG_BIN` 設為包含 `dxf2dwg`、`dwgread` 和 `dwg2dxf` 的目錄，或把該目錄加入 PATH。Windows 需原生 .exe。程式會核對轉回後的單位、圖層、圖元與尺寸，通過才提供 DWG R2000。未裝工具時仍可編修 DXF R2010。

### 相依套件與授權

套件由安裝程式另行下載。使用 [CadQuery](https://github.com/CadQuery/cadquery)、[Open CASCADE](https://dev.opencascade.org/)、[ezdxf](https://github.com/mozman/ezdxf) 和 [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license)。PyMuPDF 提供 AGPL 與商業授權，選用的 GNU LibreDWG 另依 GPL 授權。部署、整合或再散布前請核對各項適用條款，尤其是閉源發行或對外提供服務時。

## 適用範圍

- 幾何核心只接受有效的單一封閉實體。可見線和隱藏線使用 Open CASCADE 計算。正投影保留直線、圓與圓弧，橢圓及自由曲線以預設 0.01 mm 弦差取樣成折線。
- 可辨識沿圖面 X、Y、Z 軸且具有完整圓柱壁的孔段。相交孔、斜孔、螺紋、槽、錐面、曲面及中斷輪廓可能需人工補標。極密集處可能省略孔號或有線條重疊。圖面最多列 14 段，CSV 列出所有辨識到的孔段。
- 本工具不自動決定材料、熱處理、表面粗糙度、螺紋、幾何公差、配合、加工基準或檢驗要求。請在發圖前複核所有尺寸，依加工需求補充剖視圖或局部詳圖。
- 外形分類器以 300 件合成模型訓練，包含板件、塊件、軸件、法蘭和其他形狀。百分比是 13 棵決策樹的最高得票占比，無法代表加工正確率。遇到特殊外形請切換原始軸向檢查。試訓練請執行 `train_windows.bat` 或 `train_mac.command`。單獨執行 `train.py` 會覆寫預設模型。
