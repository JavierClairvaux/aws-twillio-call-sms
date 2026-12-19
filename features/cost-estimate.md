# Report: monthly cost estimate and savings

**Status: DONE, NEEDS VERIFICATION (2026-12-19).** Estimate refined for the owner's actual usage (mainly voice, a little SMS, Canadian numbers, 10-15 calls a month of 10-15 minutes each). The figures below were the first-pass US estimate. For the final Canadian-rate estimate and its sources, see "Cost model" in `CLAUDE.md`. Still to verify: the billing increment, whether Canada requires SMS registration, and the actual rates against the Twilio console usage export.

Source: cost agent. Read `template.yaml`, `CLAUDE.md`, `README.md` and the handlers. No files were changed. Prices come from Twilio's published US pages and search snippets fetched on 2026-12-19; Twilio says prices can change without notice, and cached copies of the voice page disagreed. Confirm voice rates and 10DLC fees in your own console.

**Cost is almost entirely Twilio.** AWS is pennies. The README's "~$4/month" only covers AWS, so it understates the real total. Inbound calls are billed twice because every forward is bridged.

## Billable flows in the code

| Flow | Twilio charges |
|---|---|
| Someone calls your Twilio number (`/voice/outbound-menu` or `/voice/incoming`) | Two legs: inbound to the Twilio number (A) and outbound `<Dial>` to `PERSONAL_NUMBER` (B). About $0.0225 per minute (~$0.0085 + ~$0.014) |
| You call your Twilio number and it calls the last caller back (`/voice/outbound-menu`) | Two legs again (inbound plus the outbound `<Dial>`). About $0.0225 per minute. The `Say` "Connecting you…" costs nothing extra |
| `/api/call` and `/api/call-last` | `calls.create` rings you, then `<Dial>` the target: two outbound legs, about $0.028 per minute. Unanswered calls bill $0 |
| Inbound SMS forwarded to you (`/sms/incoming`) | One inbound segment plus one outbound segment |
| `/sms/send` and `/sms/reply-last` | One outbound segment each |

Per-minute call billing rounds up to the next minute on each leg.

Other billing points from the code:
- **Lambda:** 256 MB, 30 s timeout. It returns TwiML right away and doesn't hold the call open, so duration is milliseconds.
- **Logging:** `lambda_handler` prints the whole event on every request, so CloudWatch ingestion is higher than needed. Log retention is never set, so logs are kept forever. This is the only AWS cost that grows over time.
- **API Gateway:** REST API, which costs 3.5x as much per request as an HTTP API.
- **DynamoDB:** on-demand with two tiny items; essentially free.

## Current prices

- **Number:** local $1.15/month, toll-free $2.15/month.
- **Voice, local number:** inbound $0.0085/min, outbound $0.014/min (search-snippet figures, unconfirmed). Toll-free inbound is higher, roughly $0.022/min.
- **SMS (local or toll-free):** $0.0083 per segment each way, plus carrier fees. Outbound: AT&T $0.0035, T-Mobile $0.0045, Verizon $0.005, other $0.0042. Inbound about $0.0025–0.0035. About $0.0125 per outbound segment and about $0.011 per inbound segment.
- **10DLC registration (US SMS on a local number):** sole-proprietor brand $4.50 one-time, campaign vetting $15 one-time, campaign fee about $2/month (about $10 for a standard campaign). From support-page snippets; verify.
- **AWS:** API Gateway REST $3.50/million requests, HTTP $1.00/million. Lambda free tier 1M requests/month. CloudWatch ingestion about $0.50/GB.

## Scenarios (monthly, no volume discounts)

| Assumption | Low | Typical | High |
|---|---|---|---|
| Calls in, forwarded (avg minutes each) | 20 × 3 | 100 × 3 | 500 × 4 |
| Callbacks you make (avg minutes each) | 5 × 3 | 30 × 3 | 150 × 4 |
| API-initiated calls (avg minutes each) | 0 | 10 × 3 | 50 × 4 |
| SMS in, forwarded | 30 | 150 | 1000 |
| SMS out | 10 | 50 | 300 |
| Call minutes billed ($0.0225/min) | 75 → $1.69 | 390 → $8.78 | 2600 → $58.50 |
| API-call minutes ($0.028/min) | $0 | 30 → $0.84 | 200 → $5.60 |
| SMS (forwarded ≈ $0.0235, out $0.0125) | $0.83 | $4.16 | $27.25 |
| Number rental | $1.15 | $1.15 | $1.15 |
| 10DLC campaign (monthly) | $2 | $2 | $2 |
| AWS total | < $0.10 | ~$0.20 | ~$1–2 |
| **Total** | **~$5.80** | **~$17** | **~$95** |

One-time 10DLC fees (about $19.50) are extra. In the low scenario, fixed fees are about half the bill. At typical and high volume, call minutes dominate.

## Ways to make it cheaper

1. **Avoid double-billed legs.** Each forwarded call is two legs. Take calls directly on your own number and drop forwarding if hiding your number isn't essential; let voicemail or an SMS notification handle the rest. Use `/api/call` sparingly (two outbound legs, about $0.028/min vs about $0.0225/min via the callback flow).
2. **Keep a local number instead of toll-free.** Toll-free is about $1 more per month with higher inbound voice rates. Toll-free can skip 10DLC but needs its own verification.
3. **Skip 10DLC if you don't use SMS.** Voice-only needs no campaign.
4. **HTTP API instead of REST API.** Saves about 70% of request cost, but only cents in absolute terms. Needs `AWS::Serverless::HttpApi` and a rewrite of the signature URL logic. Probably skip.
5. **Cut logging.** Set `LogGroup` retention to 7–14 days (the template has none) and stop printing the full event. This also removes phone numbers and SMS bodies from CloudWatch.
6. **Lambda memory and arm64.** 128 MB with `Architectures: [arm64]` saves fractions of a cent; cold starts may be slightly slower.
7. **DynamoDB on-demand** is already optimal here.
8. **Twilio volume discounts** don't apply at this scale.

## Inputs needed for an exact figure

**Twilio**
- Console → Monitor → Usage, filtered by Voice, SMS and Phone Numbers, for the last 3 months.
- Inbound vs outbound call split and average minutes per call (Monitor → Logs → Calls, exported as CSV).
- SMS segment counts (many messages are 2+ segments) and your exact number type and rates.

**AWS**
```bash
aws ce get-cost-and-usage --time-period Start=2026-09-01,End=2026-12-01 \
  --granularity MONTHLY --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=SERVICE \
  --filter '{"Tags":{"Key":"aws:cloudformation:stack-name","Values":["<your-stack>"]}}'
# The filter needs the cost-allocation tag activated. Otherwise drop the filter and read the per-service rows.

aws logs describe-log-groups --log-group-name-prefix /aws/lambda/twilio-forwarding-app \
  --query 'logGroups[].{n:logGroupName,bytes:storedBytes,ret:retentionInDays}'
```
Also pull the request count from the API Gateway CloudWatch metric `Count`.

## Sources

- Twilio SMS pricing (US): https://www.twilio.com/en-us/sms/pricing/us.md
- Twilio Voice pricing (US): https://www.twilio.com/en-us/voice/pricing/us.md
- AWS API Gateway pricing: https://aws.amazon.com/api-gateway/pricing/
- 10DLC fees (Twilio support article seen in search results): https://support.twilio.com/hc/en-us/articles/1260803965530
