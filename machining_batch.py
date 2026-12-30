"""Collect candidates for review, then use native StepDraft conversion in bulk."""
import argparse
import csv
import sys
from itertools import count
from pathlib import Path

from convert import convert
from machining.geometry import analyze_solid
from machining.learning import observation
from machining.reference import csv_rows
from machining.session import LIMIT, extract_file


def read_rules(path):
    """None selects the local library. An explicit CSV always replaces it."""
    if path is None:
        return None
    if path.suffix.lower() != ".csv":
        raise ValueError("請指定核准圖例 CSV。")
    # The shared importer skips pending rows and rejects model-specific feature IDs.
    rules = []
    for _, row, _, _ in csv_rows(path, {"features": []}):
        rules.append(observation({**row, "origin": row.get("origin") or path.name}))
        if len(rules) > 2000:
            raise ValueError("請將核准圖例整理至 2,000 筆以內。")
    if not rules:
        raise ValueError("沒有已核准圖例。請核對候選項目並將核准列的 approved 改為 yes。")
    return rules


def available(out, stem, suffix=""):
    for i in count(1):
        target = out / (stem + (f"_{i}" if i > 1 else "") + suffix)
        if not target.exists() and not target.is_symlink():
            return target


def save_candidates(path, candidates):
    with path.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        fields = ["kind", "color", "process", "note", "origin", "count"]
        writer.writerow(["approved", *fields, "evidence"])
        for row in candidates:
            cells = ["no", *(row[k] for k in fields), " | ".join(row["evidence"])]
            writer.writerow("'" + s if isinstance(s, str) and s.lstrip().startswith(("=", "+", "-", "@"))
                            else s for s in cells)


def main(argv=None):
    parser = argparse.ArgumentParser(description="匯整候選色碼，或使用 StepDraft 批次繪製加工審圖稿。")
    parser.add_argument("-o", "--out", type=Path, required=True, help="輸出目錄，重名時自動編號")
    parser.add_argument("--reference", type=Path, nargs=2, action="append", default=[],
                        metavar=("STEP", "PDF/DXF/DWG/CSV"), help="同版模型與參考資料，可重複指定")
    parser.add_argument("--rules", type=Path, help="使用已核准圖例 CSV 取代本機工法與個別標註")
    parser.add_argument("--draw", type=Path, nargs="+", default=[], metavar="STEP", help="待繪製零件")
    parser.add_argument("--use-library", action="store_true", help="套用本機核准的同類尺寸樣式")
    parser.add_argument("--orientation", choices=("auto", "original"), default="auto")
    parser.add_argument("--frame", default="standard", help="standard、none 或空白 A3 圖框的 DWG / DXF 路徑")
    args = parser.parse_args(argv)
    if not args.reference and not args.draw:
        parser.error("請指定 --reference 或 --draw。")

    failed = False
    candidates = []
    try:
        args.out.mkdir(exist_ok=True, parents=True)
        for step, ref in args.reference:
            try:
                _, raw = analyze_solid(step, meshes=False)
                with ref.open("rb") as fp:
                    rows = extract_file(fp.read(LIMIT + 1), f"{step.name} / {ref.name}", raw)
                candidates.extend(rows)
            except Exception as exc:
                failed = True
                print(f"{step} / {ref}  {exc}", file=sys.stderr)
        if candidates:
            path = available(args.out, "candidates", ".csv")
            save_candidates(path, candidates)
            print(f"待核准圖例  {path}")
        rules = read_rules(args.rules)
    except (OSError, ValueError, csv.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    for step in args.draw:
        try:
            folder = available(args.out, step.stem)
            report = convert(step, folder, dwg=False, machining=True, machining_rules=rules,
                             use_library=args.use_library, orientation=args.orientation, frame=args.frame)
            print(f"{step.name}  {report['hole_count']} 個孔位  {folder}")
        except Exception as exc:
            failed = True
            print(f"{step}  出圖失敗，{exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
