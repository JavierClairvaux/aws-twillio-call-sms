"""
Twilio Call & SMS Forwarding - AWS Lambda Version
With Twilio Request Signature Validation

Twilio's webhook IPs are dynamic and span a large range, making IP allowlisting
impractical. Instead, we validate the X-Twilio-Signature header which cryptographically
proves the request came from Twilio using your Auth Token.

See: https://www.twilio.com/docs/usage/security#validating-requests
"""

import json
import os
import boto3
import hmac
import hashlib
import base64
from urllib.parse import urlencode, parse_qs
from functools import wraps
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Gather, Dial
from twilio.twiml.messaging_response import MessagingResponse
from twilio.request_validator import RequestValidator

# =============================================================================
# CONFIGURATION - Set these as Lambda environment variables
# =============================================================================

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN")
TWILIO_NUMBER = os.environ.get("TWILIO_NUMBER")
PERSONAL_NUMBER = os.environ.get("PERSONAL_NUMBER")
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "twilio-app-state")

# Initialize clients
twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
request_validator = RequestValidator(TWILIO_AUTH_TOKEN)
dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(DYNAMODB_TABLE)


# =============================================================================
# TWILIO SIGNATURE VALIDATION
# =============================================================================

def validate_twilio_signature(event):
    """
    Validate that the request actually came from Twilio.
    
    Twilio signs every webhook request with X-Twilio-Signature header.
    This signature is created using your Auth Token, so only Twilio
    (and you) can generate valid signatures.
    
    Returns: (is_valid: bool, error_message: str or None)
    """
    # Get the signature from headers
    headers = event.get("headers", {})
    # Headers might be lowercase in API Gateway
    signature = headers.get("X-Twilio-Signature") or headers.get("x-twilio-signature")
    
    if not signature:
        return False, "Missing X-Twilio-Signature header"
    
    # Reconstruct the full URL that Twilio used
    # API Gateway provides these in requestContext
    request_context = event.get("requestContext", {})
    domain = request_context.get("domainName", "")
    stage = request_context.get("stage", "")
    path = event.get("path", event.get("rawPath", ""))
    
    # Build the full URL - must match EXACTLY what's configured in Twilio Console
    # API Gateway v1 (REST API): path does NOT include stage
    # API Gateway v2 (HTTP API): path includes stage
    if stage and not path.startswith(f"/{stage}"):
        url = f"https://{domain}/{stage}{path}"
    else:
        url = f"https://{domain}{path}"
    
    # Parse the POST parameters
    body = event.get("body", "")
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    
    # Twilio sends form-encoded data
    params = {}
    if body:
        # IMPORTANT: keep_blank_values=True is required!
        # Twilio includes empty params (like ToCity=) in signature calculation
        parsed = parse_qs(body, keep_blank_values=True)
        params = {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}
    
    # Debug logging - check CloudWatch to see what URL is being validated
    print(f"Signature validation:")
    print(f"  Constructed URL: {url}")
    print(f"  Signature: {signature}")
    print(f"  Params: {list(params.keys())}")
    
    # Validate the signature
    is_valid = request_validator.validate(url, params, signature)
    
    # If validation failed, try alternative URL formats
    # API Gateway URL reconstruction can be tricky
    if not is_valid:
        alternative_urls = [
            f"https://{domain}{path}",  # Without stage
            f"https://{domain}/{stage}{path}",  # With stage
            f"https://{domain}/{stage}{path}/",  # With trailing slash
        ]
        for alt_url in alternative_urls:
            if alt_url != url:
                print(f"  Trying alternative URL: {alt_url}")
                if request_validator.validate(alt_url, params, signature):
                    print(f"  SUCCESS with: {alt_url}")
                    is_valid = True
                    break
    
    if not is_valid:
        print(f"Signature validation failed:")
        print(f"  URL: {url}")
        print(f"  Signature: {signature}")
        print(f"  Params: {params}")
        return False, "Invalid Twilio signature"
    
    return True, None


def require_twilio_signature(handler):
    """
    Decorator to require valid Twilio signature for webhook endpoints.
    """
    @wraps(handler)
    def wrapper(event):
        is_valid, error = validate_twilio_signature(event)
        if not is_valid:
            print(f"Twilio signature validation failed: {error}")
            return {
                "statusCode": 403,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": error})
            }
        return handler(event)
    return wrapper


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def parse_body(event):
    """Parse form-encoded or JSON body from API Gateway event."""
    body = event.get("body", "")
    
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    
    # Check if it's form-encoded (Twilio webhooks)
    if "=" in body and "&" in body or "=" in body:
        parsed = parse_qs(body)
        return {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}
    
    # Try JSON
    try:
        return json.loads(body) if body else {}
    except:
        return {}


def twiml_response(twiml):
    """Return TwiML response for API Gateway."""
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/xml"},
        "body": str(twiml)
    }


def json_response(data, status=200):
    """Return JSON response for API Gateway."""
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(data)
    }


def get_last_sender():
    """Get last SMS sender from DynamoDB."""
    try:
        response = table.get_item(Key={"pk": "last_sms_sender"})
        return response.get("Item", {})
    except:
        return {}


def set_last_sender(number, body):
    """Store last SMS sender in DynamoDB."""
    table.put_item(Item={
        "pk": "last_sms_sender",
        "number": number,
        "body": body
    })


def get_last_caller():
    """Get last caller from DynamoDB."""
    try:
        response = table.get_item(Key={"pk": "last_caller"})
        return response.get("Item", {})
    except:
        return {}


def set_last_caller(number):
    """Store last caller in DynamoDB."""
    table.put_item(Item={
        "pk": "last_caller",
        "number": number
    })


def get_query_params(event):
    """Get query string parameters."""
    return event.get("queryStringParameters") or {}


# =============================================================================
# API KEY VALIDATION (for your own API endpoints)
# =============================================================================

API_KEY = os.environ.get("API_KEY")  # Optional: Set this to protect your API endpoints


def validate_api_key(event):
    """
    Validate API key for non-Twilio endpoints (your own API calls).
    """
    if not API_KEY:
        return True, None  # No API key configured, skip validation
    
    headers = event.get("headers", {})
    provided_key = headers.get("X-API-Key") or headers.get("x-api-key")
    
    if not provided_key:
        return False, "Missing X-API-Key header"
    
    if provided_key != API_KEY:
        return False, "Invalid API key"
    
    return True, None


def require_api_key(handler):
    """
    Decorator to require API key for your own endpoints.
    """
    @wraps(handler)
    def wrapper(event):
        is_valid, error = validate_api_key(event)
        if not is_valid:
            return {
                "statusCode": 401,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": error})
            }
        return handler(event)
    return wrapper


# =============================================================================
# TWILIO WEBHOOK HANDLERS (require Twilio signature)
# =============================================================================

@require_twilio_signature
def handle_sms_incoming(event):
    """Webhook for incoming SMS - forwards to personal number."""
    params = parse_body(event)
    from_number = params.get("From", "")
    body = params.get("Body", "")
    
    # Store last sender
    set_last_sender(from_number, body)
    
    print(f"SMS from {from_number}: {body}")
    
    # Forward to personal number
    resp = MessagingResponse()
    resp.message(f"From {from_number}:\n{body}", to=PERSONAL_NUMBER)
    
    return twiml_response(resp)


@require_twilio_signature
def handle_voice_incoming(event):
    """Webhook for incoming calls - forwards to personal number."""
    params = parse_body(event)
    from_number = params.get("From", "")
    
    print(f"Incoming call from {from_number}")
    
    resp = VoiceResponse()
    # callerId=From means YOU see who's actually calling
    # The caller still sees your Twilio number (that's what they dialed)
    dial = Dial(caller_id=from_number, timeout=30)
    dial.number(PERSONAL_NUMBER)
    resp.append(dial)
    
    return twiml_response(resp)


@require_twilio_signature
def handle_voice_outbound_menu(event):
    """
    When YOU call your Twilio number: automatically call back the last caller.
    When OTHERS call: forward to your phone showing their number, and store their number.
    """
    params = parse_body(event)
    from_number = params.get("From", "")
    
    resp = VoiceResponse()
    
    if from_number == PERSONAL_NUMBER:
        # You're calling - call back the last person who called you
        last_caller = get_last_caller()
        
        if last_caller.get("number"):
            resp.say("Connecting you to the last caller.", voice="alice")
            # They see your Twilio number, not your personal number
            dial = Dial(caller_id=TWILIO_NUMBER, timeout=30)
            dial.number(last_caller["number"])
            resp.append(dial)
        else:
            resp.say("No recent callers to call back. Goodbye.", voice="alice")
    else:
        # Someone else calling - store their number and forward to you
        set_last_caller(from_number)
        dial = Dial(caller_id=from_number, timeout=30)
        dial.number(PERSONAL_NUMBER)
        resp.append(dial)
    
    return twiml_response(resp)


@require_twilio_signature
def handle_voice_connect_outbound(event):
    """Connects your call to the dialed number."""
    params = parse_body(event)
    digits = params.get("Digits", "")
    
    # Format number
    if len(digits) == 10:
        dial_number = f"+1{digits}"
    elif len(digits) == 11 and digits.startswith("1"):
        dial_number = f"+{digits}"
    else:
        dial_number = f"+{digits}"
    
    print(f"Connecting outbound call to {dial_number}")
    
    resp = VoiceResponse()
    resp.say("Connecting your call.", voice="alice")
    
    dial = Dial(caller_id=TWILIO_NUMBER, timeout=30)
    dial.number(dial_number)
    resp.append(dial)
    
    return twiml_response(resp)


@require_twilio_signature
def handle_voice_call_last_sender(event):
    """Call the last SMS sender."""
    last_sender = get_last_sender()
    
    resp = VoiceResponse()
    
    if not last_sender.get("number"):
        resp.say("No one has texted you recently.", voice="alice")
        return twiml_response(resp)
    
    resp.say("Calling the last person who texted you.", voice="alice")
    
    dial = Dial(caller_id=TWILIO_NUMBER, timeout=30)
    dial.number(last_sender["number"])
    resp.append(dial)
    
    return twiml_response(resp)


@require_twilio_signature
def handle_voice_api_connect(event):
    """TwiML for API-initiated calls."""
    query = get_query_params(event)
    target = query.get("target", "")
    
    resp = VoiceResponse()
    resp.say("Connecting you now.", voice="alice")
    
    dial = Dial(caller_id=TWILIO_NUMBER, timeout=30)
    dial.number(target)
    resp.append(dial)
    
    return twiml_response(resp)


# =============================================================================
# YOUR API HANDLERS (require API key)
# =============================================================================

@require_api_key
def handle_sms_send(event):
    """API: Send SMS from Twilio number."""
    data = parse_body(event)
    to_number = data.get("to")
    body = data.get("body")
    
    if not to_number or not body:
        return json_response({"error": "Missing 'to' or 'body'"}, 400)
    
    message = twilio_client.messages.create(
        body=body,
        from_=TWILIO_NUMBER,
        to=to_number
    )
    
    return json_response({"status": "sent", "sid": message.sid})


@require_api_key
def handle_sms_reply_last(event):
    """API: Reply to last SMS sender."""
    data = parse_body(event)
    body = data.get("body")
    
    last_sender = get_last_sender()
    if not last_sender.get("number"):
        return json_response({"error": "No recent SMS sender"}, 404)
    
    if not body:
        return json_response({"error": "Missing 'body'"}, 400)
    
    message = twilio_client.messages.create(
        body=body,
        from_=TWILIO_NUMBER,
        to=last_sender["number"]
    )
    
    return json_response({
        "status": "sent",
        "sid": message.sid,
        "to": last_sender["number"]
    })


@require_api_key
def handle_sms_last_sender(event):
    """API: Get last SMS sender info."""
    return json_response(get_last_sender())


@require_api_key
def handle_api_call(event):
    """API: Initiate outbound call."""
    data = parse_body(event)
    to_number = data.get("to")
    
    if not to_number:
        return json_response({"error": "Missing 'to' number"}, 400)
    
    # Get the API Gateway URL from the event
    api_url = f"https://{event['requestContext']['domainName']}/{event['requestContext']['stage']}"
    
    call = twilio_client.calls.create(
        to=PERSONAL_NUMBER,
        from_=TWILIO_NUMBER,
        url=f"{api_url}/voice/api-connect?target={to_number}"
    )
    
    return json_response({"status": "initiated", "sid": call.sid})


@require_api_key
def handle_api_call_last(event):
    """API: Call the last SMS sender."""
    last_sender = get_last_sender()
    
    if not last_sender.get("number"):
        return json_response({"error": "No recent SMS sender"}, 404)
    
    api_url = f"https://{event['requestContext']['domainName']}/{event['requestContext']['stage']}"
    
    call = twilio_client.calls.create(
        to=PERSONAL_NUMBER,
        from_=TWILIO_NUMBER,
        url=f"{api_url}/voice/api-connect?target={last_sender['number']}"
    )
    
    return json_response({
        "status": "initiated",
        "sid": call.sid,
        "calling": last_sender["number"]
    })


# =============================================================================
# PUBLIC ENDPOINTS (no auth required)
# =============================================================================

def handle_health(event):
    """Health check endpoint."""
    return json_response({
        "status": "running",
        "twilio_number": TWILIO_NUMBER,
        "security": {
            "twilio_webhooks": "Protected by X-Twilio-Signature validation",
            "api_endpoints": "Protected by X-API-Key header" if API_KEY else "UNPROTECTED - Set API_KEY env var"
        },
        "endpoints": {
            "twilio_webhooks": {
                "POST /sms/incoming": "SMS webhook (Twilio signature required)",
                "POST /voice/outbound-menu": "Voice webhook (Twilio signature required)",
                "POST /voice/connect-outbound": "Voice connect (Twilio signature required)",
            },
            "api": {
                "POST /sms/send": "Send SMS (API key required)",
                "POST /sms/reply-last": "Reply to last sender (API key required)",
                "GET /sms/last-sender": "Get last sender (API key required)",
                "POST /api/call": "Initiate call (API key required)",
                "POST /api/call-last": "Call last sender (API key required)",
            }
        }
    })


# =============================================================================
# LAMBDA HANDLER - Routes requests to appropriate handler
# =============================================================================

ROUTES = {
    # Twilio webhooks (signature validated)
    ("POST", "/sms/incoming"): handle_sms_incoming,
    ("POST", "/voice/incoming"): handle_voice_incoming,
    ("POST", "/voice/outbound-menu"): handle_voice_outbound_menu,
    ("POST", "/voice/connect-outbound"): handle_voice_connect_outbound,
    ("POST", "/voice/call-last-sender"): handle_voice_call_last_sender,
    ("POST", "/voice/api-connect"): handle_voice_api_connect,
    
    # Your API (API key protected)
    ("POST", "/sms/send"): handle_sms_send,
    ("POST", "/sms/reply-last"): handle_sms_reply_last,
    ("GET", "/sms/last-sender"): handle_sms_last_sender,
    ("POST", "/api/call"): handle_api_call,
    ("POST", "/api/call-last"): handle_api_call_last,
    
    # Public
    ("GET", "/"): handle_health,
}


def lambda_handler(event, context):
    """Main Lambda entry point."""
    print(f"Event: {json.dumps(event)}")
    
    method = event.get("httpMethod", event.get("requestContext", {}).get("http", {}).get("method", ""))
    path = event.get("path", event.get("rawPath", ""))
    
    # Remove stage prefix if present (e.g., /prod/sms/incoming -> /sms/incoming)
    stage = event.get("requestContext", {}).get("stage", "")
    if stage and path.startswith(f"/{stage}"):
        path = path[len(f"/{stage}"):]
    
    route_key = (method, path)
    
    handler = ROUTES.get(route_key)
    
    if handler:
        try:
            return handler(event)
        except Exception as e:
            print(f"Error: {str(e)}")
            import traceback
            traceback.print_exc()
            return json_response({"error": str(e)}, 500)
    else:
        return json_response({
            "error": "Not found",
            "method": method,
            "path": path,
            "available_routes": [f"{m} {p}" for m, p in ROUTES.keys()]
        }, 404)
