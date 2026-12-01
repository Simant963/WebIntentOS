# WebIntentOS

WebIntentOS is a Web Development entry for SNH’26 problem SNH-WD-05. The [development plan](preperation.md) tracks the eight build steps.

## Run locally

Use Node.js 24 or newer. The project uses Node’s built-in HTTP server and SQLite API, so setup requires no package installation.

```sh
npm start
```

Open [http://127.0.0.1:3000](http://127.0.0.1:3000). The first launch creates `data/webintentos.sqlite`. Run `npm test` to verify the frontend routes, database connection, fixtures, and persistence.

## Synthetic test data

- November 2026 has four successful payments totaling **$459.00**. The fixtures include declined and pending payments, plus successful payments outside the reporting period.
- `PAY-1042` was declined due to insufficient funds. `PAY-1086` required authentication.
- The catalog contains Starter, Growth, and Scale.

The setup was developed with Codex assistance. All commerce records are synthetic.
