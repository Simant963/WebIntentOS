import { mkdirSync } from 'node:fs';
import { dirname } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const schemaVersion = 1;

const schema = `
  CREATE TABLE payments (
    reference TEXT PRIMARY KEY,
    occurred_on TEXT NOT NULL,
    customer TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL CHECK (status IN ('paid', 'declined', 'pending')),
    processor_code TEXT,
    CHECK ((status = 'declined') = (processor_code IS NOT NULL))
  ) STRICT;

  CREATE INDEX payments_status_date ON payments (status, occurred_on);

  CREATE TABLE products (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    monthly_price_cents INTEGER NOT NULL CHECK (monthly_price_cents >= 0),
    included_seats INTEGER NOT NULL CHECK (included_seats > 0),
    monthly_order_limit INTEGER NOT NULL CHECK (monthly_order_limit > 0),
    support TEXT NOT NULL
  ) STRICT;
`;

function seed(db) {
  db.exec(`
    INSERT INTO payments VALUES
      ('PAY-1001', '2026-10-31', 'Cedar Studio',  6000, 'paid',     NULL),
      ('PAY-1012', '2026-11-01', 'Cedar Studio', 12500, 'paid',     NULL),
      ('PAY-1024', '2026-11-08', 'Harbor Goods',  7500, 'paid',     NULL),
      ('PAY-1042', '2026-11-12', 'Harbor Goods', 12900, 'declined', 'insufficient_funds'),
      ('PAY-1059', '2026-11-17', 'Juniper Lab',  21000, 'paid',     NULL),
      ('PAY-1086', '2026-11-21', 'Cedar Studio',  7900, 'declined', 'authentication_required'),
      ('PAY-1090', '2026-11-28', 'Juniper Lab',   3200, 'pending',  NULL),
      ('PAY-1103', '2026-11-30', 'Harbor Goods',  4900, 'paid',     NULL),
      ('PAY-1110', '2026-12-01', 'Juniper Lab',  10000, 'paid',     NULL),
      ('PAY-1120', '2026-12-04', 'Cedar Studio',  8300, 'paid',     NULL);

    INSERT INTO products VALUES
      ('starter', 'Starter', 1900,  3,   500, 'Email'),
      ('growth',  'Growth',  4900, 15,  5000, 'Priority email'),
      ('scale',   'Scale',   9900, 50, 25000, 'Dedicated support');
  `);
}

export function openDatabase(filename) {
  if (filename !== ':memory:') mkdirSync(dirname(filename), { recursive: true });
  const db = new DatabaseSync(filename);
  try {
    db.exec('PRAGMA busy_timeout = 5000; PRAGMA journal_mode = WAL; BEGIN IMMEDIATE');
    const { user_version: version } = db.prepare('PRAGMA user_version').get();
    if (version === 0) {
      db.exec(schema);
      seed(db);
      db.exec(`PRAGMA user_version = ${schemaVersion}`);
    } else if (version !== schemaVersion) {
      throw new Error(`Unsupported database schema version ${version}.`);
    }
    db.exec('COMMIT');
    return db;
  } catch (error) {
    db.close();
    throw error;
  }
}
