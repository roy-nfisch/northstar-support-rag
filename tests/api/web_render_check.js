const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor() {
    this.children = [];
    this.events = {};
    this.classList = { add() {}, remove() {} };
  }
  set innerHTML(_) { throw new Error('Untrusted HTML sink'); }
  set outerHTML(_) { throw new Error('Untrusted HTML sink'); }
  insertAdjacentHTML() { throw new Error('Untrusted HTML sink'); }
  addEventListener(name, callback) { this.events[name] = callback; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  focus() {}
}

const nodes = new Map();
function get(id) {
  if (!nodes.has(id)) nodes.set(id, new Element());
  return nodes.get(id);
}
globalThis.document = {
  getElementById: get,
  createElement: () => new Element(),
  querySelectorAll: () => [],
};

const payload = '<img src=x onerror="window.compromised=true">';
const calls = [];
const hit = {
  chunk: { document_id: 'policy', position: 1, title: payload, text: payload },
  score: 0.9,
};
const responses = {
  '/health': { status: 'ready' },
  '/questions/random?set=calibration': { id: 'cal01', question: payload },
  '/questions/ask': {
    status: 'answered', question: payload, answer: payload, citations: ['policy'],
    server_elapsed_ms: 10, reason: null,
    trace: {
      configuration_id: 'snapshot', ranked_safe: [hit], passed_evidence: [hit],
      omitted_evidence: [], safety_events: [],
    },
  },
  '/evaluation/cases?set=final': {
    case_set: 'final', cases: [{
      id: 'final01', question: payload, expected_sources: ['policy'],
      required_terms: [payload], should_abstain: false,
    }],
  },
};
globalThis.fetch = async (url, options) => {
  assert.ok(url in responses, `Unexpected request ${url}`);
  calls.push({ url, options });
  if (url === '/questions/ask' && JSON.parse(options.body).question === 'Busy?') {
    return { ok: false, json: async () => ({
      error: { code: 'busy', message: 'The local worker is busy.' },
    }) };
  }
  return { ok: true, json: async () => responses[url] };
};

async function check() {
  vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));
  get('random-set').value = 'calibration';
  await get('random').events.click({ currentTarget: get('random') });
  assert.equal(get('question').value, payload);
  assert.deepEqual(calls.map(({ url }) => url), [
    '/health', '/questions/random?set=calibration',
  ]);
  await get('ask-form').events.submit({ preventDefault() {} });
  const ask = calls.find(({ url }) => url === '/questions/ask');
  assert.deepEqual(JSON.parse(ask.options.body), { question: payload });
  assert.equal(get('answer-text').textContent, payload);
  assert.equal(get('answer-question').textContent, payload);
  assert.equal(get('evidence').children[0].children.at(-1).textContent, payload);
  assert.equal(get('server-time').textContent, '10.0 ms');
  assert.match(get('browser-time').textContent, /ms$/);
  assert.equal(get('config-id').textContent, 'snapshot');
  assert.equal(get('citations').children[0].textContent, '[policy]');
  get('question').value = 'Busy?';
  await get('ask-form').events.submit({ preventDefault() {} });
  assert.equal(get('answer-question').textContent, 'Busy?');
  assert.equal(get('answer-status').textContent, 'Busy');
  assert.equal(get('answer-text').textContent, 'The local worker is busy.');
  assert.equal(get('config-id').textContent, '');
  assert.equal(get('citations').children.length, 0);
  assert.equal(get('evidence').children.length, 0);
  assert.ok(get('trace-content').hidden);
  get('case-set').value = 'final';
  await get('cases-form').events.submit({
    preventDefault() {}, submitter: new Element(),
  });
  assert.equal(calls.at(-1).url, '/evaluation/cases?set=final');
  const expected = get('case-list').children[0].children[1];
  assert.equal(expected.children.at(-1).textContent, `Required terms · ${payload}`);
}

check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
