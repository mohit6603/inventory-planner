// The dashboard: loads the store, shows what is waiting, and follows a check while it runs.

import { agentPage, stepList } from './agent.js';
import { orderForm, productDetail } from './detail.js';
import { api, day, dollars, h, longDay, money, number, plural, shortDay } from './dom.js';

const $ = (id) => document.getElementById(id);
const main = $('main');
const sheet = $('sheet');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

let store = null; // the latest /api/dashboard
let selected = null; // product_id open on the Approvals page
let wanted = 0; // guards against a slow answer overwriting a newer one

// --- Pages ----------------------------------------------------------------------------------------

const pages = { approvals: showApprovals, agent: showAgent, products: showProducts, history: showHistory };
const page = () => (location.hash.slice(1) in pages ? location.hash.slice(1) : 'approvals');

async function refresh() {
  store = await api('dashboard');
  showFrame();
  if (store.check) await pages[page()]();
  if (store.progress.running) safely(follow);
}

function showFrame() {
  for (const link of document.querySelectorAll('.tabs a')) {
    const current = link.hash === `#${page()}`;
    if (current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  const waiting = store.check ? store.orders.length + store.price_changes.length : 0;
  $('waiting').textContent = waiting || '';
  $('today').textContent = store.today ? longDay(store.today) : '';
  showProgress(store.progress);
}

// --- Approvals ------------------------------------------------------------------------------------

const papers = () => [...store.orders, ...store.price_changes];
const queue = () => [...papers(), ...store.held];

async function showApprovals() {
  const items = queue();
  if (!items.some((item) => item.product_id === selected)) selected = items[0]?.product_id ?? null;

  let detail = main.querySelector('.detail');
  if (!detail) {
    detail = h('article', { class: 'detail', 'aria-live': 'off' });
    main.replaceChildren(h('section', { class: 'briefing' }), h('div', { class: 'desk' }, h('nav', { class: 'queue', 'aria-label': 'Suggestions' }), detail));
  }
  main.querySelector('.briefing').replaceChildren(...briefing());
  main.querySelector('.queue').replaceChildren(...queueGroups());
  keepInView(main.querySelector('.queue'));
  await openDetail(detail);
}

/** Scroll the list itself to its selected row, and leave the page where it is. */
function keepInView(list) {
  const row = list.querySelector('[aria-current]');
  if (!row) return;
  const hidden = row.offsetTop < list.scrollTop || row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight;
  if (hidden) list.scrollTop = row.offsetTop - list.clientHeight / 2;
}

function briefing() {
  const { check, numbers, orders, price_changes: prices } = store;
  const waiting = orders.length + prices.length;
  const error = `The forecast has been off by ${Math.round(check.accuracy.model * 100)}% lately.`;
  const writer = check.decided_by === 'agent'
    ? ['Written by your agent after ', h('a', { href: '#agent' }, plural(check.steps, 'step')), `. ${error}`]
    : [`Written by the built-in rules, because ${check.note}. ${error}`];
  const figures = [
    [number(waiting), 'waiting for you'],
    [number(numbers.runs_out_within_a_week), 'run out within a week'],
    [number(numbers.undercut), 'cheaper at a competitor'],
    [dollars(store.limit.left_cents), `left of today’s ${dollars(store.limit.total_cents)} limit`, 'After everything approved today and everything waiting for you.'],
  ];
  return [
    h(
      'div',
      {},
      h('p', { class: 'summary' }, check.summary),
      h('p', { class: 'byline' }, writer),
      overnight(),
    ),
    h('dl', { class: 'figures' }, figures.map(([value, label, title]) => h('div', { title }, h('dt', {}, label), h('dd', {}, value)))),
  ];
}

function overnight() {
  const of = (kind) => store.overnight.filter((event) => event.kind === kind);
  const deliveries = of('delivery');
  const news = [
    ...of('sales'),
    ...of('sold_out'),
    deliveries.length && { text: `${plural(deliveries.length, 'delivery').replace('deliverys', 'deliveries')} came in.`, title: deliveries.map((event) => event.text).join('\n') },
    ...of('price_cut'),
    ...of('price_restored'),
  ].filter(Boolean);
  return h('ul', { class: 'overnight' }, h('li', {}, h('strong', {}, 'Since yesterday')), news.map((event) => h('li', { title: event.title }, event.text)));
}

function queueGroups() {
  const total = store.orders.reduce((sum, order) => sum + order.total_cents, 0);
  const groups = [
    ['Orders', store.orders, (order) => dollars(order.total_cents), store.orders.length > 1 && `${dollars(total)} in total`],
    ['Price cuts', store.price_changes, (change) => money(change.new_price_cents)],
    ['Looked at, no change needed', store.held, () => null],
  ].filter(([, items]) => items.length);
  if (!papers().length) {
    groups.unshift(null);
  }
  return groups.map((group) => {
    if (!group) {
      return h('div', { class: 'empty' }, h('strong', {}, 'Nothing is waiting for you.'), h('p', {}, 'Move on to the next day to see what comes up.'));
    }
    const [title, items, figure, note] = group;
    return h(
      'section',
      {},
      h('h2', {}, title, ' ', h('span', {}, items.length), note && h('small', {}, note)),
      h('ul', {}, items.map((item) => h('li', {}, queueRow(item, figure(item))))),
    );
  });
}

function queueRow(item, figure) {
  return h(
    'button',
    {
      class: 'row',
      type: 'button',
      'data-product': item.product_id,
      'aria-current': item.product_id === selected ? 'true' : null,
      onclick: () => select(item.product_id),
    },
    h('span', { class: 'row-name' }, item.name),
    figure && h('span', { class: 'row-figure' }, figure),
    h('span', { class: 'row-note' }, item.headline),
  );
}

async function select(productId) {
  selected = productId;
  for (const row of main.querySelectorAll('.row')) {
    if (Number(row.dataset.product) === selected) row.setAttribute('aria-current', 'true');
    else row.removeAttribute('aria-current');
  }
  const detail = main.querySelector('.detail');
  await openDetail(detail);
  document.body.classList.add('reading'); // on a phone, the detail takes over the screen
  if (matchMedia('(max-width: 760px)').matches) scrollTo(0, 0);
  else if (detail.getBoundingClientRect().top < 0) detail.scrollIntoView();
  detail.querySelector('h2')?.focus({ preventScroll: true });
}

async function openDetail(detail) {
  if (selected === null) {
    detail.replaceChildren();
    return;
  }
  const ticket = (wanted += 1);
  detail.classList.add('loading');
  const paper = papers().find((item) => item.product_id === selected);
  const body = await productDetail(selected, { paper, check: store.check, onDecided: decided, talk });
  if (ticket !== wanted) return;
  const back = h('button', { class: 'back', type: 'button', onclick: () => document.body.classList.remove('reading') }, '← All suggestions');
  detail.replaceChildren(back, body);
  detail.classList.remove('loading');
}

/** After a yes or no: say what happened, let the stamp be seen, then move on to the next one. */
async function decided(paper, verdict, problem) {
  const what = paper.kind === 'order' ? `${paper.number}` : paper.name;
  if (problem) toast(problem);
  else if (verdict === 'reject') toast(`${paper.kind === 'order' ? `${what} rejected` : `Price cut for ${what} rejected`}. It stays away for 3 days.`);
  else if (paper.kind === 'order') toast(`${what} approved. ${paper.name} should arrive ${day(paper.arrives_day)}.`);
  else toast(`${what} now sells for ${money(paper.new_price_cents)}.`);

  if (verdict && !reducedMotion.matches) await new Promise((done) => setTimeout(done, 750));
  const order = papers().map((item) => item.product_id);
  const next = order[order.indexOf(paper.product_id) + 1] ?? order[order.indexOf(paper.product_id) - 1];
  if (sheet.open) sheet.close();
  else if (page() === 'approvals') selected = next ?? null;
  await refresh();
  main.querySelector('.detail h2')?.focus({ preventScroll: true });
}

// --- Products -------------------------------------------------------------------------------------

const view = { search: '', show: 'all', sort: 'name', descending: false };

async function showProducts() {
  const products = await api('products');
  if (page() !== 'products') return;
  const search = h('input', { type: 'search', placeholder: 'Find a product', 'aria-label': 'Find a product', value: view.search });
  const show = h(
    'select',
    { 'aria-label': 'Show' },
    [['all', 'All products'], ['waiting', 'Waiting for you'], ['look', 'Needed a look'], ['fine', 'Nothing to do']].map(([value, label]) =>
      h('option', { value, selected: value === view.show }, label),
    ),
  );
  const body = h('tbody');
  const count = h('span', { class: 'count', role: 'status' });
  const columns = [
    ['name', 'Product', (p) => p.name],
    ['stock', 'In stock', (p) => p.stock],
    ['on_order', 'On the way', (p) => p.on_order],
    ['next', 'Forecast, 2 weeks', (p) => p.next_14_days],
    ['runs_out', 'Runs out', (p) => p.runs_out_on ?? '9999'],
    ['price', 'Your price', (p) => p.price_cents],
    ['rival', 'Cheapest competitor', (p) => p.cheapest?.price_cents ?? Infinity],
    ['status', 'Latest check', (p) => (p.waiting ? 0 : p.flagged ? 1 : 2)],
  ];
  const heads = columns.map(([id, label]) =>
    h('th', { scope: 'col' }, h('button', { type: 'button', onclick: () => sortBy(id) }, label)),
  );
  const update = () => {
    const value = columns.find(([id]) => id === view.sort)[2];
    const term = view.search.trim().toLowerCase();
    const shown = products
      .filter((p) => `${p.name} ${p.sku} ${p.category}`.toLowerCase().includes(term))
      .filter((p) => ({ all: true, waiting: p.waiting, look: p.flagged, fine: !p.flagged })[view.show])
      .sort((a, b) => (value(a) > value(b) ? 1 : value(a) < value(b) ? -1 : 0) * (view.descending ? -1 : 1));
    heads.forEach((head, i) => head.setAttribute('aria-sort', columns[i][0] !== view.sort ? 'none' : view.descending ? 'descending' : 'ascending'));
    body.replaceChildren(...shown.map(productRow));
    if (!shown.length) body.append(h('tr', {}, h('td', { colspan: columns.length, class: 'none' }, 'No product matches.')));
    count.textContent = plural(shown.length, 'product');
  };
  const sortBy = (id) => {
    view.descending = view.sort === id && !view.descending;
    view.sort = id;
    update();
  };
  search.addEventListener('input', () => { view.search = search.value; update(); });
  show.addEventListener('change', () => { view.show = show.value; update(); });
  update();
  main.replaceChildren(
    h('div', { class: 'filters' }, search, show, count),
    h('div', { class: 'table-wrap' }, h('table', { class: 'listing products' }, h('thead', {}, h('tr', {}, heads)), body)),
  );
}

function productRow(p) {
  const gap = p.cheapest ? p.price_cents / p.cheapest.price_cents - 1 : 0;
  const status = p.waiting ? 'Waiting for you' : p.flagged ? 'No change' : 'Fine';
  return h(
    'tr',
    {},
    h('th', { scope: 'row' }, h('button', { class: 'link', type: 'button', onclick: () => openSheet(p.id) }, p.name), h('small', {}, `${p.sku}, ${p.category}`)),
    h('td', {}, p.stock ? number(p.stock) : h('strong', { class: 'bad' }, 'Sold out')),
    h('td', {}, p.on_order ? number(p.on_order) : '–'),
    h('td', {}, number(p.next_14_days)),
    h('td', {}, p.runs_out_on ? shortDay(p.runs_out_on) : 'Over a month'),
    h('td', {}, money(p.price_cents)),
    h('td', {}, p.cheapest ? money(p.cheapest.price_cents) : '–', gap > 0.05 && h('small', {}, `${p.cheapest.name}, you are ${Math.round(gap * 100)}% dearer`)),
    h('td', {}, h('span', { class: `status ${p.waiting ? 'waiting' : p.flagged ? 'look' : 'fine'}` }, status), p.flagged && h('small', {}, p.headline)),
  );
}

async function openSheet(productId) {
  const paper = papers().find((item) => item.product_id === productId);
  const body = await productDetail(productId, { paper, check: store.check, onDecided: decided, talk });
  showSheet(body, 'wide');
}

function showSheet(body, size) {
  sheet.className = size;
  sheet.replaceChildren(h('button', { class: 'close', type: 'button', onclick: () => sheet.close() }, 'Close'), body);
  sheet.showModal();
  sheet.scrollTop = 0;
}

// --- Agent ----------------------------------------------------------------------------------------

async function showAgent() {
  const body = await agentPage({ store, talk });
  if (page() === 'agent') main.replaceChildren(body);
}

/** Send the agent a message, then watch it think. Its answer lands where the question was asked. */
async function talk(text, productId) {
  if (sheet.open) sheet.close();
  if (productId && page() !== 'approvals') {
    selected = productId;
    location.hash = '#approvals';
  }
  try {
    await api('agent/messages', 'POST', { text, product_id: productId });
  } catch (problem) {
    toast(problem.message);
    return;
  }
  safely(follow);
}

// --- History --------------------------------------------------------------------------------------

const STATUS = {
  approved: ['On the way', 'waiting'],
  received: ['Delivered', 'fine'],
  rejected: ['Rejected', 'look'],
  ended: ['Ended, price back to normal', 'fine'],
};

async function showHistory() {
  const { orders, price_changes: prices } = await api('history');
  if (page() !== 'history') return;
  main.replaceChildren(
    h('h2', {}, 'Orders'),
    listing(['Order', 'Product', 'Quantity', 'Total', 'Decided', 'Delivery', 'Status'], orders.map((order) => [
      h('button', { class: 'link code', type: 'button', onclick: () => openOrder(order) }, order.number),
      order.name,
      number(order.quantity),
      dollars(order.total_cents),
      shortDay(order.decided_day),
      order.status === 'rejected' ? '–' : shortDay(order.arrives_day),
      status(order.status),
    ])),
    h('h2', {}, 'Price changes'),
    prices.length
      ? listing(['Product', 'From', 'To', 'Matches', 'Decided', 'Status'], prices.map((change) => [
          change.name,
          money(change.old_price_cents),
          money(change.new_price_cents),
          change.competitor,
          shortDay(change.decided_day),
          change.status === 'approved' ? h('span', { class: 'status waiting' }, 'Active') : status(change.status),
        ]))
      : h('p', { class: 'empty' }, 'No price has changed yet. Price cuts you approve show up here.'),
  );
}

const status = (name) => h('span', { class: `status ${STATUS[name][1]}` }, STATUS[name][0]);

function listing(heads, rows) {
  return h(
    'div',
    { class: 'table-wrap' },
    h(
      'table',
      { class: 'listing' },
      h('thead', {}, h('tr', {}, heads.map((head) => h('th', { scope: 'col' }, head)))),
      h('tbody', {}, rows.map(([first, ...rest]) => h('tr', {}, h('th', { scope: 'row' }, first), rest.map((cell) => h('td', {}, cell))))),
    ),
  );
}

/** The finished order form, ready to print or send. */
function openOrder(order) {
  const body = [
    `Hello ${order.supplier},`, '', 'Please supply the following:', '',
    `${order.number}`, `${order.name} (${order.sku})`, `Quantity: ${order.quantity}`,
    `Unit cost: ${money(order.unit_cost_cents)}`, `Total: ${money(order.total_cents)}`, '',
    `We expect delivery by ${longDay(order.arrives_day)}.`, '', 'Thank you',
  ].join('\r\n');
  const mail = `mailto:${order.supplier_email}?subject=${encodeURIComponent(`Purchase order ${order.number}`)}&body=${encodeURIComponent(body)}`;
  const form = orderForm(order);
  if (order.status === 'rejected') form.append(h('div', { class: 'stamp reject' }, 'Rejected'));
  showSheet(
    h(
      'div',
      { class: 'form-sheet' },
      form,
      order.status !== 'rejected' &&
        h('div', { class: 'sign-buttons' }, h('button', { class: 'button primary', type: 'button', onclick: () => print() }, 'Print or save as PDF'), h('a', { class: 'button', href: mail }, 'Write email')),
    ),
    'narrow',
  );
}

// --- Running a check ------------------------------------------------------------------------------

let following = false;
let live = null; // the list of steps on screen while the agent works

async function run(path) {
  try {
    await api(path, 'POST');
  } catch (problem) {
    toast(problem.message);
  }
  safely(follow);
}

/** Watch the running check, then load its results. */
async function follow() {
  if (following) return;
  following = true;
  live = null;
  let seen = 0;
  try {
    let progress;
    do {
      progress = await api(`progress?after=${seen}`);
      seen += progress.steps.length;
      if (progress.steps.length) showLive(progress.steps);
      showProgress({ ...progress, count: seen });
      if (progress.running) await new Promise((done) => setTimeout(done, 400));
    } while (progress.running);
    following = false;
    live = null;
    if (progress.error) toast(progress.error);
    await refresh();
  } finally {
    following = false;
  }
}

/** While the agent works, its steps take the place of the detail. */
function showLive(steps) {
  const place = main.querySelector('.detail, .agent-page .panel') ?? (store.check ? null : firstRun());
  if (!place) return;
  if (!live || !live.list.isConnected) {
    live = stepList();
    place.replaceChildren(h('div', { class: 'live' }, h('h2', {}, 'Your agent is at work'), h('p', { class: 'byline' }, 'It decides for itself what to look at next. Open a step to see what it found.'), live.list));
    document.body.classList.add('reading');
  }
  live.add(steps);
  const box = live.list;
  box.scrollTop = box.scrollHeight;
}

/** The very first check: there is nothing else to show yet, so the agent gets the whole page. */
function firstRun() {
  if (!main.querySelector('.panel')) main.replaceChildren(h('section', { class: 'panel' }));
  return main.querySelector('.panel');
}

function showProgress({ running, stage, count }) {
  $('progress').hidden = !running;
  $('stage').textContent = running ? `${stage}${count ? `, step ${count}` : ''}` : '';
  for (const id of ['next-day', 'run-check', 'start-over']) $(id).disabled = running;
}

// --- Small things ---------------------------------------------------------------------------------

let toastTimer;
function toast(text) {
  const box = $('toast');
  box.textContent = text;
  box.classList.add('shown');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove('shown'), 5000);
}

async function safely(work) {
  try {
    await work();
    $('offline').hidden = true;
  } catch (problem) {
    console.error(problem);
    $('offline').hidden = false;
  }
}

$('next-day').addEventListener('click', () => run('next-day'));
$('run-check').addEventListener('click', () => run('check'));
$('start-over').addEventListener('click', () => $('confirm').showModal());
$('confirm').addEventListener('close', () => {
  if ($('confirm').returnValue === 'yes') run('start-over');
  $('confirm').returnValue = '';
});
sheet.addEventListener('click', (event) => event.target === sheet && sheet.close());
addEventListener('hashchange', () => {
  document.body.classList.remove('reading');
  main.replaceChildren();
  safely(refresh);
});
// Someone else may be deciding too, or the daily check may have run, so look again now and then.
setInterval(() => document.visibilityState === 'visible' && !sheet.open && !following && page() === 'approvals' && safely(refreshIfChanged), 30_000);

async function refreshIfChanged() {
  const latest = await api('dashboard');
  const fingerprint = (data) => JSON.stringify([data.check?.id, data.progress.running, data.orders?.map((o) => o.id), data.price_changes?.map((p) => p.id)]);
  if (fingerprint(latest) !== fingerprint(store)) await refresh();
}

safely(refresh);
