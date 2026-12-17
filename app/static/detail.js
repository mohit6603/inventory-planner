// One product in depth: the case for the decision on the left, the paper to sign on the right.

import { stepList, talkBox } from './agent.js';
import { lineChart } from './charts.js';
import { addDays, api, day, dollars, h, longDay, money, number, plural } from './dom.js';

const STOCK_HISTORY = 14;

/**
 * paper: the order form or price tag waiting for this product, if any
 * onDecided: called after a person approved or rejected it
 * talk: sends the agent a message about this product
 */
export async function productDetail(productId, { paper, check, onDecided, talk }) {
  const product = await api(`products/${productId}`);
  const { facts } = product;
  const [first, ...more] = charts(product, check.day);
  return h(
    'div',
    { class: 'detail-body' },
    h(
      'header',
      { class: 'detail-head' },
      h('p', { class: 'detail-product' }, product.name, ' ', h('span', { class: 'code' }, product.sku)),
      h('h2', { tabindex: -1 }, product.headline),
    ),
    h(
      'div',
      { class: 'detail-grid' },
      h(
        'div',
        { class: 'words' },
        h('p', { class: 'explanation' }, product.explanation),
        product.caution && h('p', { class: 'caution' }, h('strong', {}, 'Watch out: '), product.caution),
        h('p', { class: 'byline' }, decidedBy(product, check)),
      ),
      paper && h('aside', { class: 'sign' }, signable(paper, onDecided)),
      paper && first,
    ),
    product.steps.length > 0 && howItGotHere(product),
    check.can_talk && product.decided_by === 'agent' && h(
      'section',
      { class: 'ask' },
      h('h3', {}, 'Ask the agent'),
      talkBox({ about: `Ask or tell the agent something about ${product.name}`, ideas: questions(product), send: (text) => talk(text, product.id) }),
    ),
    h('div', { class: 'charts' }, paper ? more : [first, ...more]),
    workings(product, facts),
  );
}

function decidedBy(product, check) {
  if (product.decided_by === 'agent') return 'Decided by your agent.';
  return `Decided by the built-in rules${check.decided_by === 'rules' && check.note ? `, because ${check.note}` : ''}.`;
}

/** The agent's own path to this decision. Conversations are open right away, the rest on request. */
function howItGotHere(product) {
  const talked = product.steps.some((step) => step.kind === 'owner');
  return h(
    'details',
    { class: 'trail', open: talked },
    h('summary', {}, `How the agent got here: ${plural(product.steps.length, 'step')}`),
    stepList(product.steps).list,
  );
}

function questions(product) {
  if (product.action === 'reorder') return [`Why ${number(product.facts.order.quantity)}?`, 'I think this jump in sales is a one-off.', 'Can this wait until tomorrow?'];
  if (product.action === 'lower_price') return ['What if we keep the price?', 'How long do their sales usually last?'];
  return ['Why not act today?', 'What would change your mind?'];
}

// --- Charts ---------------------------------------------------------------------------------------

function charts(product, today) {
  const { action, facts } = product;
  const sales = salesChart(product, today);
  const stock = stockChart(product, today);
  const prices = priceChart(product, today);
  if (action === 'lower_price' || (facts.undercut && action === 'do_nothing')) return [prices, sales, stock];
  return [stock, sales, prices];
}

function salesChart({ history, facts }, today) {
  const ahead = facts.daily.demand.slice(0, 14);
  const past = history.units.length;
  const blank = (count) => Array(count).fill(null);
  const miss = 1.28 * facts.daily.daily_miss;
  const normal = facts.daily.normal_sales?.slice(-past);
  const series = [
    { name: 'Sold', look: 'ink', values: [...history.units, ...blank(14)] },
    { name: 'Forecast', look: 'main', dashed: true, values: [...blank(past), ...ahead] },
  ];
  if (normal?.length) {
    const name = `Normal, without ${facts.undercut.competitor}’s price`;
    series.push({ name, look: 'second', dashed: true, values: [...blank(past - normal.length), ...normal, ...blank(14)] });
  }
  return lineChart({
    title: 'Sales per day',
    note: `About ${number(facts.next_14_days)} in the next two weeks, most likely ${number(facts.next_14_days_low)} to ${number(facts.next_14_days_high)}.`,
    days: [...history.days, ...ahead.map((_, i) => addDays(today, i))],
    series,
    range: {
      name: 'Likely range',
      low: [...blank(past), ...ahead.map((value) => Math.max(value - miss, 0))],
      high: [...blank(past), ...ahead.map((value) => value + miss)],
    },
    shaded: { name: 'Sold out', days: [...history.sold_out, ...Array(14).fill(false)] },
    marks: [{ index: past, label: 'Today' }],
    format: (value) => (value % 1 ? value.toFixed(1) : number(value)),
  });
}

function stockChart({ history, facts }, today) {
  const past = history.stock.slice(-STOCK_HISTORY);
  const last = past.at(-1);
  const { stock: expected, stock_with_order: withOrder } = facts.daily;
  const lead = (values) => [...Array(past.length - 1).fill(null), last, ...values];
  const series = [{ name: 'So far', look: 'ink', values: [...past, ...expected.map(() => null)] }];
  const marks = [{ index: past.length, label: 'Today' }];
  if (facts.order) {
    series.push(
      { name: 'If you order today', look: 'main', values: lead(withOrder) },
      { name: 'If you don’t', look: 'quiet', dashed: true, values: lead(expected) },
    );
    marks.push({ index: past.length + facts.lead_days, label: 'Delivery' });
  } else {
    series.push({ name: 'Expected', look: 'main', dashed: true, values: lead(expected) });
  }
  let note = facts.runs_out_on ? `Runs out around ${day(facts.runs_out_on)}.` : 'No shortage in sight.';
  if (facts.order) note = `${note.replace(/\.$/, '')} without an order.`;
  return lineChart({
    title: 'Stock on the shelf',
    note,
    days: [...past.map((_, i) => addDays(today, i - past.length)), ...expected.map((_, i) => addDays(today, i))],
    series,
    marks,
    format: number,
  });
}

function priceChart({ history, facts, price_cents: price }, today) {
  const cheapest = facts.undercut?.competitor;
  const rivals = Object.entries(history.competitors);
  const gap = facts.undercut && facts.undercut.gap;
  return lineChart({
    title: 'Price',
    note: gap ? `You are ${Math.round(gap * 100)}% dearer than ${cheapest}.` : 'Nobody is much cheaper than you.',
    days: [...history.days, today],
    series: [
      { name: 'You', look: 'main', stepped: true, values: [...history.our_price, price] },
      ...rivals
        .sort(([a], [b]) => (b === cheapest) - (a === cheapest))
        .map(([name, values]) => ({
          name,
          look: name === cheapest ? 'second' : 'quiet',
          legend: name === cheapest ? name : cheapest ? 'Other competitors' : 'Competitors',
          stepped: true,
          values,
        })),
    ],
    format: (cents) => (cents % 100 ? money(cents) : `$${cents / 100}`),
    fromZero: false,
  });
}

// --- The arithmetic, line by line -----------------------------------------------------------------

function workings(product, facts) {
  const tables = [];
  const have = facts.stock + facts.on_order;
  tables.push(
    sums('When to order', [
      [`Forecast for the ${facts.lead_days + 1} days until a new delivery could be on the shelf`, facts.until_delivery],
      ['Plus safety stock, in case those days are busier', facts.safety_stock],
      ['Order once stock is down to', facts.reorder_point, true],
      [facts.on_order ? `You have ${facts.stock} and ${facts.on_order} on the way` : 'You have', have, true],
    ]),
  );
  if (facts.order) {
    tables.push(
      sums('How much to order', [
        ['Needed to last until two weeks after the delivery', facts.stock_target],
        ['Minus what you have', -have],
        [`Rounded up to ${plural(facts.order.packs, 'full pack')} of ${facts.pack_size}`, facts.order.quantity, true],
        ['Profit you would miss by not ordering', dollars(facts.order.worth_cents)],
      ]),
    );
  }
  if (facts.undercut) {
    const { undercut: cut, price_match: match } = facts;
    const rows = [
      [`Sold since ${day(cut.since)}`, cut.sold],
      ['Normal for those days', cut.expected],
      ['Lowest price that keeps a 20% margin', money(cut.floor_cents)],
    ];
    if (match) {
      rows.push(
        [`Profit in two weeks at ${money(facts.price_cents)}`, dollars(match.profit_if_held_cents)],
        [`Profit in two weeks at ${money(match.price_cents)}, if shoppers come back`, dollars(match.profit_if_matched_cents), true],
      );
    }
    tables.push(sums('Whether to match the price', rows));
  }
  tables.push(
    sums('How far to trust the forecast', [
      ['What it would have said for the last two weeks', facts.tested_predicted],
      ['What really sold', facts.tested_sold, true],
    ]),
  );
  return h('details', { class: 'workings' }, h('summary', {}, 'How these numbers were worked out'), h('div', {}, tables));
}

function sums(title, rows) {
  return h(
    'table',
    {},
    h('caption', {}, title),
    h(
      'tbody',
      {},
      rows.map(([label, value, strong]) =>
        h(
          'tr',
          { class: strong ? 'total' : null },
          h('th', { scope: 'row' }, label),
          h('td', {}, typeof value === 'number' ? number(value).replace('-', '−') : value),
        ),
      ),
    ),
  );
}

// --- The paper ------------------------------------------------------------------------------------

/** The paper with its Approve and Reject buttons. */
function signable(paper, onDecided) {
  const sheet = paper.kind === 'order' ? orderForm(paper) : priceTag(paper);
  const path = paper.kind === 'order' ? 'orders' : 'price-changes';
  const error = h('p', { class: 'sign-error', role: 'alert' });
  const decide = async (verdict, reason = '') => {
    buttons.forEach((button) => (button.disabled = true));
    error.textContent = '';
    try {
      await api(`${path}/${paper.id}/${verdict}`, 'POST', { reason });
    } catch (problem) {
      if (problem.status === 404 || problem.status === 409) return onDecided(paper, null, problem.message);
      error.textContent = problem.message;
      buttons.forEach((button) => (button.disabled = false));
      return undefined;
    }
    sheet.append(h('div', { class: `stamp ${verdict}` }, verdict === 'approve' ? 'Approved' : 'Rejected'));
    return onDecided(paper, verdict);
  };
  const buttons = [
    h(
      'button',
      { class: 'button primary', type: 'button', onclick: () => decide('approve') },
      paper.kind === 'order' ? 'Approve order' : 'Approve price',
    ),
    h('button', { class: 'button', type: 'button', onclick: () => askWhy() }, 'Reject'),
  ];
  const row = h('div', { class: 'sign-buttons' }, buttons);
  // Saying why is optional, but the agent remembers it for next time.
  const askWhy = () => {
    const why = h('input', { type: 'text', maxlength: 300, id: 'why', placeholder: 'Optional, for example: it was a one-off' });
    const no = h('button', { class: 'button danger', type: 'submit' }, paper.kind === 'order' ? 'Reject order' : 'Reject price');
    const back = h('button', { class: 'button', type: 'button', onclick: () => form.replaceWith(row) }, 'Back');
    const form = h(
      'form',
      { class: 'why', onsubmit: (event) => { event.preventDefault(); no.disabled = back.disabled = true; decide('reject', why.value); } },
      h('label', { for: 'why' }, 'Why not? Your agent will remember.'),
      why,
      h('div', { class: 'sign-buttons' }, no, back),
    );
    row.replaceWith(form);
    why.focus();
  };
  return [sheet, row, error];
}

export function orderForm(order) {
  const sent = order.status === 'approved' || order.status === 'received';
  return h(
    'section',
    { class: 'order-form', 'aria-label': `Purchase order ${order.number}` },
    h('header', {}, h('h3', {}, 'Purchase order'), h('span', { class: 'code' }, order.number)),
    h(
      'dl',
      {},
      h('div', {}, h('dt', {}, 'Supplier'), h('dd', {}, order.supplier, h('small', {}, order.supplier_email))),
      h('div', {}, h('dt', {}, sent ? 'Ordered' : 'Drafted'), h('dd', {}, longDay(order.decided_day ?? order.created_day))),
      h('div', {}, h('dt', {}, 'Delivery'), h('dd', {}, longDay(order.arrives_day))),
    ),
    h(
      'table',
      {},
      h(
        'thead',
        {},
        h('tr', {}, ['Item', 'Quantity', 'Unit cost'].map((name) => h('th', { scope: 'col' }, name))),
      ),
      h(
        'tbody',
        {},
        h(
          'tr',
          {},
          h(
            'td',
            {},
            order.name,
            h('small', {}, `${order.sku}, ${plural(order.quantity / order.pack_size, 'pack')} of ${order.pack_size}`),
          ),
          h('td', {}, number(order.quantity)),
          h('td', {}, money(order.unit_cost_cents)),
        ),
      ),
      h(
        'tfoot',
        {},
        h('tr', {}, h('th', { scope: 'row', colspan: 2 }, 'Total'), h('td', {}, money(order.total_cents))),
      ),
    ),
  );
}

export function priceTag(change) {
  const [whole, cents] = money(change.new_price_cents).slice(1).split('.');
  return h(
    'section',
    { class: 'price-tag', 'aria-label': `New price for ${change.name}` },
    h('p', { class: 'tag-name' }, change.name),
    h('p', { class: 'tag-old' }, 'Was ', h('s', {}, money(change.old_price_cents))),
    h(
      'p',
      { class: 'tag-price', 'aria-label': money(change.new_price_cents) },
      h('sup', {}, '$'), whole, h('sup', {}, cents),
    ),
    h('p', { class: 'tag-note' }, `Matches ${change.competitor}. Goes back to ${money(change.regular_price_cents)} once nobody is cheaper.`),
  );
}
