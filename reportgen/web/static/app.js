/* 检测报告自动生成系统 · 录入界面的少量脚本（不依赖任何框架）。
 * - 数字输入框即时检查格式；有格式错误时不让提交
 * - 有未保存的修改时，离开页面前提醒
 * - 房间布点：增删行、调整顺序、实时显示点数、面积档自动勾选
 * - 检测数据：页签、批量填充、从 Excel 粘贴一列数字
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
    const area = normalizeNumber(row.querySelector(".room-area").value);
    const points = normalizeNumber(row.querySelector(".room-points").value);
    const countEl = row.querySelector(".count");
    const msgEl = row.querySelector(".point-msg");
    try {
      const url = `/api/indoor-air/points?area=${encodeURIComponent(area)}&override=${encodeURIComponent(points)}`;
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

  // 从 Excel 粘贴多行（房间名称、面积、手动点数，用制表符分列）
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
    lines.forEach((line, i) => {
      if (i > 0) row = row.nextElementSibling || addRow(false);
      line.split("\t").forEach((value, j) => {
        const cls = columns[start + j];
        if (!cls) return;
        const target = row.querySelector("." + cls);
        target.value = value.trim();
        if (target.matches(NUMERIC)) checkInput(target);
      });
      scheduleRefresh(row);
    });
    setDirty(form, true);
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
  const tabs = [...document.querySelectorAll(".tab[data-tab]")];
  const panels = [...document.querySelectorAll("[data-panel]")];
  const tabInput = document.getElementById("current-tab");

  function showTab(key) {
    tabs.forEach((t) => t.classList.toggle("active", t.dataset.tab === key));
    panels.forEach((p) => (p.hidden = p.dataset.panel !== key));
    tabInput.value = key;
    history.replaceState(null, "", "#" + key);
  }
  window.showTab = showTab;

  function updateStatus(panel) {
    const points = [...panel.querySelectorAll("input[data-point]")];
    const others = [...panel.querySelectorAll(".blank-outdoor input[data-num]")];
    const all = points.concat(others);
    const filled = all.filter((i) => i.value.trim()).length;
    const invalid = all.some((i) => i.classList.contains("invalid") || i.closest(".has-error"));
    const status = tabs.find((t) => t.dataset.tab === panel.dataset.panel).querySelector(".tab-status");
    status.className = "tab-status";
    if (invalid) {
      status.textContent = "!";
      status.classList.add("invalid");
    } else if (all.length && filled === all.length) {
      status.textContent = "✓";
      status.classList.add("done");
    } else if (filled) {
      status.textContent = `${points.filter((i) => i.value.trim()).length}/${points.length}`;
      status.classList.add("partial");
    } else {
      status.textContent = "";
    }
  }

  tabs.forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  form.addEventListener("input", (e) => {
    const panel = e.target.closest("[data-panel]");
    if (panel) updateStatus(panel);
  });

  function setValue(input, value) {
    input.value = value;
    checkInput(input);
  }

  // 批量填充：一个值填到本项目全部测点（主要用于氡）
  form.addEventListener("click", (e) => {
    const fill = e.target.closest("[data-fill]");
    const clear = e.target.closest("[data-clear]");
    if (!fill && !clear) return;
    const panel = e.target.closest("[data-panel]");
    const inputs = [...panel.querySelectorAll("input[data-point]")];
    if (fill) {
      const box = panel.querySelector(".fill-value");
      const value = normalizeNumber(box.value);
      if (!value || !checkInput(box)) {
        alert("请先在“批量填充”框里填一个数值");
        box.focus();
        return;
      }
      const overwrite = inputs.filter((i) => i.value.trim() && normalizeNumber(i.value) !== value).length;
      if (overwrite && !confirm(`有 ${overwrite} 个测点已经填了别的数值，要全部改成 ${value} 吗？`)) return;
      inputs.forEach((i) => setValue(i, value));
    } else {
      if (!inputs.some((i) => i.value.trim())) return;
      if (!confirm("清空本页签全部测点的读数吗？（保存后生效）")) return;
      inputs.forEach((i) => setValue(i, ""));
    }
    setDirty(form, true);
    updateStatus(panel);
  });

  // 从 Excel 复制一列数字，粘贴到某个测点：从这个测点开始依次往下填
  form.addEventListener("paste", (e) => {
    const input = e.target;
    if (!input.matches("input[data-point]")) return;
    const text = (e.clipboardData || window.clipboardData).getData("text");
    const values = text.split(/[\r\n\t]+/).map((v) => v.trim()).filter(Boolean);
    if (values.length <= 1) return; // 一个数照常粘贴
    e.preventDefault();
    const panel = input.closest("[data-panel]");
    const inputs = [...panel.querySelectorAll("input[data-point]")];
    const start = inputs.indexOf(input);
    const room = inputs.slice(start, start + values.length);
    room.forEach((target, i) => setValue(target, normalizeNumber(values[i])));
    setDirty(form, true);
    updateStatus(panel);
    if (values.length > room.length) {
      alert(`粘贴了 ${values.length} 个数，从这个测点往下只有 ${room.length} 个输入框，多出的 ${values.length - room.length} 个没有填入。请核对。`);
    }
    const last = room[room.length - 1];
    if (last) last.focus();
  });

  // 回车跳到下一个输入框（像 Excel 一样），不提交表单
  form.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.matches("input[type=text], input:not([type])")) return;
    e.preventDefault();
    if (e.target.classList.contains("fill-value")) return;
    const panel = e.target.closest("[data-panel]");
    const inputs = [...panel.querySelectorAll("input:not([type=hidden]):not(.fill-value)")];
    const next = inputs[inputs.indexOf(e.target) + 1];
    if (next) next.focus();
  });

  panels.forEach(updateStatus);
  const fromHash = location.hash.slice(1);
  const withError = panels.find((p) => p.querySelector(".has-error"));
  if (withError) showTab(withError.dataset.panel);
  else if (tabs.some((t) => t.dataset.tab === fromHash)) showTab(fromHash);
  else showTab(tabs[0].dataset.tab);
}

// ---------------------------------------------------------------- 启动

initNumberInputs();
initTrackedForms();
initConfirmForms();
initFlash();
