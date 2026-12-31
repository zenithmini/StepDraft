"""STEP to editable drawings. Run python convert.py part.step [-o drawings]."""
import argparse
import csv
import json
import ntpath
from pathlib import Path
import sys
import zipfile

from layout_choices import STRATEGIES

from model import read_solid, analyze
from sheet import make_sheet
from render import plot
from dwg import export_dwg


def _reserved(filename):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(filename)
    from pathlib import PureWindowsPath  # CPython 3.12
    return PureWindowsPath(filename).is_reserved()


def convert(source, folder, orientation="auto", *, name=None, dwg=True, use_library=False, frame="standard", layout="BASE",
            machining=False, machining_rules=None, review_ui=None, redraw=None):
    """Write all outputs to a new folder. No existing drawings are overwritten."""
    source, folder = Path(source), Path(folder)
    name = name or source.name
    if machining:
        from machining.geometry import analyze_solid
        original, raw = analyze_solid(source)
    else:
        original = read_solid(source)
    shape, report = analyze(original, orientation)
    report["name"] = name
    report["_layout"] = layout
    if use_library:
        from learning import update, database
        from engineering import examples
        import preferences
        library = update("list", {"family": report["family"]})
        report["dimension_style"] = library["style"]
        report["standards"] = library["rules"]
        profile = preferences.active()
        if profile:
            report["dimension_preferences"] = profile
            report["_preferences"] = dict(profile)
        if orientation == "auto":
            with database() as db:
                report["_training"] = list(examples(db, report["family"]))
    folder.mkdir(parents=True,exist_ok=False)
    # Restrict output names to a portable set. Chinese source names remain in JSON.
    stem = "".join(c if c.isalnum() or c in "_.-" else "_" for c in Path(name).stem)
    stem = stem[:70].strip(".") or "part"
    if _reserved(stem + ".dxf"):
        stem = "_" + stem
    dxf = folder / (stem+".dxf")
    if redraw and "DIM" in redraw["actions"]:
        report["_recover_pockets"] = True
    doc = make_sheet(shape, report, dxf, frame)
    if machining:
        from machining.integration import prepare, attach
        work = prepare(source, raw, report, mode=machining, ui_path=review_ui, rules=machining_rules)
    if redraw:
        from machining.redraw import apply_redraw
        if not machining:
            raise ValueError("重畫需要同一份 3D 工法資料。")
        report["redraw"] = apply_redraw(doc, report, redraw["actions"],
                                        focus=redraw.get("focus"), targets=redraw["targets"])
        doc.saveas(dxf)
    plot(doc,report["plot_scale"],dxf, report["layers"])
    report["dwg_verified"] = False
    if dwg:
        try:
            report["dwg_verified"] = export_dwg(dxf) is not None
        except RuntimeError as exc:
            report["warnings"].insert(0, str(exc)+" 已保留 DXF。")
    if machining:
        attach(dxf, work)
        if review_ui:
            # Private review evidence stays outside the drawing package.
            from machining.audit import build_audit
            build_audit(report, dxf, review_ui.parent)
    fields = ["id","axis","side","u","v","diameter","kind","depth","low","high"]
    with dxf.with_suffix(".csv").open("w",encoding="utf-8-sig",newline="") as f:
        out = csv.writer(f)
        out.writerow(fields)
        for row in report["holes"]:
            out.writerow([round(row[k],6) if isinstance(row[k],float) else row[k] for k in fields])
    dxf.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                  allow_nan=False),encoding="utf-8")
    files = sorted(folder.iterdir())
    with zipfile.ZipFile(dxf.with_suffix(".zip"),"w",compression=zipfile.ZIP_DEFLATED) as archive:
        for p in files:
            archive.write(p,p.name)
    return report


def main():
    parser = argparse.ArgumentParser(description="STEP 單一實體 → DXF、PDF、SVG、孔表、JSON，選配 DWG")
    parser.add_argument("source",type=Path,nargs="+",help=".step 或 .stp")
    parser.add_argument("-o","--out",type=Path,default=Path("drawings"),help="輸出根目錄")
    parser.add_argument("--orientation",choices=("auto","original"),default="auto")
    parser.add_argument("--no-dwg",action="store_true",help="略過選用的 DWG 轉檔")
    parser.add_argument("--use-library",action="store_true",help="套用本機核准的同類尺寸樣式")
    parser.add_argument("--frame",default="standard",help="standard、none 或空白 A3 圖框的 DWG / DXF 路徑")
    parser.add_argument("--layout", choices=("BASE", *STRATEGIES), default="BASE", help=argparse.SUPPRESS)
    parser.add_argument("--machining", action="store_true", help="附上原始面色、工法明細及 3D 對照，讀取本機已核准色碼")
    parser.add_argument("--machining-demo", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--job",action="store_true",help=argparse.SUPPRESS)
    args = parser.parse_args()
    machining = "demo" if args.machining_demo else args.machining
    if args.job:
        # Private web worker. Source file names are never used as paths.
        folder = args.source[0].parent
        name = (folder/"name.txt").read_text(encoding="utf-8")
        try:
            convert(args.source[0],folder/"result",args.orientation,name=name,use_library=True,
                    frame=args.frame, layout=args.layout, machining=machining,
                    review_ui=folder/"review.json" if machining else None,
                    redraw=json.loads((folder/"plan.json").read_text(encoding="utf-8"))
                    if (folder/"plan.json").is_file() else None)
        except ValueError as e:
            (folder/"error.txt").write_text(str(e),encoding="utf-8")
            return 1
        return 0
    failed = False
    for source in args.source:
        path = args.out / source.stem
        version = 1
        while path.exists():
            version += 1
            path = args.out / (source.stem + f"_{version}")
        try:
            report = convert(source,path,args.orientation,dwg=not args.no_dwg, use_library=args.use_library,frame=args.frame,layout=args.layout,machining=machining)
        except Exception as exc:
            failed = True
            print(f"{source}  轉換失敗，{exc}",file=sys.stderr)
            continue
        formats = "DXF / DWG" if report["dwg_verified"] else "DXF"
        print(f"{source.name}  {report['size']} mm  {report['hole_count']} 個孔位  {formats}  {path}")
        for note in report["warnings"]:
            print("  "+note)
    return int(failed)


if __name__=="__main__":
    sys.exit(main())
