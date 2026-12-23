"""Local, revocable training labels and reviewed datum/tolerance evidence."""
import json
import math
import re


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dimension_examples(
        example_id INTEGER NOT NULL REFERENCES examples(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        observation TEXT NOT NULL,
        PRIMARY KEY(example_id,position))""")
    db.execute("""CREATE TABLE IF NOT EXISTS engineering_specs(
        example_id INTEGER NOT NULL, position INTEGER NOT NULL,
        datum TEXT, datum_letter TEXT, lower_mm REAL, upper_mm REAL, fit TEXT, origin TEXT,
        PRIMARY KEY(example_id,position),
        FOREIGN KEY(example_id,position) REFERENCES dimension_examples(example_id,position)
        ON DELETE CASCADE)""")


def _deviation(v):
    if type(v) not in (float, int) or not -100 <= v <= 100 or not math.isfinite(v):
        raise ValueError("請輸入有效的毫米偏差（−100 至 +100）。")
    return float(v)


def _spec(item, review):
    datum = review.get("datum") or None
    letter = review.get("letter") or None
    if datum and datum not in ["X−", "X+", "Y−", "Y+", "Z−", "Z+", *item["holes"]]:
        raise ValueError("請選擇有效的加工基準。")
    if letter and (not datum or not isinstance(letter, str) or not re.fullmatch("[A-Z]", letter)):
        raise ValueError("基準代號需搭配已確認的基準，限 A 至 Z。")
    tol = review.get("tolerance")
    if tol == "native":
        tol = item.get("tolerance")
        if not tol:
            raise ValueError("此尺寸沒有可用的原生公差。")
        origin = tol["origin"]
    elif isinstance(tol, dict):
        origin = "manual"
    elif tol is None:
        if not datum:
            return None
        tol = {}
        origin = None
    else:
        raise ValueError("不支援的公差來源。")
    fit = tol.get("fit") or None
    low = high = None
    if fit and (not isinstance(fit, str) or not re.fullmatch(r"[A-Za-z]{1,2}(?:[0-9]|1[0-8])", fit)):
        raise ValueError("請核對配合代號，例如 H7 或 g6。")
    if "lower" in tol or "upper" in tol:
        low, high = _deviation(tol.get("lower")), _deviation(tol.get("upper"))
        if low > high:
            raise ValueError("下偏差不得大於上偏差。")
    if origin and low is None and not fit:
        raise ValueError("請輸入上下偏差或配合代號。")
    return datum, letter, low, high, fit, origin


def approve(db, example_id, result, data):
    alignment = result.get("alignment", {})
    positive = alignment.get("items", [])
    missing = alignment.get("missing", [])
    choices = data.get("annotations", [])
    if not isinstance(choices, list):
        raise ValueError("請確認尺寸選項。")
    seen = set()
    for choice in choices:
        idx = choice.get("index") if isinstance(choice, dict) else None
        if type(idx) is not int or not 0 <= idx < len(positive)+len(missing) or idx in seen:
            raise ValueError("尺寸對應已失效或重複，請重新分析。")
        seen.add(idx)
        use = idx < len(positive)
        item = positive[idx] if use else missing[idx-len(positive)]
        if choice.get("use") is not use:
            raise ValueError("請確認原圖標註和可省略尺寸。")
        if not use and (choice.get("datum") or choice.get("letter") or choice.get("tolerance")):
            raise ValueError("請先確認原圖標註。")
        observation = {k: v for k, v in item.items() if k not in ("tolerance", "witness")}
        observation["use"] = use
        db.execute("INSERT INTO dimension_examples VALUES(?,?,?)",
                   (example_id, idx, json.dumps(observation, allow_nan=False)))
        spec = _spec(item, choice) if use else None
        if spec:
            db.execute("INSERT INTO engineering_specs VALUES(?,?,?,?,?,?,?,?)", (example_id, idx, *spec))


def examples(db, family):
    for row in db.execute("""SELECT id, observation FROM dimension_examples JOIN examples ON id=example_id
                          WHERE family=? ORDER BY id DESC, position""", (family,)):
        yield row["id"], json.loads(row["observation"])


def overview(directory, family):
    from learning import database, family_name
    family_name(family)
    with database(directory) as db:
        rows = db.execute("""SELECT s.*,source,observation FROM engineering_specs s
            JOIN dimension_examples USING(example_id,position) JOIN conventions USING(example_id)
            JOIN examples ON id=s.example_id WHERE family=? ORDER BY id DESC,position""", (family,))
        specs = []
        for row in rows:
            item = dict(row)
            observation = json.loads(item.pop("observation"))
            item.update({k: observation[k] for k in ("number", "label", "value", "holes")})
            specs.append(item)
        count = omissions = 0
        parts = set()
        records = list(examples(db, family))
        for example, item in records:
            parts.add(example)
            count += int(item["use"])
            omissions += int(not item["use"])
    result = dict(parts=len(parts), matched=count, omitted=omissions, specs=specs)
    if len(parts) >= 2:
        from dimensioning import check_latest
        result["validation"] = check_latest(records)
    return result
