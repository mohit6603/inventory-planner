// One chart type does every job here: lines over days, with an optional range, shaded days and marked dates.

import { day, h, s, shortDay } from './dom.js';

const HEIGHT = 196;
const MARGIN = { top: 18, right: 22, bottom: 24 };

/**
 * days:    ISO dates along the bottom
 * series:  [{ name, look: 'main' | 'second' | 'quiet' | 'ink', dashed, stepped, values, legend }], null where there is
 *          nothing. Lines that share a `legend` name get one entry between them.
 * range:   { name, low, high } drawn as a soft band
 * shaded:  { name, days: [true, false, ...] }
 * marks:   [{ index, label }] vertical lines
 */
export function lineChart({ title, note, days, series, range, shaded, marks = [], format, fromZero = true }) {
  const tip = h('div', { class: 'tip', hidden: true });
  const plot = h('div', { class: 'plot' }, tip);
  const hasShade = shaded?.days.some(Boolean);

  const named = new Map(series.map((line) => [line.legend ?? line.name, line]));
  const keys = [
    ...[...named].map(([name, line]) => key(name, `line ${line.look}${line.dashed ? ' dashed' : ''}`)),
    range && key(range.name, 'range'),
    hasShade && key(shaded.name, 'shade'),
  ].filter(Boolean);

  let width = 0;
  new ResizeObserver(([entry]) => {
    const next = Math.round(entry.contentRect.width);
    if (next && next !== width) {
      width = next;
      plot.querySelector('svg')?.remove();
      plot.prepend(draw(width));
    }
  }).observe(plot);

  return h(
    'figure',
    { class: 'chart' },
    h('figcaption', {}, h('strong', {}, title), note && h('span', {}, note)),
    keys.length > 1 && h('ul', { class: 'legend' }, keys),
    plot,
    tableView(),
  );

  function draw(width) {
    const all = [...series.flatMap((line) => line.values), ...(range ? [...range.low, ...range.high] : [])];
    const present = all.filter((value) => value !== null);
    const ticks = niceTicks(fromZero ? 0 : Math.min(...present) * 0.96, Math.max(...present, 1));
    const [bottom, top] = [ticks[0], ticks.at(-1)];
    const left = 14 + 7 * Math.max(...ticks.map((tick) => format(tick).length)); // room for the longest label
    const inner = { width: width - left - MARGIN.right, height: HEIGHT - MARGIN.top - MARGIN.bottom };
    const x = (i) => left + (i / (days.length - 1)) * inner.width;
    const y = (value) => MARGIN.top + inner.height * (1 - (value - bottom) / (top - bottom));
    const half = inner.width / (days.length - 1) / 2;
    const base = MARGIN.top + inner.height;

    const svg = s('svg', {
      width, height: HEIGHT, viewBox: `0 0 ${width} ${HEIGHT}`, role: 'img', tabindex: 0,
      'aria-label': `${title}. ${note ?? ''} Use the arrow keys to read each day, or open the table below.`,
    });

    if (hasShade) {
      shaded.days.forEach((on, i) => {
        if (on) svg.append(s('rect', { class: 'shade', x: x(i) - half, y: MARGIN.top, width: half * 2, height: inner.height }));
      });
    }
    for (const tick of ticks) {
      svg.append(
        s('line', { class: tick === bottom ? 'axis' : 'grid', x1: left, x2: width - MARGIN.right, y1: y(tick), y2: y(tick) }),
        s('text', { class: 'tick', x: left - 8, y: y(tick) + 4, 'text-anchor': 'end' }, format(tick)),
      );
    }
    const every = [7, 14, 28].find((gap) => (days.length / gap) * 58 < inner.width) ?? 28;
    for (let i = (days.length - 1) % every; i < days.length; i += every) {
      svg.append(s('text', { class: 'tick', x: x(i), y: HEIGHT - 6, 'text-anchor': 'middle' }, shortDay(days[i])));
    }

    if (range) {
      const points = range.low.map((low, i) => [i, low, range.high[i]]).filter(([, low]) => low !== null);
      const path = [...points.map(([i, , high]) => [i, high]), ...points.reverse().map(([i, low]) => [i, low])];
      svg.append(s('path', { class: 'range', d: `M${path.map(([i, value]) => `${x(i)},${y(value)}`).join('L')}Z` }));
    }
    marks.forEach(({ index, label }) => {
      const flip = x(index) > width - 90;
      svg.append(
        s('line', { class: 'mark', x1: x(index), x2: x(index), y1: MARGIN.top - 4, y2: base }),
        s('text', { class: 'mark-label', x: x(index) + (flip ? -5 : 5), y: 10, 'text-anchor': flip ? 'end' : 'start' }, label),
      );
    });
    for (const line of [...series].reverse()) {
      svg.append(s('path', { class: `line ${line.look}${line.dashed ? ' dashed' : ''}`, d: linePath(line, x, y) }));
    }

    // Reading values: the cursor snaps to the nearest day and lists every line there.
    const cursor = s('line', { class: 'cursor', y1: MARGIN.top, y2: base, visibility: 'hidden' });
    const dots = series.map((line) => s('circle', { class: `dot ${line.look}`, r: 4, visibility: 'hidden' }));
    svg.append(cursor, ...dots);
    let at = null;
    const show = (index) => {
      at = Math.min(Math.max(index, 0), days.length - 1);
      cursor.setAttribute('x1', x(at));
      cursor.setAttribute('x2', x(at));
      cursor.setAttribute('visibility', 'visible');
      series.forEach((line, n) => {
        const value = line.values[at];
        dots[n].setAttribute('visibility', value === null ? 'hidden' : 'visible');
        if (value !== null) {
          dots[n].setAttribute('cx', x(at));
          dots[n].setAttribute('cy', y(value));
        }
      });
      tip.replaceChildren(h('div', { class: 'tip-day' }, day(days[at])), ...readout(at));
      tip.hidden = false;
      const flip = x(at) > width / 2;
      tip.style.left = flip ? 'auto' : `${x(at) + 12}px`;
      tip.style.right = flip ? `${width - x(at) + 12}px` : 'auto';
    };
    const hide = () => {
      at = null;
      tip.hidden = true;
      [cursor, ...dots].forEach((mark) => mark.setAttribute('visibility', 'hidden'));
    };
    svg.addEventListener('pointermove', (event) => {
      const pointer = event.clientX - svg.getBoundingClientRect().left;
      show(Math.round(((pointer - left) / inner.width) * (days.length - 1)));
    });
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('blur', hide);
    svg.addEventListener('keydown', (event) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!step) return;
      event.preventDefault();
      show((at ?? days.length - 1 - Math.max(step, 0)) + step);
    });
    return svg;
  }

  function readout(at) {
    const rows = series
      .filter((line) => line.values[at] !== null)
      .map((line) => tipRow(`line ${line.look}${line.dashed ? ' dashed' : ''}`, format(line.values[at]), line.name));
    if (range && range.low[at] !== null) {
      rows.push(tipRow('range', `${format(range.low[at])} to ${format(range.high[at])}`, range.name));
    }
    if (shaded?.days[at]) rows.push(h('div', { class: 'tip-note' }, shaded.name));
    return rows;
  }

  function tableView() {
    const details = h('details', { class: 'table-view' }, h('summary', {}, 'Show as a table'));
    details.addEventListener('toggle', () => {
      if (details.querySelector('table')) return;
      const names = [...series.map((line) => line.name), ...(range ? [range.name] : [])];
      const rows = days.map((iso, i) =>
        h(
          'tr',
          {},
          h('th', { scope: 'row' }, day(iso)),
          series.map((line) => h('td', {}, line.values[i] === null ? '' : format(line.values[i]))),
          range && h('td', {}, range.low[i] === null ? '' : `${format(range.low[i])} to ${format(range.high[i])}`),
        ),
      );
      details.append(
        h(
          'div',
          { class: 'table-scroll', tabindex: 0 },
          h(
            'table',
            {},
            h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Day'), names.map((name) => h('th', { scope: 'col' }, name)))),
            h('tbody', {}, rows),
          ),
        ),
      );
    });
    return details;
  }
}

function linePath(line, x, y) {
  let path = '';
  let previous = null;
  line.values.forEach((value, i) => {
    if (value === null) {
      previous = null;
      return;
    }
    if (previous === null) path += `M${x(i)},${y(value)}`;
    else if (line.stepped) path += `H${x(i)}V${y(value)}`;
    else path += `L${x(i)},${y(value)}`;
    previous = value;
  });
  return path;
}

function niceTicks(low, high) {
  const rough = (high - low) / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((size) => size >= rough);
  const ticks = [];
  for (let n = Math.floor(low / step); ; n += 1) {
    ticks.push(n * step);
    if (n * step >= high) return ticks;
  }
}

const swatch = (look) =>
  s(
    'svg',
    { class: 'swatch', width: 18, height: 10, 'aria-hidden': 'true' },
    look.startsWith('line')
      ? s('line', { class: look, x1: 1, x2: 17, y1: 5, y2: 5 })
      : s('rect', { class: look, width: 18, height: 10, rx: 2 }),
  );
const key = (name, look) => h('li', {}, swatch(look), name);
const tipRow = (look, value, name) => h('div', { class: 'tip-row' }, swatch(look), h('strong', {}, value), h('span', {}, name));
