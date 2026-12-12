"""One-time Gmail authorization (Lecture 03, step 6).

    python mail/authorize.py

Opens a browser: sign in with the Gmail account that will SEND the confirmations
and allow "Send email on your behalf". Writes mail/token.json.
Needs mail/credentials.json (Desktop app OAuth client from Google Cloud Console).
Never commit credentials.json or token.json, and never show them to the LLM.
"""
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

# OAuth 權限只要求「寄信」，不能讀取信箱
SCOPES = ["https://www.googleapis.com/auth/gmail.send"]   # least privilege: send only
HERE = Path(__file__).resolve().parent
CREDENTIALS = HERE / "credentials.json"
TOKEN = HERE / "token.json"


# 第一次使用時執行：開瀏覽器登入 Google 授權，並把 token 存成 token.json
def main():
    if not CREDENTIALS.exists():
        raise SystemExit(f"Missing {CREDENTIALS}. Download the Desktop app OAuth client JSON and rename it.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved {TOKEN}. Gmail sending is authorized.")


if __name__ == "__main__":
    main()
