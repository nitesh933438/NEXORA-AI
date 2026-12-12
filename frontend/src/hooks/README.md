# Browser voice hook
`useBrowserVoice()` uses the browser's built-in Web Speech APIs for speech-to-text and text-to-speech.
Support and language availability depend on browser and operating system. It does not upload audio
to NEXORA's backend. Integrate into a page with microphone permission UX before calling `start()`.
