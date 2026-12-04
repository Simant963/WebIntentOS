import { clearLocalWorkspace, readLocalWorkspace, updateLocalWorkspace } from './local-database.js';

const form = document.querySelector('#report-form');
const month = document.querySelector('#report-month');
const role = document.querySelector('#demo-role');
const generate = document.querySelector('#generate');
const feedback = document.querySelector('#form-status');
const caption = document.querySelector('#report-caption');
const summary = document.querySelector('#report-summary');
const revenue = document.querySelector('#revenue');
const payments = document.querySelector('#payments');
const exported = document.querySelector('#export-link');
const hint = document.querySelector('#access-hint');
const intentForm = document.querySelector('#intent-form');
const goal = document.querySelector('#report-goal');
const examples = document.querySelectorAll('[data-goal]');
const previewButton = document.querySelector('#preview-workflow');
const simulateTimeout = document.querySelector('#simulate-timeout');
const clarification = document.querySelector('#clarification');
const clarificationQuestion = document.querySelector('#clarification-question');
const clarificationMonth = document.querySelector('#clarification-month');
const clarificationAnswer = document.querySelector('#clarification-answer');
const clarificationHint = document.querySelector('#clarification-hint');
const clarificationChoices = document.querySelector('#clarification-choices');
const intentStatus = document.querySelector('#intent-status');
const preview = document.querySelector('#workflow-preview');
const workflowTitle = document.querySelector('#workflow-title');
const workflowSummary = document.querySelector('#workflow-summary');
const workflowSteps = document.querySelector('#workflow-steps');
const runButton = document.querySelector('#run-workflow');
const resultTitle = document.querySelector('#result-title');
const resultStatus = document.querySelector('#result-status');
const resumeBanner = document.querySelector('#resume-banner');
const restoreButton = document.querySelector('#restore-workflow');
const reconnect = document.querySelector('#reconnect');
const localStatus = document.querySelector('#local-status');
const openSetup = document.querySelector('#open-setup');
const signOut = document.querySelector('#sign-out');
const accountContext = document.querySelector('#account-context');
const accountFeedback = document.querySelector('#account-feedback');
const sessionChannel = 'BroadcastChannel' in window ? new BroadcastChannel('webintentos-session') : null;
const operationResult = document.querySelector('#operation-result');
const library = document.querySelector('#report-library');
const libraryFilter = document.querySelector('#library-filter');
const libraryMonth = document.querySelector('#library-month');
const applyLibraryFilter = document.querySelector('#apply-library-filter');
const clearLibraryFilter = document.querySelector('#clear-library-filter');
const libraryStatus = document.querySelector('#library-status');
const libraryEntries = document.querySelector('#library-entries');
const olderReports = document.querySelector('#load-library-page');
const auditPanel = document.querySelector('#audit-panel');
const auditStatus = document.querySelector('#audit-status');
const auditEvents = document.querySelector('#audit-events');

function formatMoney(cents, currency = 'USD', signed = false) {
  return new Intl.NumberFormat('en-US', {
    style: 'currency', currency, signDisplay: signed ? 'exceptZero' : 'auto',
  }).format(cents / 100);
}
const count = new Intl.NumberFormat();
const searchDay = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' });
const paymentStatus = { paid: 'Paid', declined: 'Declined', pending: 'Pending', refunded: 'Refunded' };
const signedCount = new Intl.NumberFormat(undefined, { signDisplay: 'exceptZero' });
const monthLabel = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'long', timeZone: 'UTC' });

let activeRole;
let report;
let operation;
let pendingPlan;
let resuming = false;
let pendingExportId;
let savedPause;
let ready = false;
let busy = false;
let downloading = false;
let offlineMode = false;
let workspaceId;
let defaultMonth;
let customData = false;
let leavingWorkspace = false;
let signingOut = false;

async function leaveWorkspace(expired = false) {
  if (leavingWorkspace) return;
  leavingWorkspace = true;
  ready = false;
  workspaceId = undefined;
  document.querySelector('main').hidden = true;
  await clearLocalWorkspace();
  location.replace(expired ? '/?expired=1' : '/');
}

signOut.addEventListener('click', async () => {
  if (signingOut || leavingWorkspace) return;
  signingOut = true;
  signOut.disabled = true;
  accountFeedback.hidden = false;
  showMessage('Signing out...', false, accountFeedback);
  try {
    const response = await fetch('/api/auth/logout', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) throw new Error('Sign-out could not be completed.');
    sessionChannel?.postMessage('signed-out');
    await leaveWorkspace();
  } catch {
    showMessage('Could not sign out. Check your connection and try again.', true, accountFeedback);
  } finally {
    signingOut = false;
    if (!leavingWorkspace) signOut.disabled = false;
  }
});

sessionChannel?.addEventListener('message', ({ data }) => {
  if (data === 'signed-out' || data === 'signed-in') void leaveWorkspace();
});
window.addEventListener('pageshow', (event) => {
  if (event.persisted) location.reload();
});

async function call(path = '', method = 'GET', body, timeout = 8000) {
  const response = await fetch('/api/reports' + path, {
    method,
    signal: AbortSignal.timeout(timeout),
    ...(body instanceof FormData ? { body, headers: { 'X-Workspace-Setup': 'import' } } :
      body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  }).catch(() => { throw new Error('Could not reach the workspace. Try again.'); });
  const json = await response.json().catch(() => ({}));
  if (response.status === 401) void leaveWorkspace(true);
  if (!response.ok) throw new Error(json.error ?? 'The request failed. Try again.');
  return json;
}

function setBusy(next) {
  busy = next;
  const locked = busy || !ready;
  goal.disabled = busy || (!ready && !offlineMode);
  const controls = [role, month, generate, openSetup, ...examples, simulateTimeout, restoreButton, libraryMonth,
    applyLibraryFilter, clearLibraryFilter, ...clarificationChoices.children];
  for (const control of controls) control.disabled = locked;
  previewButton.hidden = Boolean(pendingPlan && !resuming);
  previewButton.disabled = locked || previewButton.hidden || !goal.value.trim();
  clarificationMonth.disabled = locked || clarification.hidden || clarificationMonth.hidden;
  clarificationAnswer.disabled = locked || clarification.hidden || clarificationAnswer.hidden;
  runButton.disabled = locked || !pendingPlan;
  intentForm.setAttribute('aria-busy', String(busy));
  if (!busy && ready && !navigator.onLine) queueMicrotask(() => void loadWorkspace());
}

function showMessage(text, error = false, region = feedback) {
  region.textContent = text;
  region.classList.toggle('error', error);
}

function clearPlan() {
  pendingPlan = undefined;
  resuming = false;
  preview.hidden = true;
  runButton.hidden = false;
  runButton.disabled = true;
  resumeBanner.hidden = !savedPause;
}

function clearClarification() {
  clarification.hidden = true;
  clarificationChoices.hidden = true;
  clarificationChoices.replaceChildren();
  for (const input of [clarificationMonth, clarificationAnswer]) {
    input.value = '';
    input.required = false;
    input.disabled = true;
    input.hidden = true;
  }
}

function addTerm(list, label, value) {
  const item = document.createElement('div');
  const title = document.createElement('dt');
  const content = document.createElement('dd');
  title.textContent = label;
  content.textContent = value;
  item.append(title, content);
  list.append(item);
}

function renderOperation() {
  operationResult.replaceChildren();
  const { currency, insight, search } = operation.result;
  if (search) {
    renderPaymentSearch(search, currency);
    return;
  }
  if (insight) {
    renderInsight(insight, currency);
    return;
  }
  if (operation.kind === 'payment') {
    const { payment, explanation, nextAction } = operation.result;
    resultTitle.textContent = 'Payment investigation';
    caption.textContent = payment.reference;
    const details = document.createElement('dl');
    details.className = 'payment-data';
    addTerm(details, 'Status', payment.status[0].toUpperCase() + payment.status.slice(1));
    addTerm(details, 'Customer', payment.customer);
    addTerm(details, 'Amount', formatMoney(payment.amountCents, currency));
    addTerm(details, 'Date', payment.date);
    if (payment.processorCode) addTerm(details, 'Processor code', payment.processorCode);
    const reason = document.createElement('p');
    reason.textContent = explanation;
    const next = document.createElement('p');
    next.textContent = nextAction;
    operationResult.append(details, reason, next);
    return;
  }

  if (operation.result.months) {
    const { months, revenueChangeCents, revenueChangePercent, paymentChange } = operation.result;
    resultTitle.textContent = 'Sales comparison';
    caption.textContent = months.map(({ month }) => monthLabel.format(new Date(month + '-01'))).join(' → ');
    const grid = document.createElement('div');
    grid.className = 'catalog-grid';
    for (const month of months) {
      const card = document.createElement('article');
      card.className = 'catalog-plan';
      const heading = document.createElement('h3');
      heading.textContent = monthLabel.format(new Date(month.month + '-01'));
      const details = document.createElement('dl');
      addTerm(details, 'Sales revenue', formatMoney(month.revenueCents, currency));
      addTerm(details, 'Successful payments', count.format(month.paidCount));
      card.append(heading, details);
      grid.append(card);
    }
    const change = document.createElement('p');
    change.className = 'sales-change';
    const percent = revenueChangePercent == null ? ' · Percentage unavailable for a zero baseline'
      : ` (${signedCount.format(revenueChangePercent)}%)`;
    change.textContent = `Revenue change ${formatMoney(revenueChangeCents, currency, true)}${percent} · Payment change ${signedCount.format(paymentChange)}`;
    operationResult.append(grid, change);
    return;
  }

  resultTitle.textContent = 'Plan comparison';
  caption.textContent = `${operation.result.products.length} selected plans`;
  const grid = document.createElement('div');
  grid.className = 'catalog-grid';
  for (const product of operation.result.products) {
    const card = document.createElement('article');
    card.className = 'catalog-plan';
    const heading = document.createElement('h3');
    heading.textContent = product.name;
    const details = document.createElement('dl');
    addTerm(details, 'Monthly price', formatMoney(product.priceCents, currency));
    addTerm(details, 'Seats', count.format(product.seats));
    addTerm(details, 'Monthly orders', count.format(product.orderLimit));
    addTerm(details, 'Support', product.support);
    card.append(heading, details);
    grid.append(card);
  }
  operationResult.append(grid);
}

function searchFilters(filters, currency) {
  const pieces = [];
  if (filters.statuses.length) pieces.push(filters.statuses.map((status) => paymentStatus[status]).join(' / '));
  if (filters.start) {
    const start = searchDay.format(new Date(filters.start));
    const end = searchDay.format(new Date(filters.end));
    pieces.push(start === end ? start : `${start} to ${end}`);
  } else {
    pieces.push('All available dates');
  }
  if (filters.order === 'amount') pieces.push('Largest first');
  if (filters.customer) pieces.push(`Customer ${filters.customer}`);
  const thresholds = { gt: 'Over', lt: 'Under', gte: 'At least', lte: 'At most' };
  for (const amount of filters.amounts) {
    pieces.push(`${thresholds[amount.operator]} ${formatMoney(amount.cents, amount.currency || currency)}`);
  }
  return pieces.join(' · ');
}

function renderPaymentSearch(search, currency) {
  resultTitle.textContent = 'Payment search';
  caption.textContent = searchFilters(search.filters, currency);
  if (!search.matchedCount) {
    const empty = document.createElement('p');
    empty.textContent = 'No payments match. Try a different date, customer, or status.';
    operationResult.append(empty);
    return;
  }
  const details = document.createElement('dl');
  details.className = 'metrics search-metrics';
  addTerm(details, 'Matching payments', count.format(search.matchedCount));
  if (search.paidCount) addTerm(details, 'Gross paid amount', formatMoney(search.grossPaidCents, currency));
  operationResult.append(details);

  if (search.matchedCount > search.rows.length) {
    const note = document.createElement('p');
    note.className = 'search-note';
    const ordering = search.filters.order === 'amount' ? 'largest' : 'most recent';
    note.textContent = `Showing ${search.rows.length} of ${count.format(search.matchedCount)} matches, ${ordering} first.`;
    operationResult.append(note);
  }
  const list = document.createElement('ul');
  list.className = 'payment-list';
  for (const payment of search.rows) {
    const item = document.createElement('li');
    const record = document.createElement('div');
    const reference = document.createElement('strong');
    reference.textContent = payment.reference;
    const description = document.createElement('span');
    description.textContent = `${payment.customer} · ${searchDay.format(new Date(payment.date))}`;
    record.append(reference, description);

    const amount = document.createElement('div');
    const amountText = document.createElement('strong');
    amountText.textContent = formatMoney(payment.amountCents, currency);
    const status = document.createElement('span');
    status.textContent = paymentStatus[payment.status];
    amount.append(amountText, status);
    item.append(record, amount);
    list.append(item);
  }
  operationResult.append(list);
}

function renderInsight(insight, currency) {
  resultTitle.textContent = 'Monthly insight';
  caption.textContent = monthLabel.format(new Date(insight.month + '-01'));
  const sections = document.createElement('div');
  sections.className = 'insight-sections';
  function section(label) {
    const box = document.createElement('article');
    box.className = 'catalog-plan';
    const heading = document.createElement('h3');
    heading.textContent = label;
    const list = document.createElement('dl');
    box.append(heading, list);
    sections.append(box);
    return list;
  }
  if (insight.payments) {
    const { attempts, paid, declined, pending, grossRevenueCents } = insight.payments;
    const list = section('Payments');
    addTerm(list, 'Gross successful payments', formatMoney(grossRevenueCents, currency));
    addTerm(list, 'Successful', count.format(paid));
    addTerm(list, 'Declined', count.format(declined));
    addTerm(list, 'Pending', count.format(pending));
    addTerm(list, 'Success rate', attempts ? new Intl.NumberFormat(undefined, {
      style: 'percent', maximumFractionDigits: 1,
    }).format(paid / attempts) : 'No payment attempts');
  }
  if (insight.profitLoss) {
    const finance = insight.profitLoss;
    const amount = (value) => formatMoney(value, currency);
    const list = section('Profit and loss');
    addTerm(list, 'Net sales', amount(finance.netSalesCents));
    addTerm(list, finance.directCosts ? 'Direct costs after recovery' : 'Cost of goods', amount(finance.costOfGoodsCents));
    addTerm(list, 'Operating expenses', amount(finance.operatingExpensesCents));
    addTerm(list, finance.netProfitCents < 0 ? 'Net loss' : 'Net profit', amount(finance.netProfitCents));
    if (finance.marginPercent !== null) addTerm(list, 'Net margin', `${finance.marginPercent}%`);
  } else {
    const help = document.createElement('p');
    help.textContent = 'Import monthly profit-and-loss figures in Setup to see expenses and profit for this period.';
    sections.append(help);
  }
  operationResult.append(sections);
}

function render() {
  role.value = activeRole;
  operationResult.hidden = !operation;
  summary.hidden = Boolean(operation) || !report;
  if (operation) {
    hint.hidden = true;
    renderOperation();
    return;
  }
  resultTitle.textContent = report ? 'Report result' : 'Workflow result';
  const canExport = activeRole === 'operator' && !offlineMode;
  const preparing = Boolean(report && (pendingExportId === report.id || report.exportPending));
  hint.hidden = !report || offlineMode || (canExport && !preparing);
  hint.textContent = canExport ? 'Resume the workflow to prepare this CSV.' : 'Switch to Operator to download CSV files.';
  if (!report) {
    caption.textContent = 'Run a workflow to see its result here.';
    return;
  }
  caption.textContent = monthLabel.format(new Date(report.month + '-01'));
  summary.hidden = false;
  revenue.textContent = formatMoney(report.revenueCents, report.currency);
  payments.textContent = count.format(report.paidCount);
  exported.href = `/api/reports/${report.id}.csv`;
  exported.hidden = !canExport || preparing;
}

function renderWorkflow(plan, progress) {
  const label = plan.month ? monthLabel.format(new Date(plan.month + '-01')) : plan.label;
  const actionCount = `${plan.steps.length} ${plan.steps.length === 1 ? 'action' : 'actions'}`;
  const detail = progress
    ? `${progress.completedSteps} of ${plan.steps.length} actions verified`
    : [actionCount, plan.reusesReport && 'Using an existing report', plan.simulatesExportTimeout && 'Timeout simulation on'].filter(Boolean).join(' · ');
  workflowTitle.textContent = progress ? 'Workflow paused' : 'Workflow preview';
  const filters = plan.filters ? searchFilters(plan.filters, plan.currency) : '';
  workflowSummary.textContent = [label, filters, detail].filter(Boolean).join(' · ');
  workflowSteps.replaceChildren(...plan.steps.map((title, index) => {
    const item = document.createElement('li');
    item.textContent = title;
    if (progress && index <= progress.completedSteps) {
      const state = document.createElement('span');
      state.className = 'step-status';
      state.textContent = index < progress.completedSteps ? 'Verified' : 'Next';
      item.append(' ', state);
    }
    return item;
  }));
  runButton.textContent = progress
    ? (progress.nextStep === 'export' ? 'Retry export' : 'Resume workflow')
    : (plan.includesExport ? 'Run and download CSV' : 'Run workflow');
  preview.hidden = false;
}

function restoreWorkflow(progress) {
  savedPause = progress;
  pendingPlan = progress.plan;
  resuming = true;
  resumeBanner.hidden = true;
  operation = undefined;
  if (progress.report) {
    report = progress.report;
    if (progress.plan.includesExport) pendingExportId = report.id;
  }
  render();
  renderWorkflow(progress.plan, progress);
  showMessage(progress.message, true, intentStatus);
}

function resetIntent() {
  clearPlan();
  clearClarification();
  showMessage('', false, intentStatus);
  setBusy(busy);
}

function rememberWorkspace() {
  if (!ready || !workspaceId) return;
  void updateLocalWorkspace(workspaceId, {
    snapshot: customData ? null : { role: activeRole, report, lastResult: operation, defaultMonth },
    ...(customData && { draft: '' }),
  }, true);
}

function rememberDraft() {
  if (customData) return;
  void updateLocalWorkspace(workspaceId, { draft: goal.value });
}

goal.addEventListener('input', () => {
  resetIntent();
  rememberDraft();
});
goal.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    if (!previewButton.disabled) intentForm.requestSubmit(previewButton);
  }
});
restoreButton.addEventListener('click', () => {
  if (!savedPause) return;
  restoreWorkflow(savedPause);
  setBusy(false);
  workflowTitle.focus();
});
simulateTimeout.addEventListener('change', () => {
  if (pendingPlan && !resuming) {
    clearPlan();
    setBusy(false);
    showMessage('Preview the workflow again to apply this demo setting.', false, intentStatus);
  }
});
for (const example of examples) {
  example.addEventListener('click', () => {
    goal.value = customData ? (example.dataset.liveGoal ?? example.dataset.goal)
      : activeRole === 'analyst' ? (example.dataset.analystGoal ?? example.dataset.goal) : example.dataset.goal;
    resetIntent();
    rememberDraft();
    intentForm.requestSubmit(previewButton);
  });
}

intentForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy || !ready || !goal.value.trim()) return;
  const request = {
    goal: goal.value.trim(),
    month: clarificationMonth.value,
    answer: clarificationAnswer.value.trim(),
    simulateTimeout: simulateTimeout.checked,
  };
  clearPlan();
  setBusy(true);
  showMessage('Planning your workflow…', false, intentStatus);
  let nextFocus = previewButton;
  try {
    const result = await call('/plan', 'POST', request);
    if (result.question) {
      const answerField = result.field === 'month' ? clarificationMonth : clarificationAnswer;
      clearClarification();
      clarificationQuestion.textContent = result.question;
      clarificationQuestion.htmlFor = answerField.id;
      const instructions = {
        reference: 'Enter a payment reference or pick an example.',
        plans: 'Enter plan names or pick the example.',
        sales_months: 'Enter two months or pick an example.',
      };
      clarificationHint.textContent = instructions[result.field] ?? 'Pick a month or enter it as YYYY-MM.';
      const choices = result.choices ?? (result.examples ?? []).map((value) => ({ label: value, value }));
      clarificationChoices.hidden = choices.length === 0;
      for (const choice of choices) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'example';
        button.textContent = choice.label;
        button.addEventListener('click', () => {
          answerField.value = choice.value;
          intentForm.requestSubmit(previewButton);
        });
        clarificationChoices.append(button);
      }
      clarification.hidden = false;
      answerField.hidden = false;
      answerField.required = true;
      showMessage('', false, intentStatus);
      nextFocus = answerField;
    } else if (result.unsupported) {
      showMessage(result.unsupported, true, intentStatus);
      nextFocus = goal;
    } else if (result.plan) {
      pendingPlan = result.plan;
      clearClarification();
      renderWorkflow(pendingPlan);
      showMessage('', false, intentStatus);
      nextFocus = workflowTitle;
    } else {
      throw new Error('The workspace could not preview that goal. Try again.');
    }
  } catch (error) {
    showMessage(error.message, true, intentStatus);
  } finally {
    setBusy(false);
    nextFocus.focus();
    void refreshAudit();
  }
});

async function downloadCsv() {
  if (downloading || offlineMode) return;
  const path = exported.getAttribute('href');
  const reportMonth = report?.month;
  if (!path || !reportMonth) return;
  downloading = true;
  exported.setAttribute('aria-disabled', 'true');
  showMessage('Downloading CSV…', false, resultStatus);
  try {
    const response = await fetch(path, { signal: AbortSignal.timeout(8000) });
    if (response.status === 401) {
      void leaveWorkspace(true);
      return;
    }
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.error ?? 'Could not download the CSV. Try again.');
    }
    const file = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = file;
    link.download = `sales-${reportMonth}.csv`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(file), 1000);
    showMessage('CSV download started.', false, resultStatus);
  } catch (error) {
    const message = error.name === 'TimeoutError' ? 'The download took too long. Try Download CSV again.'
      : error instanceof TypeError ? 'Could not connect to download the CSV. Try again.' : error.message;
    showMessage(message, true, resultStatus);
  } finally {
    downloading = false;
    exported.removeAttribute('aria-disabled');
    void refreshAudit();
  }
}

exported.addEventListener('click', (event) => {
  event.preventDefault();
  void downloadCsv();
});

runButton.addEventListener('click', async () => {
  if (!pendingPlan || busy) return;
  const shouldDownload = pendingPlan.includesExport && !resuming;
  showMessage('', false, resultStatus);
  setBusy(true);
  showMessage(resuming ? 'Resuming from the last verified action…' : 'Running your workflow…', false, intentStatus);
  let nextFocus = runButton;
  try {
    const result = await call('/plan/run', 'POST', { id: pendingPlan.id, retry: resuming });
    if (result.retry) {
      restoreWorkflow(result.retry);
      rememberWorkspace();
      return;
    }

    operation = result.kind ? result : undefined;
    if (result.report) report = result.report;
    if (result.report && pendingExportId === report.id) pendingExportId = undefined;
    if (savedPause?.plan.id === pendingPlan.id) savedPause = undefined;
    resumeBanner.hidden = !savedPause;
    renderWorkflow(pendingPlan, { completedSteps: pendingPlan.steps.length });
    workflowTitle.textContent = 'Workflow complete';
    resuming = false;
    render();
    if (result.exportUrl) exported.href = result.exportUrl;
    rememberWorkspace();
    const message = result.exportUrl ? 'Workflow complete. Your CSV is ready to download.'
      : operation ? 'Workflow complete. The result is ready.' : 'Workflow complete. Your report is saved.';
    showMessage(message, false, intentStatus);
    pendingPlan = undefined;
    runButton.hidden = true;
    nextFocus = resultTitle;
    if (shouldDownload && result.exportUrl) await downloadCsv();
  } catch (error) {
    showMessage(error.message, true, intentStatus);
  } finally {
    setBusy(false);
    nextFocus.focus();
    void refreshAudit();
    void refreshLibrary();
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const selected = month.value;
  showMessage('', false, resultStatus);
  setBusy(true);
  showMessage('Generating report…');
  let nextFocus = generate;
  try {
    ({ report } = await call('', 'POST', { month: selected }));
    operation = undefined;
    render();
    rememberWorkspace();
    showMessage(`${caption.textContent} report saved.`);
    nextFocus = resultTitle;
  } catch (error) {
    showMessage(error.message, true);
  } finally {
    setBusy(false);
    nextFocus.focus();
    void refreshAudit();
    void refreshLibrary();
  }
});

role.addEventListener('change', async () => {
  const selected = role.value;
  setBusy(true);
  showMessage('Updating demo role…');
  try {
    ({ role: activeRole } = await call('/session', 'PATCH', { role: selected }));
    if (!preview.hidden && !resuming) {
      clearPlan();
      showMessage('Preview the workflow again for the new role.', false, intentStatus);
    }
    showMessage(activeRole === 'operator' ? 'Operator role active.' : 'Analyst role active.');
    rememberWorkspace();
  } catch (error) {
    showMessage(error.message, true);
  } finally {
    render();
    setBusy(false);
    role.focus();
    void refreshAudit();
  }
});

const auditTitles = {
  'workflow.preview': 'Workflow preview',
  'workflow.run': 'Workflow execution',
  'report.generate': 'Generate report',
  'report.calculate': 'Calculate sales totals',
  'report.save': 'Save report',
  'report.export': 'Prepare CSV download',
  'setup.import': 'Data imported',
  'report.download': 'Download CSV',
  'payment.search_payments': 'Payments searched',
  'payment.lookup': 'Look up payment',
  'payment.explain': 'Explain payment outcome',
  'comparison.compare': 'Compare catalog plans',
  'comparison.compare_sales': 'Compare monthly sales',
  'role.change': 'Change demo role',
};
const auditDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium' });
let auditRequest = 0;
let libraryRequest = 0;
let libraryCursor;
let libraryFilterValue = '';

async function refreshLibrary(append = false) {
  if (!library.open) return;
  const sequence = ++libraryRequest;
  if (!ready) {
    libraryEntries.replaceChildren();
    olderReports.hidden = true;
    showMessage('Reconnect to view saved reports.', false, libraryStatus);
    return;
  }
  const params = new URLSearchParams();
  if (libraryFilterValue) params.set('month', libraryFilterValue);
  if (append && libraryCursor) params.set('before', libraryCursor);
  if (!append) {
    libraryCursor = undefined;
    libraryEntries.replaceChildren();
    olderReports.hidden = true;
  }
  olderReports.disabled = true;
  showMessage('Loading saved reports…', false, libraryStatus);
  try {
    const result = await call('/library?' + params);
    if (sequence !== libraryRequest) return;
    for (const entry of result.reports) {
      const item = document.createElement('li');
      const details = document.createElement('div');
      const title = document.createElement('strong');
      const displayMonth = monthLabel.format(new Date(entry.month + '-01'));
      title.textContent = displayMonth;
      const values = document.createElement('p');
      values.textContent = `${formatMoney(entry.revenueCents, entry.currency)} · ${count.format(entry.paidCount)} successful payments`;
      details.append(title, values);
      const saved = document.createElement('p');
      saved.className = 'hint';
      saved.textContent = [entry.savedAt && auditDate.format(new Date(entry.savedAt)), entry.exportPending && 'Export paused']
        .filter(Boolean).join(' · ');
      if (saved.textContent) details.append(saved);
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'example';
      open.textContent = 'Open report';
      open.setAttribute('aria-label', `Open ${displayMonth} report, ${values.textContent}${saved.textContent ? ', ' + saved.textContent : ''}`);
      open.addEventListener('click', () => {
        if (!ready || busy) return;
        report = entry;
        operation = undefined;
        showMessage('', false, resultStatus);
        render();
        rememberWorkspace();
        resultTitle.focus();
      });
      item.append(details, open);
      libraryEntries.append(item);
    }
    libraryCursor = result.next;
    olderReports.hidden = !libraryCursor;
    showMessage(libraryEntries.children.length ? '' : 'No saved reports for this view.', false, libraryStatus);
  } catch (error) {
    if (sequence === libraryRequest) showMessage(error.message, true, libraryStatus);
  } finally {
    if (sequence === libraryRequest) olderReports.disabled = false;
  }
}

async function refreshAudit() {
  if (!auditPanel.open) return;
  if (offlineMode) {
    auditEvents.replaceChildren();
    showMessage('Reconnect to view activity history.', false, auditStatus);
    return;
  }
  const sequence = ++auditRequest;
  try {
    const { events } = await call('/audit');
    if (sequence !== auditRequest) return;
    showMessage(events.length ? '' : 'No workflow activity yet.', false, auditStatus);
    const current = Array.from(auditEvents.children);
    if (current.length === events.length && events.every((event, i) => current[i].dataset.eventId === String(event.id))) {
      return;
    }
    const existing = new Map(current.map((item) => [item.dataset.eventId, item]));
    auditEvents.replaceChildren(...events.map((event) => {
      const id = String(event.id);
      if (existing.has(id)) return existing.get(id);
      const item = document.createElement('li');
      item.dataset.eventId = id;
      const header = document.createElement('div');
      header.className = 'audit-row';
      const title = document.createElement('strong');
      title.textContent = auditTitles[event.action] ?? event.action;
      const status = document.createElement('span');
      status.className = 'audit-outcome';
      status.dataset.outcome = event.outcome;
      status.textContent = event.outcome === 'verified' ? 'Verified' : event.outcome === 'denied' ? 'Denied' : 'Failed';
      const detail = document.createElement('p');
      detail.textContent = event.detail;
      const time = document.createElement('time');
      time.dateTime = event.occurredAt;
      const actor = event.role === 'operator' ? 'Operator' : 'Analyst';
      time.textContent = `${auditDate.format(new Date(event.occurredAt))} · ${actor}`;
      header.append(title, status);
      item.append(header, detail, time);
      return item;
    }));
  } catch {
    if (sequence === auditRequest) showMessage('Could not load activity. Select Refresh history to try again.', true, auditStatus);
  }
}

document.querySelector('a[href="#manual-report"]').addEventListener('click', (event) => {
  event.preventDefault();
  document.querySelector('#form-title').focus({ preventScroll: true });
  document.querySelector('#manual-report').scrollIntoView({ block: 'start' });
});

for (const [link, panel] of [['#activity-link', auditPanel], ['#library-link', library]]) {
  document.querySelector(link).addEventListener('click', (event) => {
    event.preventDefault();
    panel.open = true;
    panel.querySelector('summary').focus({ preventScroll: true });
    panel.scrollIntoView({ block: 'start' });
  });
}

library.addEventListener('toggle', () => void refreshLibrary());
libraryFilter.addEventListener('submit', (event) => {
  event.preventDefault();
  libraryFilterValue = libraryMonth.value;
  void refreshLibrary();
});
clearLibraryFilter.addEventListener('click', () => {
  libraryMonth.value = '';
  libraryFilterValue = '';
  void refreshLibrary();
});
olderReports.addEventListener('click', () => void refreshLibrary(true));

auditPanel.addEventListener('toggle', () => void refreshAudit());
document.querySelector('#audit-refresh').addEventListener('click', () => void refreshAudit());

async function loadWorkspace() {
  if (busy || leavingWorkspace) return;
  const wasReconnecting = !reconnect.hidden;
  const local = readLocalWorkspace();
  setBusy(true);
  reconnect.disabled = true;
  showMessage('Connecting to the workspace…', false, intentStatus);
  try {
    const workspace = await call();
    if (!workspace.role || !workspace.defaultMonth || !workspace.workspaceId || !workspace.account) {
      throw new Error('Unexpected workspace response.');
    }
    const saved = await local;
    if (workspaceId !== workspace.workspaceId) {
      goal.value = saved?.workspaceId === workspace.workspaceId ? (saved.draft ?? '') : '';
    }
    workspaceId = workspace.workspaceId;
    defaultMonth = workspace.defaultMonth;
    activeRole = workspace.role;
    customData = workspace.customData;
    accountContext.textContent = [workspace.account.name, workspace.account.company].join(' · ');
    accountContext.hidden = false;
    if (!signingOut) signOut.disabled = false;
    document.querySelector('.role-control').hidden = customData;
    document.querySelector('#demo-options').hidden = customData;
    if (customData) simulateTimeout.checked = false;
    const source = document.querySelector('#data-source');
    source.textContent = customData ? 'Your workspace data' : 'Demo data · Add your own in Setup';
    source.hidden = false;
    report = workspace.report;
    operation = workspace.lastResult;
    month.value = report?.month ?? defaultMonth;
    ready = true;
    offlineMode = false;
    reconnect.hidden = true;
    localStatus.hidden = true;
    savedPause = undefined;
    pendingExportId = undefined;
    clearPlan();
    if (workspace.retry) restoreWorkflow(workspace.retry);
    else {
      render();
      showMessage('', false, intentStatus);
    }
    rememberWorkspace();
    void refreshAudit();
    void refreshLibrary();
  } catch {
    if (leavingWorkspace) return;
    ready = false;
    const saved = await local;
    offlineMode = Boolean(workspaceId && saved?.workspaceId === workspaceId && saved?.snapshot);
    if (offlineMode) {
      if (workspaceId !== saved.workspaceId) goal.value = saved.draft ?? '';
      workspaceId = saved.workspaceId;
      ({ role: activeRole, report, lastResult: operation, defaultMonth } = saved.snapshot);
      month.value = report?.month ?? defaultMonth;
      localStatus.textContent = 'Offline view. You can edit your goal and view the last saved result. Reconnect to preview, run, or export.';
      localStatus.hidden = false;
      showMessage('', false, intentStatus);
      render();
      void refreshAudit();
      void refreshLibrary();
    } else {
      showMessage('Could not connect to the workspace. Check the local server, then reconnect.', true, intentStatus);
    }
    reconnect.hidden = false;
  } finally {
    setBusy(false);
    reconnect.disabled = false;
    if (wasReconnecting && ready) goal.focus();
  }
}

reconnect.addEventListener('click', () => void loadWorkspace());
window.addEventListener('online', () => { if (offlineMode) void loadWorkspace(); });
window.addEventListener('offline', () => { if (ready) void loadWorkspace(); });
if ('serviceWorker' in navigator) void navigator.serviceWorker.register('/sw.js').catch(() => {});

const setupDialog = document.querySelector('#setup-dialog');
const setupSource = document.querySelector('#setup-source');
const setupStatus = document.querySelector('#setup-status');
const setupProvider = document.querySelector('#setup-provider');
const providerDescription = document.querySelector('#provider-description');
const providerForm = document.querySelector('#provider-import');
const providerKey = document.querySelector('#provider-key');
const providerSecret = document.querySelector('#provider-secret');
const providerButton = document.querySelector('#connect-provider');
const paypalMode = document.querySelector('#paypal-mode');
const providerNames = { razorpay: 'Razorpay', paypal: 'PayPal', stripe: 'Stripe' };
const stripeButton = document.querySelector('#connect-stripe');
const setupForm = document.querySelector('#setup-import');
const setupDataset = document.querySelector('#setup-dataset');
const setupCurrency = document.querySelector('#setup-currency');
const setupFile = document.querySelector('#setup-file');
const setupFileHint = document.querySelector('#setup-file-hint');
const importDataset = document.querySelector('#import-dataset');
const templateButton = document.querySelector('#download-template');

const datasetTemplates = {
  payments: {
    header: 'reference,occurred_on,customer,amount_cents,status,processor_code',
    hint: 'Use YYYY-MM-DD dates, whole minor units (1250 means 12.50) and paid, declined, or pending.',
  },
  plans: {
    header: 'id,name,monthly_price_cents,included_seats,monthly_order_limit,support',
    hint: 'Provide two or more plans. Enter prices in whole minor units (1250 means 12.50).',
  },
  'profit-loss': {
    header: 'month,net_sales_cents,cost_of_goods_cents,operating_expenses_cents',
    hint: 'Use YYYY-MM and whole minor units. Enter net sales and costs from your accounting report.',
  },
};

let setupBusy = false;
let setupState;

function renderSetup() {
  const template = datasetTemplates[setupDataset.value];
  setupFileHint.textContent = template.hint;
  setupCurrency.disabled = setupBusy || Boolean(setupState?.custom);
  setupDataset.disabled = setupBusy;
  setupFile.disabled = setupBusy;
  importDataset.disabled = setupBusy || !setupState || !setupFile.files.length;
  const provider = setupProvider.value;
  const name = providerNames[provider];
  const stripe = provider === 'stripe';
  const credentialsAvailable = setupState?.providerCredentialsAvailable;
  setupProvider.disabled = setupBusy || !setupState;
  stripeButton.hidden = !stripe;
  stripeButton.disabled = setupBusy || !setupState?.stripeAvailable;
  providerForm.hidden = stripe || !credentialsAvailable;
  document.querySelector('#provider-mode').hidden = provider !== 'paypal';
  document.querySelector('#provider-key-label').textContent = provider === 'paypal' ? 'Client ID' : 'Key ID';
  document.querySelector('#provider-secret-label').textContent = provider === 'paypal' ? 'Client secret' : 'Key secret';
  for (const field of [providerKey, providerSecret, paypalMode, providerButton]) field.disabled = setupBusy;
  providerForm.setAttribute('aria-busy', String(setupBusy));
  setupForm.setAttribute('aria-busy', String(setupBusy));
  if (!setupState) return;
  const { custom, currency, counts, paymentSource, paymentSince, stripeAvailable } = setupState;
  if (custom) setupCurrency.value = currency;
  setupSource.textContent = custom
    ? [currency, `${count.format(counts.payments)} payments`, `${counts.plans} plans`,
      `${counts['profit-loss']} monthly P&L rows`, paymentSource, paymentSince && `since ${paymentSince}`]
      .filter(Boolean).join(' · ')
    : 'The workspace is using demo data.';
  const usingProvider = paymentSource?.startsWith(name);
  stripeButton.textContent = usingProvider ? 'Refresh from Stripe' : 'Connect Stripe';
  providerButton.textContent = usingProvider ? `Refresh from ${name}` : `Import from ${name}`;
  if (stripe && !stripeAvailable) {
    providerDescription.textContent = 'Stripe is unavailable on this server. Choose another provider or import a CSV.';
  } else if (!stripe && !credentialsAvailable) {
    providerDescription.textContent = 'Open this page over HTTPS or on your local computer to import with provider credentials.';
  } else if (provider === 'paypal') {
    providerDescription.textContent = 'Enable Transaction Search on your PayPal REST app. This replaces the current payment dataset.';
  } else if (provider === 'razorpay') {
    providerDescription.textContent = 'Use an API key from your Razorpay dashboard. This replaces the current payment dataset.';
  } else {
    providerDescription.textContent = 'Import charges from this month and the previous three months. This replaces the payment dataset.';
  }
}

async function refreshSetup() {
  setupState = await call('/setup');
  const active = setupState.paymentSource?.toLowerCase().split(' ')[0];
  if (active && providerNames[active]) setupProvider.value = active;
  renderSetup();
}

async function setupAction(progress, action) {
  if (setupBusy) return;
  setupBusy = true;
  renderSetup();
  showMessage(progress, false, setupStatus);
  try {
    await action();
  } catch (error) {
    showMessage(error.message, true, setupStatus);
  } finally {
    setupBusy = false;
    renderSetup();
  }
}

openSetup.addEventListener('click', () => {
  setupDialog.showModal();
  void setupAction('Loading your data sources…', async () => {
    await refreshSetup();
    showMessage('', false, setupStatus);
  });
});
setupDataset.addEventListener('change', () => {
  setupFile.value = '';
  showMessage('', false, setupStatus);
  renderSetup();
});
setupFile.addEventListener('change', renderSetup);

templateButton.addEventListener('click', () => {
  const { header } = datasetTemplates[setupDataset.value];
  const url = URL.createObjectURL(new Blob([header, '\r\n'], { type: 'text/csv' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `webintentos-${setupDataset.value}-template.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

setupForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const file = setupFile.files[0];
  if (!file) return;
  const kind = setupDataset.value;
  const form = new FormData();
  form.set('file', file);
  form.set('currency', setupCurrency.value);
  void setupAction('Validating and importing your CSV…', async () => {
    setupState = await call(`/setup/import/${kind}`, 'POST', form, 30000);
    setupFile.value = '';
    await loadWorkspace();
    showMessage(`Imported ${count.format(setupState.counts[kind])} ${setupState.counts[kind] === 1 ? 'row' : 'rows'}. Close Setup to run a workflow.`, false, setupStatus);
  });
});

function clearProviderKeys() {
  providerKey.value = '';
  providerSecret.value = '';
}

setupProvider.addEventListener('change', () => {
  clearProviderKeys();
  showMessage('', false, setupStatus);
  renderSetup();
});
setupDialog.addEventListener('close', clearProviderKeys);
providerForm.addEventListener('submit', (event) => {
  event.preventDefault();
  if (setupBusy) return;
  const provider = setupProvider.value;
  const name = providerNames[provider];
  const body = { key: providerKey.value.trim(), secret: providerSecret.value.trim(), mode: paypalMode.value };
  clearProviderKeys();
  void setupAction(`Importing ${name} payments from this month and the previous three months…`, async () => {
    setupState = await call(`/setup/providers/${provider}/import`, 'POST', body, 35000);
    await loadWorkspace();
    const imported = setupState.counts.payments;
    const noun = imported === 1 ? 'payment' : 'payments';
    showMessage(`Imported ${count.format(imported)} ${noun} from ${setupState.paymentSource}.`, false, setupStatus);
  });
});

stripeButton.addEventListener('click', () => {
  void setupAction('Opening Stripe to authorize access…', async () => {
    const { url } = await call('/setup/stripe/start', 'POST', {});
    window.location.assign(url);
  });
});

async function handleStripeReturn() {
  const url = new URL(window.location.href);
  const state = url.searchParams.get('state');
  const code = url.searchParams.get('code');
  const denied = url.searchParams.has('error');
  if (!state || (!code && !denied)) return;
  for (const key of ['state', 'code', 'error', 'error_description']) url.searchParams.delete(key);
  history.replaceState(null, '', url);
  if (!setupDialog.open) setupDialog.showModal();
  await setupAction('Authorizing Stripe and importing charges…', async () => {
    await refreshSetup();
    if (denied) {
      showMessage('Stripe authorization was canceled. You can try again or upload a CSV.', true, setupStatus);
      return;
    }
    setupState = await call('/setup/stripe/finish', 'POST', { state, code }, 35000);
    await loadWorkspace();
    showMessage(`Imported ${count.format(setupState.counts.payments)} Stripe charges. Close Setup to run a workflow.`, false, setupStatus);
  });
}

void loadWorkspace().then(handleStripeReturn);
