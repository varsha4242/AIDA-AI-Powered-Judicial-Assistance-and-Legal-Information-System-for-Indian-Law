import sqlite3
import os
from dotenv import load_dotenv
from werkzeug.security import check_password_hash

load_dotenv()

password = os.getenv("JUDGE_PASSWORD")

conn = sqlite3.connect("data/chatbot.db")

row = conn.execute(
    "SELECT password_hash FROM users WHERE username=? AND role='judge'",
    ("judge",)
).fetchone()

conn.close()

if not row:
    print("Judge account not found.")
else:
    password_hash = row[0]

    print("Password configured:", bool(password))
    print("Password hash exists:", bool(password_hash))

    if password and password_hash:
        print("PASSWORD MATCH:", check_password_hash(password_hash, password))
    else:
        print("Cannot test password because password/hash is missing.")