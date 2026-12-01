import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtempSync, rmSync, rmdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { openDatabase } from '../src/database.js';
import { createApp } from '../src/server.js';

test('fixture results stay deterministic and database changes survive reopening', (t) => {
  const directory = mkdtempSync(join(tmpdir(), 'webintentos-test-'));
  const filename = join(directory, 'workspace.sqlite');
  t.after(() => {
    rmSync(filename, { force: true });
    rmdirSync(directory);
  });

  let db = openDatabase(filename);
  try {
    const totals = db.prepare(`
      SELECT COUNT(*) AS payments, SUM(amount_cents) AS revenue
      FROM payments WHERE status = 'paid' AND occurred_on >= '2026-11-01' AND occurred_on < '2026-12-01'
    `).get();
    assert.deepEqual({ ...totals }, { payments: 4, revenue: 45_900 });
    assert.equal(db.prepare("SELECT processor_code FROM payments WHERE reference = 'PAY-1042'").get().processor_code, 'insufficient_funds');
    assert.deepEqual(db.prepare('SELECT id FROM products ORDER BY monthly_price_cents').all().map(({ id }) => id), ['starter', 'growth', 'scale']);
    db.exec("UPDATE products SET support = 'Help desk' WHERE id = 'starter'");
  } finally {
    db.close();
  }

  db = openDatabase(filename);
  try {
    assert.equal(db.prepare('SELECT count(*) AS count FROM payments').get().count, 10);
    assert.equal(db.prepare('SELECT count(*) AS count FROM products').get().count, 3);
    assert.equal(db.prepare("SELECT support FROM products WHERE id = 'starter'").get().support, 'Help desk');
  } finally {
    db.close();
  }
});

test('the local server serves the frontend and reports a live database', async (t) => {
  const db = openDatabase(':memory:');
  const server = createApp(db);
  t.after(async () => {
    try {
      if (server.listening) await new Promise((resolve) => server.close(resolve));
    } finally {
      db.close();
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const address = `http://127.0.0.1:${server.address().port}`;

  const [page, css, script, health] = await Promise.all(
    ['/', '/style.css', '/app.js', '/api/health'].map((path) => fetch(`${address}${path}`)),
  );
  assert.match(await page.text(), /<h1>WebIntentOS<\/h1>/);
  assert.match(css.headers.get('content-type'), /^text\/css/);
  assert.match(script.headers.get('content-type'), /^text\/javascript/);
  await Promise.all([css.text(), script.text()]);
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { status: 'ready', database: 'connected' });
});
