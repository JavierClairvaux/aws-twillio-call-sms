# CLAUDE.md

## Overview

A single AWS Lambda (Python 3.12) behind API Gateway (REST API, `Prod` stage) that forwards calls and SMS from a Twilio number to a personal phone, hiding the personal number. Deployed with AWS SAM. The only state is in one DynamoDB table.

- **Twilio webhooks** (form-encoded POSTs from Twilio) return TwiML and are protected by `X-Twilio-Signature` validation (403 on failure).
- **API endpoints the owner calls** (JSON) are protected by the `X-API-Key` header (401 on failure).
- `GET /` is a public health check.

## Files

| File | Purpose |
|------|---------|
| `lambda_function.py` | All application code: config, signature/API-key validation decorators, DynamoDB helpers, handlers, `ROUTES` dict, `lambda_handler` router |
| `template.yaml` | SAM template: DynamoDB table, Lambda function, one API event per route, stack outputs (webhook URLs) |
| `samconfig.toml.example` | Deploy config template. Copy it to `samconfig.toml` (gitignored) and fill in values |
| `requirements.txt` | Only `twilio>=8.0.0`. `boto3` comes from the Lambda runtime and is not listed |
| `README.md` | Setup, Twilio console steps, curl examples |

## Commands

These are the only commands the repo documents:

```bash
cp samconfig.toml.example samconfig.toml   # then fill in parameter_overrides
openssl rand -hex 32                       # generate ApiKey
sam build
sam deploy                                 # non-interactive; confirm_changeset = false
```

The repo has **no tests, linter, formatter, CI or local-run setup**. Don't claim to have run any of them.

## Configuration and secrets

SAM parameters (in `samconfig.toml` `parameter_overrides`) map to Lambda environment variables:

| SAM parameter | Env var | Notes |
|---|---|---|
| `TwilioAccountSid` | `TWILIO_ACCOUNT_SID` | |
| `TwilioAuthToken` | `TWILIO_AUTH_TOKEN` | `NoEcho`; also the key for signature validation |
| `TwilioNumber` | `TWILIO_NUMBER` | E.164 |
| `PersonalNumber` | `PERSONAL_NUMBER` | E.164; compared to `From` with exact string equality |
| `ApiKey` | `API_KEY` | `NoEcho`, default `""` |
| (table ref) | `DYNAMODB_TABLE` | Set by the template |

- `samconfig.toml`, `apikey.txt`, `outputs.txt` and `.aws-sam/` are gitignored. `samconfig.toml` holds real secrets in plain text. Never commit it, and never put real values into `samconfig.toml.example` or the README.
- `NoEcho` only hides the values in CloudFormation. They are still plain-text Lambda env vars.

## Cost model

Expected usage: mainly voice (recruiter screenings), a little SMS, 10-15 calls a month of 10-15 minutes each. Both the Twilio and personal numbers are Canadian. **Status: done, needs verification** (see "Not confirmed" below). Full first-pass report: `features/cost-estimate.md`.

**Estimate: about $4-6.50 a month, most likely ~$5.** Almost all of it is Twilio. AWS is under $0.05 a month.

| Item | Rate (USD) | Monthly |
|---|---|---|
| Canadian local number | $1.15/mo | $1.15 |
| Forwarded call | inbound $0.0085/min + outbound $0.0140/min = $0.0225/min | ~$2.25 (10 x 10 min) to ~$5.05 (15 x 15 min) |
| SMS | $0.0083/segment each way, plus $0.0064-0.0087 carrier fee on outbound | ~$0.25 for ~20 texts |
| AWS (Lambda, API Gateway, DynamoDB, logs) | | < $0.05 |

Reasoning:
- **Every forwarded call bills two legs** (caller to the Twilio number, then the `<Dial>` to `PERSONAL_NUMBER`). That bridge is the main cost, and it is inherent to hiding the personal number. `/api/call` and `/api/call-last` are two outbound legs instead (~$0.028/min on US rates).
- **At this usage, call minutes dominate.** Number rental is a small fixed cost. Switching to an HTTP API, shrinking Lambda memory or moving to arm64 saves fractions of a cent, so don't bother.
- **Worth doing for privacy, not cost:** set CloudWatch log retention (the template sets none, so logs are kept forever) and stop logging the full event.
- Toll-free would cost more ($2.15/mo, $0.0220/min inbound) and needs verification.

Not confirmed (don't state these as fact):
- **Billing increment.** The pricing pages don't say whether calls bill per minute or per second. Rounding up to the next minute on each leg is an assumption and would raise the high scenario slightly.
- **SMS registration in Canada.** No registration or campaign fee is listed for Canadian local numbers, but the pages don't say whether Canada requires any. The US A2P 10DLC fees (~$2/mo plus ~$19.50 one-time) are assumed not to apply, but this was not verified. Toll-free numbers in Canada do need verification.
- **Landline vs mobile.** The voice page gives no split, so no mobile surcharge is assumed. Calls to Yukon are $0.1525/min.
- Rates are list prices as of Dec 2026 and may change without notice. For an exact figure, use the Twilio console usage export (Monitor -> Usage, Monitor -> Logs -> Calls).

Sources (Twilio pricing pages, read 2026-12-19):
- Voice, Canada: https://www.twilio.com/en-us/voice/pricing/ca ("current as of December 2026")
- SMS and phone numbers, Canada: https://www.twilio.com/en-us/sms/pricing/ca ("current as of November 2026")
- Toll-free verification: https://www.twilio.com/en-us/phone-numbers/toll-free (read via a summary; the page was truncated)
- `https://www.twilio.com/en-us/phone-numbers/pricing/ca` returns 404. Number prices come from the voice and SMS pages.

## Architecture notes and gotchas

- **To add an endpoint, change two places:** add a `(METHOD, path)` entry to `ROUTES` in `lambda_function.py` and an `Events` entry in `template.yaml`. If you skip the template entry, API Gateway never routes the request to the Lambda.
- **Pick a decorator for each handler:** `@require_twilio_signature` for anything Twilio calls and `@require_api_key` for owner APIs. Handlers take only `event`; the router passes nothing else.
- **If `API_KEY` is empty, the API endpoints are unprotected.** `validate_api_key` returns valid in that case.
- **Signature validation rebuilds the URL** from `requestContext.domainName`, `stage` and `path`, and tries several fallback variants (with and without the stage, with a trailing slash). It does **not** include the query string. Twilio signs the full URL, so `/voice/api-connect?target=...` (used by `/api/call` and `/api/call-last`) is at risk of failing validation. The `target` value is also put into the URL without URL-encoding (`+` in E.164 numbers). Check both if outbound API calls return 403 or dial the wrong number.
- **Validation needs `parse_qs(..., keep_blank_values=True)`.** Twilio signs empty params too. `parse_body` (used by handlers) does not keep blank values. That's fine for handlers, but don't reuse it for validation.
- **`parse_body` treats any body containing `=` as form-encoded**, including JSON. A JSON API request whose text contains `=` (e.g. an SMS `body` with `=`) is parsed incorrectly.
- **Configure the Twilio voice webhook as `/voice/outbound-menu`, not `/voice/incoming`.** `outbound-menu` stores the last caller, and when `PERSONAL_NUMBER` calls in it dials that caller back. `/voice/incoming` only forwards. `/voice/connect-outbound` (reads `Digits`) and `/voice/call-last-sender` exist but no flow in the repo points to them (`Gather` is imported but unused).
- **DynamoDB uses a single table with key `pk`.** It holds two fixed items: `last_sms_sender` (`number`, `body`) and `last_caller` (`number`). Each new SMS or call overwrites the previous one; there is no history.
- **Names are hardcoded:** the table is `twilio-app-state` and the function is `twilio-forwarding-app`. Only one stack can exist per account and region.
- **Clients are created at import time** (Twilio `Client`, `RequestValidator`, the boto3 DynamoDB table). Importing the module outside Lambda needs the env vars and an AWS region configured.
- **Logging is verbose and includes PII.** `lambda_handler` prints the full event, and signature checks print the signature and params. Phone numbers and message bodies end up in CloudWatch.
- **Errors:** unhandled exceptions in handlers become a JSON 500 with `str(e)`. Unknown routes return a 404 that lists the available routes. The router strips a leading `/{stage}` from the path.
- Some imports are unused (`hmac`, `hashlib`, `urlencode`, `Gather`).
