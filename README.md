# Twilio Call & SMS Forwarding - AWS Lambda

Forward calls/SMS through Twilio with caller ID masking. Secured with Twilio signature validation.

## Features
- Forward incoming SMS to your phone
- Forward incoming calls to your phone  
- Call back the last caller by dialing your Twilio number
- Reply to last SMS sender via API
- Call last SMS sender via API

## Quick Deploy

### 1. Get Twilio Credentials

1. **Create account**: [twilio.com/try-twilio](https://www.twilio.com/try-twilio)

2. **Get API credentials** from [Twilio Console](https://console.twilio.com) dashboard:
   - **Account SID**: Starts with `AC...` (visible on dashboard)
   - **Auth Token**: Click "Show" to reveal

3. **Buy a phone number**: 
   - Go to Phone Numbers → Manage → [Buy a number](https://console.twilio.com/us1/develop/phone-numbers/manage/search)
   - Ensure **Voice** and **SMS** capabilities are checked
   - Note the number in E.164 format: `+12025551234`

4. **Verify your personal number** (trial accounts only):
   - Go to Phone Numbers → Manage → [Verified Caller IDs](https://console.twilio.com/us1/develop/phone-numbers/manage/verified)
   - Add your personal phone number

### 2. Install AWS Tools
```bash
# Install AWS SAM CLI
brew install aws-sam-cli  # or see https://docs.aws.amazon.com/sam/latest/userguide/install-sam-cli.html

# Configure AWS credentials
aws configure
```

### 3. Deploy
```bash
# Generate API key
openssl rand -hex 32

# Copy and edit config file
cp samconfig.toml.example samconfig.toml
nano samconfig.toml  # Fill in your values
```

**Edit `samconfig.toml`:**
```toml
parameter_overrides = [
    "TwilioAccountSid=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "TwilioAuthToken=your_auth_token_here",
    "TwilioNumber=+12025551234",
    "PersonalNumber=+19876543210",
    "ApiKey=your_generated_api_key"
]
```

**Deploy:**
```bash
sam build
sam deploy
```

That's it—no interactive prompts. Run `sam deploy` again anytime to update.

### 4. Configure Twilio Webhooks

After deployment, SAM outputs your webhook URLs. Go to [Twilio Console → Phone Numbers → Your Number](https://console.twilio.com/us1/develop/phone-numbers/manage/incoming):

| Setting | Value |
|---------|-------|
| **Voice → A call comes in** | `https://YOUR_API.execute-api.REGION.amazonaws.com/Prod/voice/outbound-menu` |
| **Messaging → A message comes in** | `https://YOUR_API.execute-api.REGION.amazonaws.com/Prod/sms/incoming` |

Set both to **POST**.

## Usage

### Automatic (via Twilio webhooks)
- **Someone texts your Twilio number** → Forwarded to your phone
- **Someone calls your Twilio number** → Rings your phone (their number stored as last caller)
- **You call your Twilio number** → Automatically calls back the last caller (they see your Twilio number)

### API (requires X-API-Key header)
```bash
# Send SMS
curl -X POST https://YOUR_API/sms/send \
  -H "X-API-Key: YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"to": "+1234567890", "body": "Hello"}'

# Reply to last person who texted
curl -X POST https://YOUR_API/sms/reply-last \
  -H "X-API-Key: YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"body": "Thanks for your message"}'

# Call any number (calls your phone first, then connects)
curl -X POST https://YOUR_API/api/call \
  -H "X-API-Key: YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"to": "+1234567890"}'

# Call last person who texted (calls your phone first, then connects)
curl -X POST https://YOUR_API/api/call-last \
  -H "X-API-Key: YOUR_KEY"

# Get last sender info
curl https://YOUR_API/sms/last-sender \
  -H "X-API-Key: YOUR_KEY"
```

## Security

**Why not IP allowlisting?** Twilio's webhook IPs are dynamic and unpublished—they explicitly say IP filtering is impractical.

**Instead, we use:**
| Endpoint | Protection |
|----------|------------|
| Twilio webhooks | `X-Twilio-Signature` validation (cryptographic, uses your Auth Token) |
| Your API | `X-API-Key` header |

Unsigned requests return 403. Missing/invalid API key returns 401.

## Cost Estimate
~$4/month (Lambda + API Gateway + DynamoDB on-demand)

## Troubleshooting

**"Invalid Twilio signature"**
- Verify `TWILIO_AUTH_TOKEN` matches your Twilio Console exactly
- Check CloudWatch Logs for the URL being validated

**Webhook not working**
- Confirm webhook URLs in Twilio Console match SAM output exactly
- Check Lambda CloudWatch Logs for errors

**Trial account limitations**
- Verify your personal number at: Phone Numbers → Verified Caller IDs
