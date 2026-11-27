const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
const fullDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "long", timeZone: "UTC" });
const clock = new Intl.DateTimeFormat("ru-RU", { timeStyle: "short", timeZone: "UTC", hourCycle: "h23" });
const missing = "Нет данных";
const dayMs = 86400000;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function dayPoint(date, period) {
  const day = Date.parse(date + "T00:00:00Z");
  if (!Number.isFinite(day)) return { label: date, axisLabel: date };
  const start = Math.max(day, Date.parse(period?.from));
  const end = Math.min(day + dayMs, Date.parse(period?.to));
  let context;
  if (end <= start) {
    context = "Срез заканчивается в начале этих суток.";
  } else if (start > day || end < day + dayMs) {
    const until = end === day + dayMs ? "24:00" : clock.format(end);
    context = "Неполные сутки, " + clock.format(start) + "–" + until + " UTC";
  }
  return {
    label: fullDate.format(day),
    axisLabel: date.slice(8, 10) + "." + date.slice(5, 7),
    context,
  };
}

export function chartValue(value, unit) {
  if (!Number.isFinite(value)) return missing;
  if (unit === "ratio") return value > 0 && value < 0.001 ? "<" + percent.format(0.001) : percent.format(value);
  if (unit === "ms") return (value > 0 && value < 0.1 ? "<" + number.format(0.1) : number.format(value)) + " мс";
  return number.format(value);
}

function ticksFor(points, unit) {
  if (unit === "ratio") return [0, 0.25, 0.5, 0.75, 1];
  const maximum = Math.max(0, ...points.map(({ value }) => value ?? 0));
  if (maximum === 0) return [0, 1];
  const roughStep = maximum / 4;
  const magnitude = 10 ** Math.floor(Math.log10(roughStep));
  const factor = [1, 2, 2.5, 5, 10].find((candidate) => candidate >= roughStep / magnitude) ?? 10;
  const step = unit === "count" ? Math.ceil(factor * magnitude) : Math.max(0.1, factor * magnitude);
  return Array.from({ length: Math.ceil(maximum / step) + 1 }, (_, index) => index * step);
}

function arrow(text, title) {
  const button = element("button", "analytics-chart-step", text);
  button.type = "button";
  button.setAttribute("aria-label", title);
  return button;
}

export function renderAnalyticsChart(container, points, {
  metric, unit, daily = false, compact = daily, initialIndex = daily ? points.length - 1 : 0,
}) {
  if (!points.some(({ value }) => Number.isFinite(value))) {
    container.replaceChildren(element("p", "empty-data", "За выбранный период по этому показателю нет данных."));
    return;
  }

  const chart = element("figure", "analytics-chart");
  const caption = element("figcaption", "analytics-chart-sr", metric);
  const fields = element("fieldset", "analytics-chart-fieldset");
  fields.append(element("legend", "analytics-chart-sr", "Значения показателя «" + metric + "»"));
  const plot = element("div", "analytics-chart-plot");
  const scale = element("div", "analytics-chart-scale");
  const scroll = element("div", "analytics-chart-scroll");
  const columns = element("div", "analytics-chart-columns");
  const grid = element("div", "analytics-chart-grid");
  const ticks = ticksFor(points, unit);
  const upper = ticks.at(-1);
  columns.toggleAttribute("data-categories", !compact);
  grid.setAttribute("aria-hidden", "true");
  for (const tick of ticks) {
    const position = (100 * (1 - tick / upper)) + "%";
    const label = element("span", undefined, chartValue(tick, unit));
    const line = element("span");
    label.style.setProperty("--y", position);
    line.style.setProperty("--y", position);
    scale.append(label);
    grid.append(line);
  }
  scale.setAttribute("aria-hidden", "true");
  columns.append(grid);

  const radios = [];
  const marks = [];
  const step = points.length > 12 ? 3 : points.length > 7 ? 2 : 1;
  const last = points.length - 1;
  for (const [index, point] of points.entries()) {
    const slot = element("div", "analytics-chart-slot");
    const radio = element("input", "analytics-chart-radio");
    radio.type = "radio";
    radio.name = container.id + "-point";
    radio.id = radio.name + "-" + index;
    const mark = element("label", "analytics-chart-mark");
    mark.htmlFor = radio.id;
    const description = [point.label, chartValue(point.value, unit), point.detail, point.context].filter(Boolean);
    mark.append(element("span", "analytics-chart-sr", description.join(" · ")));
    mark.dataset.measure = !Number.isFinite(point.value) ? "missing" : point.value === 0 ? "zero" : "positive";
    mark.style.setProperty("--height", Math.min(100, Math.max(0, (point.value ?? 0) / upper * 100)) + "%");
    if (!compact || index === last || (index % step === 0 && last - index >= step)) {
      const axis = element("span", "analytics-chart-date", point.axisLabel);
      axis.setAttribute("aria-hidden", "true");
      mark.append(axis);
    }
    slot.append(radio, mark);
    columns.append(slot);
    radios.push(radio);
    marks.push(mark);
  }
  scroll.append(columns);
  plot.append(scale, scroll);
  fields.append(plot);

  const readout = element("div", "analytics-chart-readout");
  const selection = element("div");
  const label = element("strong", "analytics-chart-selection");
  const value = element("div", "analytics-chart-value");
  const valueText = element("strong");
  value.append(valueText, element("span", undefined, metric));
  const extra = element("div", "analytics-chart-context");
  selection.append(label, value, extra);
  const controls = element("div", "analytics-chart-controls");
  const previous = arrow("‹", "Предыдущая точка");
  const next = arrow("›", "Следующая точка");
  controls.append(previous, next);
  controls.hidden = points.length < 2;
  const announcement = element("div", "analytics-chart-sr");
  announcement.setAttribute("role", "status");
  const hint = element("p", "section-note analytics-chart-hint",
    "Выберите столбец или используйте стрелки ← → при фокусе на графике.");
  hint.id = container.id + "-hint";
  hint.hidden = points.length < 2;
  if (points.length > 1) fields.setAttribute("aria-describedby", hint.id);
  readout.append(selection, controls);
  chart.append(caption, fields, readout, announcement, hint);
  container.replaceChildren(chart);

  let selected = initialIndex;
  let preview;
  radios[selected].checked = true;

  function show(index) {
    if (preview !== undefined) marks[preview].classList.remove("is-preview");
    preview = index === selected ? undefined : index;
    if (preview !== undefined) marks[preview].classList.add("is-preview");
    const point = points[index];
    label.textContent = point.label;
    valueText.textContent = chartValue(point.value, unit);
    extra.textContent = [point.detail, point.context].filter(Boolean).join(" · ");
    extra.hidden = !extra.textContent;
  }

  function reveal(index) {
    const slot = marks[index].getBoundingClientRect();
    const viewport = scroll.getBoundingClientRect();
    if (slot.left < viewport.left) scroll.scrollLeft += slot.left - viewport.left;
    if (slot.right > viewport.right) scroll.scrollLeft += slot.right - viewport.right;
  }

  function select(index) {
    selected = index;
    radios[index].checked = true;
    previous.setAttribute("aria-disabled", String(index === 0));
    next.setAttribute("aria-disabled", String(index === last));
    show(index);
    reveal(index);
  }

  for (const [index, radio] of radios.entries()) {
    const mark = marks[index];
    radio.addEventListener("change", () => select(index));
    mark.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse") show(index);
    });
  }
  scroll.addEventListener("pointerleave", () => show(selected));
  // A keyboard user can focus the selected bar while the pointer stays over another bar.
  fields.addEventListener("focusin", () => show(selected));
  for (const [button, offset] of [[previous, -1], [next, 1]]) {
    button.addEventListener("click", () => {
      const index = selected + offset;
      if (index < 0 || index > last) return;
      select(index);
      announcement.textContent = [label.textContent, valueText.textContent, extra.textContent].filter(Boolean).join(". ");
    });
  }
  select(selected);
  // The surrounding report is still hidden when its first chart is assembled.
  requestAnimationFrame(() => { if (chart.isConnected) reveal(selected); });
}
