// Loaded only when the user opens the local 3D inspection dialog.
import { Viewer } from "./scene.js";
import * as iconsLib from "./vendor.js";

const panel = document.getElementById("machining-view");
const root = panel.querySelector("div").attachShadow({ mode: "open" });
const response = await fetch("/machining/panel.html", {
  mode: "same-origin",
  redirect: "error",
});
if (!response.ok) throw Error("請更新 StepDraft 並重新啟動。");
root.innerHTML = await response.text();
const css = document.createElement("link");
css.rel = "stylesheet";
css.href = "/machining/style.css";
await new Promise((resolve, reject) => {
  css.onload = resolve;
  css.onerror = () => reject(Error("工法視窗樣式載入失敗。"));
  root.append(css);
});
const $ = (id) => root.getElementById(id);
function icons() {
  for (const span of root.querySelectorAll("span[data-icon]")) {
    const name = span.dataset.icon.replace(/(^|-)([a-z0-9])/g, (_, a, b) =>
      b.toUpperCase(),
    );
    const svg = iconsLib.createElement(iconsLib[name], {
      class: "lucide",
      "aria-hidden": "true",
      "stroke-width": 1.8,
    });
    span.replaceWith(svg);
  }
}
const ico = (name) => `<span data-icon="${name}"></span>`;
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (m) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        m
      ],
  );
const fmt = (n) => Number(n.toFixed(3)).toString();
const xyz = (p) => p.map(fmt).join(" / ");
const axis = (p) => {
  const i = p?.findIndex((v) => Math.abs(v) > 0.999999);
  return i >= 0 ? (p[i] < 0 ? "−" : "+") + "XYZ"[i] : p ? xyz(p) : "—";
};
const kind = { hole: "孔", plane: "平面", other: "其他面" };
const ht = { through: "通孔", blind: "盲孔", unknown: "孔段待查" };
const types = {
  grind: "研磨",
  mill: "銑削",
  drill: "鑽孔",
  ream: "鉸孔",
  tap: "攻牙",
  inspect: "檢驗",
  none: "不加工",
  unknown: "待確認",
};
const label = (f) => ht[f.hole_type] || kind[f.kind];
const swatch = (color) =>
  `<i class="swatch" style="background:${/^#[0-9a-f]{6}$/i.test(color) ? color : "#BDC9D6"}"></i>`;
const status = (f) =>
  `<span class="process">${swatch(f.display_color)}${f.label}</span>`;
const compact = ({ kind, color, process, note, origin }) => ({
  kind,
  color,
  process,
  note: note || "",
  origin: origin || "",
});
let data,
  view,
  selected,
  rules = [],
  edits = {},
  filter = "all",
  toastTimer,
  revision,
  csv,
  changed,
  saving;
const dlg = $("modal");
const active = () => data.features.find((f) => f.id === selected);
const canTeach = (f) =>
  Boolean(f.color && f.color_scope === "face" && !f.color_conflict);
function flash(message, fail = false) {
  $("toast").textContent = message;
  $("toast").classList.toggle("fail", fail);
  if (dlg.open) dlg.append($("toast"));
  else $("app").append($("toast"));
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), fail ? 6500 : 3200);
}
function modal(title, html, className = "") {
  moveStatus();
  dlg.className = className;
  dlg.innerHTML = `<div class="modal-head"><h2>${title}</h2><button id="close" aria-label="關閉" class="quiet">${ico("x")}</button></div><div class="inner">${html}</div>`;
  icons();
  $("close").onclick = () => dlg.close();
  if (!dlg.open) dlg.showModal();
}
dlg.addEventListener("close", () => {
  moveStatus();
  dlg.innerHTML = "";
});
const moveStatus = () => {
  for (const id of ["toast", "busy"]) $("app").append($(id));
};

async function busy(title, fn) {
  const veil = $("busy");
  saving = true;
  if (dlg.open) dlg.append(veil);
  $("status").textContent = title;
  veil.hidden = false;
  try {
    await fn();
  } catch (e) {
    console.error(e);
    flash(e.message, true);
  } finally {
    saving = false;
    veil.hidden = true;
    $("app").append(veil);
  }
}
async function call(action, payload) {
  const isFile = action === "reference";
  if (isFile && (!payload.size || payload.size > 16 * 1024 * 1024))
    throw Error("參考檔需介於 1 byte 到 16 MiB。");
  const query = new URLSearchParams({ ticket: data.ticket });
  if (isFile) query.set("name", payload.name);
  const headers = {
    "X-StepDraft": "local",
    "X-PDM-Session": window.pdmSession,
    "Content-Type": isFile ? "application/octet-stream" : "application/json",
  };
  const res = await fetch("/ai/machining/" + action + "?" + query, {
    method: "POST",
    mode: "same-origin",
    redirect: "error",
    headers,
    body: isFile ? payload : JSON.stringify(payload),
  });
  const result = await res.json();
  if (!res.ok) throw Error(result.error || "本機請求失敗。");
  return result;
}
function saveBlob(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
function refreshUI() {
  $("fileName").textContent = data.name;
  $("mode").textContent = data.demo ? "示範件" : "審圖草稿";
  $("size").textContent =
    data.max.map((n, i) => fmt(n - data.min[i])).join(" × ") + " mm";
  const palette = new Map();
  for (const f of data.features) {
    if (view.original) {
      if (f.color) palette.set(f.color, f.color);
    } else palette.set(f.label, f.display_color);
  }
  $("legend").innerHTML = [...palette]
    .slice(0, view.original ? 5 : 8)
    .map(([l, c]) => `<span>${swatch(c)}${l}</span>`)
    .join("");
  renderTable();
  inspect();
}
function receive(result) {
  ({ rules, edits, revision } = result.state);
  csv = result.csv;
  data.features = result.features;
  data.warnings = result.warnings;
  changed = revision !== data.revision;
  $("finishText").textContent = changed ? "更新加工圖" : "返回加工圖";
}
export async function openReview(drawing) {
  data = { ...drawing.machining, name: drawing.name };
  receive(await call("state", {}));
  if (!view) {
    view = new Viewer(select, $);
    view.controls.addEventListener("start", () => toggle("views", "", "view"));
  }
  panel.showModal();
  $("busy").hidden = true;
  $("toast").hidden = true;
  panel.scrollTop = 0;

  selected = (
    data.features.find((f) => f.process === "grind") ||
    data.features.find((f) => f.color) ||
    data.features[0]
  ).id;
  filter = "all";
  view.original =
    !data.demo && data.features.every((f) => f.process === "unknown");
  toggle("colors", view.original ? "original" : "process", "color");
  toggle("views", "iso", "view");
  view.load(data, selected);
  refreshUI();
  $("rows").parentElement.parentElement.scrollTop = 0;

  return new Promise((resolve) =>
    panel.addEventListener(
      "close",
      () => {
        view.clear();
        data = null;
        rules = [];
        edits = {};
        csv = null;
        $("rows").replaceChildren();
        $("inspector").replaceChildren();
        resolve(changed);
      },
      { once: true },
    ),
  );
}
async function update(patch) {
  receive(await call("update", { approved: true, revision, ...patch }));
  view.original = false;
  toggle("colors", "process", "color");
  view.shade();
  refreshUI();
}
function select(id, scroll = true) {
  selected = id;
  view.selected = id;
  view.shade();
  if (scroll && !$("rows").querySelector('[data-id="' + id + '"]')) {
    filter = "all";
    renderTable();
  }
  for (const row of $("rows").children) {
    const on = row.dataset.id === id;
    row.classList.toggle("active", on);
    if (on && scroll)
      row.scrollIntoView({ block: "nearest", behavior: "instant" });
  }
  inspect();
}
function renderTable() {
  const fs = data.features;
  const choices = {
    all: ["全部", () => true],
    hole: ["孔段", (f) => f.kind === "hole"],
    surface: ["加工面", (f) => f.kind !== "hole"],
    grind: ["研磨", (f) => f.process === "grind"],
    unknown: ["待確認", (f) => f.process === "unknown"],
  };
  $("filters").innerHTML = Object.entries(choices)
    .map(
      ([k, [name, fn]]) =>
        `<button class="${filter === k ? "on" : ""}" data-filter="${k}">${name} <em>${fs.filter(fn).length}</em></button>`,
    )
    .join("");
  const shown = fs
    .filter(choices[filter][1])
    .sort(
      (a, b) =>
        Number(b.process === "grind") - Number(a.process === "grind") ||
        Number(a.process === "unknown") - Number(b.process === "unknown"),
    );
  $("rows").innerHTML =
    shown
      .map(
        (f) =>
          `<tr tabindex="0" role="button" data-id="${f.id}" class="${selected === f.id ? "active" : ""}"><td><b>${f.id}</b></td><td>${f.drawing_id || "—"}</td><td>${label(f)}</td><td>${status(f)}</td><td>${f.kind === "hole" ? "Ø" + fmt(f.diameter) + " × " + fmt(f.depth) : fmt(f.area) + " mm²"}</td><td class="wide">${xyz(f.center)}</td><td>${esc(f.basis)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="7">沒有符合的特徵</td></tr>';
}
function inspect() {
  const f = active(),
    hole = f.kind === "hole";
  const params = hole
    ? [
        ["圖面孔號", f.drawing_id || "未唯一對應"],
        ["孔徑", "Ø" + fmt(f.diameter) + " mm"],
        ["圓柱段長", fmt(f.depth) + " mm"],
        ["孔軸方向", axis(f.axis)],
        ["孔段中點 XYZ", xyz(f.center) + " mm"],
      ]
    : [
        ["面積", fmt(f.area) + " mm²"],
        ["外法向", axis(f.normal)],
        ["面心 XYZ", xyz(f.center) + " mm"],
      ];
  const note = [
    ...new Set([f.note, ...f.checks, ...data.warnings].filter(Boolean)),
  ];
  const basis = ["learned", "conflict"].includes(f.source)
    ? f.origins.join("、")
    : "";
  $("inspector").innerHTML =
    `<div class="inspect-head"><h2>${ico("crosshair")}特徵檢視</h2><button class="quiet blue" id="edit">${ico("pencil")}編輯標註</button></div>
  <div class="inspect-body">
   <div class="feature-title"><b>${f.id}</b><strong>${label(f)}</strong>${f.axis || f.normal ? '<button class="quiet" title="正對所選面或孔軸" aria-label="正對所選面或孔軸" id="align">' + ico("focus") + "</button>" : ""}<span>${status(f)}</span></div>
   <dl>${params.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
   <hr><h3>工法判斷</h3>
   <dl><dt>原始面色</dt><dd class="mono">${f.color ? swatch(f.color) + f.color : "無面色"}</dd><dt>判斷依據</dt><dd>${esc(f.basis)}</dd></dl>
   ${basis ? '<p class="hint">參考檔案　' + esc(basis) + "</p>" : ""}
   <div class="attention"><h3>${ico("triangle-alert")}${f.process === "grind" ? "研磨注意事項" : "加工注意事項"}</h3>
    <ul>${note.map((s) => "<li>" + esc(s) + "</li>").join("")}</ul></div>
   <div class="source-tip">${ico("info")}<span>${data.demo ? "練習件使用內建圖例，僅供檢視。匯入自己的 STEP 即可標註。" : "工法由面色與已確認案例推定。孔段長度不含鑽尖，公差與粗糙度請核對原圖。"}</span></div>
  </div>
  <div class="review">${ico("clipboard-check")}<div><b>審圖草稿</b><span>核對材質、基準與公差後再投產</span></div></div>`;
  icons();
  $("edit").hidden = data.demo;
  $("edit").onclick = editFeature;
  if ($("align"))
    $("align").onclick = () => {
      view.orient(f.axis || f.normal);
      toggle("views", "", "view");
      $("viewer").scrollIntoView({ block: "nearest" });
    };
}
function editFeature() {
  const f = active(),
    teach = canTeach(f) && !data.demo;
  modal(
    "編輯標註 · " + f.id,
    `
  <p class="hint">${label(f)}　${f.color ? swatch(f.color) + f.color : "無獨立面色"}　${esc(f.basis)}</p>
  <label>工法<select id="method">${Object.entries(types)
    .filter(([k]) => f.kind === "hole" || !["drill", "ream", "tap"].includes(k))
    .map(
      ([k, v]) =>
        `<option value="${k}" ${k === f.process ? "selected" : ""}>${v}</option>`,
    )
    .join("")}</select></label>
  <label>加工注意事項<textarea id="note" maxlength="120" placeholder="空白時顯示工法的預設提醒">${esc(f.note)}</textarea></label>
  ${teach ? `<label class="check"><input type="checkbox" id="teach">加入規則庫，同類同色特徵沿用工法與註記</label><p class="hint">請只加入已確認且適用於其他零件的內容。</p>` : '<p class="hint">沒有獨立面色，標註只儲存在本件。</p>'}
  <div class="actions">${edits[f.id] ? '<button id="reset">還原判斷</button>' : ""}<button id="save" class="primary">儲存標註</button></div>`,
  );
  $("method").onchange = () => {
    $("note").value = "";
  };
  if ($("reset"))
    $("reset").onclick = () =>
      busy("還原標註…", async () => {
        const next = { ...edits };
        delete next[f.id];
        await update({ edits: next });
        dlg.close();
        flash("已還原本件判斷");
      });
  $("save").onclick = () =>
    busy("更新標註…", async () => {
      const v = { process: $("method").value, note: $("note").value.trim() };
      const add = $("teach")?.checked;
      if (add && v.process === "unknown")
        throw Error("請選擇確定的工法，或取消加入規則庫。");
      const obs = {
        ...v,
        kind: f.kind,
        color: f.color,
        origin: data.name.slice(0, 70) + " · " + f.id,
      };
      await update({ edits: { ...edits, [f.id]: v }, add: add ? [obs] : [] });
      dlg.close();
      flash("已儲存 " + f.id + " 的標註");
    });
}
function conflictCheck(samples) {
  const processes = new Map();
  for (const s of samples) {
    const key = s.kind + s.color;
    if (!processes.has(key)) processes.set(key, new Set());
    processes.get(key).add(s.process);
  }
  return (row) => processes.get(row.kind + row.color).size > 1;
}
function rulesDialog() {
  const conflict = conflictCheck(rules);
  modal(
    "色碼學習",
    `
    <p class="hint">依「特徵種類＋原始面色」比對已確認範例。同類同色有不同工法時保留待確認。核准後會存入本機 StepDraft 資料庫。</p>
    <div class="learn-import"><div><b>從加工圖或圖例學習</b><p>PDF、DWG、DXF 文字或圖例 CSV，最多 16 MiB</p></div><button class="primary" id="loadRef">${ico("file-up")}匯入參考檔</button></div>
    <details><summary>支援的標註方式與練習檔</summary><p>可讀取「平面 #F18B36 研磨」或「孔 #2476D5 鑽孔」。若省略色碼，可用文字左側的 PDF 色塊或 DXF 文字的真彩色。亦可使用與 STEP 原座標一致的「X13 Y13 Ø9 鑽孔」配對唯一的 Z 向孔。請先核對圖面版次與原點。掃描圖請用人工標註。</p>
    <div class="samples"><a href="/machining/legend.csv" download>CSV 範本</a><a href="/machining/reference.pdf" download>教學 PDF</a><a href="/machining/variant.step" download>變體 STEP</a></div></details>
    <div class="rules-title"><h3>我的規則庫 · ${rules.length}</h3>${rules.length ? '<button id="backup" class="quiet blue">匯出 CSV</button>' : ""}</div>
    ${data?.demo ? '<p class="demo-note">練習模式可試讀圖例，不會存入私人規則。請匯入自己的 STEP 學習。</p>' : ""}
    <div class="rule-list">${rules.map((r, i) => `<div class="rule"><div><b>${swatch(r.color)}${kind[r.kind]}　${esc(r.color)}　→　${types[r.process]}</b><p>${esc(r.origin)}　${esc(r.note)}</p>${conflict(r) ? "<strong>同類同色的工法衝突</strong>" : ""}</div><button class="quiet" aria-label="刪除此規則" data-remove="${i}">${ico("trash-2")}</button></div>`).join("") || '<p class="empty">目前沒有規則。匯入參考檔或在實件上編輯標註即可開始。</p>'}</div>
  `,
    "learn",
  );
  $("loadRef").onclick = () => $("reference").click();
  dlg.querySelectorAll("[data-remove]").forEach(
    (b) =>
      (b.onclick = () => {
        if (!b.dataset.confirm) {
          b.dataset.confirm = "yes";
          b.textContent = "確認刪除";
          return;
        }
        busy("更新規則庫…", async () => {
          await update({ remove: [rules[+b.dataset.remove].id] });
          rulesDialog();
        });
      }),
  );
  if ($("backup"))
    $("backup").onclick = () => {
      const quote = (v) =>
        '"' + (/^[=+@-]/.test(v) ? "'" : "") + v.replaceAll('"', '""') + '"';
      const lines = rules.map((r) =>
        [r.kind, r.color, r.process, r.note, r.origin].map(quote).join(","),
      );
      saveBlob(
        new Blob(
          ["\ufeffkind,color,process,note,origin\r\n" + lines.join("\r\n")],
          { type: "text/csv" },
        ),
        "machining-rules.csv",
      );
    };
}
function learnRef(ref) {
  busy("比對圖面註記與模型…", async () => {
    const found = await call("reference", ref);
    const conflict = conflictCheck([...rules, ...found]);
    modal(
      "核對學習結果",
      `<p class="hint">${esc(ref.name)} · 請逐項核對原圖註記、版次和面色。勾選後，同類同色特徵會沿用工法與註記。不同工法會保留為衝突。</p>
      ${data.demo ? '<p class="demo-note">練習件只展示配對結果，不會變更本機規則。</p>' : ""}
      <div class="rule-list">${found
        .map(
          (
            r,
            i,
          ) => `<div class="candidate"><label class="check"><input type="checkbox" value="${i}">${swatch(r.color)}${kind[r.kind]}　${r.color}　→　${types[r.process]}　<span>符合 ${r.count} 項</span></label>
        ${r.evidence.map((s) => "<p>" + esc(s) + "</p>").join("")}${conflict(r) ? "<strong>工法衝突，請核對</strong>" : ""}</div>`,
        )
        .join("")}</div>
      <div class="actions"><button id="back">返回</button><button class="primary" id="accept">確認加入規則庫</button></div>`,
      "learn",
    );
    $("back").onclick = rulesDialog;
    if (data.demo) {
      $("accept").hidden = true;
      for (const box of dlg.querySelectorAll("input")) box.disabled = true;
    }
    $("accept").onclick = () =>
      busy("套用規則…", async () => {
        const chosen = [...dlg.querySelectorAll("input:checked")].map(
          (i) => found[+i.value],
        );
        if (!chosen.length) throw Error("請先勾選已核對的規則。");
        await update({ add: chosen.map(compact) });
        rulesDialog();
        flash("已更新規則庫，重複資料僅保留一筆。");
      });
  });
}
$("rules").onclick = rulesDialog;
$("reference").onchange = (e) => {
  if (e.target.files.length) learnRef(e.target.files[0]);
  e.target.value = "";
};
$("export").onclick = () => {
  const a = document.createElement("a");
  a.download = data.name.replace(/\.[^.]+$/, "") + ".machining.csv";
  a.href = csv;
  a.click();
};
$("backTo2d").onclick = $("finish").onclick = () => {
  if (!saving) panel.close();
};
panel.addEventListener("cancel", (e) => {
  if (saving) e.preventDefault();
});
dlg.addEventListener("cancel", (e) => {
  if (saving) e.preventDefault();
  else moveStatus();
});
$("filters").onclick = (e) => {
  const name = e.target.closest("button")?.dataset.filter;
  if (name) {
    filter = name;
    renderTable();
    $("rows").parentElement.parentElement.scrollTop = 0;
    const id = $("rows").querySelector("[data-id]")?.dataset.id;
    if (id) select(id, false);
  }
};
$("rows").onclick = (e) => {
  const id = e.target.closest("tr")?.dataset.id;
  if (id) select(id, false);
};
$("rows").onkeydown = (e) => {
  if (["Enter", " "].includes(e.key)) {
    e.preventDefault();
    e.target.click();
  }
};
function toggle(id, value, key) {
  for (const b of $(id).querySelectorAll("button"))
    b.classList.toggle("on", b.dataset[key] === value);
}
$("views").onclick = (e) => {
  const k = e.target.closest("button")?.dataset.view;
  if (k) {
    view.orient(k);
    toggle("views", k, "view");
  }
};
$("colors").onclick = (e) => {
  const k = e.target.closest("button")?.dataset.color;
  if (k) {
    view.original = k === "original";
    toggle("colors", k, "color");
    view.shade();
    refreshUI();
  }
};
$("fit").onclick = () => view.fit();
$("zoomIn").onclick = () => view.zoom(1.22);
$("zoomOut").onclick = () => view.zoom(1 / 1.22);
$("tags").onclick = () => {
  view.showPins = !view.showPins;
  $("tags").classList.toggle("on", view.showPins);
  view.pins();
};
icons();
