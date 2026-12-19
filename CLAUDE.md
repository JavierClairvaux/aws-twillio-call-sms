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
