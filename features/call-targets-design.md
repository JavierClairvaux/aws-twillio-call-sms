# Report: a more robust "who can I call" system

Source: design agent. Read `CLAUDE.md`, `lambda_function.py` and `template.yaml`. Nothing below has been run or tested; no files were changed.

## 1. Current state

- **State:** one table, `twilio-app-state`, hash key `pk` only, holding two overwritten items: `last_sms_sender` and `last_caller`.
- **Calling out:**
  - The IVR path `/voice/outbound-menu` dials `last_caller` when `From == PERSONAL_NUMBER`.
  - `/api/call-last` uses `last_sms_sender`, not `last_caller`, so the IVR and API mean different things by "last".
  - `/api/call` takes an arbitrary `to` number with no validation.
- **Dormant code:** `/voice/connect-outbound` (reads `Digits`) and `/voice/call-last-sender` exist but nothing points to them. `Gather` is imported but unused.
- **IAM:** `DynamoDBCrudPolicy` already grants Get, Put, Delete, Update, Query, Scan and Batch on the table and its indexes. No IAM change is needed for any option below.

### Existing bugs that affect the design

1. Signature validation ignores the query string (see `signature-validation-bug.md`).
2. `target` isn't URL-encoded; the `+` in E.164 becomes a space.
3. `parse_body` treats any body containing `=` as form-encoded, so a JSON body like `{"name":"a=b"}` is mis-parsed. New JSON endpoints taking names or notes will hit this.

Recommended shared fix: stop passing the target in the URL. Pass inline TwiML via `twiml=` in `calls.create`. Fallback: `quote()` the target and include the query string in the signature URL.

## 2. Options, ranked

| Rank | Option | Effort | Value | Notes |
|---|---|---|---|---|
| 1 | Recents history plus a contacts book, called by name or index through the API | ~1 day | High | Fixes "last caller isn't enough" directly. Pure API, no new Twilio surface. |
| 2 | IVR menu on the outbound call: a `Gather` reads "press 1 for …", or key a speed-dial code | +0.5–1 day | High | Works from any phone with no API client. Adds a bit of Twilio voice cost and latency. |
| 3 | SMS commands: text `CALL mom` or `CALL 3` from `PERSONAL_NUMBER` | +0.5 day | Medium | The SMS webhook gets two roles. Strictly gate on `From == PERSONAL_NUMBER`. |
| 4 | Fuzzy or voice name match (Twilio speech `Gather input=speech`) | +1–2 days | Low | Speech recognition costs more and is error-prone. Skip unless wanted. |

Recommendation: build option 1 first, then add option 2 as a thin layer over the same data functions. Option 3 is optional.

## 3. Data model

The existing table's key schema is immutable and the hardcoded `TableName` blocks a replacement, so keep `pk` as the only key and use prefixed pks:

| pk | Attributes | Purpose |
|---|---|---|
| `last_caller`, `last_sms_sender` | unchanged | Backward compatible |
| `recent#<number>` | `number`, `direction` ("call" or "sms"), `body` (SMS only, optional), `ts`, `expires_at` (TTL, epoch seconds) | History, one entry per number with latest `ts`. Written wherever `set_last_caller` and `set_last_sender` are called |
| `contact#<slug>` | `name`, `number` (E.164), `speed_dial` (optional "1".."99"), `created_at` | Address book. Slug is the lowercase name |
| `config#settings` (optional) | `allow_unknown` (bool), `max_calls_per_day` | Safety knobs |

- **Listing recents:** at personal-use volume, `Scan` with `FilterExpression=begins_with(pk, "recent#")`, sort by `ts` in Python, take the top N. If it grows, add a GSI with `gsi_pk="recent"` and `gsi_sk=ts` (can be added to an existing table; CRUD policy already covers it).
- **TTL:** add `TimeToLiveSpecification: {AttributeName: expires_at, Enabled: true}` to the table in `template.yaml`, ~30 days retention. In-place update, not a replacement.
- **Cost:** pay-per-request DynamoDB at this volume is cents per month or less.

## 4. Endpoints

Each needs a `ROUTES` entry in `lambda_function.py` and an `Events` block in `template.yaml`; skipping the template makes API Gateway 404 the route. All use `@require_api_key`.

| Method and path | Body or query | Behavior |
|---|---|---|
| `GET /api/recents` | `?limit=10` | Recent callers and texters, newest first, with 1-based index |
| `GET /api/contacts` | none | List contacts |
| `PUT /api/contacts` | `{name, number, speed_dial?}` | Upsert. Validates E.164 |
| `POST /api/contacts/delete` | `{name}` | Remove. POST because the router matches `(method, path)` exactly with no path parameters |
| `POST /api/call` (extended) | `{to}` or `{contact}` or `{recent: N}` or `{speed_dial: "3"}` | Resolves to a number, then places the call. Existing `{to}` keeps working |
| `POST /api/call-last` (fix) | `{source: "call" or "sms"}` | Default to `call` for consistency with the IVR, or document the current SMS behavior |

## 5. Safety and allow-list

- `/api/call` can currently dial any number from the Twilio number. If the API key leaks, that means toll fraud or premium-rate numbers. An empty `API_KEY` also leaves everything open.
- Add an allow-list mode, off by default: resolve only to contacts and recents, and reject raw `to` unless `allow_unknown` is on.
- Add E.164 validation (`^\+[1-9]\d{6,14}$`) everywhere a number is accepted. Optionally add a country-code allow-list (for example `+1` only).
- Rate limit: count outbound calls per day in a `config` item, with a conditional update that refuses past a cap.
- IVR and SMS gating: check `From == PERSONAL_NUMBER` before acting. The Twilio signature authenticates Twilio as the sender; caller ID can be spoofed on some networks, so keep the allow-list as the real guard.
- Privacy: the whole event is logged, so contact names and numbers end up in CloudWatch. Reduce that logging in the same change.

## 6. Option 2 detail: IVR flow

In `handle_voice_outbound_menu`, when `From == PERSONAL_NUMBER`:
1. Build a `Gather` that says "Press 1 for last caller, 2 for Mom, …", reading the top ~5 recents and speed-dials, or accepts a speed-dial code directly. Its `action` is `/voice/menu-select`.
2. Add `POST /voice/menu-select` with `@require_twilio_signature`. It maps `Digits` to a number and returns `Dial(caller_id=TWILIO_NUMBER)`. It could reuse the dormant `handle_voice_connect_outbound`.
3. Fallback: if there's no input, dial the last caller so today's behavior is preserved.

The `action` URL has no query string, so it avoids the signature bug.

## 7. Cost and complexity

- DynamoDB and Lambda are negligible.
- Extra Twilio cost is mainly a few more billed seconds per call for the `Gather`. Speech recognition (option 4) adds a per-request charge.
- Complexity is moderate. All of it stays in `lambda_function.py`; the router needs no change.

## 8. Implementation outline

1. **Fix the shared bugs (0.25 day):** inline `twiml=` for API calls instead of the `target` query string; E.164 validation; make `parse_body` choose JSON or form from `Content-Type` instead of `=`.
2. **Data layer (0.25 day):** `add_recent`, `list_recents`, `put_contact`, `list_contacts`, `delete_contact`, `resolve_target`. Call `add_recent` from the SMS and voice handlers. Enable TTL in `template.yaml`.
3. **Endpoints (0.25–0.5 day):** add the routes to `ROUTES` and `template.yaml`. Extend `handle_health`'s endpoint list.
4. **Safety layer (0.25 day):** allow-list flag, country-code check, daily cap.
5. **IVR menu (0.5–1 day):** add `/voice/menu-select`.
6. **Test and document:** the repo has no tests, so verify manually with curl and real calls. Update README and CLAUDE.md.

Total: about 1.5–2 days for options 1 and 2, about 1 day for option 1 alone. SMS commands add half a day.

## 9. Open questions for the owner

- Should "last" mean last caller, last texter, or either? The agent would merge them into recents with a `direction` tag.
- Strict allow-list mode (contacts and recents only), or keep dialing arbitrary numbers?
- Is the IVR menu worth it? It matters only if calls are often made from a phone without an API client.
