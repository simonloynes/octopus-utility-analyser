const state = {
  minDate: null,
  maxDate: null,
  start: "",
  end: "",
  calendarMonth: new Date().toISOString().slice(0, 7),
  granularity: "daily",
  metric: "kwh",
  includeSc: true,
  lastData: null,
};

const els = {
  dbRangeLabel: document.getElementById("db-range-label"),
  monthPicker: document.getElementById("month-picker"),
  monthPrevBtn: document.getElementById("month-prev-btn"),
  monthNextBtn: document.getElementById("month-next-btn"),
  includeScToggle: document.getElementById("include-sc-toggle"),
  evSettingsForm: document.getElementById("ev-settings-form"),
  evWindowStart: document.getElementById("ev-window-start"),
  evWindowEnd: document.getElementById("ev-window-end"),
  evAmps: document.getElementById("ev-amps"),
  evVolts: document.getElementById("ev-volts"),
  evMethod: document.getElementById("ev-method"),
  evPowerBadge: document.getElementById("ev-power-badge"),
  metricButtons: document.querySelectorAll("[data-metric]"),
  calMonthLabel: document.getElementById("cal-month-label"),
  calGrid: document.getElementById("calendar-grid"),
  calCalcNote: document.getElementById("cal-calc-note"),
  tableSection: document.querySelector(".table-section"),
  tableTooltip: document.getElementById("table-tooltip"),
  tariffForm: document.getElementById("tariff-form"),
  tariffMeter: document.getElementById("tariff-meter"),
  tariffName: document.getElementById("tariff-name"),
  tariffStart: document.getElementById("tariff-start"),
  tariffEnd: document.getElementById("tariff-end"),
  tariffTbody: document.getElementById("tariff-tbody"),
  dbRestoreForm: document.getElementById("db-restore-form"),
  dbRestoreInput: document.getElementById("db-restore-input"),
  dbRestoreStatus: document.getElementById("db-restore-status"),
  kpiElecIn: document.getElementById("kpi-elec-in"),
  kpiElecInCost: document.getElementById("kpi-elec-in-cost"),
  kpiElecOut: document.getElementById("kpi-elec-out"),
  kpiElecOutCredit: document.getElementById("kpi-elec-out-credit"),
  kpiNetGrid: document.getElementById("kpi-net-grid"),
  kpiNetGridSub: document.getElementById("kpi-net-grid-sub"),
  kpiGasIn: document.getElementById("kpi-gas-in"),
  kpiGasInCost: document.getElementById("kpi-gas-in-cost"),
  kpiEvDays: document.getElementById("kpi-ev-days"),
  kpiEvCompare: document.getElementById("kpi-ev-compare"),
  daysTbody: document.getElementById("days-tbody"),
  settingsDialog: document.getElementById("settings-dialog"),
  openSettingsBtn: document.getElementById("open-settings-btn"),
  closeSettingsBtn: document.getElementById("close-settings-btn"),
  doneSettingsBtn: document.getElementById("done-settings-btn"),
  uploadForm: document.getElementById("upload-form"),
  csvInput: document.getElementById("csv-files-input"),
  fileDropZone: document.getElementById("file-drop-zone"),
  uploadMeterType: document.getElementById("upload-meter-type"),
  uploadStatus: document.getElementById("upload-status"),
};

function getThemeColors() {
  const isDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  return isDark
    ? {
        text: "#f3f4f6",
        muted: "#9ca3af",
        border: "#2d3748",
        brand: "#38bdf8",
        exportCol: "#34d399",
        gas: "#fbbf24",
        ev: "#a78bfa",
      }
    : {
        text: "#111827",
        muted: "#4b5563",
        border: "#d7dfeb",
        brand: "#0066cc",
        exportCol: "#059669",
        gas: "#d97706",
        ev: "#7c3aed",
      };
}

function addDays(isoDate, deltaDays) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  return dt.toISOString().slice(0, 10);
}

function buildQuery() {
  const params = new URLSearchParams();
  if (state.start) params.set("start", state.start);
  if (state.end) params.set("end", state.end);
  return params.toString();
}

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
}

function monthBounds(yyyyMm) {
  const [y, m] = yyyyMm.split("-").map(Number);
  const lastDay = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return {
    start: `${yyyyMm}-01`,
    end: `${yyyyMm}-${String(lastDay).padStart(2, "0")}`,
  };
}

function setMonthState(yyyyMm) {
  state.calendarMonth = yyyyMm;
  els.monthPicker.value = yyyyMm;
  const { start, end } = monthBounds(yyyyMm);
  state.start = start;
  state.end = end;
}

async function selectMonth(yyyyMm) {
  setMonthState(yyyyMm);
  await refreshDashboard();
}

async function loadMeta({ resetRange = false } = {}) {
  const meta = await fetchJson("api/meta");
  state.minDate = meta.min_date;
  state.maxDate = meta.max_date;

  if (!meta.min_date || !meta.max_date) {
    els.dbRangeLabel.textContent = "No readings imported yet — open Config & Data to upload CSVs";
    setMonthState(new Date().toISOString().slice(0, 7));
    return;
  }

  els.dbRangeLabel.textContent = `Database: ${meta.min_date} to ${meta.max_date} (${meta.total_readings.toLocaleString()} intervals)`;

  if (resetRange || !state.start || !state.end) {
    setMonthState(meta.max_date.slice(0, 7));
  }
}

function updatePowerBadge() {
  const amps = Number(els.evAmps.value) || 0;
  const volts = Number(els.evVolts.value) || 230;
  const kw = (amps * volts) / 1000;
  const slotKwh = kw * 0.5;
  els.evPowerBadge.textContent = `${kw.toFixed(2)} kW (${slotKwh.toFixed(3)} kWh/30m)`;
}

function applySettingsToForm(settings) {
  if (!settings) return;
  els.evWindowStart.value = settings.ev_window_start;
  els.evWindowEnd.value = settings.ev_window_end;
  els.evAmps.value = settings.ev_amps;
  els.evVolts.value = settings.ev_volts;
  els.evMethod.value = settings.ev_method;
  updatePowerBadge();
  if (els.calCalcNote) {
    const methodText =
      settings.ev_method === "baseline_capped"
        ? "with non-EV overnight baseline subtracted"
        : "using all window import up to the cap";
    els.calCalcNote.textContent =
      `Note: EV kWh & cost on flagged days are estimated in the ${settings.ev_window_start}–${settings.ev_window_end} window, ` +
      `capped at ${settings.ev_amps}A @ ${settings.ev_volts}V (${settings.ev_kw.toFixed(2)} kW / ${settings.ev_max_slot_kwh.toFixed(3)} kWh per 30-min slot), ` +
      `${methodText}. Calendar cells show total daily electricity import (kWh) once CSVs are loaded.`;
  }
}

async function refreshDashboard() {
  const qs = buildQuery();
  const [summary, series, days, tariffs] = await Promise.all([
    fetchJson(`api/summary?${qs}`),
    fetchJson(`api/timeseries?${qs}&granularity=${encodeURIComponent(state.granularity)}`),
    fetchJson(`api/days?${qs}`),
    fetchJson("api/tariffs"),
  ]);

  applySettingsToForm(summary.ev_settings);
  state.lastData = { summary, series, days, tariffs };
  renderTariffTable(tariffs);
  renderFromState();
  await renderCalendar();
}

const METER_META = {
  electricity_import: { label: "Elec In", color: "var(--brand)" },
  electricity_export: { label: "Export", color: "var(--export)" },
  gas_import: { label: "Gas", color: "var(--gas)" },
};

function renderTariffTable(tariffs) {
  els.tariffTbody.innerHTML = "";
  if (!tariffs.length) {
    els.tariffTbody.innerHTML = '<tr><td colspan="5" class="empty-cell">No tariffs added yet.</td></tr>';
    return;
  }

  for (const tf of tariffs) {
    const tr = document.createElement("tr");
    const meterLabel = METER_META[tf.meter_type]?.label || tf.meter_type;

    const tdMeter = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = "tariff-badge";
    badge.dataset.meter = tf.meter_type;
    badge.textContent = meterLabel;
    tdMeter.appendChild(badge);

    const tdName = document.createElement("td");
    tdName.textContent = tf.name;

    const tdStart = document.createElement("td");
    tdStart.textContent = tf.start_date;

    const tdEnd = document.createElement("td");
    const endInput = document.createElement("input");
    endInput.type = "date";
    endInput.className = "tariff-end-input";
    endInput.value = tf.end_date || "";
    endInput.title = "Leave blank for ongoing/current tariff";
    endInput.setAttribute("aria-label", `End date for ${tf.name}`);
    endInput.addEventListener("change", async () => {
      await fetchJson(`api/tariffs/${tf.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          meter_type: tf.meter_type,
          name: tf.name,
          start_date: tf.start_date,
          end_date: endInput.value || null,
          note: tf.note || "",
        }),
      });
      await refreshDashboard();
    });
    tdEnd.appendChild(endInput);
    if (!tf.end_date) {
      const ongoing = document.createElement("span");
      ongoing.className = "card-hint";
      ongoing.style.marginLeft = "0.4rem";
      ongoing.textContent = "Ongoing";
      tdEnd.appendChild(ongoing);
    }

    const tdActions = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      await fetchJson(`api/tariffs/${tf.id}`, { method: "DELETE" });
      await refreshDashboard();
    });
    tdActions.appendChild(delBtn);

    tr.append(tdMeter, tdName, tdStart, tdEnd, tdActions);
    els.tariffTbody.appendChild(tr);
  }
}

function shiftMonth(yyyyMm, delta) {
  const [y, m] = yyyyMm.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1 + delta, 1));
  return dt.toISOString().slice(0, 7);
}

async function renderCalendar() {
  const data = await fetchJson(`api/calendar?month=${encodeURIComponent(state.calendarMonth)}`);
  const [year, month] = state.calendarMonth.split("-").map(Number);
  const monthDate = new Date(Date.UTC(year, month - 1, 1));
  els.calMonthLabel.textContent = monthDate.toLocaleDateString("en-GB", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });

  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();
  // Monday = 0 .. Sunday = 6
  const firstWeekday = (monthDate.getUTCDay() + 6) % 7;
  const todayIso = new Date().toISOString().slice(0, 10);

  els.calGrid.innerHTML = "";
  const fragment = document.createDocumentFragment();

  for (let i = 0; i < firstWeekday; i++) {
    const empty = document.createElement("div");
    empty.className = "cal-cell-empty";
    fragment.appendChild(empty);
  }

  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${state.calendarMonth}-${String(d).padStart(2, "0")}`;
    const info = data.days[iso] || { ev_charged: false, has_readings: false, electricity_import_kwh: 0 };

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cal-day";
    if (iso === todayIso) btn.classList.add("is-today");
    btn.setAttribute("aria-pressed", String(Boolean(info.ev_charged)));
    btn.setAttribute("aria-label", `${iso}${info.ev_charged ? ", EV charged" : ""}`);

    const top = document.createElement("span");
    top.className = "cal-day-top";
    top.textContent = String(d);
    if (info.ev_charged) {
      const badge = document.createElement("span");
      badge.className = "cal-ev-badge";
      badge.textContent = "⚡ EV";
      top.appendChild(badge);
    }

    const sub = document.createElement("span");
    sub.className = "cal-day-sub";
    if (info.has_readings) {
      sub.textContent = `${info.electricity_import_kwh.toFixed(1)} kWh`;
    } else {
      sub.textContent = info.ev_charged ? "Pre-flagged" : "No CSV yet";
    }

    btn.append(top, sub);
    btn.addEventListener("click", () => toggleEvDay(iso, !info.ev_charged));
    fragment.appendChild(btn);
  }

  els.calGrid.appendChild(fragment);
}

function renderFromState() {
  if (!state.lastData) return;
  const { summary, series, days } = state.lastData;
  renderSummary(summary);
  renderUsageChart(series);
  renderDaysTable(days);
}

function renderSummary(s) {
  const elec = s.house_electricity;
  els.kpiElecIn.textContent = `${elec.kwh.toFixed(1)} kWh`;
  if (state.includeSc) {
    els.kpiElecInCost.textContent = `£${elec.total_cost_gbp.toFixed(2)} (£${elec.cost_gbp.toFixed(2)} energy + £${elec.standing_charge_gbp.toFixed(2)} SC · EV excluded)`;
  } else {
    els.kpiElecInCost.textContent = `£${elec.cost_gbp.toFixed(2)} energy only (£${elec.standing_charge_gbp.toFixed(2)} SC & EV excluded)`;
  }

  els.kpiElecOut.textContent = `${s.electricity_export.kwh.toFixed(1)} kWh`;
  els.kpiElecOutCredit.textContent = `£${s.electricity_export.credit_gbp.toFixed(2)} credit`;

  const netElec = s.net_electricity_kwh;
  const netSign = netElec >= 0 ? "" : "−";
  els.kpiNetGrid.textContent = `${netSign}${Math.abs(netElec).toFixed(1)} kWh`;
  const netCost = (s.electricity_import.total_cost_gbp - s.electricity_export.credit_gbp);
  els.kpiNetGridSub.textContent = `In ${s.electricity_import.kwh.toFixed(1)} − Out ${s.electricity_export.kwh.toFixed(1)} kWh · Net £${netCost.toFixed(2)}`;

  els.kpiGasIn.textContent = `${s.gas_import.kwh.toFixed(1)} kWh`;
  if (state.includeSc) {
    els.kpiGasInCost.textContent = `£${s.gas_import.total_cost_gbp.toFixed(2)} (£${s.gas_import.cost_gbp.toFixed(2)} energy + £${s.gas_import.standing_charge_gbp.toFixed(2)} SC)`;
  } else {
    els.kpiGasInCost.textContent = `£${s.gas_import.cost_gbp.toFixed(2)} energy only (£${s.gas_import.standing_charge_gbp.toFixed(2)} SC excluded)`;
  }

  const ev = s.ev_stats;
  if (ev.ev_days > 0) {
    els.kpiEvDays.textContent = `${ev.ev_kwh.toFixed(1)} kWh · £${ev.ev_cost_gbp.toFixed(2)}`;
    const avgCost = (ev.ev_cost_gbp / ev.ev_days).toFixed(2);
    const avgKwh = (ev.ev_kwh / ev.ev_days).toFixed(1);
    els.kpiEvCompare.textContent = `${ev.ev_days} EV day${ev.ev_days === 1 ? "" : "s"} · Avg ${avgKwh} kWh (£${avgCost})/charge`;
  } else {
    els.kpiEvDays.textContent = "0 EV days";
    els.kpiEvCompare.textContent = "Flag EV days below to isolate charging cost";
  }
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, text = null) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text !== null) el.textContent = text;
  return el;
}

function niceMax(val) {
  if (!val || val <= 0) return 10;
  const exp = Math.pow(10, Math.floor(Math.log10(val)));
  const frac = val / exp;
  if (frac <= 1) return 1 * exp;
  if (frac <= 2) return 2 * exp;
  if (frac <= 5) return 5 * exp;
  return 10 * exp;
}

function positionTooltip(tooltip, box, clientX, clientY) {
  const rect = box.getBoundingClientRect();
  let left = clientX - rect.left + 12;
  let top = clientY - rect.top - 12;
  if (left + tooltip.offsetWidth > rect.width - 8) {
    left = clientX - rect.left - tooltip.offsetWidth - 12;
  }
  if (top < 8) top = 8;
  tooltip.style.left = `${Math.max(8, left)}px`;
  tooltip.style.top = `${top}px`;
}

function renderUsageChart(series) {
  const svg = document.getElementById("usage-chart");
  const box = document.getElementById("usage-chart-box");
  const tooltip = document.getElementById("usage-tooltip");
  svg.innerHTML = "";
  tooltip.hidden = true;

  const W = Math.max(320, Math.round(box.clientWidth || 860));
  const H = Math.max(220, Math.round(box.clientHeight || 320));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);

  if (!series.length) {
    svg.appendChild(
      svgEl("text", { x: W / 2, y: H / 2, "text-anchor": "middle", fill: "var(--muted)", "font-size": 14 }, "No readings in selected range")
    );
    return;
  }

  const pad = { top: 34, right: 16, bottom: 48, left: 52 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const isCost = state.metric === "cost";
  const elecKey = isCost
    ? (state.includeSc ? "house_elec_cost_gbp" : "house_elec_energy_cost_gbp")
    : "house_elec_kwh";
  const evKey = isCost ? "ev_cost_gbp" : "ev_kwh";
  const exportKey = isCost ? "export_credit_gbp" : "electricity_export_kwh";
  const gasKey = isCost ? (state.includeSc ? "gas_cost_gbp" : "gas_energy_cost_gbp") : "gas_import_kwh";
  const unitLabel = isCost ? "£" : "kWh";

  const maxRaw = Math.max(
    ...series.map((d) => Math.max(d[elecKey] ?? 0, d[evKey] ?? 0, d[exportKey] ?? 0, d[gasKey] ?? 0)),
    0.1
  );
  const yMax = niceMax(maxRaw);

  // Legend
  const legendItems = [
    { label: `House Elec (${unitLabel})`, color: "var(--brand)" },
    { label: `EV Charging (${unitLabel})`, color: "var(--ev)" },
    { label: isCost ? "Export Credit (£)" : "Elec Export (kWh)", color: "var(--export)" },
    { label: `Gas Import (${unitLabel})`, color: "var(--gas)" },
  ];
  let lx = pad.left;
  for (const item of legendItems) {
    svg.appendChild(svgEl("rect", { x: lx, y: 8, width: 12, height: 12, rx: 3, fill: item.color }));
    svg.appendChild(svgEl("text", { x: lx + 17, y: 18, fill: "var(--text)", "font-size": 12 }, item.label));
    lx += item.label.length * 6.8 + 30;
  }

  // Horizontal gridlines & Y ticks
  const steps = 4;
  for (let i = 0; i <= steps; i++) {
    const val = (yMax / steps) * i;
    const y = pad.top + plotH - (val / yMax) * plotH;
    svg.appendChild(svgEl("line", { x1: pad.left, y1: y, x2: W - pad.right, y2: y, stroke: "var(--border)", "stroke-width": 1 }));
    const tickText = isCost
      ? `£${val >= 10 ? val.toFixed(0) : val.toFixed(2)}`
      : val >= 10 ? val.toFixed(0) : val.toFixed(1);
    svg.appendChild(
      svgEl(
        "text",
        { x: pad.left - 8, y: y + 4, "text-anchor": "end", fill: "var(--muted)", "font-size": 11 },
        tickText
      )
    );
  }

  const yOf = (v) => pad.top + plotH - (v / yMax) * plotH;

  if (state.granularity === "half_hourly") {
    const drawLine = (key, color) => {
      const pts = series
        .map((d, i) => {
          const x = pad.left + (series.length === 1 ? plotW / 2 : (i / (series.length - 1)) * plotW);
          return `${x.toFixed(1)},${yOf(d[key]).toFixed(1)}`;
        })
        .join(" ");
      svg.appendChild(svgEl("polyline", { points: pts, fill: "none", stroke: color, "stroke-width": 1.8 }));
    };
    drawLine(elecKey, "var(--brand)");
    drawLine(exportKey, "var(--export)");
    drawLine(gasKey, "var(--gas)");

    const labelStep = Math.max(1, Math.floor(series.length / 8));
    series.forEach((d, i) => {
      if (i % labelStep === 0) {
        const x = pad.left + (series.length === 1 ? plotW / 2 : (i / (series.length - 1)) * plotW);
        svg.appendChild(
          svgEl("text", { x, y: H - 14, "text-anchor": "middle", fill: "var(--muted)", "font-size": 10 }, `${d.local_date.slice(5)} ${d.local_time}`)
        );
      }
    });
    return;
  }

  // Grouped bars for daily
  const n = series.length;
  const groupW = plotW / n;
  const barGap = Math.min(2, groupW * 0.06);
  const innerW = Math.max(6, groupW * 0.84);
  const barW = Math.max(2, (innerW - barGap * 3) / 4);
  const labelEvery = Math.max(1, Math.ceil(n / 10));

  series.forEach((d, i) => {
    const gx = pad.left + i * groupW;
    const startX = gx + (groupW - innerW) / 2;
    const g = svgEl("g", { class: "bar-group" });

    g.appendChild(svgEl("rect", { class: "bar-hover-bg", x: gx, y: pad.top, width: groupW, height: plotH, fill: "transparent", rx: 3 }));

    const bars = [
      { val: d[elecKey] ?? 0, color: "var(--brand)" },
      { val: d[evKey] ?? 0, color: "var(--ev)" },
      { val: d[exportKey] ?? 0, color: "var(--export)" },
      { val: d[gasKey] ?? 0, color: "var(--gas)" },
    ];
    bars.forEach((b, bi) => {
      const y = yOf(b.val);
      const h = Math.max(0, pad.top + plotH - y);
      g.appendChild(
        svgEl("rect", {
          x: startX + bi * (barW + barGap),
          y,
          width: barW,
          height: h,
          rx: 2,
          fill: b.color,
        })
      );
    });

    if (i % labelEvery === 0) {
      const label = state.granularity === "daily" ? d.period.slice(5) : d.period;
      g.appendChild(
        svgEl("text", { x: gx + groupW / 2, y: H - 16, "text-anchor": "middle", fill: "var(--muted)", "font-size": 10.5 }, label)
      );
    }

    g.addEventListener("mousemove", (evt) => {
      const fmtVal = (v) => (isCost ? `£${v.toFixed(2)}` : `${v.toFixed(2)} kWh`);
      tooltip.innerHTML = `
        <strong>${d.period}</strong>
        <div>House Elec: <b>${fmtVal(d[elecKey] ?? 0)}</b></div>
        <div style="color:var(--ev)">EV Charging: <b>${fmtVal(d[evKey] ?? 0)}</b></div>
        <div>${isCost ? "Export Credit" : "Elec Export"}: <b>${fmtVal(d[exportKey] ?? 0)}</b></div>
        <div>Gas Import: <b>${fmtVal(d[gasKey] ?? 0)}</b></div>
      `;
      tooltip.hidden = false;
      positionTooltip(tooltip, box, evt.clientX, evt.clientY);
    });

    g.addEventListener("mouseleave", () => {
      tooltip.hidden = true;
    });

    svg.appendChild(g);
  });

  // Draw tariff-switch markers on Daily view
  const tariffs = state.lastData?.tariffs || [];
  if (state.granularity === "daily" && tariffs.length) {
    const indexByDate = new Map(series.map((d, i) => [d.period, i]));
    const slotOffsets = new Map();
    for (const tf of tariffs) {
      const idx = indexByDate.get(tf.start_date);
      if (idx === undefined) continue;
      const offsetCount = slotOffsets.get(tf.start_date) || 0;
      slotOffsets.set(tf.start_date, offsetCount + 1);
      const meta = METER_META[tf.meter_type] || { label: "", color: "var(--brand)" };
      const mx = pad.left + idx * groupW;
      svg.appendChild(
        svgEl("line", {
          x1: mx,
          y1: pad.top,
          x2: mx,
          y2: pad.top + plotH,
          stroke: meta.color,
          "stroke-width": 1.5,
          "stroke-dasharray": "4 3",
        })
      );
      svg.appendChild(
        svgEl(
          "text",
          {
            x: Math.min(W - pad.right - 4, mx + 4),
            y: pad.top + 12 + offsetCount * 13,
            fill: meta.color,
            "font-size": 10.5,
            "font-weight": "700",
          },
          `🏷️ ${meta.label}: ${tf.name}`
        )
      );
    }
  }
}

function renderEvSplitChart(series) {
  const svg = document.getElementById("ev-split-chart");
  const box = document.getElementById("ev-split-chart-box");
  const tooltip = document.getElementById("ev-split-tooltip");
  svg.innerHTML = "";
  tooltip.hidden = true;

  const W = Math.max(300, Math.round(box.clientWidth || 540));
  const H = Math.max(220, Math.round(box.clientHeight || 320));
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);

  if (!series.length || state.granularity === "half_hourly") {
    svg.appendChild(
      svgEl(
        "text",
        { x: W / 2, y: H / 2, "text-anchor": "middle", fill: "var(--muted)", "font-size": 13 },
        state.granularity === "half_hourly"
          ? "Switch granularity to Daily, Weekly, or Monthly for House vs EV split"
          : "No data in selected range"
      )
    );
    return;
  }

  const pad = { top: 34, right: 16, bottom: 48, left: 52 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const isCost = state.metric === "cost";
  const houseKey = isCost
    ? (state.includeSc ? "house_elec_cost_gbp" : "house_elec_energy_cost_gbp")
    : "house_elec_kwh";
  const evKey = isCost ? "ev_cost_gbp" : "ev_kwh";
  const unitLabel = isCost ? "£" : "kWh";

  const maxRaw = Math.max(
    ...series.map((d) => (d[houseKey] ?? 0) + (d[evKey] ?? 0)),
    0.1
  );
  const yMax = niceMax(maxRaw);

  svg.appendChild(svgEl("rect", { x: pad.left, y: 8, width: 12, height: 12, rx: 3, fill: "var(--brand)" }));
  svg.appendChild(svgEl("text", { x: pad.left + 17, y: 18, fill: "var(--text)", "font-size": 12 }, `House Elec (${unitLabel})`));
  svg.appendChild(svgEl("rect", { x: pad.left + 145, y: 8, width: 12, height: 12, rx: 3, fill: "var(--ev)" }));
  svg.appendChild(svgEl("text", { x: pad.left + 162, y: 18, fill: "var(--text)", "font-size": 12 }, `EV Charging (${unitLabel})`));

  const steps = 4;
  for (let i = 0; i <= steps; i++) {
    const val = (yMax / steps) * i;
    const y = pad.top + plotH - (val / yMax) * plotH;
    svg.appendChild(svgEl("line", { x1: pad.left, y1: y, x2: W - pad.right, y2: y, stroke: "var(--border)", "stroke-width": 1 }));
    const tickText = isCost
      ? `£${val >= 10 ? val.toFixed(0) : val.toFixed(2)}`
      : val >= 10 ? val.toFixed(0) : val.toFixed(1);
    svg.appendChild(svgEl("text", { x: pad.left - 8, y: y + 4, "text-anchor": "end", fill: "var(--muted)", "font-size": 11 }, tickText));
  }

  const yOf = (v) => pad.top + plotH - (v / yMax) * plotH;
  const n = series.length;
  const groupW = plotW / n;
  const barW = Math.max(3, groupW * 0.65);
  const labelEvery = Math.max(1, Math.ceil(n / 8));

  series.forEach((d, i) => {
    const gx = pad.left + i * groupW;
    const bx = gx + (groupW - barW) / 2;
    const houseVal = d[houseKey] ?? 0;
    const evVal = d[evKey] ?? 0;

    const g = svgEl("g", { class: "bar-group" });
    g.appendChild(svgEl("rect", { class: "bar-hover-bg", x: gx, y: pad.top, width: groupW, height: plotH, fill: "transparent", rx: 3 }));

    const yHouse = yOf(houseVal);
    const hHouse = Math.max(0, pad.top + plotH - yHouse);
    g.appendChild(svgEl("rect", { x: bx, y: yHouse, width: barW, height: hHouse, rx: 2, fill: "var(--brand)" }));

    if (evVal > 0) {
      const yTop = yOf(houseVal + evVal);
      const hEv = Math.max(0, yHouse - yTop);
      g.appendChild(svgEl("rect", { x: bx, y: yTop, width: barW, height: hEv, rx: 2, fill: "var(--ev)" }));
    }

    if (i % labelEvery === 0) {
      const label = state.granularity === "daily" ? d.period.slice(5) : d.period;
      g.appendChild(svgEl("text", { x: gx + groupW / 2, y: H - 16, "text-anchor": "middle", fill: "var(--muted)", "font-size": 10.5 }, label));
    }

    const fmtVal = (v) => (isCost ? `£${v.toFixed(2)}` : `${v.toFixed(2)} kWh`);
    g.addEventListener("mousemove", (evt) => {
      tooltip.innerHTML = `
        <strong>${d.period}</strong>
        <div>House Elec: <b>${fmtVal(houseVal)}</b></div>
        <div style="color:var(--ev)">EV Charging: <b>${fmtVal(evVal)}</b></div>
      `;
      tooltip.hidden = false;
      positionTooltip(tooltip, box, evt.clientX, evt.clientY);
    });
    g.addEventListener("mouseleave", () => {
      tooltip.hidden = true;
    });
    svg.appendChild(g);
  });

  // Draw tariff-switch markers on Daily view
  const tariffs = state.lastData?.tariffs || [];
  if (state.granularity === "daily" && tariffs.length) {
    const indexByDate = new Map(series.map((d, i) => [d.period, i]));
    const slotOffsets = new Map();
    for (const tf of tariffs) {
      const idx = indexByDate.get(tf.start_date);
      if (idx === undefined) continue;
      const offsetCount = slotOffsets.get(tf.start_date) || 0;
      slotOffsets.set(tf.start_date, offsetCount + 1);
      const meta = METER_META[tf.meter_type] || { label: "", color: "var(--brand)" };
      const mx = pad.left + idx * groupW;
      svg.appendChild(
        svgEl("line", {
          x1: mx,
          y1: pad.top,
          x2: mx,
          y2: pad.top + plotH,
          stroke: meta.color,
          "stroke-width": 1.5,
          "stroke-dasharray": "4 3",
        })
      );
      svg.appendChild(
        svgEl(
          "text",
          {
            x: Math.min(W - pad.right - 4, mx + 4),
            y: pad.top + 12 + offsetCount * 13,
            fill: meta.color,
            "font-size": 10.5,
            "font-weight": "700",
          },
          `🏷️ ${meta.label}: ${tf.name}`
        )
      );
    }
  }
}

function attachTariffTooltip(td, html) {
  if (!html) return;
  td.classList.add("has-tariff");
  td.addEventListener("mousemove", (evt) => {
    els.tableTooltip.innerHTML = html;
    els.tableTooltip.hidden = false;
    positionTooltip(els.tableTooltip, els.tableSection, evt.clientX, evt.clientY);
  });
  td.addEventListener("mouseleave", () => {
    els.tableTooltip.hidden = true;
  });
}

function renderDaysTable(days) {
  if (els.tableTooltip) els.tableTooltip.hidden = true;
  if (!days.length) {
    els.daysTbody.innerHTML = '<tr><td colspan="9" class="empty-cell">No readings in selected date range.</td></tr>';
    return;
  }

  els.daysTbody.innerHTML = "";
  const fragment = document.createDocumentFragment();

  for (const day of days) {
    const tr = document.createElement("tr");
    if (day.ev_charged) tr.classList.add("ev-row");
    const t = day.tariffs || {};

    const thDate = document.createElement("th");
    thDate.scope = "row";
    thDate.textContent = day.date;
    const applied = day.tariffs_applied || {};
    const dotWrap = document.createElement("span");
    dotWrap.className = "tariff-dots";
    for (const [meter, tName] of Object.entries(applied)) {
      if (!tName) continue;
      const dot = document.createElement("span");
      dot.className = "tariff-dot";
      dot.dataset.meter = meter;
      dot.setAttribute("aria-label", `${METER_META[meter]?.label || meter}: ${tName}`);
      attachTariffTooltip(
        dot,
        `<strong>${METER_META[meter]?.label || meter} Tariff</strong><div>${tName}</div>`
      );
      dotWrap.appendChild(dot);
    }
    if (dotWrap.childNodes.length) {
      thDate.appendChild(dotWrap);
    }

    const tdElecIn = document.createElement("td");
    tdElecIn.className = "num";
    const elecVal = day.house_elec_kwh;
    tdElecIn.textContent = elecVal.toFixed(2);
    if (t.elec_in_avg_p !== null && t.elec_in_avg_p !== undefined) {
      const rangeStr =
        t.elec_in_min_p !== null && t.elec_in_max_p !== null && t.elec_in_min_p !== t.elec_in_max_p
          ? `${t.elec_in_min_p.toFixed(2)}p – ${t.elec_in_max_p.toFixed(2)}p/kWh`
          : `${t.elec_in_avg_p.toFixed(2)}p/kWh`;
      attachTariffTooltip(
        tdElecIn,
        `<strong>Elec Import Tariff (${day.date})</strong>
         ${applied.electricity_import ? `<div>Tariff: <b>${applied.electricity_import}</b></div>` : ""}
         <div>Avg rate: <b>${t.elec_in_avg_p.toFixed(2)}p/kWh</b></div>
         <div>Slot range: <b>${rangeStr}</b></div>
         <div>Standing charge: <b>${(t.elec_in_sc_p ?? 0).toFixed(2)}p/day</b></div>
         <div>Energy cost: <b>£${(t.elec_in_cost_gbp ?? 0).toFixed(2)}</b></div>`
      );
    }

    const tdEvEst = document.createElement("td");
    tdEvEst.className = "num";
    tdEvEst.textContent = day.ev_charged ? `${day.ev_kwh.toFixed(2)} / £${day.ev_cost_gbp.toFixed(2)}` : "—";
    if (day.ev_charged && t.ev_avg_p !== null && t.ev_avg_p !== undefined) {
      attachTariffTooltip(
        tdEvEst,
        `<strong>EV Charging Rate (${day.date})</strong>
         <div>Effective rate: <b>${t.ev_avg_p.toFixed(2)}p/kWh</b></div>
         <div>Estimated EV: <b>${day.ev_kwh.toFixed(2)} kWh (£${day.ev_cost_gbp.toFixed(2)})</b></div>`
      );
    }

    const tdElecOut = document.createElement("td");
    tdElecOut.className = "num";
    tdElecOut.textContent = day.electricity_export_kwh.toFixed(2);
    if (t.elec_out_avg_p !== null && t.elec_out_avg_p !== undefined) {
      attachTariffTooltip(
        tdElecOut,
        `<strong>Elec Export Tariff (${day.date})</strong>
         ${applied.electricity_export ? `<div>Tariff: <b>${applied.electricity_export}</b></div>` : ""}
         <div>Export rate: <b>${t.elec_out_avg_p.toFixed(2)}p/kWh</b></div>
         <div>Export credit: <b>£${(t.elec_out_credit_gbp ?? 0).toFixed(2)}</b></div>`
      );
    }

    const tdNet = document.createElement("td");
    tdNet.className = "num";
    tdNet.textContent = (elecVal - day.electricity_export_kwh).toFixed(2);

    const tdGas = document.createElement("td");
    tdGas.className = "num";
    tdGas.textContent = day.gas_import_kwh.toFixed(2);
    if (t.gas_avg_p !== null && t.gas_avg_p !== undefined) {
      attachTariffTooltip(
        tdGas,
        `<strong>Gas Tariff (${day.date})</strong>
         ${applied.gas_import ? `<div>Tariff: <b>${applied.gas_import}</b></div>` : ""}
         <div>Unit rate: <b>${t.gas_avg_p.toFixed(2)}p/kWh</b></div>
         <div>Standing charge: <b>${(t.gas_sc_p ?? 0).toFixed(2)}p/day</b></div>
         <div>Energy cost: <b>£${(t.gas_cost_gbp ?? 0).toFixed(2)}</b></div>`
      );
    }

    const tdCost = document.createElement("td");
    tdCost.className = "num";
    const dayCost = state.includeSc ? day.house_net_cost_gbp : day.house_energy_net_cost_gbp;
    tdCost.textContent = `£${dayCost.toFixed(2)}`;
    const scTotal = ((t.elec_in_sc_p ?? 0) + (t.gas_sc_p ?? 0)) / 100;
    attachTariffTooltip(
      tdCost,
      `<strong>Cost Breakdown (${day.date})</strong>
       <div>Elec energy: <b>£${(t.elec_in_cost_gbp ?? 0).toFixed(2)}</b></div>
       <div>Gas energy: <b>£${(t.gas_cost_gbp ?? 0).toFixed(2)}</b></div>
       <div>Export credit: <b>-£${(t.elec_out_credit_gbp ?? 0).toFixed(2)}</b></div>
       ${state.includeSc ? `<div>Standing charges: <b>£${scTotal.toFixed(2)}</b></div>` : `<div>Standing charges: <b>excluded</b></div>`}
       ${day.ev_charged ? `<div style="color:var(--ev)">EV excluded: <b>-£${day.ev_cost_gbp.toFixed(2)}</b></div>` : ""}`
    );

    const tdEv = document.createElement("td");
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "ev-toggle";
    toggleBtn.setAttribute("aria-pressed", String(day.ev_charged));
    toggleBtn.textContent = day.ev_charged ? "⚡ EV Charged" : "No EV";
    toggleBtn.addEventListener("click", () => toggleEvDay(day.date, !day.ev_charged));
    tdEv.appendChild(toggleBtn);

    const tdNote = document.createElement("td");
    const noteInput = document.createElement("input");
    noteInput.type = "text";
    noteInput.className = "note-input";
    noteInput.value = day.note || "";
    noteInput.placeholder = "Add note…";
    noteInput.setAttribute("aria-label", `Note for ${day.date}`);
    noteInput.addEventListener("change", () => saveDayNote(day.date, day.ev_charged, noteInput.value));
    tdNote.appendChild(noteInput);

    tr.append(thDate, tdElecIn, tdEvEst, tdElecOut, tdNet, tdGas, tdCost, tdEv, tdNote);
    fragment.appendChild(tr);
  }

  els.daysTbody.appendChild(fragment);
}

async function toggleEvDay(date, nextVal) {
  await fetchJson(`api/days/${encodeURIComponent(date)}/flag`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ev_charged: nextVal }),
  });
  await refreshDashboard();
}

async function saveDayNote(date, evCharged, note) {
  await fetchJson(`api/days/${encodeURIComponent(date)}/flag`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ev_charged: evCharged, note }),
  });
}

function wireEvents() {
  els.monthPicker.addEventListener("change", () => {
    if (els.monthPicker.value) {
      selectMonth(els.monthPicker.value);
    }
  });

  els.monthPrevBtn.addEventListener("click", () => {
    selectMonth(shiftMonth(state.calendarMonth, -1));
  });

  els.monthNextBtn.addEventListener("click", () => {
    selectMonth(shiftMonth(state.calendarMonth, 1));
  });

  els.includeScToggle.addEventListener("change", () => {
    state.includeSc = els.includeScToggle.checked;
    renderFromState();
  });

  els.evAmps.addEventListener("input", updatePowerBadge);
  els.evVolts.addEventListener("input", updatePowerBadge);

  els.evSettingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    await fetchJson("api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ev_window_start: els.evWindowStart.value,
        ev_window_end: els.evWindowEnd.value,
        ev_amps: Number(els.evAmps.value),
        ev_volts: Number(els.evVolts.value),
        ev_method: els.evMethod.value,
      }),
    });
    await refreshDashboard();
  });

  els.tariffForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    await fetchJson("api/tariffs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        meter_type: els.tariffMeter.value,
        name: els.tariffName.value,
        start_date: els.tariffStart.value,
        end_date: els.tariffEnd.value || null,
      }),
    });
    els.tariffName.value = "";
    els.tariffStart.value = "";
    els.tariffEnd.value = "";
    await refreshDashboard();
  });

  els.metricButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.metric = btn.dataset.metric;
      els.metricButtons.forEach((b) => b.classList.toggle("active", b === btn));
      renderFromState();
    });
  });

  els.openSettingsBtn.addEventListener("click", () => {
    els.dbRestoreStatus.textContent = "";
    els.uploadStatus.textContent = "";
    els.settingsDialog.showModal();
  });
  const closeSettings = () => els.settingsDialog.close();
  els.closeSettingsBtn.addEventListener("click", closeSettings);
  els.doneSettingsBtn.addEventListener("click", closeSettings);

  els.dbRestoreForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = els.dbRestoreInput.files?.[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    els.dbRestoreStatus.textContent = "Restoring database…";
    try {
      const res = await fetchJson("api/db/restore", { method: "POST", body: formData });
      els.dbRestoreStatus.textContent = `Restored ${res.total_readings.toLocaleString()} intervals.`;
      await loadMeta({ resetRange: true });
      await refreshDashboard();
    } catch (err) {
      els.dbRestoreStatus.textContent = `Error: ${err.message}`;
    }
  });

  els.fileDropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    els.fileDropZone.classList.add("dragover");
  });
  els.fileDropZone.addEventListener("dragleave", () => {
    els.fileDropZone.classList.remove("dragover");
  });
  els.fileDropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    els.fileDropZone.classList.remove("dragover");
    if (e.dataTransfer?.files?.length) {
      els.csvInput.files = e.dataTransfer.files;
      els.uploadStatus.textContent = `${e.dataTransfer.files.length} file(s) selected.`;
    }
  });

  els.csvInput.addEventListener("change", () => {
    if (els.csvInput.files?.length) {
      els.uploadStatus.textContent = `${els.csvInput.files.length} file(s) selected.`;
    }
  });

  els.uploadForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!els.csvInput.files?.length) return;
    const formData = new FormData();
    for (const file of els.csvInput.files) {
      formData.append("files", file);
    }
    formData.append("meter_type", els.uploadMeterType.value);

    els.uploadStatus.textContent = "Importing…";
    try {
      const result = await fetchJson("api/upload", { method: "POST", body: formData });
      const total = result.ingested.reduce((acc, r) => acc + r.rows_processed, 0);
      els.uploadStatus.textContent = `Imported ${result.ingested.length} file(s), ${total} rows.`;
      await loadMeta({ resetRange: true });
      await refreshDashboard();
    } catch (err) {
      els.uploadStatus.textContent = `Error: ${err.message}`;
    }
  });

  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    refreshDashboard();
  });

  if (typeof ResizeObserver !== "undefined") {
    let resizeRaf = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(resizeRaf);
      resizeRaf = requestAnimationFrame(() => renderFromState());
    });
    ro.observe(document.getElementById("usage-chart-box"));
  }
}

function syncHomeAssistantTheme() {
  if (window.self === window.top) return;
  try {
    const parentRoot = window.parent.document.documentElement;
    if (!parentRoot) return;

    const applyParentTheme = () => {
      const cs = window.parent.getComputedStyle(parentRoot);
      const rootStyle = document.documentElement.style;
      const pick = (...vars) => {
        for (const v of vars) {
          const val = cs.getPropertyValue(v).trim();
          if (val) return val;
        }
        return "";
      };

      const mappings = [
        ["--bg", ["--primary-background-color"]],
        ["--surface", ["--ha-card-background", "--card-background-color"]],
        ["--surface-alt", ["--secondary-background-color"]],
        ["--text", ["--primary-text-color"]],
        ["--muted", ["--secondary-text-color"]],
        ["--brand", ["--primary-color"]],
        ["--brand-text", ["--text-primary-color"]],
        ["--border", ["--divider-color"]],
        ["--card-radius", ["--ha-card-border-radius"]],
        ["--card-border-width", ["--ha-card-border-width"]],
        ["--card-border-color", ["--ha-card-border-color", "--divider-color"]],
        ["--card-shadow", ["--ha-card-box-shadow"]],
        ["--app-font-family", ["--ha-font-family-body", "--paper-font-body1_-_font-family", "--paper-font-common-base_-_font-family"]],
        ["--app-font-size", ["--ha-font-size-m"]],
        ["--header-height", ["--header-height"]],
      ];

      let appliedAny = false;
      for (const [targetVar, sourceVars] of mappings) {
        const val = pick(...sourceVars);
        if (val) {
          rootStyle.setProperty(targetVar, val);
          appliedAny = true;
        }
      }

      const parentBody = window.parent.document.body;
      if (parentBody) {
        const bodyCs = window.parent.getComputedStyle(parentBody);
        if (!pick("--ha-font-family-body", "--paper-font-body1_-_font-family", "--paper-font-common-base_-_font-family") && bodyCs.fontFamily) {
          rootStyle.setProperty("--app-font-family", bodyCs.fontFamily);
          appliedAny = true;
        }
        if (!pick("--ha-font-size-m") && bodyCs.fontSize) {
          rootStyle.setProperty("--app-font-size", bodyCs.fontSize);
          appliedAny = true;
        }
      }

      if (appliedAny) {
        const scheme = cs.colorScheme || parentRoot.style.colorScheme;
        if (scheme === "dark" || scheme === "light") {
          rootStyle.colorScheme = scheme;
        }
      }
    };

    applyParentTheme();
    const observer = new MutationObserver(applyParentTheme);
    observer.observe(parentRoot, { attributes: true, attributeFilter: ["style", "class"] });
  } catch {
    // Cross-origin or standalone context; fall back to built-in light-dark() theme.
  }
}

async function init() {
  syncHomeAssistantTheme();
  wireEvents();
  await loadMeta({ resetRange: true });
  await refreshDashboard();
}

init().catch((err) => {
  console.error(err);
  els.dbRangeLabel.textContent = `Error: ${err.message}`;
});
