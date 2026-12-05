# AIDA — AI Direct Advice

AIDA is an existing Flask-based AI judicial-support application. This version upgrades the existing project with authenticated public users, secure role-based access, dataset-first retrieval, Groq fallback, conversation provenance, audit logging, and safer document handling.

AIDA is a **judge-support system, not a replacement for judges**. It must not make final judicial determinations.

## 1. Requirements

- Python 3.11 or 3.12 recommended
- Windows, macOS, or Linux
- Internet access only when Groq/translation/speech services are required

## 2. Install

From the folder containing `app.py`:

### Windows
```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### macOS/Linux
```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## 3. Configure `.env`

Copy `.env.example` to `.env` if needed. Set at least:

```text
GROQ_API_KEY=your_real_groq_key
GROQ_MODEL=openai/gpt-oss-20b

FLASK_SECRET_KEY=use-a-long-random-secret
COOKIE_SECURE=0

JUDGE_USERNAME=judge
JUDGE_PASSWORD=Use-A-Strong-Judge-Password-123!

DATASET_THRESHOLD=0.30
RATELIMIT_STORAGE_URI=memory://
```

For HTTPS production deployment set:

```text
COOKIE_SECURE=1
```

Optional administrator account:

```text
ADMIN_USERNAME=admin
ADMIN_PASSWORD=Use-A-Strong-Admin-Password-123!
```

Never commit `.env`.

## 4. Important secret rotation

The original project archive contained secret-looking Groq/Hugging Face credentials in `.env`. They were removed from the modified project and replaced with placeholders.

**Rotate/revoke those old credentials before using the project.** Never reuse credentials that have been exposed in an archive, chat, Git repository, screenshot, or log.

## 5. Start the existing application

```bash
python app.py
```

Open:

- Home: `http://127.0.0.1:5000/`
- Public login: `http://127.0.0.1:5000/public/login`
- Public registration: `http://127.0.0.1:5000/public/register`
- Public assistant: `http://127.0.0.1:5000/public`
- Judicial workspace: `http://127.0.0.1:5000/login`
- Admin workspace: `http://127.0.0.1:5000/admin` (only when an admin account is configured)

## 6. Database migration

The existing `data/chatbot.db` is the authoritative database.

Startup migration:

- preserves existing users, conversations, documents, sessions, and data
- adds missing authentication/security columns
- migrates legacy `users.password` values into `password_hash`
- clears the old password column
- creates `audit_logs`
- adds `source_type` and `dataset_used` to conversations
- assigns previously owner-less conversations to an existing judge where possible
- never recreates or deletes `chatbot.db`

A safe copy of the database should still be made before deployment.

## 7. User registration

Public registration requires:

- full name
- email
- strong password
- confirmation

Password policy:

- 12–128 characters
- uppercase letter
- lowercase letter
- number
- special character

Passwords are stored only as secure Werkzeug hashes.

New public accounts receive role:

```text
user
```

Legacy `public` accounts remain supported for compatibility.

## 8. Excel registration record

`data/users.xlsx` is generated from SQLite.

It contains only:

- User ID
- Full Name
- Email
- Role
- Account Status
- Registration Date
- Last Login

It never contains passwords or password hashes.

SQLite remains the authentication authority. Excel is only a safe registration/reporting mirror.

The export uses a lock file plus atomic replacement to reduce concurrent-write corruption.

## 9. Roles

### User
- register/login/logout
- public AIDA chatbot
- own conversation history
- own account information
- no judge APIs

### Judge
- existing judicial workspace
- legal datasets
- case/session functionality
- document analysis
- judge-only APIs

### Admin
- user management
- account enable/disable
- security audit log
- no password/hash display

Authorization is checked server-side. Hiding a frontend button does not grant access.

## 10. Dataset-first chatbot pipeline

Every substantive chatbot request follows:

```text
User question
   ↓
Authentication
   ↓
Input validation
   ↓
Search original question in local datasets
   ↓
If needed, translate only after local search
   ↓
Search local datasets again
   ↓
Relevance threshold
   ↓
Relevant dataset result?
 ┌───────────────┴───────────────┐
 YES                             NO
 ↓                                ↓
Dataset answer                   Groq fallback
 ↓                                ↓
source_type=dataset              source_type=groq
 ↓                                ↓
Save conversation                Save conversation
```

Local datasets searched include:

1. `data/Indian_Laws.xlsx`
2. `data/lawyer_knowledge_base.csv`
3. `data/New_Disposed_Cases.csv`
4. `data/New_Ongoing_Cases_5700.csv`

The threshold is configurable with:

```text
DATASET_THRESHOLD=0.30
```

The application does not blindly return the nearest row.

## 11. Source tracking

Each chatbot response records:

- `source_type`
- `dataset_used`
- relevance/confidence information in the API response

Dataset responses identify the dataset used.

Groq fallback responses explicitly say:

```text
Source:
AI-generated response using Groq

Dataset status:
No sufficiently relevant information was found in the AIDA knowledge base.
```

The Groq prompt also instructs the model not to fabricate laws, sections, case citations, punishments, or judicial outcomes.

## 12. Conversation security

Conversations are stored in `chatbot.db` with:

- authenticated `owner_id`
- session ID
- user message
- assistant response
- category
- source type
- dataset used
- timestamp

Users can retrieve only their own history.

Frontend-supplied `user_id` values are never used to authorize access.

## 13. Document security

Existing judge document functionality is preserved.

Allowed types:

- PDF
- DOCX
- TXT

Checks include:

- extension
- secure filename
- basic file signature/content check
- application upload-size limit
- user/session ownership
- storage outside `static/`

Documents are associated with the authenticated owner and session.

## 14. Security controls

Implemented:

- session-based authentication
- secure password hashing
- role-based authorization
- login failure counters
- temporary account lockout
- generic login errors
- CSRF tokens for state-changing requests
- HttpOnly/SameSite session cookies
- optional Secure cookie for HTTPS
- security headers
- parameterized SQLite queries
- secure filenames
- upload restrictions
- rate limits on login, registration, chat, speech, uploads and other expensive endpoints
- audit logging
- friendly public errors
- no password/API-key logging
- no API keys in frontend code
- no password fields in Excel

The bundled fallback rate limiter is process-local. For a multi-worker deployment, use a shared rate-limit store such as Redis with a production rate-limiting extension.

## 15. Testing

Run:

```bash
python self_test.py
```

The smoke tests use a temporary database and test:

- registration
- duplicate registration
- login
- generic invalid-login handling
- dataset-first retrieval
- judge endpoint denial for a public user
- password-hash-only storage
- safe Excel export

The project source is also checked with:

```bash
python -m compileall .
```

## 16. Existing functionality preserved

The modified project retains the existing:

- AIDA interface
- Indian law dataset
- lawyer knowledge base
- disposed/ongoing case datasets
- judge workspace
- case sessions
- document extraction
- translation and speech features
- existing Flask application structure
- Groq integration

The major behavioral change is intentional: **local AIDA datasets are now checked before Groq fallback.**

## 17. Academic/project architecture

```text
                         ┌──────────────────┐
                         │ Public / Judge    │
                         │ / Admin User      │
                         └────────┬─────────┘
                                  │
                         Authentication + RBAC
                                  │
                              CSRF/Input
                                  │
                         ┌────────▼─────────┐
                         │ AIDA Chat API    │
                         └────────┬─────────┘
                                  │
                       ┌──────────▼──────────┐
                       │ DatasetFirstRetriever│
                       └──────────┬──────────┘
                                  │
        ┌─────────────────────────┼─────────────────────────┐
        │                         │                         │
 Indian_Laws.xlsx      lawyer_knowledge_base.csv   Case datasets
        │                         │                         │
        └─────────────────────────┼─────────────────────────┘
                                  │
                         Relevance threshold
                                  │
                    ┌─────────────┴─────────────┐
                    │                           │
                  Found                       Not found
                    │                           │
             Dataset answer                  Groq
                    │                           │
                    └─────────────┬─────────────┘
                                  │
                       Source/provenance
                                  │
                         Conversation DB
                                  │
                         Audit information
```

Final judicial decisions remain the responsibility of the authorized judge.
