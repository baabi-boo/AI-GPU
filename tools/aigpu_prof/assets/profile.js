"use strict";
(() => {
  const get = id => document.getElementById(id);
  const format = n => n.toLocaleString("en-US", { maximumFractionDigits: 3 });
  const searchable = [...document.querySelectorAll(".counter")].map(block => ({
    block,
    names: block.querySelector("h3").textContent.toLowerCase(),
    rows: [...block.querySelectorAll("tbody tr")].map(row => ({
      row,
      value: [...row.cells].map(cell => cell.textContent.toLowerCase()).join(" ")
    }))
  }));
  function filter() {
    const terms = get("filter").value.toLowerCase().trim().split(/\s+/);
    let matches = 0;
    for (const {block, names, rows} of searchable) {
      let found = 0;
      for (const {row, value} of rows) {
        row.hidden = !terms.every(term => value.includes(term) || names.includes(term));
        if (!row.hidden) found++;
      }
      block.hidden = !found;
      matches += found;
    }
    get("count").textContent = format(matches) + " shown";
  }
  get("filter").addEventListener("input", filter);
  filter();
  const tracks = JSON.parse(get("timelines").textContent);
  if (!tracks.length) return;
  const chart = get("chart");
  const ctx = chart.getContext("2d");
  const palette = new Map(Object.entries({
    first: "#274463", result: "#036b6a", setup: "#586181", source: "#1a6389",
    permission: "#80502f", guard: "#10756e", serializer: "#5a639e", bound: "#55328b",
    failure: "#bd402c", quiet: "#626f7d", retire: "#575098", allocator: "#744483"
  }));
  const styles = ["#016562", "#335983", "#8b4d3e", "#704f8e", "#007080", "#5c6725"];
  const LEFT = 174;
  const RIGHT = 12;
  const TOP = 36;
  const STEP = 34;
  const PAGE_SIZE = 30;
  let track, lanes, spans, width, height, lo, hi, chosen, page, drag;
  let active = [];
  const clip = (v, a, b) => Math.max(a, Math.min(b, v));
  const pixel = time => LEFT + (width - LEFT - RIGHT) * (time - lo) / (hi - lo);
  const tick = x => lo + (hi - lo) * clip((x - LEFT) / (width - LEFT - RIGHT), 0, 1);
  const label = obj => Object.entries(obj).map(([k, v]) => k + " " + v).join(" · ");
  function choose(item) {
    chosen = item;
    const details = get("inspect");
    if (item) {
      const extent = item.start === item.end ? format(item.start) :
        format(item.start) + " → " + format(item.end) + " (" + format(item.end - item.start) + ")";
      details.textContent = [item.name, item.lane, extent + " " + track.unit, label(item.attributes)]
        .filter(Boolean).join(" · ");
      details.style.borderColor = palette.get(item.category) || "#00645e";
    } else {
      details.textContent = "Select an event to inspect its timing and fields.";
    }
    draw();
  }
  function draw() {
    if (!track) return;
    width = chart.clientWidth;
    if (!width) return;
    height = TOP + lanes.length * STEP + 10;
    const ratio = Math.min(2, window.devicePixelRatio || 1, 15000 / height, 12000 / width);
    chart.width = Math.ceil(width * ratio);
    chart.height = Math.ceil(height * ratio);
    chart.style.height = height + "px";
    ctx.scale(ratio, ratio);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, width, height);
    ctx.font = "12px monospace";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#526675";
    ctx.fillText(track.unit.toUpperCase(), 12, TOP / 2);
    const divisions = Math.max(2, Math.floor((width - LEFT - RIGHT) / 104));
    const step = Math.max(1, Math.ceil((hi - lo) / divisions));
    for (let i = 0; i <= divisions; i++) {
      const t = lo + step * i;
      if (t > hi) break;
      const x = Math.round(pixel(t)) + .5;
      ctx.fillStyle = "#e2e8ed";
      ctx.fillRect(x, TOP, 1, height - TOP - 8);
      ctx.fillStyle = "#4b6170";
      ctx.fillText(format(t), Math.min(x, width - ctx.measureText(format(t)).width - 5), TOP / 2);
    }
    active = [];
    for (const [index, [name, entries]] of lanes.entries()) {
      const y = TOP + index * STEP;
      ctx.fillStyle = index % 2 ? "rgba(30,74,79,.03)" : "rgba(30,74,79,.01)";
      ctx.fillRect(0, y, width, STEP);
      ctx.fillStyle = "#203c4b";
      ctx.fillText(name, 12, y + STEP / 2, LEFT - 22);
      ctx.save();
      ctx.beginPath();
      ctx.rect(LEFT - 3, y, width - LEFT - RIGHT + 6, STEP);
      ctx.clip();
      for (const entry of entries) {
        if (entry.start > hi) break;
        if (entry.end < lo || (entry.end === lo && entry.start < lo)) continue;
        if (!palette.has(entry.category)) {
          palette.set(entry.category, styles[palette.size % styles.length]);
        }
        const point = entry.start === entry.end;
        const x = Math.max(LEFT, pixel(entry.start)) - (point ? 2 : 0);
        const x2 = Math.min(width - RIGHT, pixel(entry.end));
        const w = point ? 4 : Math.max(1, x2 - x - 1);
        ctx.fillStyle = palette.get(entry.category);
        ctx.fillRect(x, y + 5, w, STEP - 10);
        if (w >= 40) {
          ctx.fillStyle = "#fff";
          ctx.save();
          ctx.beginPath();
          ctx.rect(x + 5, y + 5, w - 10, STEP - 10);
          ctx.clip();
          ctx.fillText(entry.name, x + 7, y + STEP / 2);
          ctx.restore();
        }
        if (entry === chosen) {
          ctx.strokeStyle = "#0f222f";
          ctx.lineWidth = 2;
          ctx.strokeRect(x - 1, y + 3, w + 2, STEP - 6);
        }
        active.push({entry, x, y, w});
      }
      ctx.restore();
    }
    if (drag) {
      ctx.fillStyle = "rgba(0,97,100,.14)";
      ctx.fillRect(Math.min(drag.origin, drag.current), TOP, Math.abs(drag.current - drag.origin), height - TOP);
    }
    get("pan").disabled = hi - lo >= track.duration;
    get("pan").value = Math.round(10000 * lo / Math.max(1, track.duration - (hi - lo)));
    get("extent").textContent = format(lo) + " – " + format(hi) + " " + track.unit;
    get("zoom-in").disabled = hi - lo <= 1;
    get("zoom-out").disabled = hi - lo >= track.duration;
  }
  function showWindow(begin, length) {
    const size = clip(Math.round(length), 1, track.duration);
    lo = clip(Math.round(begin), 0, track.duration - size);
    hi = lo + size;
    draw();
  }
  function zoom(factor) {
    const size = hi - lo;
    showWindow(lo + size * (1 - factor) / 2, size * factor);
  }
  function showRows() {
    const body = get("interval-list").tBodies[0];
    body.replaceChildren();
    const begin = page * PAGE_SIZE;
    for (const item of spans.slice(begin, begin + PAGE_SIZE)) {
      const row = body.insertRow();
      row.insertCell().textContent = item.lane;
      row.insertCell().textContent = format(item.start);
      row.insertCell().textContent = format(item.end);
      const button = document.createElement("button");
      button.textContent = item.name;
      button.addEventListener("click", () => {
        const margin = Math.max(3, (item.end - item.start) / 4);
        showWindow(item.start - margin, item.end - item.start + margin * 2);
        choose(item);
      });
      row.insertCell().appendChild(button);
    }
    const total = Math.ceil(spans.length / PAGE_SIZE);
    get("page").textContent = (page + 1) + " / " + total;
    get("back").disabled = page === 0;
    get("next").disabled = page + 1 >= total;
  }
  function load() {
    track = tracks[Number(get("track").value)];
    spans = [...track.intervals].sort((a, b) => a.start - b.start || b.end - a.end);
    const groups = new Map();
    for (const item of track.intervals) {
      if (!groups.has(item.lane)) groups.set(item.lane, []);
      groups.get(item.lane).push(item);
    }
    lanes = [...groups].map(([name, list]) => [name, list.sort((a, b) => a.start - b.start)]);
    page = 0;
    lo = 0;
    hi = track.duration;
    get("track-info").textContent = label(track.attributes);
    showRows();
    choose(null);
  }
  get("track").addEventListener("change", load);
  get("back").addEventListener("click", () => { page--; showRows(); });
  get("next").addEventListener("click", () => { page++; showRows(); });
  get("pan").addEventListener("input", event => {
    const size = hi - lo;
    showWindow((track.duration - size) * Number(event.target.value) / 10000, size);
  });
  get("reset").addEventListener("click", () => showWindow(0, track.duration));
  get("zoom-in").addEventListener("click", () => zoom(.5));
  get("zoom-out").addEventListener("click", () => zoom(2));
  chart.addEventListener("pointerdown", event => {
    if (event.button !== 0 || event.offsetX < LEFT || drag) return;
    chart.setPointerCapture(event.pointerId);
    drag = {origin: event.offsetX, current: event.offsetX, id: event.pointerId};
  });
  chart.addEventListener("pointermove", event => {
    if (!drag || drag.id !== event.pointerId) return;
    drag.current = clip(event.offsetX, LEFT, width - RIGHT);
    draw();
  });
  chart.addEventListener("pointerup", event => {
    if (!drag || drag.id !== event.pointerId) return;
    const start = drag.origin;
    const end = event.offsetX;
    drag = null;
    if (Math.abs(end - start) > 5) {
      const a = Math.floor(tick(Math.min(start, end)));
      const b = Math.ceil(tick(Math.max(start, end)));
      showWindow(a, b - a);
    } else {
      const hit = active.findLast(({x, y, w}) => end >= x && end <= x + w &&
        event.offsetY >= y && event.offsetY < y + STEP);
      choose(hit && hit.entry);
    }
  });
  chart.addEventListener("lostpointercapture", () => { drag = null; draw(); });
  chart.addEventListener("keydown", event => {
    const shift = Math.max(1, Math.round((hi - lo) / 4));
    if (event.key === "ArrowLeft") showWindow(lo - shift, hi - lo);
    else if (event.key === "ArrowRight") showWindow(lo + shift, hi - lo);
    else if (event.key === "+") zoom(.5);
    else if (event.key === "-") zoom(2);
    else if (event.key === "Home") showWindow(0, track.duration);
    else return;
    event.preventDefault();
  });
  window.addEventListener("resize", draw);
  load();
})();
