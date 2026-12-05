AIDA — integrated security and dataset-first upgrade

This folder contains the modified EXISTING AIDA project. Do not replace it with a new demo.

1. Create/activate a Python 3.11 or 3.12 virtual environment.
2. Install: python -m pip install -r requirements.txt
3. Copy .env.example to .env and set GROQ_API_KEY, FLASK_SECRET_KEY and a strong JUDGE_PASSWORD.
4. Run: python app.py
5. Open: http://127.0.0.1:5000/

Public users:
- /public/register
- /public/login
- /public

Judge:
- /login
- /judge

Admin:
- set ADMIN_USERNAME and ADMIN_PASSWORD in .env
- /admin

Database migration happens automatically without recreating data/chatbot.db.
The chatbot now searches all four AIDA datasets before any Groq fallback.
See README.md for the complete architecture, security controls and test procedure.

IMPORTANT: The original uploaded .env contained secret-looking credentials. This modified copy contains placeholders only. Rotate/revoke any credentials from the original archive before use.
