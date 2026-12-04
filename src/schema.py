# Schema versions are shared with the original WebIntentOS SQLite file.
MIGRATIONS = (
    """CREATE TABLE payments (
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
    """,
    """CREATE TABLE demo_sessions (
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('operator', 'analyst'))
  ) STRICT;

  CREATE TABLE sales_reports (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES demo_sessions(id),
    month TEXT NOT NULL,
    paid_count INTEGER NOT NULL CHECK (paid_count >= 0),
    revenue_cents INTEGER NOT NULL CHECK (revenue_cents >= 0)
  ) STRICT;

  CREATE INDEX reports_session ON sales_reports (session_id);
    """,
    """CREATE TABLE report_plans (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES demo_sessions(id),
    month TEXT NOT NULL,
    steps TEXT NOT NULL,
    source_report_id TEXT REFERENCES sales_reports(id),
    result_report_id TEXT REFERENCES sales_reports(id)
  ) STRICT;
    """,
    """CREATE TABLE audit_events (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES demo_sessions(id),
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('verified', 'denied', 'failed')),
    detail TEXT NOT NULL,
    plan_id TEXT,
    report_id TEXT,
    occurred_at TEXT NOT NULL
  ) STRICT;

  CREATE INDEX audit_events_session ON audit_events (session_id, id DESC);
    """,
    """ALTER TABLE report_plans ADD COLUMN next_step INTEGER NOT NULL DEFAULT 0;
  ALTER TABLE report_plans ADD COLUMN calculated_totals TEXT;
  ALTER TABLE report_plans ADD COLUMN export_csv TEXT;
  ALTER TABLE report_plans ADD COLUMN timeout_state TEXT NOT NULL DEFAULT 'off'
    CHECK (timeout_state IN ('off', 'armed', 'triggered'));

  UPDATE report_plans SET next_step = json_array_length(steps) WHERE result_report_id IS NOT NULL;
  CREATE INDEX plans_result_report ON report_plans (result_report_id);
    """,
    """ALTER TABLE report_plans ADD COLUMN kind TEXT NOT NULL DEFAULT 'report'
    CHECK (kind IN ('report', 'payment', 'comparison'));
  ALTER TABLE report_plans ADD COLUMN input_json TEXT;
  ALTER TABLE report_plans ADD COLUMN output_json TEXT;
    """,
    """CREATE INDEX reports_session_month ON sales_reports (session_id, month);
    CREATE INDEX audit_report_saved ON audit_events (session_id, report_id, id DESC)
      WHERE action = 'report.save' AND outcome = 'verified';
    CREATE INDEX plans_session_unfinished ON report_plans (session_id)
      WHERE next_step < json_array_length(steps) AND (next_step > 0 OR timeout_state = 'triggered');
    """,
    """CREATE TABLE workspace_data (
    session_id TEXT PRIMARY KEY REFERENCES demo_sessions(id),
    revision INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    payment_source TEXT,
    payment_since TEXT,
    updated_at TEXT
  ) STRICT;

  CREATE TABLE workspace_payments (
    session_id TEXT NOT NULL REFERENCES workspace_data(session_id),
    reference TEXT NOT NULL,
    occurred_on TEXT NOT NULL,
    customer TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL CHECK (status IN ('paid', 'declined', 'pending')),
    processor_code TEXT,
    PRIMARY KEY (session_id, reference)
  ) STRICT;
  CREATE INDEX workspace_payments_by_month ON workspace_payments (session_id, occurred_on, status);

  CREATE TABLE workspace_products (
    session_id TEXT NOT NULL REFERENCES workspace_data(session_id),
    id TEXT NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    monthly_price_cents INTEGER NOT NULL,
    included_seats INTEGER NOT NULL,
    monthly_order_limit INTEGER NOT NULL,
    support TEXT NOT NULL,
    PRIMARY KEY (session_id, id),
    UNIQUE (session_id, name)
  ) STRICT;

  CREATE TABLE workspace_finances (
    session_id TEXT NOT NULL REFERENCES workspace_data(session_id),
    month TEXT NOT NULL,
    net_sales_cents INTEGER NOT NULL,
    cost_of_goods_cents INTEGER NOT NULL,
    operating_expenses_cents INTEGER NOT NULL,
    PRIMARY KEY (session_id, month)
  ) STRICT;

  CREATE TABLE stripe_authorizations (
    session_id TEXT PRIMARY KEY REFERENCES demo_sessions(id),
    state_digest TEXT NOT NULL,
    expires_at INTEGER NOT NULL
  ) STRICT;

  ALTER TABLE sales_reports ADD COLUMN data_version INTEGER NOT NULL DEFAULT 0;
  ALTER TABLE sales_reports ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD';
  ALTER TABLE report_plans ADD COLUMN data_version INTEGER NOT NULL DEFAULT 0;
  CREATE INDEX reports_data_version ON sales_reports (session_id, data_version, month);
    """,
    """CREATE TABLE accounts (
    workspace_id TEXT PRIMARY KEY REFERENCES demo_sessions(id),
    name TEXT NOT NULL,
    company TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    phone TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL
  ) STRICT;

  CREATE TABLE username_nodes (
    username TEXT PRIMARY KEY COLLATE NOCASE,
    workspace_id TEXT NOT NULL UNIQUE REFERENCES accounts(workspace_id),
    next_username TEXT COLLATE NOCASE UNIQUE REFERENCES username_nodes(username),
    CHECK (next_username IS NULL OR next_username <> username)
  ) STRICT;

  CREATE TABLE username_list (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    head_username TEXT REFERENCES username_nodes(username),
    tail_username TEXT REFERENCES username_nodes(username),
    CHECK ((head_username IS NULL) = (tail_username IS NULL))
  ) STRICT;

  INSERT INTO username_list (id) VALUES (1);

  CREATE TABLE login_sessions (
    token_hash TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES accounts(workspace_id),
    expires_at INTEGER NOT NULL
  ) STRICT;
  CREATE INDEX login_sessions_expiry ON login_sessions (expires_at);

  CREATE TABLE auth_attempts (
    bucket TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
  ) STRICT;
  CREATE INDEX auth_attempts_expiry ON auth_attempts (expires_at);
    """,
)
