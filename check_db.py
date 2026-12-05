import sqlite3

db = "data/chatbot.db"

conn = sqlite3.connect(db)

tables = conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'"
).fetchall()

print("TABLES:")
print(tables)

print("\nJUDGE ACCOUNT:")
result = conn.execute(
    """
    SELECT id, username, role, is_active,
           failed_login_attempts, locked_until
    FROM users
    WHERE username=?
    """,
    ("judge",)
).fetchall()

print(result)

conn.close()