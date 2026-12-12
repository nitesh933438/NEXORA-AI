# Browser agent foundation
```powershell
cd "C:\Project Folder\NEXORA-AI\browser-agent"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
py -m playwright install chromium
py browser_agent.py https://example.com
```
Change `ALLOWED_HOSTS` in `browser_agent.py` only for sites you own or are authorized to automate.
This starter intentionally does not handle passwords, OTPs, purchases, or private accounts.
