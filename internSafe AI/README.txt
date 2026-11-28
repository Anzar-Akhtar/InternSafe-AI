InternSafe AI local backend

Requirements: Python 3.9 or later. No third-party packages are required.

Run on Windows:
  cd "internSafe AI"
  py server.py

Open http://127.0.0.1:8000 in your browser. The server binds to localhost and
creates internsafe.sqlite3 in this folder on first start. Set PORT to use a
different port, or INTERNSAFE_DB to store the database at another path.

The backend provides persistent accounts, cookie-based sessions, per-account
check history, saved contact feedback, and rule-based checks for URLs and job
text. Passwords are stored as salted scrypt hashes. The rules are simple
warning signals, not an AI model, employer verification, or a definitive
fraud verdict. URLs are analyzed without opening or contacting the destination.

Screenshot uploads are validated and their filenames are added to history, but
the image itself is not retained and OCR is not configured. Paste the screenshot
text into the text checker when you need its contents reviewed. Feedback is
saved in the local database; it is not emailed.

This student project is intended for local development only, not production
deployment. For tests, run:
  py -m unittest -v test_server.py
