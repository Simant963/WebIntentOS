import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openDatabase } from './database.js';

const assets = new Map([
  ['/', ['index.html', 'text/html']],
  ['/style.css', ['style.css', 'text/css']],
  ['/app.js', ['app.js', 'text/javascript']],
]);

function send(response, status, type, body) {
  response.writeHead(status, {
    'Content-Type': `${type}; charset=utf-8`,
    'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    'Cache-Control': 'no-store',
  });
  response.end(body);
}

export function createApp(db) {
  return createServer((request, response) => {
    const pathname = request.url.split('?', 1)[0];
    if (request.method !== 'GET') {
      response.setHeader('Allow', 'GET');
      return send(response, 405, 'application/json', JSON.stringify({ error: 'Method not allowed' }));
    }

    if (pathname === '/api/health') {
      try {
        db.prepare('SELECT 1 FROM payments LIMIT 1').get();
        db.prepare('SELECT 1 FROM products LIMIT 1').get();
        return send(response, 200, 'application/json', JSON.stringify({ status: 'ready', database: 'connected' }));
      } catch {
        return send(response, 503, 'application/json', JSON.stringify({ status: 'unavailable', database: 'unavailable' }));
      }
    }

    const asset = assets.get(pathname);
    if (asset) {
      const [filename, type] = asset;
      try {
        const contents = readFileSync(new URL(`../public/${filename}`, import.meta.url));
        return send(response, 200, type, contents);
      } catch (error) {
        console.error(error.message);
        return send(response, 500, 'text/plain', 'The page could not load.');
      }
    }

    return send(response, 404, 'application/json', JSON.stringify({ error: 'Not found' }));
  });
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const databasePath = process.env.INTENT_DATABASE ?? fileURLToPath(new URL('../data/webintentos.sqlite', import.meta.url));
  const db = openDatabase(databasePath);
  const server = createApp(db);
  const port = Number(process.env.PORT ?? 3000);
  server.on('close', () => db.close());
  server.listen(port, '127.0.0.1', () => {
    console.log(`WebIntentOS is ready at http://127.0.0.1:${server.address().port}`);
  });
}
