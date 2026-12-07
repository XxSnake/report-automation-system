/* 检测报告自动生成系统 · 录入界面的少量脚本（不依赖任何框架）。
 * - 数字输入框即时检查格式；有格式错误时不让提交
 * - 有未保存的修改时，离开页面前提醒
 * - 房间布点：增删行、调整顺序、实时显示点数、面积档自动勾选
 * - 检测数据：一张总表，批量填充，从 Excel 粘贴一块数字（向下、向右填入）
 * - 设置页的仪器表（静载百分表等）：添加、删除行，从 Excel 粘贴多行，行数不限
 */
"use strict";

// ---------------------------------------------------------------- 数字格式

const NUMBER_RE = /^-?(\d+(\.\d*)?|\.\d+)$/;

/** 全角数字、小数点、负号转半角，去掉首尾空白（与服务器端 forms.normalize 一致）。 */
function normalizeNumber(text) {
  return text
    .replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/[．。]/g, ".")
    .replace(/[－−]/g, "-")
    .trim();
}

/** 检查一个输入框，返回错误提示（空字符串表示没问题）。 */
function numberProblem(input) {
  const s = normalizeNumber(input.value);
  if (!s) return "";
  if (input.hasAttribute("data-int")) {
    if (!/^\d+$/.test(s)) return `“${s}”不是整数`;
    if (parseInt(s, 10) < 1) return "至少为 1";
    return "";
  }
  if (!NUMBER_RE.test(s)) return `“${s}”不是数字`;
  if (input.hasAttribute("data-positive") && !/[1-9]/.test(s)) return "必须大于 0";
  if (input.hasAttribute("data-positive") && s.startsWith("-")) return "必须大于 0";
  return "";
}

function messageSpan(input) {
  const box = input.closest(".field, td");
  return box ? box.querySelector(".msg") : null;
}

function checkInput(input) {
  const problem = numberProblem(input);
  input.classList.toggle("invalid", !!problem);
  const box = input.closest(".field, td, tr");
  if (box) box.classList.toggle("has-error", !!problem);
  const span = messageSpan(input);
  if (span) span.textContent = problem;
  return !problem;
}

const NUMERIC = "input[data-num], input[data-int]";

// ---------------------------------------------------------------- 未保存提醒、提交检查

let dirty = false;

function setDirty(form, value) {
  dirty = value;
  form.querySelectorAll(".dirty-note").forEach((el) => (el.hidden = !value));
}

function initTrackedForms() {
  document.querySelectorAll("form[data-track]").forEach((form) => {
    const mark = (e) => {
      if (e.target.classList.contains("fill-value")) return; // 批量填充的数值不算修改
      setDirty(form, true);
    };
    form.addEventListener("input", mark);
    form.addEventListener("change", mark);
    form.addEventListener("submit", (e) => {
      const invalid = [...form.querySelectorAll(NUMERIC)].filter(
        (input) => !input.classList.contains("fill-value") && !checkInput(input)
      );
      const note = form.querySelector(".invalid-note");
      if (invalid.length) {
        e.preventDefault();
        if (note) {
          note.hidden = false;
          note.textContent = `有 ${invalid.length} 处格式不对（红框），请修改后再保存`;
        }
        const panel = invalid[0].closest("[data-panel]");
        if (panel && window.showTab) window.showTab(panel.dataset.panel);
        invalid[0].focus();
        return;
      }
      if (note) note.hidden = true;
      dirty = false; // 正在保存，离开页面不再提醒
    });
  });
  // 服务器端返回格式错误时，页面上的内容是还没保存的
  if (document.querySelector("form[data-track] .has-error")) {
    const form = document.querySelector("form[data-track]");
    setDirty(form, true);
  }
  window.addEventListener("beforeunload", (e) => {
    if (dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

function initNumberInputs() {
  document.addEventListener("input", (e) => {
    if (e.target.matches(NUMERIC)) checkInput(e.target);
  });
  document.addEventListener("focusout", (e) => {
    // 离开输入框时把全角数字换成半角，看到的就是保存的
    if (e.target.matches(NUMERIC)) {
      const s = normalizeNumber(e.target.value);
      if (s !== e.target.value) e.target.value = s;
      checkInput(e.target);
    }
  });
}

function initConfirmForms() {
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (!confirm(form.dataset.confirm)) {
        e.preventDefault();
      } else {
        dirty = false;
      }
    });
  });
}

function initFlash() {
  document.querySelectorAll("[data-autohide]").forEach((el) => {
    setTimeout(() => (el.style.display = "none"), 4000);
  });
}

// ---------------------------------------------------------------- 房间布点

function initRooms() {
  const form = document.getElementById("rooms-form");
  const tbody = document.querySelector("#rooms-table tbody");
  const template = document.getElementById("room-template");
  const bandBoxes = [...document.querySelectorAll("#bands input[name=band]")];
  const timers = new WeakMap();

  function rows() {
    return [...tbody.querySelectorAll("tr.room-row")];
  }

  function updateTotals() {
    const all = rows();
    all.forEach((row, i) => (row.querySelector(".seq").textContent = i + 1));
    const named = all.filter((r) => r.querySelector(".room-name").value.trim() || r.querySelector(".room-area").value.trim());
    document.getElementById("room-total").textContent = named.length;
    document.getElementById("point-total").textContent = all.reduce((n, r) => n + (parseInt(r.dataset.points, 10) || 0), 0);
  }

  function updateBands() {
    const locked = new Set(rows().map((r) => r.dataset.band).filter(Boolean));
    bandBoxes.forEach((box) => {
      const isLocked = locked.has(box.value);
      box.closest(".band").classList.toggle("locked", isLocked);
      // 有房间的档锁定为勾选（禁用的复选框不提交，服务器端会自动补上）
      box.disabled = isLocked;
      box.checked = isLocked || box.dataset.userChecked === "1";
    });
  }

  async function refreshRow(row) {
    const area = row.querySelector(".room-area").value;
    const points = normalizeNumber(row.querySelector(".room-points").value);
    const countEl = row.querySelector(".count");
    const msgEl = row.querySelector(".point-msg");
    try {
      const url = `/api/indoor-air/points?band=${encodeURIComponent(area)}&override=${encodeURIComponent(points)}`;
      const data = await (await fetch(url)).json();
      row.dataset.points = data.points || "";
      row.dataset.band = data.band || "";
      countEl.textContent = data.points ? `${data.points} 点` : area || points ? "—" : "";
      msgEl.textContent = data.message;
      msgEl.classList.toggle("error", !!data.error);
      const needsPoints = !!data.error && data.message.includes("手动");
      row.classList.toggle("needs-points", needsPoints);
      row.querySelector(".room-points").placeholder = needsPoints ? "必须填写" : "一般留空";
    } catch (err) {
      msgEl.textContent = "无法计算点数（服务是否已关闭？）";
      msgEl.classList.add("error");
    }
    updateTotals();
    updateBands();
  }

  function scheduleRefresh(row) {
    clearTimeout(timers.get(row));
    timers.set(row, setTimeout(() => refreshRow(row), 200));
  }

  function addRow(focus = true) {
    const row = template.content.firstElementChild.cloneNode(true);
    tbody.appendChild(row);
    updateTotals();
    if (focus) row.querySelector(".room-name").focus();
    return row;
  }

  tbody.addEventListener("input", (e) => {
    const row = e.target.closest("tr.room-row");
    if (row && e.target.matches(".room-area, .room-points")) scheduleRefresh(row);
    if (row && e.target.matches(".room-area")) setDirty(form, true);
    if (row && e.target.matches(".room-name")) updateTotals();
  });

  tbody.addEventListener("click", (e) => {
    const row = e.target.closest("tr.room-row");
    if (!row) return;
    const move = e.target.closest("[data-move]");
    if (move) {
      const sibling = move.dataset.move === "-1" ? row.previousElementSibling : row.nextElementSibling;
      if (sibling) {
        if (move.dataset.move === "-1") tbody.insertBefore(row, sibling);
        else tbody.insertBefore(sibling, row);
        setDirty(form, true);
        updateTotals();
        move.focus();
      }
    }
    if (e.target.closest("[data-remove]")) {
      const name = row.querySelector(".room-name").value.trim() || "这个房间";
      if (row.dataset.hasReadings && !confirm(`“${name}”已录入检测读数，删除房间会同时删除这些读数（保存后生效）。确定删除吗？`)) return;
      row.remove();
      if (!rows().length) addRow(false);
      setDirty(form, true);
      updateTotals();
      updateBands();
    }
  });

  // 回车：跳到下一行的同一列（最后一行时新增一行），不提交表单
  tbody.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.matches("input")) return;
    e.preventDefault();
    const row = e.target.closest("tr.room-row");
    const cls = [...e.target.classList].find((c) => c.startsWith("room-"));
    const next = row.nextElementSibling || addRow(false);
    next.querySelector("." + cls).focus();
  });

  /** 粘贴的面积档文字（“500～1000㎡”“＜50”）或面积数字 → 下拉框的值；认不出时返回 null。 */
  function bandValue(text) {
    const s = normalizeNumber(text).replace(/\s|㎡|m²|m2|平方米/g, "").replace(/[～~—–至]/g, "-").replace(/＜/g, "<").replace(/[≥＞]/g, ">=");
    if (!s) return "";
    const aliases = { "<50": "lt50", "小于50": "lt50", "50以下": "lt50", ">=1000": "ge1000", ">1000": "ge1000", "1000以上": "ge1000", "大于1000": "ge1000" };
    if (aliases[s]) return aliases[s];
    if (["lt50", "50-100", "100-500", "500-1000", "ge1000"].includes(s)) return s;
    if (!NUMBER_RE.test(s) || Number(s) <= 0) return null;
    const a = Number(s);
    return a < 50 ? "lt50" : a < 100 ? "50-100" : a < 500 ? "100-500" : a < 1000 ? "500-1000" : "ge1000";
  }

  // 从 Excel 粘贴多行（房间名称、面积档或面积、手动点数，用制表符分列）
  tbody.addEventListener("paste", (e) => {
    const input = e.target;
    if (!input.matches(".room-name, .room-area, .room-points")) return;
    const text = (e.clipboardData || window.clipboardData).getData("text");
    const lines = text.replace(/\r/g, "").split("\n").filter((l) => l.trim());
    if (lines.length <= 1 && !text.includes("\t")) return;
    e.preventDefault();
    const columns = ["room-name", "room-area", "room-points"];
    const start = columns.findIndex((c) => input.classList.contains(c));
    let row = input.closest("tr.room-row");
    const unknown = [];
    lines.forEach((line, i) => {
      if (i > 0) row = row.nextElementSibling || addRow(false);
      line.split("\t").forEach((value, j) => {
        const cls = columns[start + j];
        if (!cls) return;
        const target = row.querySelector("." + cls);
        if (cls === "room-area") {
          const band = bandValue(value);
          if (band === null) unknown.push(value.trim());
          target.value = band || "";
          return;
        }
        target.value = value.trim();
        if (target.matches(NUMERIC)) checkInput(target);
      });
      scheduleRefresh(row);
    });
    setDirty(form, true);
    if (unknown.length) alert(`认不出这些面积档：${unknown.join("、")}。请在下拉框里选择。`);
  });

  bandBoxes.forEach((box) =>
    box.addEventListener("change", () => {
      if (!box.disabled) box.dataset.userChecked = box.checked ? "1" : "";
    })
  );

  document.getElementById("add-room").addEventListener("click", () => addRow());
  if (!rows().length) addRow(false);
  rows().forEach(refreshRow);
  updateTotals();
  updateBands();
}

// ---------------------------------------------------------------- 检测数据

function initData() {
  const form = document.getElementById("data-form");
  if (!form) return;
  const grid = document.getElementById("data-grid");
  // 表格里有输入框的行（空白、室外、各测点），按从上到下的顺序；每行按列号取输入框（氡的空白、室外为空）
  const rows = [...grid.querySelectorAll("tbody tr")].filter((tr) => tr.querySelector("input.g-cell"));
  const matrix = rows.map((tr) => {
    const cells = [];
    tr.querySelectorAll("input.g-cell").forEach((input) => (cells[+input.dataset.col] = input));
    return cells;
  });
  const columns = grid.querySelectorAll("thead th.g-col").length;

  function position(input) {
    const r = rows.indexOf(input.closest("tr"));
    return [r, +input.dataset.col];
  }

  function setValue(input, value) {
    input.value = value;
    checkInput(input);
  }

  // 每列表头显示录入进度：已填/测点数，全部填好打勾，有格式错误显示“!”
  function updateStatus() {
    grid.querySelectorAll("thead th.g-col").forEach((th) => {
      const col = +th.dataset.col;
      const inputs = matrix.map((cells) => cells[col]).filter(Boolean);
      const points = inputs.filter((i) => "point" in i.dataset);
      const filled = inputs.filter((i) => i.value.trim()).length;
      const status = th.querySelector(".col-status");
      status.className = "col-status";
      if (inputs.some((i) => i.classList.contains("invalid") || i.closest(".has-error"))) {
        status.textContent = "!";
        status.classList.add("invalid");
      } else if (inputs.length && filled === inputs.length) {
        status.textContent = "✓";
        status.classList.add("done");
      } else if (filled) {
        status.textContent = `${points.filter((i) => i.value.trim()).length}/${points.length}`;
        status.classList.add("partial");
      } else {
        status.textContent = "";
      }
    });
  }
  form.addEventListener("input", updateStatus);

  /** 剪贴板文字 → 二维数组。去掉末尾空行；整列都为空的列（Excel 合并单元格带出的）去掉。 */
  function parseClipboard(text) {
    const lines = text.replace(/\r/g, "").split("\n");
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    const table = lines.map((line) => line.split("\t").map((v) => normalizeNumber(v)));
    const width = Math.max(0, ...table.map((r) => r.length));
    const keep = [];
    for (let c = 0; c < width; c++) {
      if (table.some((r) => (r[c] || "") !== "")) keep.push(c);
    }
    return table.map((r) => keep.map((c) => r[c] || ""));
  }

  // 粘贴：从当前格开始向下（多列时向右）依次填入，像 Excel 一样
  form.addEventListener("paste", (e) => {
    const input = e.target;
    if (!input.matches("input.g-cell")) return;
    const table = parseClipboard((e.clipboardData || window.clipboardData).getData("text"));
    if (!table.length || (table.length === 1 && table[0].length <= 1)) return; // 一个数照常粘贴
    e.preventDefault();
    const [r0, c0] = position(input);
    let placed = 0;
    let missed = 0;
    let last = null;
    table.forEach((values, i) => {
      values.forEach((value, j) => {
        const target = (matrix[r0 + i] || [])[c0 + j];
        if (!target) {
          if (value !== "") missed++;
          return;
        }
        setValue(target, value);
        placed++;
        last = target;
      });
    });
    setDirty(form, true);
    updateStatus();
    if (last) last.focus();
    if (missed) {
      alert(`粘贴了 ${placed + missed} 个数，其中 ${missed} 个超出了表格范围（或落在没有输入框的格子里），没有填入。请核对起始格和测点数。`);
    }
  });

  // 回车、↓ 到下一行同一列，Shift+回车、↑ 到上一行（不提交表单）
  form.addEventListener("keydown", (e) => {
    const input = e.target;
    if (!input.matches("input.g-cell")) return;
    let step = 0;
    if (e.key === "Enter") step = e.shiftKey ? -1 : 1;
    else if (e.key === "ArrowDown") step = 1;
    else if (e.key === "ArrowUp") step = -1;
    if (!step) return;
    e.preventDefault();
    let [r, c] = position(input);
    for (r += step; r >= 0 && r < matrix.length; r += step) {
      if (matrix[r][c]) {
        matrix[r][c].focus();
        matrix[r][c].select();
        return;
      }
    }
  });

  // 批量填充：一个值填到某一列的全部测点（主要用于氡）；或清空某一列的测点
  form.addEventListener("click", (e) => {
    const fill = e.target.closest("[data-fill]");
    const clear = e.target.closest("[data-clear]");
    if (!fill && !clear) return;
    const col = +form.querySelector(".fill-col").value;
    const name = form.querySelector(`.fill-col option[value="${col}"]`).textContent;
    const inputs = matrix.map((cells) => cells[col]).filter((i) => i && "point" in i.dataset);
    if (fill) {
      const box = form.querySelector(".fill-value");
      const value = normalizeNumber(box.value);
      if (!value || !checkInput(box)) {
        alert("请先在“批量填充”框里填一个数值");
        box.focus();
        return;
      }
      const overwrite = inputs.filter((i) => i.value.trim() && normalizeNumber(i.value) !== value).length;
      if (overwrite && !confirm(`${name}有 ${overwrite} 个测点已经填了别的数值，要全部改成 ${value} 吗？`)) return;
      inputs.forEach((i) => setValue(i, value));
    } else {
      if (!inputs.some((i) => i.value.trim())) return;
      if (!confirm(`清空${name}全部测点的读数吗？（保存后生效）`)) return;
      inputs.forEach((i) => setValue(i, ""));
    }
    setDirty(form, true);
    updateStatus();
  });

  updateStatus();
  const firstError = grid.querySelector(".has-error input, input.invalid");
  if (firstError) firstError.focus();
}

// ---------------------------------------------------------------- 一列全部设成同一个值

/** 表格上方的“全部设置”：把旁边框里的数填到名字以 data-fill-all 开头的全部输入框（如静载各桩的 Ra）。
 *  框里的数与 data-default（项目的值）相同的格子去掉“与项目不同”的标记。保存后才生效。 */
function initFillAll() {
  document.addEventListener("click", (e) => {
    const button = e.target.closest("[data-fill-all]");
    if (!button) return;
    const form = button.closest("form");
    const box = button.parentElement.querySelector(".fill-all-value");
    const value = normalizeNumber(box.value);
    if (!value || !checkInput(box)) {
      alert(`请先在“${button.dataset.label || "全部设为"}”框里填一个数值`);
      box.focus();
      return;
    }
    const inputs = [...form.querySelectorAll("input")].filter((i) => i.name.startsWith(button.dataset.fillAll));
    inputs.forEach((i) => {
      i.value = value;
      checkInput(i);
      const same = value === normalizeNumber(button.dataset.default || "");
      i.classList.toggle("differs", !same);
      i.title = same ? "" : "与项目信息中的值不同";
    });
    setDirty(form, true);
  });
}

// ---------------------------------------------------------------- 在网页里预览报告

/** 点“预览……”：先取回服务器生成的 PDF（用 WPS 排版），再显示在下面的框里；生成期间显示已等待的秒数，
 *  出错时把原因显示在框里。不靠 iframe 的 load 事件判断是否完成：有的浏览器把 PDF 当下载、不触发 load。 */
function initPdfPreview() {
  const card = document.getElementById("pdf-preview");
  if (!card) return;
  const frame = card.querySelector(".pdf-frame");
  const iframe = frame.querySelector("iframe");
  const loading = card.querySelector(".pdf-loading");
  const elapsed = card.querySelector(".pdf-elapsed");
  const message = card.querySelector(".pdf-message");
  const open = card.querySelector("[data-pdf-open]");
  const buttons = [...card.querySelectorAll("[data-pdf-preview]")];
  let timer = null;
  let request = null;
  let blobUrl = null;

  function finish() {
    clearInterval(timer);
    loading.hidden = true;
  }

  function showError(html) {
    iframe.hidden = true;
    message.hidden = false;
    message.innerHTML = html;
  }

  buttons.forEach((button) =>
    button.addEventListener("click", async () => {
      const url = button.dataset.pdfPreview;
      if (request) request.abort();
      const controller = new AbortController();
      request = controller;
      buttons.forEach((b) => b.classList.toggle("active", b === button));
      frame.hidden = false;
      loading.hidden = false;
      message.hidden = true;
      iframe.hidden = true;
      open.href = url;
      open.hidden = false;
      const start = Date.now();
      clearInterval(timer);
      elapsed.textContent = "";
      timer = setInterval(() => (elapsed.textContent = `（已等待 ${Math.round((Date.now() - start) / 1000)} 秒）`), 1000);
      frame.scrollIntoView({ behavior: "smooth", block: "start" });
      try {
        const response = await fetch(url, { signal: controller.signal });
        if (!response.ok) {
          // 服务器返回的说明页（预览失败 / 还不能预览）：取出其中的说明显示
          const doc = new DOMParser().parseFromString(await response.text(), "text/html");
          const box = doc.querySelector(".card");
          showError(box ? box.outerHTML : `<p class="error">预览失败（${response.status}）</p>`);
          return;
        }
        const blob = await response.blob();
        if (blobUrl) URL.revokeObjectURL(blobUrl);
        blobUrl = URL.createObjectURL(blob);
        iframe.src = blobUrl;
        iframe.hidden = false;
      } catch (err) {
        if (err.name === "AbortError") return;
        showError('<p class="error">无法生成预览：没有连上本系统（是否已经退出？）。</p>');
      } finally {
        if (request === controller) {
          finish();
          request = null;
        }
      }
    })
  );
}

// ---------------------------------------------------------------- 退出系统

function initExit() {
  const button = document.getElementById("exit-app");
  if (!button) return;
  button.addEventListener("click", async () => {
    const message = dirty
      ? "本页有未保存的修改，退出后会丢失。确定退出系统吗？"
      : "确定退出系统吗？\n已保存的数据不受影响。再次使用时，双击桌面上的“检测报告系统”。";
    if (!confirm(message)) return;
    try {
      const r = await fetch("/api/shutdown", { method: "POST" });
      const data = await r.json();
      if (!data.ok) {
        alert(data.message || "无法从页面退出");
        return;
      }
    } catch (err) {
      // 服务已经停止时请求可能失败，照样显示已退出
    }
    dirty = false;
    document.title = "已退出 · 检测报告自动生成系统";
    document.body.innerHTML =
      '<div class="exited"><h1>系统已退出</h1>' +
      "<p>可以关闭这个浏览器页面了。</p>" +
      "<p>再次使用时，双击桌面上的“检测报告系统”。</p></div>";
  });
}

// ---------------------------------------------------------------- 可增加行的表格（设置页的仪器）

/** 带 data-grow-table 的表格：“添加一行”、✕ 删除行、回车到下一行、从 Excel 粘贴多行（不够时自动加行）。
 *  新行由表格中的 <template> 复制，把 __i__ 换成下一个行号（比已有的最大行号大 1；服务器按行号排序读取，
 *  删除行后行号不连续也没关系）。 */
function initGrowTables() {
  document.querySelectorAll("table[data-grow-table]").forEach((table) => {
    const tbody = table.tBodies[0];
    const template = table.querySelector("template");
    const form = table.closest("form");
    const card = table.closest("fieldset") || table.parentElement;
    let next = 0;
    tbody.querySelectorAll("input[name]").forEach((input) => {
      const m = input.name.match(/-(\d+)$/);
      if (m) next = Math.max(next, Number(m[1]) + 1);
    });

    function addRow() {
      const html = template.innerHTML.replace(/__i__/g, String(next++));
      tbody.insertAdjacentHTML("beforeend", html.trim());
      return tbody.lastElementChild;
    }

    const column = (input) => [...input.closest("tr").querySelectorAll("input")].indexOf(input);

    card.querySelector("[data-add-row]").addEventListener("click", () => {
      addRow().querySelector("input").focus();
    });

    tbody.addEventListener("click", (e) => {
      if (!e.target.closest("[data-remove-row]")) return;
      const row = e.target.closest("tr");
      const neighbor = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      if (!tbody.rows.length) addRow();
      if (form) setDirty(form, true);
      const focus = (neighbor || tbody.rows[0]).querySelector("input");
      if (focus) focus.focus();
    });

    // 回车：跳到下一行的同一列（最后一行时新增一行），不提交表单
    tbody.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || !e.target.matches("input")) return;
      e.preventDefault();
      const row = e.target.closest("tr");
      const target = row.nextElementSibling || addRow();
      target.querySelectorAll("input")[column(e.target)].focus();
    });

    // 粘贴多行或多列：从当前格开始向下、向右填入，行不够时自动添加；只有一个值时照常粘贴
    tbody.addEventListener("paste", (e) => {
      const input = e.target;
      if (!input.matches("input")) return;
      const text = (e.clipboardData || window.clipboardData).getData("text");
      const lines = text.replace(/\r/g, "").split("\n");
      while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
      if (lines.length <= 1 && !text.includes("\t")) return;
      e.preventDefault();
      const c0 = column(input);
      let row = input.closest("tr");
      let missed = 0;
      let last = input;
      lines.forEach((line, i) => {
        if (i > 0) row = row.nextElementSibling || addRow();
        const inputs = row.querySelectorAll("input");
        line.split("\t").forEach((value, j) => {
          const target = inputs[c0 + j];
          if (!target) {
            if (value.trim()) missed++;
            return;
          }
          target.value = value.trim();
          last = target;
        });
      });
      if (form) setDirty(form, true);
      last.focus();
      if (missed) alert(`有 ${missed} 个值超出了表格的列数，没有填入。请核对从哪一列开始粘贴。`);
    });
  });
}

// ---------------------------------------------------------------- 分组勾选（静载项目信息页的百分表）

/** [data-check-group] 内的“全选”“全不选”按钮；[data-check-count] 显示 [data-check-count-root] 内已勾选的个数。 */
function initCheckGroups() {
  document.querySelectorAll("[data-check-count-root]").forEach((root) => {
    const boxes = () => root.querySelectorAll("input[type=checkbox]");
    const count = root.querySelector("[data-check-count]");
    const update = () => {
      if (count) count.textContent = [...boxes()].filter((b) => b.checked).length;
    };
    root.addEventListener("change", update);
    root.querySelectorAll("[data-check-all]").forEach((button) =>
      button.addEventListener("click", () => {
        const group = button.closest("[data-check-group]");
        group.querySelectorAll("input[type=checkbox]").forEach((b) => (b.checked = button.dataset.checkAll === "1"));
        const form = root.closest("form");
        if (form) setDirty(form, true);
        update();
      })
    );
    update();
  });
}

// ---------------------------------------------------------------- 启动

initNumberInputs();
initTrackedForms();
initConfirmForms();
initFlash();
initExit();
initPdfPreview();
initFillAll();
