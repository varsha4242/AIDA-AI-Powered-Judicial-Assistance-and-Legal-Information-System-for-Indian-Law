import sqlite3

c = sqlite3.connect("chatbot.db")

result = c.execute(
    "SELECT id, username, role, is_active, failed_login_attempts, locked_until "
    "FROM users WHERE username=?",
    ("judge",)
).fetchall()

print("JUDGE ACCOUNT:")
print(result)

c.close()