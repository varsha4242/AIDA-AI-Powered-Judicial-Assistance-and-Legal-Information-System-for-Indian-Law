import os
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

key = os.getenv("GROQ_API_KEY")
model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

print("KEY LOADED:", bool(key))
print("KEY FORMAT:", bool(key and key.startswith("gsk_")))
print("MODEL:", model)

if not key:
    raise RuntimeError("GROQ_API_KEY is not loaded")

client = Groq(api_key=key)

response = client.chat.completions.create(
    model=model,
    messages=[
        {
            "role": "user",
            "content": "Reply with exactly: GROQ IS WORKING"
        }
    ],
)

print("GROQ RESPONSE:")
print(response.choices[0].message.content)