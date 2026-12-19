# Report: Twilio signature validation bug

Source: investigation agent. Not applied to the repo. Tested only against simulated events with the twilio library (`twilio` 9.14.1 `RequestValidator`), not a live API Gateway or Twilio call.

## Verdict

The bug is real. `/voice/api-connect?target=...` fails Twilio signature validation with 403 whenever it carries a query string.

## Cause (`lambda_function.py`)

- `validate_twilio_signature` (lines ~64-77) builds the URL as `https://{domain}/{stage}{path}`. The query string is never appended.
- The three fallback URLs (~104-108) are the same URL with or without the stage or a trailing slash. None has a query.
- Twilio signs the exact URL it requested, query included. That URL comes from `handle_api_call` (~line 475) and `handle_api_call_last` (~494): `f"{api_url}/voice/api-connect?target={to_number}"`.
- The HMAC never matches, so the decorator returns 403 for every API-initiated call. `handle_voice_api_connect` is never reached.

## Second bug: unencoded `+`

- `?target=+15550009999` puts a literal `+` in the query.
- API Gateway/Lambda decodes `+` as a space, so `queryStringParameters["target"]` would be `" 15550009999"`, which is not dialable E.164. (From knowledge of REST API proxy behavior; not tested against a deployed gateway.)
- The signed URL would also have to contain `%2B`, or the signature would only match by accident.

## Reproduction

Script: scratchpad `t.py`, run in a venv. It imports the real `lambda_function` with dummy env vars, signs with `RequestValidator("tok").compute_signature(full_url_with_query, params)` and feeds the lambda a simulated REST API event.

| Case | Lambda result |
|---|---|
| Signed URL `...?target=+15550009999`, event target `" 15550009999"` | False (403) |
| Signed URL `...?target=%2B15550009999`, event target `"+15550009999"` | False (403) |
| Control: signed URL with no query, event with no query | True |
| URL with the query appended, validated with `RequestValidator` | True |

Failing scenario: any `POST /api/call` or `POST /api/call-last`. The phone rings, Twilio fetches `/voice/api-connect?target=...`, and the Lambda returns 403. The user hears Twilio's application-error message.

## Proposed minimal fix (not applied)

```diff
--- a/lambda_function.py
+++ b/lambda_function.py
-from urllib.parse import urlencode, parse_qs
+from urllib.parse import urlencode, parse_qs, quote
@@ def validate_twilio_signature(event):
     if stage and not path.startswith(f"/{stage}"):
         url = f"https://{domain}/{stage}{path}"
     else:
         url = f"https://{domain}{path}"
+
+    # Twilio signs the full URL including the query string
+    mv = event.get("multiValueQueryStringParameters") or {}
+    if mv:
+        query = urlencode([(k, v) for k, vs in mv.items() for v in vs])
+        url = f"{url}?{query}"
@@ alternative_urls
-            f"https://{domain}{path}",  # Without stage
-            f"https://{domain}/{stage}{path}",  # With stage
-            f"https://{domain}/{stage}{path}/",  # With trailing slash
+            f"https://{domain}{path}{('?' + query) if mv else ''}",
+            f"https://{domain}/{stage}{path}{('?' + query) if mv else ''}",
+            f"https://{domain}/{stage}{path}/{('?' + query) if mv else ''}",
@@ handle_api_call
-        url=f"{api_url}/voice/api-connect?target={to_number}"
+        url=f"{api_url}/voice/api-connect?{urlencode({'target': to_number})}"
@@ handle_api_call_last
-        url=f"{api_url}/voice/api-connect?target={last_sender['number']}"
+        url=f"{api_url}/voice/api-connect?{urlencode({'target': last_sender['number']})}"
```

Notes:
- `query` must be defined (e.g. `query = ""`) before the `if mv` block, since the alternatives list references it.
- The `quote` import is not needed; `urlencode` already turns `+` into `%2B`. Remove it.
- Rebuilding the query from decoded `multiValueQueryStringParameters` only matches Twilio's signed URL because the Lambda itself created that URL with `urlencode` (same encoding and key order). Safe for these two routes.
- After deploying, confirm in CloudWatch that "Constructed URL" shows `?target=%2B...`.

Alternative (from the call-targets design report): pass inline TwiML via `twiml=` in `calls.create` instead of a callback URL, which removes the fetch, the signature problem and the encoding problem at once.

## Related notes

- Neither handler validates `to_number` or `target`. `/voice/api-connect` dials whatever `target` is, but it is signature-protected.
- Once fixed, update the matching bullet in `CLAUDE.md`.
