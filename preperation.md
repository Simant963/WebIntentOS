# WebIntentOS development plan

**Project** — SNH-WD-05, WebIntentOS, Web Development  
**Build window** — 1–6 December 2026

## Project development rules

- Build an original, working web project for SNH-WD-05 during the build window. Work as one participant and keep substantial code and deliverables independent of other participants.
- AI assistance and public libraries, APIs, frameworks, and services are allowed. Disclose significant tools, models, services, datasets, and other third-party materials. Use resources you have permission to use and be able to explain the implementation yourself.
- Document any reused pre-existing work and the meaningful changes made during the build. Report only results you actually observed and label simulated failures and synthetic data.
- Develop and test in the project's own environment with authorized data and services.
- The app must interpret a goal, ask for missing details, find the shortest permitted workflow, execute real application actions, verify the resulting state, recover from failures, and record an audit trail.

## Development steps

1. [x] **Set up the project.** Use HTML, CSS, and JavaScript for the frontend, Python and Flask for the REST API, SQLite for authoritative data, Redis for read caching, and IndexedDB for browser drafts and the last saved result. Create repeatable synthetic payment and product records with known expected results.
2. [x] **Build the first workflow end to end.** Start with “Prepare last month’s sales report and export it.” Implement report calculation, a persisted report, CSV generation, and a basic browser screen that displays the result and lets an authorized user download it.
3. [x] **Add intent interpretation and planning.** Parse supported goals and ask one focused question when required details are missing. Register actions with their prerequisites, outputs, and required permissions. Use breadth-first search to find the fewest valid actions from the current state and show the plan before execution.
4. [x] **Enforce permissions and verify results.** Give the Operator permission to export and the Analyst permission to generate reports. Check roles on the server during planning, execution, and download. Verify records and outputs before advancing each step. Record actions, denials, and failures with timestamps.
5. [x] **Make recovery work.** Persist progress after each verified action. Add a labeled, one-time export timeout. Verify that retrying after the timeout or a server restart resumes at export, produces the correct CSV, and preserves the original report even when two requests arrive together.
6. [x] **Add two more goals using the same engine.** Investigate a payment by reference and compare selected product plans. Show missing-input clarification and render the actual payment or catalog data in the interface.
7. [x] **Finish the browser experience.** Connect sample prompts, clarification answers, plan preview, role switching, results, retry, and audit history. Check keyboard navigation, narrow screens, and recovery after refresh.
8. [x] **Verify the full project.** Test the three workflows from a clean setup, including permissions, session isolation, output accuracy, and restart recovery. Compare the report task against a simple manual form under the same conditions and record the observed interaction counts. Document setup, architecture, supported prompts, limitations, and disclosures.
