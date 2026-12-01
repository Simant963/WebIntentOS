const status = document.querySelector('#workspace-status');

try {
  const response = await fetch('/api/health', { signal: AbortSignal.timeout(5000) });
  if (!response.ok) throw new Error('Workspace unavailable');
  const health = await response.json();
  status.textContent = health.status === 'ready' ? 'Workspace connected.' : 'Workspace unavailable.';
} catch {
  status.textContent = 'Could not connect to the workspace. Check that the server is running and refresh.';
}
