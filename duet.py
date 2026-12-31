"""Finite, pre-viewable drafting and review dialogue. No access to files or free text."""
import re
import unicodedata

from layout_choices import STRATEGIES
import preferences

NAMES = {"SPACE": "文字留白", "LINES": "縮短界線", "BALANCE": "均衡配置"}
FEEDBACK = {"GAP": "加大文字淨距", "TRIM": "減少交叉或縮短尺寸界線"}
SCOPE = ("只評估線性標註排版。沒有圖檔，不得使用工具、推測公差或判定合規。"
         "只回覆一個指定的英文代碼，不加符號或說明。")
LEVELS = ("最小文字淨距", "交叉數", "界線總長")
DIRECTIONS = {"=": "不變", "+": "改善且最優", ">": "改善", "-": "變差"}
_LABELS = {
    "PASS": ("通過", "審圖通過", "建議採用", "建議人工複核", "建議交由工程人員複核"),
    "STOP": ("停止", "保留原圖", "建議保留原圖"),
    "REDRAW": ("重畫", "重新繪製", "退修"),
    "BASE": ("保持尺寸位置",),
    **{code: (label,) for code, label in {**NAMES, **FEEDBACK}.items()},
}


def parse_decision(answer, allowed):
    """Match the whole reply against a menu. Never infer approval from a substring."""
    if not isinstance(answer, str) or not answer or len(answer) > 512:
        return None
    text = unicodedata.normalize("NFKC", answer).strip().upper()
    fence = re.fullmatch(r"```(?:JSON|TEXT|PLAINTEXT)?\s*(.+?)\s*```", text, re.S)
    if fence:
        text = fence[1]
    # A single-field response is unambiguous. Reject arrays, duplicate keys,
    # free-form explanations and any second or conflicting decision.
    field = re.fullmatch(r'\{\s*"(?:DECISION|CODE|ACTION)"\s*:\s*"([^"\\]+)"\s*\}', text)
    if field:
        text = field[1]
    text = re.sub(r"^(?:DECISION|CODE|審圖決定|審圖結果|決定|選擇)\s*:\s*", "", text)
    text = text.rstrip(".。! \t\n\r")
    for start, end in (("**", "**"), ("__", "__"), ("`", "`"), ("「", "」"), ('"', '"'), ("'", "'")):
        if text.startswith(start) and text.endswith(end):
            text = text[len(start):-len(end)].strip().rstrip(".。!")
            break
    # An echoed menu label is only valid when it agrees with the code.
    menu = re.fullmatch(r"(`|\*\*|)([A-Z_]+)\1(?:\s*[,.:。—-]\s*|\s*\(|\s+)(.+?)\)?", text)
    for code in allowed:
        labels = _LABELS.get(code, ())
        if text == code or text in labels:
            return code
        if menu and menu[2] == code and menu[3] in labels:
            return code
    return None


def catalogue(data, profile=None):
    if (set(data) != {"grades", "rounds"} or type(data["rounds"]) is not int
            or data["rounds"] not in (1, 2) or not isinstance(data["grades"], dict)):
        raise ValueError("請重新預覽雙 AI 協作內容。")
    grades = data["grades"]
    if not grades or not grades.keys() <= NAMES.keys():
        raise ValueError("沒有可用的排版方案。")
    codes = [key for key in STRATEGIES if key in grades]
    lines = []
    for key in codes:
        g = grades[key]
        if (not isinstance(g, str) or len(g) != 3 or not set(g) <= DIRECTIONS.keys()
                or "-" in g[:2] or not set(g).intersection("+>")):
            raise ValueError("排版評估格式不符。")
        values = "、".join(label + DIRECTIONS[c] for label, c in zip(LEVELS, g))
        lines.append(f"{key}（{NAMES[key]}）{values}")
    info = SCOPE + preferences.instructions(profile or {}) + "\n本機候選方案相對原圖的變化（最優可並列）\n" + "\n".join(lines)

    def draw(previous="", feedback=""):
        choices = [k for k in codes if k != previous]
        instruction = ("優先避免交叉並兼顧文字留白與界線長度。" if not previous else
                       f"上次選擇 {previous}，GPT 要求{FEEDBACK[feedback]}。請改選另一方案。")
        return ("你是 Grok 繪圖員。" + info + "\n" + instruction +
                "請指定本機 CAD 採用的排法，選 " + "、".join(choices) + " 或 STOP 保留原圖。")

    def check(code, final, previous="", feedback=""):
        options = "PASS 建議人工複核、STOP 保留原圖。"
        if not final:
            options += "如需改畫，可回覆 GAP 加大文字淨距或 TRIM 減少交叉或縮短尺寸界線。"
        prior = (f"上輪 {previous} 退修，要求{FEEDBACK[feedback]}。未改善時選 STOP。" if previous else "")
        return ("你是 GPT 審圖員。" + info + "\n" + prior + f"Grok 已選 {code}。"
                "請比較各方案，優先減少交叉，兼顧文字淨距與界線總長。" + options)

    repeat = len(codes) > 1 and data["rounds"] == 2
    groups = [{"": draw()}, {k: check(k, not repeat) for k in codes}]
    if repeat:
        groups += [{k+f: draw(k, f) for k in codes for f in FEEDBACK},
                   {k+f+n: check(n, True, k, f) for k in codes for f in FEEDBACK for n in codes if n != k}]
    return groups


class Dialogue:
    def __init__(self, data, profile=None):
        self.version = preferences.version(profile or {})
        self.groups = catalogue(data, profile)
        self.step = 0
        self.key = ""
        self.draft = ""

    def preview(self):
        return [list(group.values()) for group in self.groups]

    def outgoing(self):
        return ("grok" if self.step % 2 == 0 else "codex", self.groups[self.step][self.key])

    def receive(self, answer):
        # Never insert model output in another prompt. Select a pre-approved branch.
        drawing = self.step % 2 == 0
        if drawing:
            choices = [k for k in self.groups[1] if k != self.draft]
        else:
            choices = ["PASS"]
            if self.step + 1 < len(self.groups):
                choices.extend(FEEDBACK)
        choices.append("STOP")
        code = parse_decision(answer, choices)
        if not code:
            role = "Grok 繪圖" if drawing else "GPT 審圖"
            raise ValueError(f"{role}回覆無法判讀。本輪僅接受 {'、'.join(choices)} 其中一項，已保留原圖。")
        self.step += 1
        if code == "STOP":
            return dict(code=code, done=True)
        if drawing:
            self.draft = code
            self.key += code
        elif code == "PASS":
            return dict(code=code, done=True, approved=self.draft)
        else:
            self.key = self.draft + code
        return dict(code=code, done=False)
