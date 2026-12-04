# WebIntentOS

WebIntentOS is a Web Development entry for SNH’26 problem SNH-WD-05, Intent-Based Web Navigation. Commerce operations staff often know which result they need before they know where to find it in a dashboard. The workspace lets them state a goal, review the shortest permitted plan, and run it against the demo’s records. It covers monthly sales reporting, month-to-month sales comparisons, payment investigation, and product plan comparisons. The [development plan](preperation.md) tracks the eight build steps.

New to the workspace? Start with the [user guide](guide.md).

## Run locally

Use Python 3.12 or newer. On Windows PowerShell, run these commands from the project directory.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

With the virtual environment active, start the app with `python app.py`. You can also run `.\.venv\Scripts\python.exe app.py` directly. Open the [local workspace](http://127.0.0.1:3000).

Flask uses the existing `data/webintentos.sqlite` if present and seeds a new file when needed. Set the `PORT` environment variable to choose another port. For automatic reloads during development, run `python -m flask --app src.app --debug run --port 3000`.

With Docker running, use `docker compose up -d redis` to start the local Redis cache on port 6379. The app can also use an existing Redis instance via `REDIS_URL`. SQLite serves the same workflow if Redis is temporarily unavailable. Set `REDIS_URL=off` to run with the cache disabled. [Local cache health](http://127.0.0.1:3000/api/health)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

To include the real-Redis integration test, set `WEBINTENTOS_TEST_REDIS` to the URL of your Redis test instance before running the suite.

## Sign in and create an account

Open the homepage and select **Create an account**. Enter your full name, company, email address, phone number, username, and password. Confirm the password, then select **Create account**. Sign in with the username and password from another browser to open the same workspace.

SQLite stores each username in a singly linked list with a head and tail. Signup appends one node per account in the same transaction that creates the account. Sign-in uses the username index for lookup. Passwords use salted scrypt hashes. A server-side session expires after seven days or when the user signs out. Credentials can be submitted on localhost or over HTTPS.

## Use your own data

Open **Setup** to import a CSV or use Stripe, Razorpay, or PayPal. Download the template for each dataset. Payments drive reports, monthly sales comparisons, and payment investigations. Product plans drive plan comparisons. Monthly P&L rows supply net sales and expenses for **Monthly insight**. Estimates and source accounting figures should be entered in whole minor units in one workspace currency (USD, INR, EUR, or GBP).

The first import activates business data for the signed-in account. Each later import replaces only that dataset. Saved reports remain in the library. The app stores business data in SQLite and keeps business workflow results out of its offline browser cache. Sign in with the same account to return to your data. When you create an account from a browser with an older anonymous workspace, its reports and imported data are linked to that account.

### Enable Stripe

Configure a Stripe App with OAuth 2.0 and the `charge_read` permission. Set `STRIPE_CLIENT_ID`, `STRIPE_APP_SECRET_KEY`, and `STRIPE_REDIRECT_URI` in the server environment. Use the Stripe install credentials for the intended environment and register the workspace homepage URL as the exact redirect URI. Test with a Stripe sandbox before enabling a live installation. [Stripe OAuth setup](https://docs.stripe.com/stripe-apps/api-authentication/oauth)

**Connect Stripe** imports charges from the current UTC calendar month and the preceding three months. The import only reads charges and replaces the workspace's payment dataset after a successful sync. **Refresh from Stripe** runs this import again through Stripe authorization. The app doesn't retain Stripe access or refresh tokens. Use a CSV for longer or single-currency history from an account that uses multiple currencies.

### Import from Razorpay or PayPal

Choose the provider in **Setup**. For Razorpay, enter your account's Key ID and Key Secret. For PayPal, select Sandbox or Live and enter the Client ID and Client Secret from a REST app with Transaction Search enabled. Use localhost for local development or serve the site over HTTPS. The app uses the credentials for one read-only import and keeps them out of SQLite and browser storage. To refresh, submit your credentials again. [Razorpay Payments API](https://razorpay.com/docs/api/payments/fetch-all-payments/) and [PayPal Transaction Search](https://developer.paypal.com/api/transaction-search/v1/search-get)

Both imports cover the current UTC month and the previous three months. A successful import replaces the active payment dataset. PayPal imports supported incoming payment records from its reporting feed, which can lag and may omit declined attempts. Sales totals are gross successful payments. Use an accounting CSV to include net sales and expenses in **Monthly insight**.

## Plan a report from a goal

Choose **Sales report** to open an example preview, or type **Prepare last month's sales report and export it** and select **Preview workflow**. On a keyboard, Ctrl+Enter or Command+Enter also previews a typed goal. Review the actions, then select **Run and download CSV** to execute and download in one step. If the app asks for a month, choose a suggestion or enter it directly. Supported periods are last month, this month, YYYY-MM, and full month names with a year.

The planner uses breadth-first search over actions the active demo role can run. A new sales report needs calculation and saving, plus an export action when requested. **Export my latest saved report** starts from a report already in your session and needs only the export action.

## Supported goals

| Goal | Example | Result |
| --- | --- | --- |
| Sales report | “Prepare last month’s sales report and export it.” | A saved monthly total and, for an Operator, a downloadable CSV. November 2026 yields 4 successful payments and $459.00. |
| Sales comparison | “Compare October 2026 and November 2026 sales.” | Verified monthly totals, payment counts, and the change in revenue. |
| Payment investigation | “Why did this payment fail?” | The app asks for a reference. Use `PAY-1042` to see the saved decline code, the explanation, and the suggested next step. |
| Plan comparison | “Compare these three plans.” | The app asks which plans to use. Enter **Starter, Growth, and Scale** to compare price, seats, order limits, and support. |

Both demo roles can investigate payments and compare plans. Operator can export CSV files. Analyst can generate reports and inspect results in the signed-in workspace.

## How the workflow runs

```mermaid
flowchart LR
  Browser[Goal and clarification] --> API[Flask API]
  API --> Planner[Permission-aware breadth-first planner]
  Planner --> Preview[Workflow preview]
  Preview --> Run[Approved action execution]
  Run --> Store[(SQLite results, checkpoints, audit)]
  Run --> Cache[(Redis catalog and payment cache)]
  Store --> Browser
  Browser --> Local[(IndexedDB drafts and last result)]
```

1. The interpreter recognizes the supported goal and extracts its required inputs. It asks a focused question when the inputs are missing or ambiguous.
2. The planner searches the registered actions for the fewest permitted steps from the current state. An existing report can shorten an export to one step.
3. When the user runs a preview, the server reloads the owned plan and rechecks the active role. Each verified action advances a persisted checkpoint and writes its audit event in the same transaction.
4. The result is returned to the browser. The browser can restore the latest completed payment or comparison, or resume the latest unfinished workflow in its current session.

## Cache and offline behavior

- Redis synchronizes catalog and payment lookups in the background. Flask uses a bounded local read cache and falls back to SQLite on a miss. Catalog entries last up to five minutes and payment entries last up to one minute. Reports, roles, checkpoints, and audit events use SQLite directly.
- An already-open demo workspace can show its last saved result and retain a draft if the connection drops. Opening the workspace, running workflows, viewing activity, and exporting CSV files require a server connection.
- Reconnecting restores server state for the signed-in account. Signing out clears the browser snapshot and draft.

## Try workflow recovery

As Operator, open **Demo options** and enable **Simulate one export timeout**. Select the **Sales report** example and run the preview. The report is saved, then the simulated export pauses. Select **Retry export** to prepare the CSV from the same report. You can edit your goal and use **Review paused workflow** to return to it. You can also refresh the page or restart the server before retrying. The app restores the latest unfinished workflow in your account workspace.

Each verified action commits its result, checkpoint, and audit event in one SQLite transaction. Retrying uses the saved plan ID and resumes from the last checkpoint. Concurrent retries reuse the result from the same workflow.

## Generate a report manually

Choose a reporting month and select **Generate report**. The demo calendar defaults to November 2026, the previous month as of 1 December 2026. The latest saved report is retained in your browser's demo session. Both demo roles can generate reports. **Operator** can also download the CSV.

The role selector is for synthetic local demonstrations. Production hosting would require real authentication.

## Saved reports

Select **Saved reports** in the header to browse reports in your session. Filter by month, use **Show older reports** to load another page, and select **Open report** to view a saved report without running it again. The Operator role can download its CSV after any pending export finishes.

## Permissions and audit trail

The server checks the active demo role when planning, running, and serving a CSV. Both roles can generate reports. Operator can also export. Each saved report is read back and matched against the calculated totals before the workflow moves on.

Open **Activity history** to inspect completed actions, denied requests, failures, and their timestamps. The [audit endpoint](http://127.0.0.1:3000/api/reports/audit) returns the same latest 100 events for the active account. Events include the role, action, outcome, and UTC timestamp. Completed actions and their audit records commit together. If report verification fails, the write rolls back and the failure is recorded.

## Verification

The Python test suite covers all three workflow domains, permission checks, output and CSV verification, SQLite migration, restart recovery, and simultaneous retries. The Redis integration test verifies both cache misses and hits using a real Redis instance. Microsoft Edge checks covered the Flask workflows, draft persistence, reconnect, offline result viewing, and browser session isolation.

The UX pass also verified one-tap clarification, keyboard preview, the 320 px and 375 px layouts, role-aware examples, reconnect after an interrupted request, and returning to a paused workflow after editing the goal.

### Report interaction count

Controlled Edge trials started in fresh Operator sessions, with November 2026 preselected in the manual form and identical fixtures for the report. Counts include the task controls activated from the loaded workspace through download.

| Flow | Observed actions | Count |
| --- | --- | ---: |
| Manual | Generate report, Download CSV | 2 |
| Intent, before UX changes | Sales report example, Preview workflow, Run workflow, Download CSV | 4 |
| Intent, current | Sales report example, Run and download CSV | 2 |

The downloads contained the same row for November 2026 with 4 successful payments and $459.00 in revenue.

## Performance budget

The local API target is **under 20 ms per measured request**. This benchmark times Flask dispatch, SQLite operations, and response construction using a temporary database. It includes a 5,000-report history, the four goal workflows, permission denials, CSV delivery, retries, and a stalled Redis connection.

```powershell
.\.venv\Scripts\python.exe -m tests.benchmark_latency --stalled-redis --budget-ms 20
```

The benchmark exits with an error if any sample reaches the budget. API responses also include a `Server-Timing` header. Browser painting, file download completion, and network round-trip time depend on the device and connection. SQLite briefly waits for a write lock and returns a retryable response if another writer keeps it busy.

## Demo limits

The parser supports the goal patterns and monthly date formats above. Relative dates use the fixed December 2026 demo calendar. The workspace uses synthetic local records and switchable demo roles. SQLite is the authoritative application store. Production hosting would require real authentication, managed data retention, and a deployment plan for multiple instances.

## Synthetic test data

- November 2026 has four successful payments totaling **$459.00**. The fixtures include declined and pending payments, plus successful payments outside the reporting period.
- `PAY-1042` was declined due to insufficient funds. `PAY-1086` required authentication.
- The catalog contains Starter, Growth, and Scale.

The project was developed with Codex assistance using Ponytail and UI/UX Pro Max. The backend was migrated from Node.js to Python and Flask during development. Flask and redis-py are the runtime packages. All commerce records are synthetic fixtures in `src/schema.py`. Microsoft Edge and Playwright were used for browser verification.
