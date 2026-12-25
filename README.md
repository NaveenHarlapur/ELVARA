# ELVARA — Smart Medicine Return and Safe Disposal Platform

Phase 2 build for the **ELVARA** college mini project, built with **Python Flask**, **SQLite**, **Werkzeug** password hashing, semantic HTML, custom CSS, and lightweight vanilla JavaScript.

> **Safety Notice:** Automated OCR extraction planned for future phases is intended strictly for identifying printed packaging details (such as medicine name, strength, batch label, and expiry date). It does **not** determine whether a medicine is safe to use, consume, or redistribute.

## Project Structure

```text
elvara/
├── app.py                        # Flask app factory, public & dashboard routes, CLI
├── auth.py                       # Auth Blueprint (signup/login/logout), CSRF, RBAC guards
├── database.py                   # Isolated SQLite repository (swappable for Firestore)
├── requirements.txt              # Python dependencies
├── README.md                     # Setup, admin bootstrap, and usage instructions
├── instance/                     # Auto-created local runtime directory (do not commit)
│   ├── elvara.db                 # SQLite database (auto-initialized)
│   └── .secret_key               # Generated local session key when SECRET_KEY unset
├── templates/
│   ├── base.html                 # Shared layout, navbar, flash banners, footer
│   ├── index.html                # Landing page (preserved from Phase 1)
│   ├── dashboard.html            # Protected User Dashboard
│   ├── admin_dashboard.html      # Protected Admin Dashboard placeholder
│   └── auth/
│       ├── login.html            # Login page
│       └── signup.html           # Registration page
└── static/
    ├── css/style.css             # Warm ivory, forest green, sage & muted yellow theme
    ├── js/script.js              # Nav, journey preview, modals, password & flash UX
    └── images/
        ├── elvara-mark.svg
        ├── hero-still-life.jpg
        └── about-pharmacy.jpg
```

## Implemented Features (Phase 2)

- **Public Landing Page:** Preserved from Phase 1 with navbar updated for real Login, Sign Up, Dashboard, Admin (when admin), and Logout actions.
- **User Signup (`/signup`):** Full name, email, phone, password, confirm password with server-side validation, unique email enforcement, password strength check (8+ chars, letters + numbers), and automatic `user` role assignment.
- **User Login (`/login`) & Logout (`/logout`):** Werkzeug salted password hashing, secure session cookies (`HttpOnly`, `SameSite=Lax`, configurable `Secure`), CSRF tokens on all POST forms, and safe open-redirect checks.
- **Role-Based Access Control:** Supports `user` and `admin` roles. Public signup never accepts or assigns `admin`.
- **Protected User Dashboard (`/dashboard`):** Welcome banner, sidebar navigation, My Profile section, Medicine Return Requests placeholder (Phase 3), and Logout button.
- **Protected Admin Dashboard (`/admin`):** Restricted to `admin` accounts (`403` for regular users), showing summary counts and a read-only registered accounts directory without password hashes.
- **Swappable Persistence (`database.py`):** All SQLite operations are isolated so the storage layer can later be replaced with Firebase Firestore.

OCR scanning, Firebase integration, medicine return processing, and IoT hardware are intentionally **not** implemented in this phase.

## Local Setup & Launch

1. Open a terminal in the project directory:

   ```powershell
   cd C:\Users\NAVEEN\.gemini\antigravity\scratch\elvara
   ```

2. (Recommended) Create and activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Install dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

4. Start the Flask development server:

   ```powershell
   python app.py
   ```

5. Open in your browser:
   - Landing page: http://127.0.0.1:5000/
   - Signup: http://127.0.0.1:5000/signup
   - Login: http://127.0.0.1:5000/login
   - User Dashboard (protected): http://127.0.0.1:5000/dashboard
   - Admin Dashboard (admin only): http://127.0.0.1:5000/admin
   - Health check: http://127.0.0.1:5000/health

## Creating an Admin Account (No Hardcoded Passwords)

### Option A — Environment Variables (checked on startup)

Set these before running `python app.py`:

```powershell
$env:ELVARA_ADMIN_EMAIL = "admin@elvara.local"
$env:ELVARA_ADMIN_PASSWORD = "ChangeThisStrong123"
$env:ELVARA_ADMIN_NAME = "ELVARA Admin"
$env:ELVARA_ADMIN_PHONE = "9999999999"
python app.py
```

If an account with `ELVARA_ADMIN_EMAIL` already exists, startup leaves it untouched.

### Option B — Flask CLI Command

```powershell
$env:FLASK_APP = "app.py"
flask create-admin
```

You will be prompted interactively for name, email, phone, and password (hidden input).

## Production Security Notes

- Always set a strong `SECRET_KEY` environment variable in production.
- Set `SESSION_COOKIE_SECURE=1` (or `FLASK_ENV=production`) when serving over HTTPS.
- Do not commit `instance/` (`elvara.db` and `.secret_key`).
