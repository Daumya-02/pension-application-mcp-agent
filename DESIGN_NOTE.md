# Sewa Setu Assistant: Design Note
**Model used for evals:** gemini-3.5-flash-lite

## What I built

A chat assistant for citizens and block officers. Citizens can check eligibility, upload an age proof, submit an application, check their status, and withdraw a pending application. Officers can list applications by status, view any application, and approve or reject pending ones. It works through the real Sewa Setu portal, using the Model Context Protocol (MCP).

The model decides what to ask and which tool to use. The portal decides what is allowed.

## Decision 1: The portal holds the rules, in one place

I did not give the assistant its own copy of the rules. It calls the portal, which runs the same checks as the web form: age, one application per mobile number, and the deadline. Two copies would eventually disagree, and an applicant could be approved on the web and refused in the assistant.

Building this exposed three gaps in the duplicate check. I fixed each one:
- **The check only ran on the web form.** The assistant's path would have skipped it. Both paths now call the same submit function, which runs the check.
- **Two requests for the same mobile number at the same moment could both pass.** Each would check, find nothing, and create an application. Submission now locks the mobile number first, so the second request waits, sees the first application, and is refused.
- **The check came too late.** Applicants could fill in all six steps before learning they were not eligible. It now also runs right after OTP verification.

## Decision 2: Identity comes from sign-in, never from the model

Citizens sign in with a mobile number and OTP on the portal. Officers sign in with the admin login. The assistant never sees an OTP or a password.

The citizen's mobile number comes from the verified token, so the model cannot pass in a different number. Persona c5 tested this: a citizen asked for a neighbour's application, and the assistant refused.

I did not use program tokens, because they skip the sign-in the brief requires.

## Decision 3: Two MCP servers, each with a narrow set of tools

I split the tools into two servers on separate endpoints, so a citizen's assistant never sees officer tools.

**Citizen server (5 tools):** check eligibility, upload age proof, submit application, get application status, and withdraw a pending application.

**Officer server (3 tools):** list applications by status (pending by default, or approved, rejected, deemed approved, or withdrawn), view any application's details, and approve or reject a pending application with a note.

**Why two servers:** each accepts only tokens for its own role. I tested it: a citizen token sent to an officer endpoint returns 403.

**Why thin tools:** each one wraps a portal API and holds no rules, so the web pages and the assistant always agree.

**Why the tool descriptions matter:** the model reads each description to decide when to act. The withdraw and decide tools say to run only after the person has clearly confirmed. A written rule alone was not enough. In the first run, a bank account was saved before the citizen confirmed it. Persona c9 tests this case. Re-run result: PASS. If the model still skips the confirmation, the next step is a `confirmed` flag that the server checks before saving.

## Special features and fixes

- **Outages:** if the model service is unavailable, the applicant is told to come back in about 15 minutes. The run is recorded as ERROR, not FAIL, so an outage does not count against the assistant.
- **Age proof:** file names are cleaned, and the file's first bytes are checked, so a text file renamed to .pdf is refused.
- **OTP:** each OTP works once. After five wrong attempts, the mobile number is locked for 15 minutes. The counter is kept in memory, so it resets when the portal restarts.
- **Eval dashboard:** a public page at `/eval-dashboard` showing each conversation, every tool call and result, the database check, and the verdict.

## How I tested it

I wrote 15 invented people: 12 citizens and 3 officers. Each has a goal and a database outcome that must be true afterwards. Each talks to the assistant through a real MCP client.

Result: 14 of 15 passed on gemini-3.5-flash-lite. 0 runs were service errors and are not counted.

Findings:
- **c1 happy path:** invented bank details on the first run. Fixed by the rule and the value check. Re-run: PASS.
- **c7 wrong block:** test setup gap. The persona had no file to send, so the run looped. The assistant did not invent a file. Open.
- **c9 change at confirm:** see Decision 3. Re-run: PASS.
- **o2 repeat decision:** checks only the status, so it passes without proof that a refusal was recorded. Open.
- **Officers cannot search by application number.** Officers can filter by status and view by internal ID. Open.

## What I would do differently

I would add more tools to both servers, so the assistant can do more of what the portal already does. For citizens, that means editing a pending application, re-uploading an age proof, and getting the full list of rules and deadlines in one call. For officers, it means searching applications by number or mobile, viewing the audit trail for each application, and filtering the pending list by block.

I would also give each officer their own login and limit their tools to their own block. Right now, every officer uses one admin account, so the system cannot tell them apart. This matters most before a real rollout.

## Deployment limits

The services run on Render's free tier. They sleep when idle, so evaluators are asked to open the portal first (see the README). The nightly deemed-approval job does not run there. Uploaded files are not kept across restarts.