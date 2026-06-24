# LoopIn Interaction Logs

## AI-Human Collaboration

This project used ChatGPT as a technical and product development assistant throughout the hackathon process.

### Key AI-assisted tasks
- Ideated LoopIn as a cross-platform chat relay protocol.
- Refined the product from a generic web chat room into a protocol bridge for Telegram and WhatsApp.
- Designed the FastAPI backend structure.
- Integrated Telegram Bot API webhook flow.
- Integrated Twilio WhatsApp Sandbox webhook flow.
- Added WhatsApp relay group functionality.
- Added media relay support for images, documents, audio, and videos.
- Added AI assistant commands such as `/loopin summarize`, `/loopin actionitems`, `/loopin catchup`, and `/loopin translate`.
- Debugged webhook, ngrok, Render deployment, Twilio outbound, and bridge-state issues.
- Drafted the project pitch, problem statement, dataset rationale, and deployment instructions.

### Example AI prompts used
- “Let’s make LoopIn for PyCon hackathon.”
- “How do I create a Telegram bot?”
- “How can I integrate WhatsApp here?”
- “Why are Telegram messages not relayed to WhatsApp?”
- “Can I host it publicly?”
- “One-sentence pitch required.”
- “Datasets used and rationale.”

## Human-Human Collaboration

### Contributors and roles
- Tejaaswin V: project ideation, product direction, Telegram bot setup, Twilio Sandbox setup, testing, deployment, and pitch preparation.
- Madichetti Akshara: team member involved in product testing, WhatsApp relay validation, user-flow feedback, presentation refinement, and overall hackathon collaboration.
- WhatsApp sandbox participants: helped test WhatsApp join flow, message relay, and group relay behavior.
- Telegram test group participants: helped test Telegram-to-WhatsApp relay and bot command behavior.

### Stakeholder/testing feedback
- Early feedback showed the product should not be positioned as a new chat room app, but as a protocol bridge between native platforms.
- Testing showed the need for clearer group names instead of generic platform labels.
- WhatsApp testing revealed the need for a relay-group model because Twilio Sandbox does not support native WhatsApp group bot joining.
- Live testing revealed the need for smoother background relays and debug endpoints.

## Privacy and Security Notes

- API keys, Twilio auth tokens, Telegram bot tokens, phone numbers, and private messages are excluded or anonymized.
- The repository does not include `.env`.
- Interaction logs focus on development process, not private user conversations.
