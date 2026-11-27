import { chartValue, renderAnalyticsChart } from "./analytics-chart.js";

const metrics = { searches: "Запросы", clicks: "Переходы", quote_requests: "Интерес к КП" };
const preferredZones = [
  "UTC", "Europe/Moscow", "Asia/Yekaterinburg", "Asia/Irkutsk", "Europe/Berlin",
  "America/New_York", "Asia/Kolkata",
];

function clockHour(hour) {
  return String(hour).padStart(2, "0") + ":00";
}

function hourLabel(hour) {
  return clockHour(hour) + "–" + clockHour(hour + 1);
}

function header(row, label, scope) {
  const cell = document.createElement("th");
  cell.textContent = label;
  cell.scope = scope;
  row.append(cell);
}

function addCounts(row, counts) {
  for (const key of Object.keys(metrics)) {
    const cell = row.insertCell();
    cell.className = "numeric";
    cell.textContent = chartValue(counts[key], "count");
  }
}

function renderTable(container, report) {
  const table = document.createElement("table");
  table.className = "data-table";
  const caption = table.createCaption();
  caption.id = "hourly-table-caption";
  caption.textContent = "Активность по местному времени";
  const columns = table.createTHead().insertRow();
  for (const label of ["Час", ...Object.values(metrics)]) header(columns, label, "col");
  const body = table.createTBody();
  for (const counts of report.hours) {
    const row = body.insertRow();
    header(row, hourLabel(counts.hour), "row");
    addCounts(row, counts);
  }
  const total = table.createTFoot().insertRow();
  header(total, "За период", "row");
  addCounts(total, report.totals);
  container.replaceChildren(table);
}

function renderPeriod(container, report) {
  const format = new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
    hourCycle: "h23", timeZone: report.timezone, timeZoneName: "shortOffset",
  });
  const start = format.format(new Date(report.period.from));
  const end = format.format(new Date(report.period.to));
  container.textContent = report.timezone + " · " + start + " — " + end;
}

export function createHourlyActivity() {
  const zone = document.getElementById("hourly-timezone");
  const metric = document.getElementById("hourly-metric");
  const chart = document.getElementById("hourly-chart");
  const table = document.getElementById("hourly-table");
  const period = document.getElementById("hourly-period");
  const progress = document.getElementById("hourly-progress");
  const status = document.getElementById("hourly-status");
  const results = document.getElementById("hourly-results");
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const preferred = new Set(preferredZones);
  if (browserZone?.includes("/")) preferred.add(browserZone);
  zone.replaceChildren(...Array.from(preferred, name => new Option(name, name)));
  const additional = (Intl.supportedValuesOf?.("timeZone") ?? [])
    .filter(name => name.includes("/") && !preferred.has(name));
  if (additional.length) {
    const group = document.createElement("optgroup");
    group.label = "Другие часовые пояса";
    group.append(...additional.map(name => new Option(name, name)));
    zone.append(group);
  }
  let source;
  let active;
  let report;

  function renderChart() {
    if (!report) return;
    const key = metric.value;
    const total = report.totals[key];
    const points = report.hours.map(row => ({
      label: hourLabel(row.hour),
      axisLabel: clockHour(row.hour),
      value: row[key],
      detail: total ? chartValue(row[key], "count") + " из " + chartValue(total, "count")
        + " за период (" + chartValue(row[key] / total, "ratio") + ")" : "",
    }));
    const max = Math.max(...points.map(point => point.value));
    const peaks = points.filter(point => point.value === max);
    status.textContent = max ? metrics[key] + " · максимум " + chartValue(max, "count") + " · "
      + (peaks.length === 1 ? peaks[0].label : peaks.length + " ч с таким значением") : metrics[key] + " за период — 0.";
    renderAnalyticsChart(chart, points, {
      metric: metrics[key], unit: "count", compact: true, initialIndex: points.indexOf(peaks[0]),
    });
  }

  function show(data) {
    renderPeriod(period, data);
    renderTable(table, data);
    report = data;
    results.hidden = false;
    renderChart();
  }

  async function refresh() {
    if (!source) return;
    active?.abort();
    const controller = new AbortController();
    active = controller;
    const timeout = setTimeout(() => controller.abort(), 15000);
    const timezone = zone.value;
    progress.hidden = false;
    results.hidden = true;
    status.textContent = "";
    report = undefined;
    try {
      const data = await source(timezone, controller.signal);
      if (active !== controller) return;
      if (data?.timezone !== timezone || data.hours?.length !== 24) throw new Error("Invalid hourly report");
      show(data);
    } catch {
      if (active === controller) {
        status.textContent = "Не удалось загрузить активность по часам. Выберите другой часовой пояс или обновите отчёт.";
      }
    } finally {
      clearTimeout(timeout);
      if (active === controller) {
        active = undefined;
        progress.hidden = true;
      }
    }
  }

  function clear() {
    active?.abort();
    active = source = report = undefined;
    chart.replaceChildren();
    table.replaceChildren();
    period.textContent = status.textContent = "";
    progress.hidden = results.hidden = true;
  }

  zone.addEventListener("change", refresh);
  metric.addEventListener("change", renderChart);
  return {
    get timezone() { return zone.value; },
    clear,
    setSource(load, initial) {
      clear();
      source = load;
      if (initial?.timezone === zone.value && initial.hours?.length === 24) show(initial);
      else void refresh();
    },
  };
}
