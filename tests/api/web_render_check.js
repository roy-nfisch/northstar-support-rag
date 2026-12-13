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
const evaluation = {
  run_id: 'a'.repeat(32), case_set: 'final', configuration_id: 'b'.repeat(64),
  status: 'completed', exploratory: false, selected_count: 1,
  metrics: {
    recall_at_k: { value: null, numerator: 0, denominator: 0 },
    mrr_at_k: { value: null, numerator: 0, denominator: 0 },
    relevance: { value: null, numerator: 0, denominator: 0 },
    faithfulness: { value: 1, numerator: 1, denominator: 1 },
    faithfulness_coverage: { value: 1, numerator: 1, denominator: 1 },
    decision_accuracy: { value: 1, numerator: 1, denominator: 1 },
  },
  cases: [{
    expected: { id: 'final01', question: payload, expected_sources: ['policy'],
      required_terms: [payload], should_abstain: false },
    actual: { status: 'answered', answer: payload, reason: null, citations: ['policy'],
      trace: { ranked_safe: [hit] } },
  }],
  report_markdown: payload,
};
const timedOutRun = {
  ...evaluation, run_id: 'c'.repeat(32), status: 'incomplete', cases: [],
};
const timedOutPath = `/evaluations/${timedOutRun.run_id}`;
let evaluationTimesOut = false;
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
  '/evaluations': evaluation,
  [`/evaluations/${evaluation.run_id}`]: evaluation,
  [timedOutPath]: timedOutRun,
};
const openaiPath = '/evaluation/openai';
const preview = {
  state: 'available', ask_available: true, case_id: 'cal01', question: payload,
  model: 'reviewed-model', budget_microusd: 42000, confirmation_id: 'd'.repeat(64),
};
const openaiRun = {
  ...evaluation, case_set: 'calibration', snapshot: {
    configuration: { openai: { model: preview.model } },
  },
};
responses[openaiPath] = { state: 'unavailable' };
const askPath = '/questions/ask/openai';
responses[askPath] = responses['/questions/ask'];
globalThis.fetch = async (url, options) => {
  assert.ok(url in responses, `Unexpected request ${url}`);
  calls.push({ url, options });
  if (url === openaiPath && options.method === 'POST') {
    responses[openaiPath] = { state: 'claimed', run_id: openaiRun.run_id };
    return { ok: true, json: async () => openaiRun };
  }
  if (url === askPath) {
    responses[openaiPath] = { state: 'claimed', claimed_by: 'ask' };
  }
  if (url === '/questions/ask' && JSON.parse(options.body).question === 'Busy?') {
    return { ok: false, json: async () => ({
      error: { code: 'busy', message: 'The local worker is busy.' },
    }) };
  }
  if (url === '/evaluations' && evaluationTimesOut) {
    return {
      ok: false,
      headers: new Headers({ Location: timedOutPath }),
      json: async () => ({
        error: { code: 'evaluation_timeout', message: 'The local worker took too long.' },
      }),
    };
  }
  return { ok: true, json: async () => responses[url] };
};

async function check() {
  vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));
  get('random-set').value = 'calibration';
  await get('random').events.click({ currentTarget: get('random') });
  assert.equal(get('question').value, payload);
  assert.deepEqual(calls.map(({ url }) => url), [
    '/health', openaiPath, '/questions/random?set=calibration',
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
  get('evaluation-set').value = 'final';
  get('evaluation-set').events.change();
  assert.ok(get('frozen-id').required);
  get('frozen-id').value = evaluation.configuration_id;
  await get('evaluation-form').events.submit({ preventDefault() {} });
  assert.deepEqual(JSON.parse(calls.at(-1).options.body), {
    case_set: 'final', configuration_id: evaluation.configuration_id,
  });
  const [evaluationCase] = get('evaluation-cases').children;
  assert.equal(evaluationCase.children[1].children.at(-1).textContent,
    `Required terms · ${payload}`);
  assert.equal(evaluationCase.children[2].children[2].textContent, payload);
  assert.equal(get('evaluation-report-text').textContent, payload);
  assert.equal(get('evaluation-scores').children.at(-1).children.at(-1).textContent,
    '100.0% (n=1)');
  assert.equal(get('evaluation-scores').children[0].children.at(-1).textContent,
    'N/A (n=0)');
  await get('saved-run-form').events.submit({ preventDefault() {} });
  assert.equal(calls.at(-1).url, `/evaluations/${evaluation.run_id}`);
  evaluationTimesOut = true;
  await get('evaluation-form').events.submit({ preventDefault() {} });
  assert.equal(get('saved-run-id').value, timedOutRun.run_id);
  assert.match(get('evaluation-message').textContent, /Load run/);
  await get('saved-run-form').events.submit({ preventDefault() {} });
  assert.equal(calls.at(-1).url, timedOutPath);
  assert.equal(get('evaluation-status').textContent, 'incomplete');
  assert.equal(get('openai-ask-option').hidden, true);
  responses[openaiPath] = { ...preview, ask_available: false };
  await refreshOpenAIBrowser();
  assert.equal(get('openai-ask-option').hidden, true);
  assert.equal(get('openai-evaluation-option').disabled, false);
  responses[openaiPath] = preview;
  await refreshOpenAIBrowser();
  assert.equal(get('openai-evaluation-option').disabled, false);
  get('evaluation-provider').value = 'openai';
  get('evaluation-provider').events.change();
  assert.equal(get('evaluation-form').hidden, true);
  assert.equal(get('openai-evaluation-question').textContent, payload);
  assert.match(get('openai-evaluation-summary').textContent, /reviewed-model.*US\$0.042000/);
  const before = calls.length;
  await get('openai-evaluation-form').events.submit({ preventDefault() {} });
  assert.equal(calls.length, before);
  get('openai-evaluation-confirm').checked = true;
  const refreshed = {
    ...preview, confirmation_id: 'e'.repeat(64), model: 'new-reviewed-model',
  };
  responses[openaiPath] = refreshed;
  await refreshOpenAIBrowser();
  assert.equal(get('openai-evaluation-confirm').checked, false);
  assert.match(get('openai-evaluation-summary').textContent, /new-reviewed-model/);
  const afterRefresh = calls.length;
  await get('openai-evaluation-form').events.submit({ preventDefault() {} });
  assert.equal(calls.length, afterRefresh);
  const immediateFetch = globalThis.fetch;
  let finishStaleStatus;
  globalThis.fetch = (url, options) => {
    if (url === openaiPath && options.method !== 'POST' && !finishStaleStatus) {
      return new Promise((resolve) => {
        finishStaleStatus = () => resolve({ ok: true, json: async () => refreshed });
      });
    }
    return immediateFetch(url, options);
  };
  const staleRefresh = refreshOpenAIBrowser();
  get('openai-evaluation-confirm').checked = true;
  await get('openai-evaluation-form').events.submit({ preventDefault() {} });
  assert.equal(calls[afterRefresh].url, openaiPath);
  assert.deepEqual(JSON.parse(calls[afterRefresh].options.body), {
    confirmation_id: refreshed.confirmation_id, confirmed: true,
  });
  assert.equal(get('openai-evaluation-form').hidden, true);
  assert.match(get('evaluation-run-id').textContent, /OpenAI/);
  assert.equal(get('openai-evaluation-load').hidden, false);
  finishStaleStatus();
  await staleRefresh;
  globalThis.fetch = immediateFetch;
  assert.equal(get('openai-evaluation-form').hidden, true);
  assert.equal(get('openai-evaluation-load').hidden, false);
  assert.equal(get('openai-ask-option').disabled, true);
  get('saved-run-id').value = timedOutRun.run_id;
  responses[`/evaluations/${openaiRun.run_id}`] = openaiRun;
  await get('openai-evaluation-load').events.click();
  assert.equal(calls.at(-1).url, `/evaluations/${openaiRun.run_id}`);
  assert.equal(get('saved-run-id').value, openaiRun.run_id);

  responses[openaiPath] = preview;
  await refreshOpenAIBrowser();
  assert.equal(get('openai-ask-option').disabled, false);
  get('ask-provider').value = 'openai';
  get('ask-provider').events.change();
  assert.match(get('openai-ask-summary').textContent, /reviewed-model.*US\$0.042000/);
  const consent = get('openai-ask-confirm');
  get('question').value = 'Custom question';
  consent.checked = true;
  consent.events.change();
  get('question').value = 'Edited question';
  get('question').events.input();
  assert.equal(consent.checked, false);
  consent.checked = true;
  consent.events.change();
  await get('random').events.click({ currentTarget: get('random') });
  assert.equal(consent.checked, false);
  get('question').value = 'Custom question';
  consent.checked = true;
  consent.events.change();
  responses[openaiPath] = { state: 'unavailable' };
  await refreshOpenAIBrowser();
  assert.equal(consent.checked, false);
  assert.equal(get('ask-provider').value, 'openai');
  assert.equal(get('submit-question').disabled, true);
  const unavailableCalls = calls.length;
  await get('ask-form').events.submit({ preventDefault() {} });
  assert.equal(calls.length, unavailableCalls);
  responses[openaiPath] = refreshed;
  await refreshOpenAIBrowser();
  assert.equal(consent.checked, false);
  const askBefore = calls.length;
  await get('ask-form').events.submit({ preventDefault() {} });
  assert.equal(calls.length, askBefore);
  consent.checked = true;
  consent.events.change();
  await get('ask-form').events.submit({ preventDefault() {} });
  assert.equal(calls[askBefore].url, askPath);
  assert.deepEqual(JSON.parse(calls[askBefore].options.body), {
    question: 'Custom question', confirmation_id: refreshed.confirmation_id, confirmed: true,
  });
  assert.equal(get('submit-question').disabled, true);
  assert.equal(get('openai-evaluation-load').hidden, true);
  assert.match(get('openai-evaluation-summary').textContent, /Ask used the shared/);

}

check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
