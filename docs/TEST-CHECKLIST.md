# Final verification checklist

Run backend and frontend in separate PowerShell windows.

1. Backend: `uvicorn app.main:app --reload --host 127.0.0.1 --port 8000`
2. Open `http://127.0.0.1:8000/health`; expect healthy + database connected.
3. Frontend: `npm run dev`; open Vite localhost URL.
4. Overview should show backend Connected.
5. AI Chat: send a test prompt; requires Gemini key and available quota.
6. Memory: save a harmless test memory, refresh, delete it.
7. Voice: allow microphone, test Hindi/English recognition; browser support varies.
8. TTS: enter a sentence and press Speak text.
9. Device agent: run dry-run then explicit read-only system_info.
10. Browser agent: test only `https://example.com`.
11. Check browser console and backend terminal for errors.
12. Do not deploy to public internet until authentication, authorization, HTTPS and rate limiting exist.
