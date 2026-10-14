# Applicant portal UI tests

This Playwright suite signs into the UAT applicant portal and tests the
registration form's selectable options and address-copy behavior. Its final
end-to-end test submits a completed registration and verifies the confirmation
page.

Use a fresh, dedicated test account that can access the initial registration
form. The submit test creates an application in UAT, and a used account may be
redirected to its existing application instead.

## Setup

Install dependencies and the Chromium browser:

```powershell
npm.cmd ci
npx.cmd playwright install chromium
```

Copy `.env.example` to `.env` and set credentials for a dedicated test account.
The local `.env` file is git-ignored and is not committed:

```powershell
Copy-Item .env.example .env
```

Then edit `.env`:

```dotenv
PLAYWRIGHT_TEST_EMAIL=your-test-account@example.com
PLAYWRIGHT_TEST_PASSWORD=your-test-password
PLAYWRIGHT_BROWSER_CHANNEL=chrome
```

The default base URL is
`https://uatapplytest.azimpremjiuniversity.edu.in`. To target a different
environment, set `PLAYWRIGHT_BASE_URL` before running the tests.
`PLAYWRIGHT_BROWSER_CHANNEL` is optional. Set it to `chrome` or `msedge` to use
an installed browser instead of Playwright's managed Chromium.

## Run

```powershell
npm.cmd test
```

For a visible browser or the interactive Playwright runner:

```powershell
npm.cmd run test:headed
npm.cmd run test:ui
```

## Coverage

- Selects every programme group and every admission cycle available for each.
- Selects each option in the relationship, country, referral-source, and
  referral-detail controls, plus both parent-employment choices.
- Selects every available date-picker year and month.
- Selects every Indian state and its available districts in both address
  sections.
- Verifies that copying the permanent address populates and disables the
  communication address with the entered house/building, road, country, state,
  district, city, and PIN values. It also verifies the communication address
  can be edited independently after copying is turned off.
- Completes an Indian undergraduate registration, submits it, and verifies the
  registration confirmation page and Continue button.

The tests run sequentially because they share the configured portal account.
The first three tests stop before submission. The final test submits the form
and creates an application; run it only with a fresh, dedicated test account.
The suite waits for the portal's asynchronous programme options and admission
cycle list to load after each programme-group change before selecting options.
It also blurs selected dropdowns so the form's blur-based validation state is
updated before submission.

Use `npm.cmd test -- --headed` to watch the browser, or run a focused case with
`npx.cmd playwright test -g "communication address copies"` for address copying
or `npx.cmd playwright test -g "submitting a completed"` for the submit flow.
