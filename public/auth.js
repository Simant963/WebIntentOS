const forms = {
  login: document.querySelector('#login-form'),
  register: document.querySelector('#register-form'),
};
const title = document.querySelector('#auth-title');
const description = document.querySelector('#auth-description');
const expired = document.querySelector('#auth-expired');
let submitting = false;

const currentUrl = new URL(location.href);
if (currentUrl.searchParams.has('expired')) {
  expired.hidden = false;
  currentUrl.searchParams.delete('expired');
  history.replaceState(null, '', currentUrl);
}

async function restoreStripeReturn() {
  const query = currentUrl.searchParams;
  if (!query.has('state') || (!query.has('code') && !query.has('error'))) return;
  // A cross-site return omits the Strict cookie until this document makes a same-origin request.
  const response = await fetch('/api/auth/session', { signal: AbortSignal.timeout(8000) }).catch(() => null);
  if (response?.ok) {
    location.replace(currentUrl);
    return;
  }
  for (const key of ['state', 'code', 'error', 'error_description']) query.delete(key);
  history.replaceState(null, '', currentUrl);
  expired.hidden = false;
}

void restoreStripeReturn();

function clearError(form) {
  const status = form.querySelector('.auth-feedback');
  status.textContent = '';
  status.classList.remove('error');
  for (const input of form.querySelectorAll('[aria-invalid]')) {
    input.removeAttribute('aria-invalid');
    if (input.dataset.previousDescription) {
      input.setAttribute('aria-describedby', input.dataset.previousDescription);
    } else {
      input.removeAttribute('aria-describedby');
    }
    delete input.dataset.previousDescription;
  }
}

function showError(form, message, field) {
  const status = form.querySelector('.auth-feedback');
  status.textContent = message;
  status.classList.add('error');
  const input = field && form.elements.namedItem(field);
  if (input instanceof HTMLInputElement) {
    input.dataset.previousDescription = input.getAttribute('aria-describedby') ?? '';
    input.setAttribute('aria-describedby', [input.dataset.previousDescription, status.id].filter(Boolean).join(' '));
    input.setAttribute('aria-invalid', 'true');
    input.focus();
  }
}

for (const toggle of document.querySelectorAll('[data-mode]')) {
  toggle.addEventListener('click', () => {
    if (submitting) return;
    const mode = toggle.dataset.mode;
    for (const [name, form] of Object.entries(forms)) {
      form.hidden = name !== mode;
      clearError(form);
      if (form.hidden) {
        for (const input of form.querySelectorAll('[autocomplete$="password"]')) input.value = '';
      }
    }
    expired.hidden = true;
    title.textContent = mode === 'login' ? 'Sign in' : 'Create an account';
    description.textContent = mode === 'login'
      ? 'Use your username and password to open your workspace.'
      : 'All fields are required. You can use the same account in another browser.';
    title.focus();
  });
}

for (const reveal of document.querySelectorAll('[data-passwords]')) {
  reveal.addEventListener('click', () => {
    const fields = reveal.dataset.passwords.split(' ').map((id) => document.getElementById(id));
    const showing = fields[0].type === 'password';
    for (const field of fields) field.type = showing ? 'text' : 'password';
    const label = fields.length > 1 ? 'passwords' : 'password';
    reveal.setAttribute('aria-label', (showing ? 'Hide ' : 'Show ') + label);
    reveal.textContent = fields.length > 1 ? (showing ? 'Hide passwords' : 'Show passwords') : (showing ? 'Hide' : 'Show');
  });
}

for (const [mode, form] of Object.entries(forms)) {
  form.addEventListener('input', () => clearError(form));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submitting) return;
    clearError(form);
    expired.hidden = true;

    const values = Object.fromEntries(new FormData(form));
    if (mode === 'register' && values.password !== values.confirmPassword) {
      showError(form, 'The passwords must match.', 'confirmPassword');
      return;
    }
    const submit = form.querySelector('button[type="submit"]');
    const status = form.querySelector('.auth-feedback');
    const buttons = form.querySelectorAll('button');
    submitting = true;
    form.setAttribute('aria-busy', 'true');
    for (const button of buttons) button.disabled = true;
    status.textContent = mode === 'login' ? 'Signing in...' : 'Creating your account...';
    try {
      const response = await fetch('/api/auth/' + mode, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(values),
        signal: AbortSignal.timeout(10000),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.signedIn) {
        showError(form, result.error ?? 'Could not sign in. Try again.', result.field);
        return;
      }
      if ('BroadcastChannel' in window) {
        const channel = new BroadcastChannel('webintentos-session');
        channel.postMessage('signed-in');
        channel.close();
      }
      location.replace('/');
    } catch {
      showError(form, 'Could not reach the workspace. Check the connection and try again.');
    } finally {
      submitting = false;
      form.setAttribute('aria-busy', 'false');
      for (const button of buttons) button.disabled = false;
      if (!status.classList.contains('error')) submit.disabled = true;
    }
  });
}
