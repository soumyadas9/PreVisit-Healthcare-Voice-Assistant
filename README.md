# PreVisit
Voice-first pre-consultation intake prototype.

## Run
1. Copy `.env.example` to `.env` in this folder.
2. Put your Gemini key after `GEMINI_API_KEY=` in `.env`.
3. Run `docker compose up --build` from this folder.
4. Open http://localhost:3000

Without a key, the app runs a basic demo fallback. Voice input uses browser speech recognition; Chrome/Edge on localhost is recommended. Select English or Hindi before speaking.

Use fictional demo information only. The free Gemini API tier may use submitted content to improve Google's products. This is not a real clinical system: it does not diagnose, prescribe, or replace clinician verification. Production use needs consent, authentication, encryption, access controls, retention policies, clinical validation and regulatory review.
