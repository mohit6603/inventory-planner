// The agent made visible: what it did, what it remembers, and a way to talk to it.

import { api, day, h } from './dom.js';

/** The agent's steps as a list that can grow while it works. */
export function stepList(steps = []) {
  const list = h('ol', { class: 'steps' });
  const add = (more) => list.append(...more.map(stepItem));
  add(steps);
  return { list, add };
}

function stepItem(step) {
  if (step.kind === 'owner' || step.kind === 'agent') {
    return h('li', { class: `step said ${step.kind}` }, h('strong', {}, step.kind === 'owner' ? 'You' : 'Agent'), h('p', {}, step.title));
  }
  const decided = ['suggest_order', 'suggest_price', 'no_change_today', 'finish'].includes(step.tool) && step.kind === 'tool';
  return h(
    'li',
    { class: `step ${step.kind === 'refused' ? 'refused' : decided ? 'decided' : ''}` },
    step.detail
      ? h('details', {}, h('summary', {}, step.title), step.kind === 'refused' ? h('p', {}, step.detail) : h('pre', { tabindex: 0 }, pretty(step.detail)))
      : h('p', {}, step.title),
  );
}

function pretty(detail) {
  try {
    return JSON.stringify(JSON.parse(detail), null, 2);
  } catch {
    return detail;
  }
}

/** A box to ask or tell the agent something. `send` gets the text. */
export function talkBox({ about, ideas, send }) {
  const input = h('textarea', { rows: 2, maxlength: 500, 'aria-label': about, placeholder: about });
  const button = h('button', { class: 'button primary', type: 'submit' }, 'Send');
  const submit = (event) => {
    event.preventDefault();
    if (input.value.trim()) send(input.value.trim());
  };
  input.addEventListener('keydown', (event) => event.key === 'Enter' && !event.shiftKey && submit(event));
  return h(
    'form',
    { class: 'talk', onsubmit: submit },
    h('div', { class: 'ideas' }, ideas.map((idea) => h('button', { class: 'idea', type: 'button', onclick: () => send(idea) }, idea))),
    h('div', { class: 'talk-row' }, input, button),
  );
}

export async function agentPage({ store, talk }) {
  const { steps, notes } = await api('agent');
  const { check, agent_connected: connected } = store;
  const tools = steps.filter((step) => step.kind === 'tool' || step.kind === 'refused');
  const refused = tools.filter((step) => step.kind === 'refused').length;
  const status = check.decided_by === 'agent'
    ? `${tools.length} steps in the latest check${refused ? `, ${refused} of them stopped by a rule` : ''}. Model: ${check.model}.${check.note ? ` Note: ${check.note}.` : ''}`
    : `The agent did not do this check, because ${check.note}. The built-in rules decided instead.`;

  const memory = h('ul', { class: 'notes' }, notes.map((note) => {
    const item = h(
      'li',
      {},
      h('p', {}, note.text),
      h('small', {}, `${note.source === 'owner' ? 'From you' : 'Its own note'}, ${day(note.day)}. `, h('button', { class: 'link', type: 'button', onclick: async () => { await api(`notes/${note.id}`, 'DELETE'); item.remove(); } }, 'Forget')),
    );
    return item;
  }));

  return h(
    'div',
    { class: 'agent-page' },
    h(
      'section',
      { class: 'panel' },
      h('h2', {}, 'What the agent did'),
      h('p', { class: 'byline' }, status),
      steps.length ? stepList(steps).list : h('p', { class: 'quiet-note' }, 'Its steps show up here after it has done a check.'),
    ),
    h(
      'aside',
      {},
      h(
        'section',
        { class: 'panel' },
        h('h2', {}, 'Talk to it'),
        check.can_talk
          ? talkBox({ about: 'Ask or tell the agent something', ideas: ['What should I look at first?', 'I can only spend $10,000 today.'], send: (text) => talk(text, null) })
          : h('p', { class: 'quiet-note' }, connected ? 'You can talk to it once it has done a check.' : 'No AI service is connected yet.'),
      ),
      h(
        'section',
        { class: 'panel' },
        h('h2', {}, 'What it remembers'),
        notes.length ? memory : h('p', { class: 'quiet-note' }, 'Nothing yet. When you reject something and say why, it is kept here and read every morning.'),
      ),
    ),
  );
}
