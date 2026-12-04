# WebIntentOS user guide

## Open your workspace

1. Select **Create an account** on the sign-in screen. Enter your full name, company name, email, phone, and username. Enter your password twice and select **Create account**.
2. Use **Sign in** with your username and password when returning. Your imported data and saved reports follow your account across browsers.
3. Select **Sign out** in the header when you finish.

## Start with your own data

1. Open **Setup**. Choose **Payments** and your currency, then download the CSV template and add the rows from your export. Select the file and choose **Import CSV**. You can also choose **Razorpay**, **PayPal**, or **Stripe** in Setup. Enter the provider credentials for a one-time import, or authorize on Stripe when the server has Stripe enabled.
2. Add **Product plans** if you want to compare your own plans. Add **Monthly profit and loss** to see net sales, costs and profit alongside payment activity. Each import replaces that selected dataset in your account workspace.
3. Close **Setup** and choose a workflow. **Sales report** summarizes successful payments and can export a CSV. **Compare sales** shows the change between two months. **Payment check** looks up the reference in your imported data. **Compare plans** compares your plans. **Monthly insight** shows payment status counts and the accounting figures available for that month.
4. Choose **Preview workflow**, finish any month or reference prompts, and run the workflow. Sign in to the same account to use the workspace again.

WebIntentOS is a demo workspace for sales reports, payment investigations, and product plan comparisons. Open the workspace in your browser and start with an example or type your own goal. For a local demo, start the app and open the workspace. [Open WebIntentOS](http://127.0.0.1:3000) · [Local setup instructions](README.md#run-locally)

## Your first workflow

1. Leave **Demo role** set to **Operator**.
2. Select **Sales report** under **Your goal**. The example opens a **Workflow preview** with the actions it will take.
3. Review the plan and select **Run and download CSV**. The app saves the report, shows the result, and starts the download.
4. Look for **4 successful payments** and **$459.00** in November 2026. Use **Download CSV** in the result panel whenever you want another copy.

## Choose how to start

| Example button | What it opens |
| --- | --- |
| **Sales report** | A preview for last month’s sales report. The Operator example includes CSV export. |
| **Payment check** | A preview for investigating the declined payment `PAY-1042`. |
| **Compare plans** | A preview for comparing Starter, Growth, and Scale. |
| **Compare sales** | A preview for comparing sales in October and November 2026. |

To enter your own request, type it in **Your goal** and select **Preview workflow**. You can also press **Ctrl+Enter** on Windows or **Command+Enter** on a Mac. If the app asks a question, a suggested answer opens the updated preview. To use a custom answer, enter it and select **Preview workflow** again. The preview lists the actions your role can run. Review them before approving the workflow. Use **Run workflow** for goals without a CSV export.

## Ask in your own words

Type a request into **Your goal**, select **Preview workflow**, then run the plan. The preview shows interpreted dates, payment statuses, customer names, and amount filters before a search runs.

- **How much did we make in Nov 2026?** opens a monthly sales report.
- **List declined payments for Harbor Goods in Nov 2026.** lists the matching records.
- **Show payments over USD 100 from 2026-10-01 to 2026-11-30.** applies a date and amount filter.
- **How did sales change from Oct to Nov 2026?** opens a comparison.
- **Were we profitable in November 2026?** opens an insight for the month. Import P&L data to see your company's net profit.

Payment search totals cover every match and the result shows up to 12 records per search. Use a narrower filter to find a specific record, or enter its payment reference to investigate it.

## Sales reports and CSV

- Try **“Prepare last month’s sales report and export it.”** The report counts successful payments for the selected month and shows sales revenue in USD.
- For a report without an export, try **“Generate a sales report for October 2026.”** You can use **last month**, **this month**, `YYYY-MM`, or a full month and year. In the demo, **last month** means November 2026 and **this month** means December 2026.
- For a saved report, try **“Export my latest saved report.”** As Operator, you can preview and download a CSV from that report without generating it again. The file includes the month, the successful payment count, and revenue in USD.
- If you prefer a form, select **Manual report** in the header. Choose a **Reporting month**, select **Generate report**, and review the result. Operators can select **Download CSV** from the result.

## Compare monthly sales

Select **Compare sales**, or type **“Compare sales in October 2026 and November 2026.”** If asked for dates, pick a suggested pair or enter two different months. Run the workflow to see revenue, successful payments, and changes from the earlier month to the later month. October’s demo revenue is **$60.00**, and November’s is **$459.00**.

## Reopen a saved report

Select **Saved reports**, then **Open report** next to the report you want. Use **Filter by month** and **Apply filter** to narrow the list, or **Show older reports** when another page is available. Operators can download the CSV from the reopened report once the export is ready.

## Investigate a payment

Select **Payment check** or type **“Why did this payment fail?”** When prompted, select a suggested reference or enter one. Preview and run the workflow to see the payment status, customer, amount, date, available processor code, explanation, and suggested next step.

| Try this reference | Expected result |
| --- | --- |
| `PAY-1042` | Declined due to insufficient funds |
| `PAY-1086` | Declined because the issuer required additional authentication |
| `PAY-1090` | Pending a final processor response |
| `PAY-1103` | Paid successfully |

If the app can’t find a payment, check the reference and preview a new investigation.

## Compare product plans

Select **Compare plans** to preview all three plans, or type a goal such as **“Compare Starter and Growth.”** If the app asks which plans to compare, provide two or more plan names and preview again. Run the workflow to compare monthly price, seats, monthly order limits, and support.

## Demo roles

Use **Demo role** in the header to switch between roles.

| Role | Available actions |
| --- | --- |
| **Operator** | Generate and reopen reports, download CSVs, investigate payments, and compare sales or plans |
| **Analyst** | Generate and reopen reports, investigate payments, and compare sales or plans |

The **Sales report** example adapts to your role. If the Analyst role needs a CSV, switch to Operator and preview the request again. The role selector is part of the demo.

## Recover a paused export

1. As **Operator**, open **Demo options** and enable **Simulate one export timeout**.
2. Select the **Sales report** example, then **Run and download CSV**. The workflow pauses at export and shows the report that has already been saved.
3. Select **Retry export** to resume from the saved report, then select **Download CSV**.
4. If you edit the goal while it’s paused, select **Review paused workflow** to return to it. If you refresh the page or restart the local server, your account workspace can restore the latest paused workflow.

## Work offline

If a connection drops while a demo workspace is open, its last saved result and draft are available in that page. Sign in online to reopen the workspace. Reconnect to preview a goal, run a workflow, view activity, or download a CSV.

## Activity history and connection issues

- Select **Activity** in the header to open **Activity history**. It shows verified actions, permission denials, and failures, with the active role and time. Use **Refresh history** to reload the list.
- If the page shows **Reconnect**, check that the local server is running, then select **Reconnect**. If a CSV download fails after a report is saved, use **Download CSV** to try the download again.
- The demo starts with 10 synthetic payments and 3 sample plans. Saved reports, recent results, paused workflows, and activity history belong to your browser’s demo session. A different browser or private window starts a separate session.
