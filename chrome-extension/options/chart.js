/**
 * "Blocked over time": a small stacked bar chart drawn as inline SVG. All
 * colours and fonts come from options.css (tokens), so it follows light/dark.
 */
import { axisTicks, dayToDate, formatCount, formatTick, groupHistory, summarize } from '../lib/stats.js';

const $ = (id) => document.getElementById(id);
const SVG = 'http://www.w3.org/2000/svg';
const PERIOD_NAMES = { 7: 'the last 7 days', 30: 'the last 30 days', 12: 'the last 12 months' };
const MARGIN = { top: 8, right: 4, bottom: 24, left: 40 };
const GAP = 2; // between the two parts of a bar

let data = { history: {}, today: null };
let period = 7;
let focused = 0; // the bar the Tab key goes to; arrow keys move it
let drawn = ''; // what is on screen, to skip needless redraws
let grown = false; // the bars grow in once

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

const locale = (date, options) => date.toLocaleDateString('en-GB', options);
const barDate = (bar) => dayToDate(period === 12 ? `${bar.key}-01` : bar.key);

/** Full name for the tooltip and the table: "Wed, 9 Dec 2026" / "December 2026". */
function barName(bar) {
  return locale(barDate(bar), period === 12
    ? { month: 'long', year: 'numeric' }
    : { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
}

/** Text under the axis, or "" for bars without one. */
function barLabel(bar, i, count) {
  if (period === 7) return locale(barDate(bar), { weekday: 'narrow' });
  if (period === 12) return locale(barDate(bar), { month: 'narrow' });
  return (count - 1 - i) % 5 === 0 ? locale(barDate(bar), { day: 'numeric', month: 'short' }) : '';
}

/** A rectangle from `top` to `bottom`, with round top corners if r > 0. */
function barPath(x, top, w, bottom, r) {
  const c = Math.min(r, bottom - top, w / 2);
  return `M${x} ${bottom}V${top + c}Q${x} ${top} ${x + c} ${top}H${x + w - c}Q${x + w} ${top} ${x + w} ${top + c}V${bottom}Z`;
}

function showTip(bar, x, top) {
  const tip = $('chartTip');
  $('tipDate').textContent = barName(bar);
  $('tipTotal').textContent = formatCount(bar.total);
  $('tipYouTube').textContent = formatCount(bar.youtube);
  tip.hidden = false;
  const box = $('chart').clientWidth;
  const half = tip.offsetWidth / 2;
  tip.style.left = `${Math.max(half, Math.min(box - half, x))}px`;
  tip.style.top = `${Math.max(0, top - tip.offsetHeight - 8)}px`;
}
const hideTip = () => { $('chartTip').hidden = true; };

function draw() {
  const { history, today } = data;
  const empty = !Object.keys(history).length;
  $('chartEmpty').hidden = !empty;
  $('chartBody').hidden = empty;
  const width = $('chart').clientWidth;
  if (empty) drawn = '';
  if (empty || !width) return; // no width: the tab is hidden, drawn when it's shown

  const state = JSON.stringify([history, today, period, width]);
  if (state === drawn) return;
  drawn = state;
  hideTip();

  const bars = groupHistory(history, period, today);
  const sum = summarize(history, period, today);
  $('periodTotal').textContent = formatCount(sum.total);
  $('periodAverage').textContent = formatCount(sum.average);

  const height = $('chart').clientHeight;
  const bottom = height - MARGIN.bottom;
  const plotH = bottom - MARGIN.top;
  const ticks = axisTicks(Math.max(...bars.map((b) => b.total)));
  const y = (v) => bottom - (v / ticks.at(-1)) * plotH;
  const slot = (width - MARGIN.left - MARGIN.right) / bars.length;
  const maxBar = parseFloat(getComputedStyle($('chart')).getPropertyValue('--x-chart-bar')) || 28;
  const barW = Math.min(maxBar, slot * 0.64);

  const root = svg('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'group', 'aria-labelledby': 'chartTitle', 'aria-describedby': 'chartDesc' });
  root.append(
    svg('title', { id: 'chartTitle' }, `Ads and trackers blocked in ${PERIOD_NAMES[period]}`),
    svg('desc', { id: 'chartDesc' }, `Bar chart. ${formatCount(sum.total)} blocked in total, ${formatCount(sum.average)} a day on average. `
      + 'Use the arrow keys to move between bars.')
  );
  for (const t of ticks) {
    const line = Math.round(y(t)) + 0.5;
    root.append(
      svg('line', { class: 'grid', x1: MARGIN.left, x2: width, y1: line, y2: line }),
      svg('text', { class: 'axis', x: MARGIN.left - 10, y: line, dy: '0.35em', 'text-anchor': 'end', 'aria-hidden': 'true' }, formatTick(t))
    );
  }

  const hadFocus = $('chart').contains(document.activeElement);
  focused = hadFocus ? Math.min(focused, bars.length - 1) : bars.length - 1;
  const hits = bars.map((bar, i) => {
    const mid = MARGIN.left + slot * (i + 0.5);
    const x = mid - barW / 2;
    const g = svg('g', { class: `bar${bar.current ? ' current' : ''}` });
    const marks = svg('g', { class: 'marks' });
    marks.style.transformOrigin = `0 ${bottom}px`;
    if (bar.total) {
      // At least 2px, so a quiet day next to a busy one is still visible.
      const top = Math.min(y(bar.total), bottom - 2);
      const radius = Math.min(6, barW / 3);
      const other = bar.total - bar.youtube;
      const split = bar.youtube ? Math.min(y(bar.youtube), bottom - 2) : bottom;
      // The gap is taken from the upper part, and left out when there's no room.
      const upper = split - (bar.youtube && split - top > 2 * GAP ? GAP : 0);
      if (other && upper > top) marks.append(svg('path', { class: 'all', d: barPath(x, top, barW, upper, radius) }));
      if (bar.youtube) {
        const alone = !other || upper <= top;
        marks.append(svg('path', { class: 'youtube', d: barPath(x, alone ? top : split, barW, bottom, alone ? radius : 0) }));
      }
    }
    const hit = svg('rect', {
      class: 'hit', x: MARGIN.left + slot * i, y: 0, width: slot, height: bottom, rx: 6, role: 'img', tabindex: i === focused ? 0 : -1,
      'aria-label': `${barName(bar)}: ${formatCount(bar.total)} blocked, ${formatCount(bar.youtube)} YouTube ads`
    });
    const tip = () => showTip(bar, mid, y(bar.total));
    hit.addEventListener('pointerenter', tip);
    hit.addEventListener('pointerleave', hideTip);
    hit.addEventListener('focus', tip);
    hit.addEventListener('blur', hideTip);
    g.append(hit, marks);
    root.append(g);
    const label = barLabel(bar, i, bars.length);
    if (label) {
      // The last date would stick out on the right: end it at the edge instead.
      const last = period === 30 && i === bars.length - 1;
      root.append(svg('text', { class: 'axis', x: last ? width : mid, y: height - 6, 'text-anchor': last ? 'end' : 'middle', 'aria-hidden': 'true' }, label));
    }
    return hit;
  });
  root.addEventListener('keydown', (e) => {
    const next = { ArrowLeft: focused - 1, ArrowRight: focused + 1, Home: 0, End: hits.length - 1 }[e.key];
    if (e.key === 'Escape') hideTip();
    if (next === undefined) return;
    e.preventDefault();
    if (!hits[next]) return;
    hits[focused].setAttribute('tabindex', -1);
    focused = next;
    hits[focused].setAttribute('tabindex', 0);
    hits[focused].focus();
  });

  if (!grown) {
    grown = true;
    root.classList.add('grow');
    // Without the class, so it doesn't play again when the tab is reopened.
    setTimeout(() => root.classList.remove('grow'), 1200);
  }
  $('chartSvg').replaceChildren(root);
  if (hadFocus) hits[focused].focus();

  // The same numbers for screen readers.
  $('chartTableCaption').textContent = root.querySelector('title').textContent;
  $('chartRows').replaceChildren(...bars.map((bar) => {
    const tr = document.createElement('tr');
    const th = document.createElement('th');
    th.scope = 'row';
    th.textContent = barName(bar);
    tr.append(th, ...[bar.total, bar.youtube].map((n) => {
      const td = document.createElement('td');
      td.textContent = formatCount(n);
      return td;
    }));
    return tr;
  }));
}

/** New numbers from the background worker ({ history, today }). */
export function setHistory(next) {
  data = next;
  draw();
}

export function wireChart() {
  const buttons = [...document.querySelectorAll('#chartPeriod button')];
  for (const button of buttons) {
    button.addEventListener('click', () => {
      period = Number(button.dataset.period);
      buttons.forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
      draw();
    });
  }
  // Also fires when the Stats tab is opened (its width was 0 before).
  new ResizeObserver(draw).observe($('chart'));
}
