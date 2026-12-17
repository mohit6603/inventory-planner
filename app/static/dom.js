// Small helpers: building elements, and formatting money and dates.

const SVG = 'http://www.w3.org/2000/svg';

/** Build an element. Text always goes in as text, never as HTML, so product names and AI output are safe. */
export function h(tag, props = {}, ...children) {
  return fill(document.createElement(tag), props, children);
}

export function s(tag, props = {}, ...children) {
  return fill(document.createElementNS(SVG, tag), props, children);
}

function fill(element, props, children) {
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) element.addEventListener(key.slice(2), value);
    else element.setAttribute(key, value === true ? '' : value);
  }
  element.append(...children.flat(2).filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

export const money = (cents) =>
  `$${(cents / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** For estimates and totals, where cents would be noise. */
export const dollars = (cents) => `$${Math.round(cents / 100).toLocaleString('en-US')}`;

export const number = (value) => Math.round(value).toLocaleString('en-US');

const toDate = (iso) => new Date(`${iso}T00:00:00`);
const part = (iso, options) => toDate(iso).toLocaleDateString('en-GB', options);

/** Thu 17 Dec */
export const day = (iso) => `${part(iso, { weekday: 'short' })} ${part(iso, { day: 'numeric', month: 'short' })}`;

/** 17 Dec */
export const shortDay = (iso) => part(iso, { day: 'numeric', month: 'short' });

/** 17 December 2026 */
export const longDay = (iso) => part(iso, { day: 'numeric', month: 'long', year: 'numeric' });

export function addDays(iso, count) {
  const date = toDate(iso);
  date.setDate(date.getDate() + count);
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map((n) => String(n).padStart(2, '0')).join('-');
}

export const plural = (count, noun) => `${number(count)} ${noun}${count === 1 ? '' : 's'}`;

export async function api(path, method = 'GET', body = null) {
  const options = body ? { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { method };
  const response = await fetch(`/api/${path}`, options);
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const message = typeof detail === 'string' ? detail : 'Something went wrong. Please try again.';
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response.status === 204 || response.status === 202 ? null : response.json();
}
