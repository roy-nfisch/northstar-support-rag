const get = (id) => document.getElementById(id);
const question = get('question');

function element(tag, value = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = className;
  return node;
}

async function json(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok && !result.trace) {
    const error = new Error(
      result.error?.message || 'The request could not be served.',
    );
    error.code = result.error?.code;
    error.location = response.headers?.get('Location');
    throw error;
  }
  return result;
}

function milliseconds(value) {
  return `${value.toFixed(1)} ms`;
}

function showEvidence(trace) {
  const passed = new Set(trace.passed_evidence.map(({ chunk }) =>
    `${chunk.document_id}:${chunk.position}`));
  const omitted = new Map(trace.omitted_evidence.map((event) =>
    [event.chunk_id, event.reason]));
  const rows = trace.ranked_safe.map(({ chunk, score }) => {
    const id = `${chunk.document_id}:${chunk.position}`;
    const details = element('details', '', 'evidence-row');
    details.open = passed.has(id);
    const summary = element('summary');
    summary.append(element('strong', chunk.title),
      element('span', score.toFixed(3), 'mono score'));
    const annotation = passed.has(id) ? 'Passed to answer' :
      (omitted.get(id) || 'Omitted').replaceAll('_', ' ');
    details.append(
      summary,
      element('div', `${id} · ${annotation}`, 'mono evidence-id'),
      element('p', chunk.text, 'body-text'),
    );
    return details;
  });
  get('evidence').replaceChildren(...rows);
  get('evidence-empty').hidden = rows.length > 0;
  const safety = trace.safety_events.map((event) =>
    element('li', `${event.chunk_id} · ${event.reason.replaceAll('_', ' ')}`));
  get('safety-events').replaceChildren(...safety);
  get('safety-events').hidden = safety.length === 0;
}

const statusText = {
  answered: ['Answered', 'good'],
  abstained: ['Abstained', 'neutral'],
  invalid_input: ['Invalid input', 'error'],
  invalid_citation: ['Invalid citation', 'error'],
  operational_error: ['Operational error', 'error'],
  busy: ['Busy', 'error'],
  answer_timeout: ['Timed out', 'error'],
  invalid_request: ['Invalid request', 'error'],
};

function showStatus(code) {
  const [label, tone] = statusText[code] || ['Error', 'error'];
  const status = get('answer-status');
  status.textContent = label;
  status.className = `tag ${tone}`;
  status.hidden = false;
}

function startAnswer(submittedQuestion) {
  const status = get('answer-status');
  status.hidden = true;
  status.textContent = '';
  get('answer-question').hidden = false;
  get('answer-question').textContent = submittedQuestion;
  get('answer-text').textContent = 'Checking local evidence…';
  for (const id of ['citations', 'evidence', 'safety-events']) {
    get(id).replaceChildren();
  }
  get('citations').hidden = true;
  get('trace-content').hidden = true;
  get('trace-empty').hidden = false;
  get('trace-empty').textContent = 'Waiting for the local worker.';
  for (const id of ['server-time', 'browser-time', 'config-id', 'answer-reason']) {
    get(id).textContent = '';
  }
}

function showAnswer(result, browserTime) {
  showStatus(result.status);
  get('answer-question').textContent = result.question;
  get('answer-text').textContent = result.answer || (result.status === 'abstained'
    ? 'No answer could be supported by the available evidence.'
    : 'The request did not produce an answer.');
  const citations = result.citations.map((id) => element('li', `[${id}]`));
  get('citations').replaceChildren(...citations);
  get('citations').hidden = result.citations.length === 0;
  get('trace-empty').hidden = true;
  get('trace-content').hidden = false;
  get('server-time').textContent = milliseconds(result.server_elapsed_ms);
  get('browser-time').textContent = milliseconds(browserTime);
  get('config-id').textContent = result.trace.configuration_id || 'Unavailable';
  get('answer-reason').textContent = result.reason || '—';
  showEvidence(result.trace);
}

const askForm = get('ask-form');
const askProvider = get('ask-provider');
const askConfirmation = get('openai-ask-confirm');
let askApproval = null;

function clearAskApproval() {
  askApproval = null;
  askConfirmation.checked = false;
}

function openAIAskAvailable() {
  return openaiStatus?.state === 'available' && openaiStatus.ask_available === true;
}

function updateAskForm() {
  const live = askProvider.value === 'openai';
  const available = openAIAskAvailable();
  const option = get('openai-ask-option');
  option.hidden = !available && !live;
  option.disabled = !available;
  get('openai-ask').hidden = !live;
  get('openai-ask-approval').hidden = !available;
  askConfirmation.disabled = !live || !available;
  askConfirmation.required = live && available;
  get('submit-question').disabled = askForm.ariaBusy === 'true' || (live && !available);
  if (!live) return;
  if (available) {
    get('openai-ask-summary').textContent =
      `${openaiStatus.model} · One shared reservation with a ${reservationCeiling(openaiStatus)} ceiling.`;
  } else {
    get('openai-ask-summary').textContent = openaiStatus?.state === 'claimed'
      ? 'The shared OpenAI attempt was claimed. Choose Local (extractive) to continue.'
      : 'OpenAI is unavailable. Choose Local (extractive) to continue.';
  }
}

question.addEventListener('input', clearAskApproval);
askProvider.addEventListener('change', () => {
  clearAskApproval();
  updateAskForm();
});
askConfirmation.addEventListener('change', () => {
  askApproval = askConfirmation.checked && openAIAskAvailable()
    ? { question: question.value, confirmationId: openaiStatus.confirmation_id }
    : null;
});

askForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (askForm.ariaBusy === 'true') return;
  const submittedQuestion = question.value;
  const live = askProvider.value === 'openai';
  const payload = { question: submittedQuestion };
  if (live) {
    if (!openAIAskAvailable() || !askConfirmation.checked
        || askApproval?.question !== submittedQuestion
        || askApproval?.confirmationId !== openaiStatus.confirmation_id) return;
    payload.confirmation_id = askApproval.confirmationId;
    payload.confirmed = true;
    clearAskApproval();
  }
  askForm.ariaBusy = 'true';
  updateAskForm();
  get('ask-message').textContent = '';
  startAnswer(submittedQuestion);
  const start = performance.now();
  try {
    const path = live ? '/questions/ask/openai' : '/questions/ask';
    const result = await json(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    showAnswer(result, performance.now() - start);
  } catch (error) {
    showStatus(error.code);
    get('answer-text').textContent = error.message;
    const elapsed = milliseconds(performance.now() - start);
    get('trace-empty').textContent = `No request trace. Browser round trip ${elapsed}.`;
  } finally {
    if (live) await refreshOpenAIBrowser();
    askForm.ariaBusy = 'false';
    updateAskForm();
    void checkHealth();
  }
});

get('random').addEventListener('click', async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const set = encodeURIComponent(get('random-set').value);
    const example = await json(`/questions/random?set=${set}`);
    question.value = example.question;
    clearAskApproval();
    question.focus();
    get('ask-message').textContent = '';
  } catch (error) {
    get('ask-message').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function caseCard(item) {
  const row = element('article', '', 'case-row');
  const questionDetails = element('div');
  questionDetails.append(
    element('span', item.id, 'mono muted'), element('h3', item.question),
  );
  const expected = element('div', '', 'case-expected');
  const decision = item.should_abstain ? 'Expected abstention' : 'Expected answer';
  expected.append(element('span', decision, 'tag neutral'));
  if (item.expected_sources.length) {
    const sources = item.expected_sources.join(', ');
    expected.append(element('p', `Sources · ${sources}`, 'mono'));
  }
  if (item.required_terms.length) {
    const terms = item.required_terms.join(', ');
    expected.append(element('p', `Required terms · ${terms}`));
  }
  row.append(questionDetails, expected);
  return row;
}

get('cases-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const set = get('case-set').value;
  const button = event.submitter;
  button.disabled = true;
  get('case-list').replaceChildren();
  get('case-message').textContent = 'Loading cases…';
  try {
    const result = await json(`/evaluation/cases?set=${encodeURIComponent(set)}`);
    get('case-list').replaceChildren(...result.cases.map(caseCard));
    const count = result.cases.length;
    get('case-message').textContent = `${count} ${result.case_set} cases loaded.`;
  } catch (error) {
    get('case-message').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

const metricLabels = {
  recall_at_k: 'Recall@k',
  mrr_at_k: 'MRR@k',
  relevance: 'Required term coverage',
  faithfulness: 'Faithfulness',
  faithfulness_coverage: 'Rated answer coverage',
  decision_accuracy: 'Decision accuracy',
};

function evaluationCase({ expected, actual, scores }) {
  const row = caseCard(expected);
  row.className = 'case-row evaluation-case';
  const comparison = element('div', '', 'case-actual');
  const [label, tone] = statusText[actual.status] || ['Error', 'error'];
  comparison.append(element('h3', 'Actual result'),
    element('span', label, `tag ${tone}`));
  if (actual.reason) {
    comparison.append(element('p', actual.reason.replaceAll('_', ' ')));
  }
  if (actual.answer) {
    comparison.append(element('p', actual.answer, 'body-text'));
  }
  if (actual.citations.length) {
    comparison.append(element('p', `Citations · ${actual.citations.join(', ')}`, 'mono'));
  }
  if (actual.status === 'answered' && scores?.faithfulness === null) {
    comparison.append(element('p', 'Faithfulness unrated'));
  }
  if (actual.trace) {
    const trace = element('details', '', 'evidence-row');
    trace.append(element('summary', 'Case trace'),
      element('pre', JSON.stringify(actual.trace, null, 2), 'body-text evaluation-report'));
    comparison.append(trace);
  }
  row.append(comparison);
  return row;
}

function showEvaluation(run) {
  const model = run.snapshot?.configuration?.openai?.model;
  const source = model ? `OpenAI · ${model} · ` : '';
  get('evaluation-run-id').textContent = `${source}${run.case_set} · ${run.run_id} · ${run.cases.length}/${run.selected_count} cases`;
  get('saved-run-id').value = run.run_id;
  const label = run.exploratory ? `${run.status} · exploratory` : run.status;
  const badge = get('evaluation-status');
  badge.textContent = label;
  badge.className = `tag ${run.status === 'completed' ? 'good' : 'error'}`;
  const scores = Object.entries(metricLabels).map(([key, name]) => {
    const metric = run.metrics[key];
    const item = element('div');
    const unavailable = key === 'faithfulness' && model ? 'Unrated' : 'N/A';
    const value = metric.value == null ? unavailable : `${(metric.value * 100).toFixed(1)}%`;
    item.append(element('dt', name), element('dd', `${value} (n=${metric.denominator})`));
    return item;
  });
  get('evaluation-scores').replaceChildren(...scores);
  get('evaluation-cases').replaceChildren(...run.cases.map(evaluationCase));
  get('evaluation-report-text').textContent = run.report_markdown || '';
  get('evaluation-report').hidden = !run.report_markdown;
  get('evaluation-result').hidden = false;
}

const evaluationSet = get('evaluation-set');
const evaluationProvider = get('evaluation-provider');
let openaiStatus = null;
let openaiStatusRequest = 0;

function reservationCeiling(preview) {
  return `US$${(preview.budget_microusd / 1_000_000).toFixed(6)}`;
}

function updateEvaluationForm() {
  const isFinal = evaluationSet.value === 'final';
  const isOpenAI = evaluationProvider.value === 'openai';
  get('evaluation-form').hidden = isOpenAI;
  get('frozen-settings').hidden = !isFinal;
  get('final-hint').hidden = !isFinal || isOpenAI;
  get('frozen-id').disabled = !isFinal || isOpenAI;
  get('frozen-id').required = isFinal && !isOpenAI;
  get('openai-evaluation').hidden = !isOpenAI;
  const available = openaiStatus?.state === 'available';
  get('openai-evaluation-form').hidden = !available;
  get('openai-evaluation-load').hidden = openaiStatus?.state !== 'claimed' || !openaiStatus.run_id;
  get('openai-evaluation-question').hidden = !available;
  get('openai-evaluation-question').textContent = available ? openaiStatus.question : '';
  if (!isOpenAI) return;
  if (available) {
    get('openai-evaluation-summary').textContent =
      `Case ${openaiStatus.case_id} · ${openaiStatus.model} · One shared reservation with a ${reservationCeiling(openaiStatus)} ceiling.`;
  } else if (openaiStatus?.state === 'claimed') {
    get('openai-evaluation-summary').textContent = openaiStatus.claimed_by === 'ask'
      ? 'Ask used the shared OpenAI reservation. Choose Local (extractive) to run an evaluation.'
      : 'The attempt was claimed. Its trace may still be writing or may be unavailable after an interruption.';
  } else {
    get('openai-evaluation-summary').textContent =
      'OpenAI is unavailable. Choose Local (extractive) to continue.';
  }
}

evaluationSet.addEventListener('change', updateEvaluationForm);
evaluationProvider.addEventListener('change', () => {
  get('openai-evaluation-confirm').checked = false;
  updateEvaluationForm();
});

async function refreshOpenAIBrowser() {
  const requestId = ++openaiStatusRequest;
  let preview;
  try {
    preview = await json('/evaluation/openai', { cache: 'no-store' });
  } catch {
    preview = null;
  }
  if (requestId !== openaiStatusRequest) return;
  if (openaiStatus?.confirmation_id !== preview?.confirmation_id) {
    get('openai-evaluation-confirm').checked = false;
    clearAskApproval();
  }
  openaiStatus = preview;
  const available = openaiStatus?.state === 'available';
  const evaluationEnabled = available || openaiStatus?.state === 'claimed';
  const evaluationOption = get('openai-evaluation-option');
  evaluationOption.hidden = !evaluationEnabled && evaluationProvider.value !== 'openai';
  evaluationOption.disabled = !evaluationEnabled;
  updateAskForm();
  updateEvaluationForm();
}

async function loadEvaluation(path, options, feedback) {
  if (get('evaluation-form').ariaBusy === 'true') return;
  get('evaluation-form').ariaBusy = 'true';
  get('evaluation-message').textContent = feedback;
  get('evaluation-result').hidden = true;
  try {
    const run = await json(path, options);
    showEvaluation(run);
    get('evaluation-message').textContent = run.status === 'completed'
      ? 'Saved evaluation loaded.'
      : 'The run did not complete successfully. Review its saved results below.';
  } catch (error) {
    const savedRun = /^\/evaluations\/([a-f0-9]{32})$/.exec(error.location);
    if (savedRun) {
      get('saved-run-id').value = savedRun[1];
      const when = error.code === 'evaluation_timeout' ? ' after the worker finishes' : '';
      get('evaluation-message').textContent =
        `${error.message} Use Load run${when} to see the saved trace.`;
    } else {
      get('evaluation-message').textContent = error.message;
    }
  } finally {
    get('evaluation-form').ariaBusy = 'false';
  }
}

get('evaluation-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const set = evaluationSet.value;
  const configurationId = set === 'final' ? get('frozen-id').value.trim() : 'draft';
  return loadEvaluation('/evaluations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ case_set: set, configuration_id: configurationId }),
  }, 'Running the local evaluation…');
});

get('openai-evaluation-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const confirm = get('openai-evaluation-confirm');
  if (!confirm.checked || openaiStatus?.state !== 'available'
      || get('evaluation-form').ariaBusy === 'true') return;
  confirm.checked = false;
  const runButton = get('openai-evaluation-run');
  runButton.disabled = true;
  try {
    await loadEvaluation('/evaluation/openai', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_id: openaiStatus.confirmation_id, confirmed: true }),
    }, 'Running the OpenAI evaluation…');
    await refreshOpenAIBrowser();
  } finally {
    runButton.disabled = false;
  }
});

get('openai-evaluation-load').addEventListener('click', () => {
  if (openaiStatus?.state !== 'claimed' || !openaiStatus.run_id) return;
  const runId = encodeURIComponent(openaiStatus.run_id);
  return loadEvaluation(`/evaluations/${runId}`, {}, 'Loading the saved OpenAI evaluation…');
});

get('saved-run-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const runId = encodeURIComponent(get('saved-run-id').value.trim());
  return loadEvaluation(`/evaluations/${runId}`, {}, 'Loading the saved evaluation…');
});

async function showIndex() {
  get('sample-text').textContent = 'Reading index summary…';
  try {
    const index = await json('/index');
    get('documents').textContent = index.document_count;
    get('chunks').textContent = index.chunk_count;
    const sample = index.sample;
    get('sample-title').textContent = sample?.title || '';
    get('sample-id').textContent = sample ? [
      `${sample.document_id}:${sample.position}`,
      `Paragraph ${sample.paragraph}`,
      `Part ${sample.part}`,
    ].join(' · ') : '';
    get('sample-text').textContent = sample?.text || 'No safe sample is available.';
  } catch (error) {
    get('sample-text').textContent = error.message;
  }
}

const nav = document.querySelectorAll('[data-view]');
nav.forEach((button) => {
  button.addEventListener('click', () => {
    const view = button.dataset.view;
    for (const item of nav) {
      const active = item === button;
      item.classList.toggle('active', active);
      if (active) item.setAttribute('aria-current', 'page');
      else item.removeAttribute('aria-current');
      get(`${item.dataset.view}-view`).hidden = !active;
    }
    if (view === 'index') void showIndex();
    if (view === 'evaluation' || view === 'ask') void refreshOpenAIBrowser();
    if (view !== 'evaluation') get('openai-evaluation-confirm').checked = false;
    if (view !== 'ask') clearAskApproval();
  });
});

async function checkHealth() {
  const health = get('health');
  try {
    await json('/health', { cache: 'no-store' });
    health.textContent = 'Local index ready';
    health.classList.add('ready');
  } catch {
    health.textContent = 'Local answering unavailable';
    health.classList.remove('ready');
  }
}

void checkHealth();
void refreshOpenAIBrowser();
