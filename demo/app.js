import { WHY } from './why.js';

const main = document.querySelector('#main');
const { detectors, cases } = await (await fetch('cases.json')).json();

// A fixed order that mixes equivalent and wrong rewrites, easy ones first.
const ORDER = ['M07', 'Q02', 'M04', 'M14', 'Q03', 'M06', 'M01', 'Q06', 'M13', 'M02', 'Q04', 'M05', 'M19', 'M15', 'Q05', 'M11', 'M08', 'M03', 'Q01', 'M09', 'M16', 'M18', 'M17', 'M10'];
const list = ORDER.map((id) => cases.find((c) => c.id === id));
const answers = [];

/** Small hyperscript: h('p.why', {}, 'text', node…) */
function h(tag, props = {}, ...children) {
  const [name, ...classes] = tag.split('.');
  const el = Object.assign(document.createElement(name), props);
  if (classes.length) el.className = classes.join(' ');
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}

// ---- difference between the two queries

function diff(a, b) {
  const n = a.length, m = b.length;
  const t = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
  const out = [];
  for (let i = 0, j = 0; i < n || j < m;) {
    if (i < n && j < m && a[i] === b[j]) out.push(['same', a[i++]]), j++;
    else if (i < n && (j >= m || t[i + 1][j] >= t[i][j + 1])) out.push(['del', a[i++]]);
    else out.push(['add', b[j++]]);
  }
  return out;
}

/** Marks what changed inside a line, given the line it is compared with. */
function marked(text, other) {
  if (!other) return [text];
  let s = 0, e = 0;
  while (s < text.length && text[s] === other[s]) s++;
  while (e < text.length - s && e < other.length - s && text.at(-1 - e) === other.at(-1 - e)) e++;
  const word = /[\w*$.<>=]/;
  while (s > 0 && word.test(text[s - 1])) s--;
  while (e > 0 && word.test(text[text.length - e])) e--;
  const middle = text.slice(s, text.length - e);
  return [text.slice(0, s), middle && h('mark', {}, middle), text.slice(text.length - e)].filter(Boolean);
}

function code(c) {
  const lines = diff(c.base.split('\n'), c.rewrite.split('\n'));
  const changed = lines.flatMap(([k], i) => (k === 'same' ? [] : [i]));
  const near = (i) => changed.some((j) => Math.abs(i - j) <= 2);
  const dels = lines.filter(([k]) => k === 'del'), adds = lines.filter(([k]) => k === 'add');
  const pair = dels.length === adds.length;
  const body = h('code');
  let hidden = 0;
  lines.forEach(([kind, text], i) => {
    const other = pair && kind !== 'same' ? (kind === 'del' ? adds[dels.findIndex((d) => d === lines[i])] : dels[adds.findIndex((d) => d === lines[i])])?.[1] : null;
    const line = h(`span.ln.${kind}`, {}, marked(text, other));
    if (!near(i)) { line.hidden = true; hidden++; }
    body.append(line);
  });
  const wrap = h('div.code', {}, h('pre', { tabIndex: 0, ariaLabel: 'The two queries, with the lines that change' }, body));
  if (hidden) {
    const more = h('button.fold', { type: 'button' }, `Show the ${hidden} other lines, identical in both`);
    more.onclick = () => { body.querySelectorAll('[hidden]').forEach((l) => { l.hidden = false; }); more.remove(); };
    wrap.append(more);
  }
  return wrap;
}

// ---- the graph that separates them

const SVG = 'http://www.w3.org/2000/svg';
function s(tag, attrs = {}, text) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
}
const short = (v) => (/^\d{4}-\d\d-\d\dT/.test(v) ? v.replace(/T00:00:00Z$/, '').replace('T', ' ').replace(/:00Z$/, '') : String(v));

/** Force layout with fixed starting points, so that a graph is always drawn the same way. */
function layout(n, links, w, height) {
  const p = Array.from({ length: n }, (_, i) => ({ x: w / 2 + w * 0.32 * Math.cos((i * 2 * Math.PI) / n + 0.4), y: height / 2 + height * 0.32 * Math.sin((i * 2 * Math.PI) / n + 0.4) }));
  const want = Math.min(150, Math.sqrt((w * height) / n) * 0.8);
  for (let step = 0; step < 600; step++) {
    const heat = 14 * (1 - step / 600);
    const f = p.map((q) => ({ x: (w / 2 - q.x) * 0.02, y: (height / 2 - q.y) * 0.035 }));
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const dx = p[i].x - p[j].x || 0.1, dy = p[i].y - p[j].y || 0.1, d2 = dx * dx + dy * dy, k = (want * want * 1.5) / d2;
      f[i].x += dx * k * 0.1; f[i].y += dy * k * 0.1; f[j].x -= dx * k * 0.1; f[j].y -= dy * k * 0.1;
    }
    for (const [a, b] of links) {
      const dx = p[b].x - p[a].x, dy = p[b].y - p[a].y, d = Math.hypot(dx, dy) || 1, k = (d - want) / d * 0.12;
      f[a].x += dx * k; f[a].y += dy * k; f[b].x -= dx * k; f[b].y -= dy * k;
    }
    p.forEach((q, i) => {
      const size = Math.hypot(f[i].x, f[i].y) || 1, move = Math.min(size, heat) / size;
      q.x = Math.max(62, Math.min(w - 62, q.x + f[i].x * move));
      q.y = Math.max(34, Math.min(height - 48, q.y + f[i].y * move));
    });
  }
  return p;
}

function graph(c) {
  const index = new Map(c.nodes.map(([alias], i) => [alias, i]));
  const links = c.rels.map(([type, a, b]) => [index.get(a), index.get(b), type]);
  const phone = innerWidth < 600, many = c.nodes.length > 9;
  const W = phone ? 400 : 620, H = c.nodes.length < 3 ? 190 : many ? (phone ? 760 : 620) : 420;
  const at = layout(c.nodes.length, links, W, H);
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Graph with ${c.nodes.length} nodes: ${c.rels.map(([t, a, b]) => `${a} ${t} ${b}`).join(', ') || 'no relationship'}` });
  const defs = s('defs'), arrow = s('marker', { id: 'arrow', viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' });
  arrow.append(s('path', { d: 'M0 0 8 4 0 8z', fill: '#52646b' })); defs.append(arrow); svg.append(defs);
  const radius = c.nodes.length > 9 ? 15 : 19, seen = {}, labels = [], placed = at.map(({ x, y }) => [x, y + 14, 26, 32]), named = {};
  for (const [a, b, type] of links) {
    const key = [a, b].sort().join('-'), rank = (seen[key] = (seen[key] ?? 0) + 1), total = links.filter(([x, y]) => [x, y].sort().join('-') === key).length;
    const [lo, hi] = a < b ? [a, b] : [b, a];
    const nx = -(at[hi].y - at[lo].y), ny = at[hi].x - at[lo].x, len = Math.hypot(nx, ny) || 1, bend = (rank - (total + 1) / 2) * 46;
    const mx = (at[a].x + at[b].x) / 2 + (nx / len) * bend, my = (at[a].y + at[b].y) / 2 + (ny / len) * bend;
    const edge = (from, gap) => { const d = Math.hypot(mx - from.x, my - from.y) || 1; return [from.x + ((mx - from.x) * gap) / d, from.y + ((my - from.y) * gap) / d]; };
    const [x1, y1] = edge(at[a], radius), [x2, y2] = edge(at[b], radius + 3);
    svg.append(s('path', { d: `M${x1} ${y1}Q${mx} ${my} ${x2} ${y2}`, fill: 'none', stroke: '#52646b', 'stroke-width': 1.5, 'marker-end': 'url(#arrow)' }));
    // A fan of identical relationships towards one node is named once.
    const fan = links.filter(([, y, t]) => y === b && t === type).length > 3;
    if (fan && (named[`${b}${type}`] ??= key) !== key) continue;
    // Slide the label along its line until it covers neither a node nor another label.
    const half = type.length * 3.4 + 3;
    const spot = (t) => [(1 - t) ** 2 * x1 + 2 * t * (1 - t) * mx + t * t * x2, (1 - t) ** 2 * y1 + 2 * t * (1 - t) * my + t * t * y2];
    const clash = ([x, y]) => placed.reduce((sum, [px, py, w, hh]) => sum + Math.max(0, half + w - Math.abs(x - px)) * Math.max(0, 8 + hh - Math.abs(y - py)), 0);
    const best = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.2, 0.8].map(spot).reduce((p, q) => (clash(q) < clash(p) ? q : p));
    placed.push([...best, half, 8]);
    labels.push(s('text', { class: 'rel halo', x: best[0], y: best[1] + 4, 'text-anchor': 'middle' }, type));
  }
  svg.append(...labels);
  c.nodes.forEach(([, kind, props], i) => {
    const { x, y } = at[i];
    svg.append(s('circle', { cx: x, cy: y, r: radius, fill: '#17252b' }));
    svg.append(s('text', { class: 'halo', x, y: y + radius + 14, 'text-anchor': 'middle' }, kind));
    const value = props.name ?? props.creationDate;
    if (value != null) svg.append(s('text', { class: 'prop halo', x, y: y + radius + 28, 'text-anchor': 'middle' }, short(value)));
  });
  return h('figure.graph', {}, svg, h('figcaption', {}, `${c.nodes.length} node${c.nodes.length > 1 ? 's' : ''} are enough to tell the two queries apart.`.replace(/^1 node are/, '1 node is')));
}

function rows(c, who) {
  const mine = who === 'a' ? c.base_rows : c.rewrite_rows, theirs = who === 'a' ? c.rewrite_rows : c.base_rows;
  // Columns that are empty on both sides only add noise.
  const keep = c.columns.map((_, i) => i).filter((i) => [...mine, ...theirs].some((r) => r[i] != null));
  const box = h(`div.r${who}`, {}, h(`span.${who}`, {}, who === 'a' ? 'A, the original' : 'B, the rewrite'));
  if (!mine.length) return box.append(h('p.none', {}, 'No row at all')), box;
  box.append(h('table', {}, h('thead', {}, h('tr', {}, keep.map((i) => h('th', { scope: 'col' }, c.columns[i])))),
    h('tbody', {}, mine.map((r, k) => h('tr', {}, keep.map((i) => h(theirs[k] && theirs[k][i] !== r[i] ? 'td.diff' : 'td', {}, String(r[i]))))))));
  return box;
}

const TESTS = { d1: 'Comparing results on the 3-million-node database', d3: 'Trying 60 random small graphs', d5: 'Trying 60 graphs built from the two queries', d6: 'Asking a language model for a graph, then running it' };

function checks(c) {
  return h('ul.checks', {}, Object.keys(detectors).map((k) => h('li', {}, h('span', {}, TESTS[k]),
    c.caught[k] ? h('strong', {}, 'caught it') : h('strong.miss', {}, c.equivalent ? 'found nothing' : 'missed it'))));
}

// ---- screens

function track(i) {
  return h('ol.track', { ariaLabel: `Pair ${Math.min(i + 1, list.length)} of ${list.length}` }, list.map((_, k) => h('li' + (k < answers.length ? (answers[k] ? '.ok' : '.no') : '') + (k === i ? '.now' : ''))));
}

function show(...nodes) {
  main.replaceChildren(...nodes);
  scrollTo({ top: 0 });
  main.focus({ preventScroll: true });
}

function ask(i) {
  const c = list[i];
  const answer = (same) => { answers[i] = same === c.equivalent; reveal(i); };
  show(track(i), h('h1', {}, 'Do these two queries always return the same rows?'),
    h('p.lead', {}, h('span.a', {}, 'A'), ' is the original query. ', h('span.b', {}, 'B'), ' is a rewrite of it. Think of any social network the database could hold, not only a typical one.'),
    h('div.board.ask', {}, code(c)),
    h('div.choices', {}, h('button.btn', { type: 'button', onclick: () => answer(true) }, 'Always the same'), h('button.btn', { type: 'button', onclick: () => answer(false) }, 'They can differ')));
}

function reveal(i) {
  const c = list[i], right = answers[i], last = i === list.length - 1;
  const title = `${right ? 'Right' : 'Not quite'}: ${c.equivalent ? 'they always return the same rows.' : 'they can differ.'}`;
  const next = h('button.btn.go.next', { type: 'button', onclick: () => (last ? end() : ask(i + 1)) }, last ? 'See how you did' : 'Next pair');
  const text = h('div', {}, h('p.why', {}, WHY[c.id]), !c.equivalent && h('div.rows', {}, rows(c, 'a'), rows(c, 'b')), h('h2', {}, c.equivalent ? 'None of the four checks raised a false alarm' : 'Which checks noticed'), checks(c), next);
  show(track(i), h('h1', {}, title), h('div.board', {}, h('div', {}, code(c), !c.equivalent && h('div', { style: 'margin-top:1.5rem' }, graph(c))), text));
}

function end() {
  const wrong = list.filter((c) => !c.equivalent), you = list.filter((c, i) => !c.equivalent && answers[i]).length;
  const alarms = list.filter((c, i) => c.equivalent && !answers[i]).length;
  const line = (label, n, cls = '') => h('li' + cls, {}, h('span', {}, label, h('strong', {}, `${n} of ${wrong.length}`)), h('span.bar', {}, h('i', { style: `width:${(100 * n) / wrong.length}%` })));
  show(h('h1', {}, `You caught ${you} of the ${wrong.length} wrong rewrites.`),
    h('p.lead', {}, alarms ? `You also rejected ${alarms} of the 6 correct ones. The automatic checks rejected none.` : 'You rejected none of the 6 correct ones, and neither did the automatic checks.'),
    h('ul.sum', {}, line('You', you, '.you'), Object.keys(detectors).map((k) => line(TESTS[k], wrong.filter((c) => c.caught[k]).length))),
    h('p.lead', {}, 'Comparing results on the real database is the usual test, and it lets 8 wrong rewrites through. A language model proposes better graphs than the generators written for this project, and it cannot raise a false alarm: a graph only counts once the database has returned two different results on it.'),
    h('p.lead', {}, 'These 18 wrong rewrites are small edits made by hand. Longer rewrites are harder to check, and finding no counterexample is not a proof.'),
    h('div.choices', {}, h('button.btn.go', { type: 'button', onclick: () => { answers.length = 0; ask(0); } }, 'Start again'), h('a.btn', { href: 'https://github.com/yanimohellebi26/verified-cypher-rewriting', style: 'text-decoration:none' }, 'Read the method')));
}

ask(0);
