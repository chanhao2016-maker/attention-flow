// Attention Flow — static site. Reads the JSON and Parquet files that pipeline/build.py writes to data/.
{
const $ = (s, el = document) => el.querySelector(s);
const nf = new Intl.NumberFormat('en-US');
const short = (n) => n == null ? '—' : n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'K' : String(n);
const title = (a) => (a || '').replace(/_/g, ' ');
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v != null) e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
};
const safeUrl = (u) => /^https?:\/\//.test(u || '') ? u : null;
const wiki = (a) => 'https://en.wikipedia.org/wiki/' + encodeURIComponent(a);
const json = (p) => fetch('data/' + p).then((r) => { if (!r.ok) throw new Error(p + ' ' + r.status); return r.json(); });
const PAT = {never_seen: '从没被看见', faded_early: '热度早退', late: '迟到的关注'};
const GEO = {US: '美国', GB: '英国', IN: '印度', CA: '加拿大', AU: '澳洲', NG: '尼日利亚', ZA: '南非', PH: '菲律宾', SG: '新加坡', MY: '马来西亚', DE: '德国', FR: '法国', BR: '巴西', JP: '日本'};

const state = {domains: null, now: null, stories: null, detail: null, weekly: null, health: null, manifest: null, story: null};

// ---------- tiny chart helpers ----------
function spark(values, w = 92, h = 26) {
  const svg = d3.create('svg').attr('width', w).attr('height', h).attr('role', 'img').attr('aria-label', '最近 14 天浏览量');
  const v = (values || []).map(Number);
  if (v.length < 2) return svg.node();
  const x = d3.scaleLinear().domain([0, v.length - 1]).range([2, w - 2]);
  const y = d3.scaleLinear().domain([0, d3.max(v)]).range([h - 2, 2]);
  svg.append('path').attr('d', d3.line().x((_, i) => x(i)).y((d) => y(d))(v)).attr('fill', 'none').attr('stroke', 'var(--heat)').attr('stroke-width', 1.6);
  return svg.node();
}

function lineChart(box, pts, {events = [], label = ''} = {}) {
  // pts: [{t: Date, v: number}], events: [{t: Date, r: number, text}]
  box.replaceChildren();
  const W = box.clientWidth || 800, H = 260, M = {t: 16, r: 14, b: 28, l: 52};
  const x = d3.scaleUtc().domain(d3.extent([...pts, ...events], (p) => p.t)).range([M.l, W - M.r]);
  const y = d3.scaleLinear().domain([0, (d3.max(pts, (p) => p.v) || 1) * 1.08]).nice().range([H - M.b, M.t]);
  const svg = d3.select(box).append('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('role', 'img').attr('aria-label', label);
  svg.append('g').selectAll('line').data(y.ticks(4)).join('line').attr('x1', M.l).attr('x2', W - M.r).attr('y1', y).attr('y2', y).attr('stroke', 'var(--line)');
  svg.append('g').selectAll('text').data(y.ticks(4)).join('text').attr('x', M.l - 6).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text(short);
  svg.append('g').attr('transform', `translate(0,${H - M.b})`).call(d3.axisBottom(x).ticks(Math.max(2, Math.floor(W / 110))).tickSizeOuter(0))
    .call((g) => g.select('.domain').attr('stroke', 'var(--line)')).call((g) => g.selectAll('line').attr('stroke', 'var(--line)'));
  svg.append('path').attr('d', d3.line().defined((p) => p.v != null).x((p) => x(p.t)).y((p) => y(p.v))(pts))
    .attr('fill', 'none').attr('stroke', 'var(--heat)').attr('stroke-width', 1.8);
  const tip = d3.select(box).append('div').attr('class', 'tip');
  const show = (e, html) => { const [px, py] = d3.pointer(e, box); tip.style('opacity', 1).style('left', Math.min(px + 12, W - 290) + 'px').style('top', (py + 10) + 'px').text(html); };
  if (events.length) {
    const r = d3.scaleSqrt().domain([0, d3.max(events, (e) => e.r) || 1]).range([4, 14]);
    svg.append('g').selectAll('circle').data(events).join('circle').attr('cx', (e) => x(e.t)).attr('cy', H - M.b - 6).attr('r', (e) => r(e.r || 0))
      .attr('fill', 'var(--real)').attr('fill-opacity', .55).attr('stroke', 'var(--real)')
      .on('pointerenter', (e, d) => show(e, `${d3.utcFormat('%Y-%m-%d')(d.t)}：${d.text}`)).on('pointerleave', () => tip.style('opacity', 0));
  }
  const bis = d3.bisector((p) => p.t).center;
  svg.append('rect').attr('x', M.l).attr('y', M.t).attr('width', W - M.l - M.r).attr('height', H - M.t - M.b - 18).attr('fill', 'transparent')
    .on('pointermove', (e) => { const p = pts[bis(pts, x.invert(d3.pointer(e)[0]))]; if (p) show(e, `${d3.utcFormat('%Y-%m-%d')(p.t)}：${p.v == null ? '未进前 1,000 名' : nf.format(p.v) + ' 次浏览'}`); })
    .on('pointerleave', () => tip.style('opacity', 0));
}

// ---------- NOW ----------
function renderNow() {
  const n = state.now;
  $('#now-date').textContent = n.date;
  $('#hot-list').replaceChildren(...n.hot.map((h) => el('li', {class: 'item'},
    el('div', {class: 'rk'}, h.rank),
    el('div', {},
      el('a', {class: 't', href: wiki(h.article), target: '_blank', rel: 'noopener'}, title(h.article)),
      h.event_text
        ? el('div', {class: 'why real'}, h.event_text, h.event_story ? el('button', {class: 'tag', type: 'button', onclick: () => openStory(h.event_story)}, '故事：' + title(h.event_story)) : null)
        : el('div', {class: 'why none'}, '没有对应到被记录的现实事件')),
    el('div', {class: 'side num'}, short(h.views), spark(h.last14)))));

  const geos = [...new Set(n.trends.map((t) => t.geo))];
  let geo = geos.includes('US') ? 'US' : geos[0];
  const chips = $('#geo-chips');
  const draw = () => {
    chips.replaceChildren(...geos.map((g) => el('button', {type: 'button', 'aria-pressed': String(g === geo), onclick: () => { geo = g; draw(); }}, GEO[g] || g)));
    const rows = n.trends.filter((t) => t.geo === geo);
    $('#trend-list').replaceChildren(...(rows.length ? rows : [null]).map((t) => t ? el('div', {class: 'trend'},
      el('div', {}, el('span', {class: 'q'}, t.query), ' ', el('span', {class: 'n num'}, t.approx_traffic ? nf.format(t.approx_traffic) + '+ 次搜索' : '')),
      t.news_title ? (safeUrl(t.news_url) ? el('a', {href: safeUrl(t.news_url), target: '_blank', rel: 'noopener'}, t.news_title + ' — ' + (t.news_source || '')) : el('div', {class: 'muted small'}, t.news_title)) : null)
      : el('div', {class: 'empty'}, '这个国家暂时没有数据')));
  };
  if (geos.length) draw(); else $('#trend-list').replaceChildren(el('div', {class: 'empty'}, '还没有 Google 热搜快照'));
  $('#trends-time').textContent = n.trends[0] ? '快照 ' + n.trends[0].fetched_at.slice(0, 16).replace('T', ' ') + ' UTC' : '';
  $('#trend-week').replaceChildren(...n.trends_week.slice(0, 15).map((t) => el('div', {class: 'trend'},
    el('div', {}, el('span', {class: 'q'}, t.query), ' ', el('span', {class: 'n'}, t.geos.map((g) => GEO[g] || g).join('、'))),
    t.news_title ? el('div', {class: 'muted small'}, t.news_title) : null)));
}

function renderShare() {
  const box = $('#share-chart');
  const ls = state.now.linked_share || [];
  box.replaceChildren();
  if (ls.length < 2) { box.append(el('p', {class: 'muted'}, '数据还不够。')); return; }
  const W = box.clientWidth || 700, H = 200, M = {t: 10, r: 10, b: 26, l: 40};
  const pts = ls.map((d) => ({t: new Date(d.date), v: d.share}));
  const x = d3.scaleUtc().domain(d3.extent(pts, (p) => p.t)).range([M.l, W - M.r]);
  const y = d3.scaleLinear().domain([0, Math.max(.3, d3.max(pts, (p) => p.v))]).nice().range([H - M.b, M.t]);
  const svg = d3.select(box).append('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('role', 'img').attr('aria-label', '热榜浏览量中与现实事件有关的比例，按日');
  svg.append('g').selectAll('line').data(y.ticks(3)).join('line').attr('x1', M.l).attr('x2', W - M.r).attr('y1', y).attr('y2', y).attr('stroke', 'var(--line)');
  svg.append('g').selectAll('text').data(y.ticks(3)).join('text').attr('x', M.l - 6).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text(d3.format('.0%'));
  svg.append('g').attr('transform', `translate(0,${H - M.b})`).call(d3.axisBottom(x).ticks(Math.max(2, Math.floor(W / 120))).tickSizeOuter(0))
    .call((g) => g.select('.domain').attr('stroke', 'var(--line)')).call((g) => g.selectAll('line').attr('stroke', 'var(--line)'));
  svg.append('path').attr('d', d3.area().x((p) => x(p.t)).y0(y(0)).y1((p) => y(p.v))(pts)).attr('fill', 'var(--real)').attr('fill-opacity', .15);
  svg.append('path').attr('d', d3.line().x((p) => x(p.t)).y((p) => y(p.v))(pts)).attr('fill', 'none').attr('stroke', 'var(--real)').attr('stroke-width', 1.6);
  const med = d3.median(pts, (p) => p.v);
  svg.append('line').attr('x1', M.l).attr('x2', W - M.r).attr('y1', y(med)).attr('y2', y(med)).attr('stroke', 'var(--ink)').attr('stroke-dasharray', '4 4');
  svg.append('text').attr('x', W - M.r).attr('y', y(med) - 6).attr('text-anchor', 'end').style('fill', 'var(--ink)').text('中位数 ' + d3.format('.1%')(med));
}

// ---------- DOMAINS ----------
const DCOL = {tech: '#2563eb', finance: '#059669', entertainment: '#ff5a36', life: '#eab308', sports: '#0891b2',
  politics: '#be123c', crime: '#44403c', science: '#7c3aed', health: '#ec4899', civilization: '#92400e', disaster: '#4d7c0f', people: '#9aa0ae', places: '#b9bdc8', other: '#d4d6dc'};
const HOW = {model: '主题模型', description: '简短描述', 'model (broad)': '主题模型（粗略）', list: '名单'};
const pct = (x) => x == null ? '—' : (x * 100 >= 10 ? Math.round(x * 100) : (x * 100).toFixed(1)) + '%';
function renderDomains() {
  const D = state.domains;
  if (!D) return;
  const order = [...D.order, 'people', 'places', 'other'];
  const wk = Object.fromEntries(D.week.map((r) => [r.domain, r.share]));
  // YouTube: heat from each category's own chart when we have it; it is the fair comparison
  const heat = D.youtube.heat || [];
  const yt = Object.fromEntries(heat.map((r) => [r.domain, r.share]));
  const hasYT = heat.length > 0;
  const ex = Object.fromEntries((D.excluded || []).map((r) => [r.domain, r.share_of_all]));
  $('#dom-note').textContent = `${D.date} 为止 · 已分类 ${pct(D.coverage_week)} 的浏览量`;
  $('#dom-excluded').textContent = `不计入任何领域：消歧义页 ${pct(ex.disambig || 0)}、疑似自动流量 ${pct(ex.automated || 0)}（占热门浏览量）。成人内容已在数据清理时整个移除，见「定义与数据」。`;
  const max = Math.max(...Object.values(wk), ...Object.values(yt), .01);
  $('#dom-cmp').replaceChildren(...order.filter((d) => wk[d] || yt[d]).sort((a, b) => (wk[b] || 0) - (wk[a] || 0)).map((d) => el('div', {class: 'cmp-row'},
    el('div', {}, D.labels[d]),
    el('div', {class: 'bars'},
      el('div', {style: `display:flex;align-items:center;gap:8px`}, el('div', {class: 'b', style: `width:${(wk[d] || 0) / max * 85}%;background:${DCOL[d]}`}), el('span', {class: 'v'}, pct(wk[d]))),
      hasYT ? el('div', {style: `display:flex;align-items:center;gap:8px`}, el('div', {class: 'b', style: `width:${(yt[d] || 0) / max * 85}%;background:repeating-linear-gradient(45deg,${DCOL[d]} 0 3px,transparent 3px 6px);border:1px solid ${DCOL[d]}`}), el('span', {class: 'v'}, pct(yt[d]))) : null))));
  if (!hasYT) $('#dom-cmp').append(el('p', {class: 'muted small'}, 'YouTube 各类别的热门榜每天收集一次，下一次自动运行后出现。'));
  else $('#dom-cmp').append(el('p', {class: 'muted small'}, `YouTube 热度：${D.youtube.heat_date} 各类别热门榜前 10 名的视频，平均每小时增加的播放量，按领域加总后的比例。YouTube 没有「灾难」这个类别。`));

  $('#dom-legend').replaceChildren(...order.map((d) => el('span', {}, el('i', {style: `background:${DCOL[d]}`}), D.labels[d])));
  const weeks = [...new Set(D.weekly.map((r) => r.week))].sort();
  const cov = Object.fromEntries(D.weekly.map((r) => [r.week, r.coverage]));
  const good = weeks.filter((w) => cov[w] >= .3);   // weeks with too little classified are not drawn
  const box = $('#dom-area');
  box.replaceChildren();
  if (good.length < 2) {
    box.append(el('p', {class: 'muted'}, `分类还在进行中：目前只有 ${good.length} 周的数据有 30% 以上的浏览量完成分类。分类会随每次自动运行往回补，补到的周数够了才会画出趋势。`));
  } else {
    const rows = good.map((w) => Object.fromEntries([['week', new Date(w)], ...order.map((d) => [d, (D.weekly.find((r) => r.week === w && r.domain === d) || {}).share || 0])]));
    const stack = d3.stack().keys(order)(rows);
    const W = box.clientWidth || 600, H = 300, M = {t: 8, r: 8, b: 26, l: 36};
    const x = d3.scaleUtc().domain(d3.extent(rows, (r) => r.week)).range([M.l, W - M.r]);
    const y = d3.scaleLinear().domain([0, 1]).range([H - M.b, M.t]);
    const svg = d3.select(box).append('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('role', 'img').attr('aria-label', '各领域每周的注意力比例');
    svg.append('g').selectAll('path').data(stack).join('path').attr('fill', (s) => DCOL[s.key])
      .attr('d', d3.area().x((p) => x(p.data.week)).y0((p) => y(p[0])).y1((p) => y(p[1])));
    svg.append('g').selectAll('text').data([0, .5, 1]).join('text').attr('x', M.l - 6).attr('y', (v) => y(v) + 4).attr('text-anchor', 'end').text(d3.format('.0%'));
    svg.append('g').attr('transform', `translate(0,${H - M.b})`).call(d3.axisBottom(x).ticks(Math.max(2, Math.floor(W / 110))).tickSizeOuter(0))
      .call((g) => g.select('.domain').attr('stroke', 'var(--line)'));
  }
  $('#dom-cov').textContent = `只画出至少 30% 浏览量已分类的周。目前分类了 ${nf.format((D.method || []).reduce((a, m) => a + m.n, 0))} 个条目。`;

  const ytTop = d3.group(D.youtube.channel_top || [], (r) => r.domain);
  const top = d3.group(D.top, (r) => r.domain);
  $('#dom-cards').replaceChildren(...order.filter((d) => top.has(d) || ytTop.has(d)).map((d) => el('div', {class: 'dcard', style: `--c:${DCOL[d]}`},
    el('h3', {}, D.labels[d], el('span', {}, '维基 ' + pct(wk[d]) + (hasYT ? ' · YouTube ' + pct(yt[d]) : ''))),
    el('ol', {}, (top.get(d) || []).slice(0, 5).map((r) => el('li', {},
      el('span', {class: 'badge ' + (r.status === 'rising' ? 'b-up' : 'b-st')}, r.status === 'rising' ? '新升温' : '有新闻'), ' ',
      el('a', {href: wiki(r.article), target: '_blank', rel: 'noopener'}, title(r.article)), ' ', el('span', {class: 'muted small num'}, short(r.views)),
      el('span', {class: 'd'}, (r.description || '') + ' · ' + (HOW[r.how] || r.how))))),
    ytTop.has(d) ? el('div', {class: 'yt'}, el('b', {}, '这个领域的频道（近 7 天）'), ...ytTop.get(d).map((v) => el('div', {},
      el('a', {href: 'https://www.youtube.com/watch?v=' + encodeURIComponent(v.video), target: '_blank', rel: 'noopener'}, v.title || v.video),
      el('span', {class: 'muted small'}, ` · ${v.channel || ''} · ${md(v.date)}` + (v.views != null ? ` · ${short(v.views)} 次观看` : ''))))) : null)));
}

// ---------- HISTORY (DuckDB-WASM over Parquet) ----------
let dbPromise = null;
function db() {
  dbPromise ??= (async () => {
    const duckdb = await import('https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@1.29.0/+esm');
    const bundle = await duckdb.selectBundle(duckdb.getJsDelivrBundles());
    const url = URL.createObjectURL(new Blob([`importScripts("${bundle.mainWorker}");`], {type: 'text/javascript'}));
    const d = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), new Worker(url));
    await d.instantiate(bundle.mainModule, bundle.pthreadWorker);
    URL.revokeObjectURL(url);
    const m = state.manifest;
    for (const y of m.top_years) await d.registerFileURL(`top_${y}.parquet`, new URL(`data/top/${y}.parquet`, location.href).href, duckdb.DuckDBDataProtocol.HTTP, false);
    for (const y of m.event_years) await d.registerFileURL(`events_${y}.parquet`, new URL(`data/events/${y}.parquet`, location.href).href, duckdb.DuckDBDataProtocol.HTTP, false);
    return d.connect();
  })();
  return dbPromise;
}
const sqlStr = (s) => "'" + String(s).replace(/'/g, "''") + "'";
async function query(sql) {
  const c = await db();
  return (await c.query(sql)).toArray().map((r) => r.toJSON());
}
const tops = () => '[' + state.manifest.top_years.map((y) => `'top_${y}.parquet'`).join(',') + ']';
const evs = () => '[' + state.manifest.event_years.map((y) => `'events_${y}.parquet'`).join(',') + ']';

async function searchArticle(q) {
  const box = $('#search-chart');
  box.replaceChildren(el('p', {class: 'muted'}, '查询中…（第一次会先载入数据库）'));
  try {
    const name = q.trim().replace(/ /g, '_');
    let rows = await query(`SELECT date::VARCHAR AS d, views::BIGINT AS v, rank FROM read_parquet(${tops()}) WHERE lower(article) = lower(${sqlStr(name)}) ORDER BY date`);
    if (!rows.length) {
      const cand = await query(`SELECT article, count(*) AS n FROM read_parquet(${tops()}) WHERE article ILIKE ${sqlStr('%' + name + '%')} GROUP BY 1 ORDER BY n DESC LIMIT 8`);
      box.replaceChildren(el('p', {class: 'muted'}, cand.length ? '没有完全相同的条目。你是不是要找：' : '这个条目从没进入过每日前 1,000 名。'),
        ...cand.map((c) => el('button', {class: 'tag', type: 'button', onclick: () => { $('#search-q').value = title(c.article); searchArticle(c.article); }}, title(c.article) + `（${c.n} 天）`)));
      return;
    }
    const byDay = new Map(rows.map((r) => [r.d, Number(r.v)]));
    const first = d3.utcDay.offset(new Date(rows[0].d), -14), last = new Date(state.now.date);
    const pts = d3.utcDays(first, d3.utcDay.offset(last, 1)).map((t) => ({t, v: byDay.get(d3.utcFormat('%Y-%m-%d')(t)) ?? null}));
    const peak = rows.reduce((a, b) => (Number(b.v) > Number(a.v) ? b : a));
    lineChart(box, pts, {label: `${title(name)} 每日浏览量`});
    box.prepend(el('p', {class: 'small'}, el('b', {}, title(name)), `：进入前 1,000 名共 ${nf.format(rows.length)} 天，最高一天 ${peak.d}，${nf.format(Number(peak.v))} 次（当天第 ${peak.rank} 名）。`));
  } catch (e) {
    box.replaceChildren(el('p', {class: 'muted'}, '历史查询载入失败：' + e.message));
  }
}

async function showDay(d) {
  const out = $('#day-out');
  out.replaceChildren(el('p', {class: 'muted'}, '查询中…'));
  try {
    const [top, ev] = await Promise.all([
      query(`SELECT article, views::BIGINT AS v, rank FROM read_parquet(${tops()}) WHERE date = DATE ${sqlStr(d)} ORDER BY rank LIMIT 25`),
      state.manifest.event_years.length ? query(`SELECT category, story, text, deaths FROM read_parquet(${evs()}) WHERE date = DATE ${sqlStr(d)}`) : [],
    ]);
    out.replaceChildren(
      el('div', {}, el('h3', {style: 'font-size:18px;margin:0 0 8px'}, `大家在看（${d}）`),
        top.length ? el('ol', {class: 'list'}, top.map((t) => el('li', {class: 'item'}, el('div', {class: 'rk'}, t.rank), el('div', {}, el('a', {class: 't', href: wiki(t.article), target: '_blank', rel: 'noopener'}, title(t.article))), el('div', {class: 'side num'}, short(Number(t.v))))))
          : el('p', {class: 'muted'}, '这一天的热榜还没回补。')),
      el('div', {}, el('h3', {style: 'font-size:18px;margin:0 0 8px'}, '世界发生了什么'),
        ev.length ? el('ul', {class: 'dayev'}, ev.map((e) => el('li', {}, el('span', {class: 'c'}, e.category + (e.story ? ' › ' + title(e.story) : '')), e.text)))
          : el('p', {class: 'muted'}, '这一天的事件还没回补。')));
  } catch (e) {
    out.replaceChildren(el('p', {class: 'muted'}, '载入失败：' + e.message));
  }
}

function renderWeeks() {
  const years = [...new Set(state.weekly.map((w) => w.week.slice(0, 4)))].sort().reverse();
  const sel = $('#year-sel');
  if (!sel.options.length) {
    sel.replaceChildren(...years.map((y) => new Option(y, y)));
    sel.onchange = renderWeeks;
  }
  const y = sel.value || years[0];
  const weeks = d3.groups(state.weekly.filter((w) => w.week.startsWith(y) && w.rk <= 3), (w) => w.week).sort((a, b) => b[0].localeCompare(a[0]));
  $('#weeks').replaceChildren(...weeks.map(([wk, items]) => el('div', {class: 'wk'}, el('div', {class: 'd'}, wk + ' 这一周'),
    el('ol', {}, items.map((i) => el('li', {}, el('button', {type: 'button', onclick: () => { $('#search-q').value = title(i.article); searchArticle(i.article); $('#search-q').scrollIntoView({behavior: 'smooth', block: 'center'}); }}, title(i.article)), el('span', {class: 'muted small'}, ' ' + short(i.views))))))));
}

// ---------- RADAR ----------
function renderRadar() {
  const s = state.stories;
  const under = s.filter((r) => r.underestimated);
  $('#radar-n').textContent = `已评分 ${s.length} 个故事，其中 ${under.length} 个被低估`;
  const box = $('#radar-chart');
  box.replaceChildren();
  const W = box.clientWidth || 800, H = 420, M = {t: 14, r: 16, b: 40, l: 46};
  const x = d3.scaleLinear().domain([0, 1]).range([M.l, W - M.r]);
  const y = d3.scaleLinear().domain([0, 1]).range([H - M.b, M.t]);
  const svg = d3.select(box).append('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('role', 'img').attr('aria-label', '散点图：横轴为影响，纵轴为注意力，右下角为被低估');
  svg.append('rect').attr('x', x(.7)).attr('y', y(.3)).attr('width', x(1) - x(.7)).attr('height', y(0) - y(.3)).attr('fill', 'var(--heat)').attr('fill-opacity', .08);
  svg.append('text').attr('x', x(1) - 6).attr('y', y(0) - 8).attr('text-anchor', 'end').style('fill', 'var(--heat)').style('font-weight', 600).text('被低估区');
  for (const v of [0, .25, .5, .75, 1]) {
    svg.append('line').attr('x1', x(v)).attr('x2', x(v)).attr('y1', M.t).attr('y2', H - M.b).attr('stroke', 'var(--line)');
    svg.append('line').attr('y1', y(v)).attr('y2', y(v)).attr('x1', M.l).attr('x2', W - M.r).attr('stroke', 'var(--line)');
    svg.append('text').attr('x', x(v)).attr('y', H - M.b + 16).attr('text-anchor', 'middle').text(v);
    svg.append('text').attr('x', M.l - 8).attr('y', y(v) + 4).attr('text-anchor', 'end').text(v);
  }
  svg.append('text').attr('x', W - M.r).attr('y', H - 6).attr('text-anchor', 'end').text('影响 →');
  svg.append('text').attr('x', M.l).attr('y', M.t - 2).text('注意力 ↑');
  const tip = d3.select(box).append('div').attr('class', 'tip');
  svg.append('g').selectAll('circle').data(s).join('circle').attr('cx', (d) => x(d.impact)).attr('cy', (d) => y(d.attention)).attr('r', (d) => d.underestimated ? 6 : 3.5)
    .attr('fill', (d) => d.underestimated ? 'var(--heat)' : 'var(--calm)').attr('fill-opacity', (d) => d.underestimated ? 1 : .45).attr('stroke', (d) => d.underestimated ? 'var(--bg)' : 'none').style('cursor', 'pointer')
    .on('pointerenter', (e, d) => { const [px, py] = d3.pointer(e, box); tip.style('opacity', 1).style('left', Math.min(px + 12, W - 290) + 'px').style('top', (py + 10) + 'px').text(`${title(d.story)} · ${d.n_events} 个事件 · 浏览 ${short(d.views_window)}`); })
    .on('pointerleave', () => tip.style('opacity', 0)).on('click', (e, d) => openStory(d.story));

  let pat = 'under';
  const chips = $('#pat-chips');
  const drawTable = () => {
    const opts = [['under', '被低估'], ['never_seen', PAT.never_seen], ['faded_early', PAT.faded_early], ['late', PAT.late], ['all', '全部']];
    chips.replaceChildren(...opts.map(([k, l]) => el('button', {type: 'button', 'aria-pressed': String(k === pat), onclick: () => { pat = k; drawTable(); }}, l)));
    const rows = s.filter((r) => pat === 'all' || (pat === 'under' ? r.underestimated : r.pattern === pat)).slice(0, 200);
    $('#radar-table tbody').replaceChildren(...(rows.length ? rows.map((r) => el('tr', {},
      el('td', {}, el('button', {type: 'button', onclick: () => openStory(r.story)}, title(r.story))),
      el('td', {}, r.category || ''), el('td', {class: 'small'}, `${r.first_date} → ${r.last_date}`),
      el('td', {class: 'n'}, r.n_events), el('td', {class: 'n'}, r.deaths_max == null ? '—' : nf.format(r.deaths_max)),
      el('td', {class: 'n'}, short(r.views_window)), el('td', {class: 'n'}, r.impact.toFixed(2)), el('td', {class: 'n'}, r.attention.toFixed(2)),
      el('td', {}, r.pattern ? el('span', {class: 'pat ' + r.pattern}, PAT[r.pattern]) : ''))) : [el('tr', {}, el('td', {colspan: 9, class: 'muted'}, '目前没有符合的故事。数据回补越完整，这里越准。'))]));
  };
  drawTable();
}

// ---------- STORY ----------
async function openStory(name) {
  location.hash = 'story';
  state.story = name;
  state.detail ??= await json('story_detail.json').catch(() => ({}));
  const d = state.detail[name], meta = state.stories.find((s) => s.story === name);
  $('#story-title').textContent = title(name);
  $('#story-meta').textContent = meta ? `${meta.category || ''} · ${meta.first_date} → ${meta.last_date} · 影响 ${meta.impact.toFixed(2)} · 注意力 ${meta.attention.toFixed(2)}${meta.pattern ? ' · ' + PAT[meta.pattern] : ''}` : '';
  const box = $('#story-chart');
  if (!d) { box.replaceChildren(el('p', {class: 'muted'}, '这个故事还没有详细数据。')); $('#story-tl').replaceChildren(); return; }
  const pts = d.views.map(([t, v]) => ({t: new Date(t), v: Number(v)}));
  const events = d.events.map((e) => ({t: new Date(e.date), r: e.deaths || 0, text: e.text}));
  lineChart(box, pts.length ? pts : events.map((e) => ({t: e.t, v: 0})), {events, label: `${title(name)} 的注意力与事件`});
  $('#story-tl').replaceChildren(...d.events.slice().reverse().map((e) => el('li', {}, el('span', {class: 'd'}, e.date + ' · ' + e.category),
    e.text, e.deaths ? el('span', {class: 'x'}, ` （报道死亡 ${nf.format(e.deaths)}）`) : null)));
  window.scrollTo({top: 0});
}

// ---------- ABOUT ----------
function renderHealth() {
  const h = state.health;
  const lbl = {wikipedia_top: '维基热榜', current_events: '现实事件', story_views: '故事条目浏览量', stories_scored: '已评分的故事', articles_classified: '已分领域的条目', youtube_snapshots: 'YouTube 快照', stories_waiting: '等待浏览量数据的故事', bot_filter_days: '机器人过滤', google_trends: 'Google 热搜'};
  $('#health').replaceChildren(...h.sources.map((s) => el('div', {}, el('span', {class: 'muted small'}, lbl[s.source] || s.source),
    el('b', {class: 'num'}, nf.format(s.units)), el('span', {class: 'small'}, ({days: '天', articles: '个条目', snapshots: '次快照', stories: '个故事'})[s.unit] || s.unit),
    el('div', {class: 'muted small'}, [s.first, s.last].filter(Boolean).map((x) => x.slice(0, 10)).join(' → ')))));
}


// ---------- SUMMARY (main page) ----------
const ss = {kind: 'month', id: null, cache: {}};
const md = (d) => String(d).slice(5).replace('-', '/');
function fillPeriods() {
  const list = state.sindex.filter((p) => p.kind === ss.kind);
  if (!list.some((p) => p.id === ss.id)) ss.id = list.length ? list[0].id : null;
  $('#s-period').replaceChildren(...list.map((p) => el('option', {value: p.id}, p.label + (p.partial && p.end > p.data_end ? `（至 ${md(p.data_end)}）` : ''))));
  $('#s-period').value = ss.id;
  for (const b of document.querySelectorAll('.seg button')) b.setAttribute('aria-pressed', String(b.dataset.k === ss.kind));
}
async function renderSummary() {
  if (!state.sindex || !ss.id) return;
  const p = state.sindex.find((x) => x.id === ss.id);
  const box = $('#s-cards');
  let S = ss.cache[ss.id];
  if (!S) {
    box.replaceChildren(el('p', {class: 'empty'}, '载入中…'));
    try { S = ss.cache[ss.id] = await json('summary/' + ss.id + '.json'); }
    catch (e) { box.replaceChildren(el('p', {class: 'empty'}, '载入失败：' + e.message)); return; }
  }
  if (ss.id !== p.id) return;
  const prevWord = {month: '上个月', half: '上一个半年', year: '前一年'}[p.kind];
  $('#s-title').textContent = p.label + (p.partial && p.end > p.data_end ? '（进行中）' : '');
  $('#s-sub').textContent = `${p.start} → ${p.data_end}`;
  const notes = [`各领域里浏览量最多的事，相关条目合在一起算。「新升温」是比平常高 2 倍以上；「持续关注」是平常就很多人看、而且这段期间有相关新闻。常用网站和常年热门的话题列在卡片底部。领域比例是该期间维基热门浏览量的分布，箭头是和${prevWord}相比。`];
  if (p.coverage < 0.9) notes.push(`这段期间有 ${pct(1 - p.coverage)} 的浏览量还没分类，部分事情暂时放在「待分类」，之后会自动归位。`);
  if (p.short_baseline) notes.push('这是数据最开头的几个月，没有满 6 个月的历史可以比较，结果比较粗略。');
  $('#s-note').textContent = notes.join(' ');
  const order = [...state.domains.order, 'unclassified'];
  const labels = {...state.domains.labels, unclassified: '待分类'};
  const cards = order.filter((d) => S.domains[d] && (S.domains[d].items.length || d !== 'unclassified')).map((d) => {
    const D = S.domains[d];
    const ch = D.share_prev == null ? null : D.share - D.share_prev;
    const head = el('header', {}, el('h3', {}, labels[d]),
      d === 'unclassified' ? el('span', {class: 'm'}, '还在等主题模型分类的条目') :
        el('span', {class: 'm num'}, '维基浏览 ' + pct(D.share),
          ch == null || Math.abs(ch) < 0.002 ? '' : el('span', {class: ch > 0 ? 'up' : 'down'}, (ch > 0 ? ' ▲' : ' ▼') + pct(Math.abs(ch))),
          D.events ? ` · 新闻记录 ${nf.format(D.events)} 则` : '',
          D.shown_share ? ` · 下面几件事占这个领域浏览量的 ${pct(D.shown_share)}` : ''));
    const items = D.items.length ? D.items.map((t) => thingEl(t, p)) : [el('p', {class: 'none', style: 'padding:10px 0;border-top:1px solid var(--line);margin:0'}, '这段期间没有明显升温的事。')];
    const cv = D.channel_videos && D.channel_videos.length
      ? el('div', {class: 'chv'}, el('div', {class: 'lab v'}, '这个领域的频道在讲什么'), el('ul', {class: 'vids'}, D.channel_videos.map(videoEl)))
      : null;
    const eg = D.evergreen && D.evergreen.length
      ? el('div', {class: 'rel', style: 'padding:0 0 10px'}, '常年热门（这段期间没有相关新闻，不列入排名）：' + D.evergreen.join('、'))
      : null;
    return el('article', {class: 'scard', style: `--c:${DCOL[d] || 'var(--calm)'}`}, head, ...items, cv, eg);
  });
  box.replaceChildren(...cards);
}
function noEvent(t, p) {
  if (t.status !== 'rising' && !/[–-]\s*\d{4}\)?\s*$/.test(t.description || '')) return '长期都有很多人看，这段期间没有对应的新闻事件。';
  // Current events lists deaths on a separate page, so a death is read from the article's description
  const m = /[–-]\s*(\d{4})\)?\s*$/.exec(t.description || '');
  const died = m && +m[1] >= +p.start.slice(0, 4) && +m[1] <= +p.end.slice(0, 4);
  if (died) return `逝世（条目描述的卒年是 ${m[1]} 年）。新闻记录把逝世列在另一页，这里没有对应的句子。`;
  return t.videos && t.videos.length
    ? '新闻记录里没有对应的句子。下面的相关视频，可能说明了它为什么升温。'
    : '新闻记录里没有对应的句子，原因还不清楚。影视、名人、网络话题通常不会被新闻记录收录。';
}
function thingEl(t, p) {
  const seen = new Set([t.title]);
  const rel = t.members.map((m) => m[0]).filter((n) => !seen.has(n) && seen.add(n)).slice(0, 5);
  const sig = t.signals && (t.signals.google || t.signals.youtube)
    ? ` · Google 热搜 ${t.signals.google} 次 · YouTube 热门标题 ${t.signals.youtube} 次` : '';
  return el('div', {class: 'thing'},
    el('div', {class: 'th'}, el('span', {class: 'badge ' + (t.status === 'rising' ? 'b-up' : 'b-st')}, t.status === 'rising' ? '新升温' : '持续关注'),
      el('a', {class: 'tt', href: wiki(t.article), target: '_blank', rel: 'noopener'}, t.title)),
    el('div', {class: 'meta num'}, `${short(t.views)} 次浏览` + (t.status === 'rising' ? ` · 平常的 ${t.lift >= 100 ? Math.round(t.lift) : t.lift} 倍` : '') + sig + (t.description ? ' · ' + t.description : '')),
    t.happened.length
      ? [el('div', {class: 'lab'}, '发生了什么'), el('ul', {}, t.happened.map((e) => el('li', {}, el('span', {class: 'dt'}, md(e.date)), e.text)))]
      : el('div', {class: 'none'}, noEvent(t, p)),
    t.followed ? el('details', {},
      el('summary', {}, `后来：之后还有 ${nf.format(t.followed.n)} 则相关记录，最近一则在 ${t.followed.last}`),
      el('ul', {}, t.followed.latest.map((x) => el('li', {}, x)))) : null,
    t.videos && t.videos.length ? [el('div', {class: 'lab v'}, `相关视频${t.n_videos > t.videos.length ? `（共 ${t.n_videos} 支）` : ''}`),
      el('ul', {class: 'vids'}, t.videos.map(videoEl))] : null,
    rel.length ? el('div', {class: 'rel'}, '一起升温的条目：' + rel.join('、')) : null);
}
function videoEl(v) {
  return el('li', {},
    el('a', {href: 'https://www.youtube.com/watch?v=' + v.id, target: '_blank', rel: 'noopener'}, v.title),
    el('div', {class: 'vm'}, `${v.channel} · ${md(v.date)}` + (v.views != null ? ` · ${short(v.views)} 次观看` : '')),
    v.chapters && v.chapters.length ? el('div', {class: 'vc'}, v.chapters.slice(0, 6).map((c) => c[1]).join(' · ')) : null);
}
for (const b of document.querySelectorAll('.seg button')) b.addEventListener('click', () => { ss.kind = b.dataset.k; ss.id = null; fillPeriods(); renderSummary(); });
$('#s-period').addEventListener('change', (e) => { ss.id = e.target.value; renderSummary(); });

function renderCleaning() {
  const C = Object.fromEntries((state.cleaning || []).map((r) => [r.step, r]));
  const lbl = {noise: '非条目页面', bot: '疑似机器人', bot_partial: '部分自动流量（按手机浏览量回推）', adult: '成人内容', automated: '疑似自动流量（不计入领域）'};
  $('#cleaning').replaceChildren(...['noise', 'bot', 'bot_partial', 'adult', 'automated'].filter((k) => C[k]).map((k) => el('div', {},
    el('span', {class: 'muted small'}, lbl[k]), el('b', {class: 'num'}, pct(C[k].share)),
    el('span', {class: 'small'}, '的热榜浏览量'), el('div', {class: 'muted small'}, `${nf.format(C[k].articles)} 个条目 · 最近 7 天 ${pct(C[k].share_week || 0)}`))));
}

// ---------- routing ----------
const VIEWS = ['summary', 'now', 'domains', 'history', 'radar', 'story', 'about'];
function route() {
  const v = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'summary';
  for (const id of VIEWS) $('#' + id).hidden = id !== v;
  for (const a of document.querySelectorAll('.tabs a')) {
    if (a.getAttribute('href') === '#' + v) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  if (v === 'summary') renderSummary();
  if (v === 'now' && state.now) renderShare();
  if (v === 'domains') renderDomains();
  if (v === 'radar' && state.stories) renderRadar();
  if (v === 'history' && state.weekly) renderWeeks();
}
addEventListener('hashchange', route);
$('#story-back').addEventListener('click', () => history.back());
$('#search-form').addEventListener('submit', (e) => { e.preventDefault(); if ($('#search-q').value.trim()) searchArticle($('#search-q').value); });
$('#day-form').addEventListener('submit', (e) => { e.preventDefault(); if ($('#day-q').value) showDay($('#day-q').value); });

(async () => {
  try {
    [state.now, state.stories, state.weekly, state.health, state.manifest, state.domains, state.sindex, state.cleaning] = await Promise.all(
      ['now.json', 'stories.json', 'weekly_top.json', 'health.json', 'manifest.json', 'domains.json', 'summary/index.json', 'cleaning.json'].map(json));
  } catch (e) {
    $('#hot-list').replaceChildren(el('li', {class: 'empty'}, '数据载入失败：' + e.message));
    $('#s-cards').replaceChildren(el('p', {class: 'empty'}, '数据载入失败：' + e.message));
    return;
  }
  const ls = state.now.linked_share || [];
  // the last 3 days are still being written up by editors, so they are left out of the headline
  const settled = ls.slice(-33, -3);
  $('#f-share').textContent = settled.length ? Math.round(d3.median(settled, (d) => d.share) * 100) + '%' : '—';
  $('#f-date').textContent = state.now.date;
  $('#f-under').textContent = nf.format(state.stories.filter((s) => s.underestimated).length);
  $('#day-q').max = state.now.date;
  $('#day-q').value = state.now.date;
  renderNow();
  renderHealth();
  renderCleaning();
  fillPeriods();
  route();
  let w = innerWidth;
  new ResizeObserver(() => { if (Math.abs(innerWidth - w) > 40) { w = innerWidth; route(); } }).observe(document.body);
})();
}
