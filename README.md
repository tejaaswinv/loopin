# LoopIn PyCon MVP v14 Smooth Relay

LoopIn is a cross-platform bridge protocol for native chat apps. This MVP demonstrates:

- Telegram group/channel ↔ LoopIn protocol ↔ WhatsApp relay group
- Web protocol monitor for demo visibility
- OpenAI/Mock AI bridge commands: summarize, action items, catch-up, translate
- Media relay for common image/audio/video/document formats

## What changed in v14

v14 is focused on demo smoothness:

- Incoming Telegram/Twilio webhooks now acknowledge quickly.
- Outbound delivery to Telegram and WhatsApp runs in the background.
- Telegram and WhatsApp fan-out sends run concurrently instead of one-by-one.
- The web console auto-refreshes status every 5 seconds.
- The UI now shows the WhatsApp join command clearly: `/loopin join BRIDGECODE`.
- The UI shows recent relay events with basic delivery status and elapsed time.

## Run

```bash
cd loopin
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.app.main:app --reload
```

Open:

```text
http://localhost:8000
```

## Required `.env`

```env
TWILIO_ACCOUNT_SID=your_twilio_account_sid
TWILIO_AUTH_TOKEN=your_twilio_auth_token
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
WHATSAPP_TO=whatsapp:+65YOUR_NUMBER
WHATSAPP_TO_LIST=

TELEGRAM_BOT_TOKEN=your_telegram_bot_token
PUBLIC_BASE_URL=https://your-current-ngrok-url.ngrok-free.app
LOOPIN_WEBHOOK_SECRET=dev-secret

AI_PROVIDER=mock
AI_API_KEY=
AI_MODEL=
AI_BASE_URL=
AI_CONTEXT_MESSAGES=40
```

## Twilio Sandbox URLs

Set these once in Twilio Sandbox:

```text
When a message comes in:
https://YOUR_NGROK_URL/whatsapp/twilio-webhook

Status callback URL:
https://YOUR_NGROK_URL/whatsapp/status-callback
```

Both should use POST.

## Demo flow

1. Click **Start clean demo**.
2. Click **Set Telegram webhook**.
3. Add your bot to a Telegram group.
4. Send the Telegram command shown in the UI.
5. Ask each WhatsApp sandbox participant to send the WhatsApp join command shown in the UI.
6. Send messages both ways.
7. Use `/loopin summarize`, `/loopin actionitems`, `/loopin catchup`, or `/loopin translate Tamil` from Telegram or WhatsApp.

## Debug endpoints

```text
/api/demo/status
/api/demo/relay-events
/telegram/debug
/whatsapp/status
/openai/status
```


## v15 WhatsApp outbound debugging

If Telegram messages appear in the LoopIn web monitor but do not reach WhatsApp, use the new button **Test WhatsApp outbound** or call:

```bash
curl -s -X POST http://localhost:8000/whatsapp/test-send/YOUR_BRIDGE_CODE | python3 -m json.tool
```

Then check:

```bash
curl -s http://localhost:8000/api/demo/relay-events | python3 -m json.tool
curl -s http://localhost:8000/whatsapp/status | python3 -m json.tool
```

The debug output masks phone numbers and shows Twilio HTTP status/error details so you can tell whether the problem is: no WhatsApp participants on that bridge, Twilio credentials, or sandbox membership.
