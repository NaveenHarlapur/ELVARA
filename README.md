# ELVARA — Smart Medicine Return and Safe Disposal Platform

Phase 5 build for the **ELVARA** college mini project, built with **Python Flask**, **Supabase PostgreSQL & Storage**, **Tesseract OCR + OpenCV + Pillow** (local OCR — no paid external APIs), temporary **SQLite** credential storage for Flask-session auth, **Werkzeug** password hashing, semantic HTML, custom CSS, and lightweight vanilla JavaScript.

> **Safety Notice:** ELVARA helps coordinate responsible medicine returns. Expiry-date and medicine identification information (including OCR output) does not determine whether a medicine is safe to use.

## Project Structure

```text
ELVARA/
├── app.py                        # Flask app factory, public & dashboard routes, CLI
├── auth.py                       # Auth Blueprint (signup/login/logout), CSRF, RBAC, profile sync
├── returns.py                    # Medicine return Blueprint (/returns, /returns/new, /returns/<id>)
├── ocr.py                        # OCR scanning Blueprint (/ocr, /ocr/scan, /ocr/verify)
├── database.py                   # Isolated SQLite auth store (temporary credentials only)
├── supabase_config.py            # Supabase env loader & cached Python client factory
├── supabase_service.py           # Supabase PostgreSQL user profile CRUD & validation
├── returns_service.py            # Medicine return CRUD, validation & private Storage uploads
├── ocr_service.py                # OpenCV preprocessing, Tesseract OCR & date/field parser
├── sql/
│   ├── schema.sql                # Fresh-project bootstrap schema, Storage bucket & RLS
│   └── migrations/
│       └── 001_step4_medicine_returns.sql  # Non-destructive Step 4 upgrade migration
├── requirements.txt              # Pinned Python dependencies
├── .env.example                  # Environment variable template (copy to .env)
├── .gitignore                    # Excludes .env, instance/, keys, caches
├── README.md                     # Setup, Tesseract OCR, Supabase & security notes
├── templates/
│   ├── base.html                 # Shared layout, navbar, flash banners, footer
│   ├── index.html                # Landing page (preserved)
│   ├── dashboard.html            # User Dashboard (metrics, recent requests, profile)
│   ├── admin_dashboard.html      # Protected Admin Dashboard placeholder
│   ├── auth/
│   │   ├── login.html
│   │   └── signup.html
│   ├── returns/
│   │   ├── new.html              # Medicine Return Request form (receives verified OCR prefill)
│   │   ├── list.html             # My Requests list & status filtering
│   │   └── detail.html           # Request details, status tracker & signed image view
│   └── ocr/
│       └── scan.html             # OCR packaging scanner & editable verification review
└── static/
    ├── css/style.css             # Warm ivory, forest green, sage & muted yellow theme
    ├── js/script.js              # Nav, modals, password UX, upload preview & OCR progress
    └── images/
```

## Implemented Features (Through Step 5)

- **Supabase PostgreSQL Integration (Step 3):** `public.users` profile sync & retrieval (passwords/hashes stay strictly in local SQLite).
- **Medicine Return Request System (Step 4):** `/returns/new`, `/returns`, `/returns/<id>`, private `medicine-images` Storage bucket with short-lived signed URLs, owner-scoped RLS, and `Pending` / `Approved` / `Rejected` / `Collected` tracking.
- **OCR-Based Medicine Information Extraction (Step 5):**
  - **Scanner UI (`/ocr`):** Upload JPG, JPEG, or PNG packaging photos (strips, boxes, bottles, ≤ 5 MB) with preview, replace/remove buttons, and scanning progress indicator.
  - **OpenCV Preprocessing (`ocr_service.py`):** EXIF orientation fix, smart upscaling/resizing, blur & lighting diagnostics, grayscale conversion, CLAHE contrast enhancement, bilateral noise reduction, Tesseract OSD tilt correction, and adaptive + Otsu thresholding.
  - **Field Parsing:** Extracts candidate **medicine name**, **expiry date** (`EXP` / `Expiry` / `Use Before` / `Use By` / `Best Before`), **manufacturing date** (`MFG` / `MFD` / `PKD`), and **batch number** (`Batch` / `B.No` / `Lot`). Supports `MM/YYYY`, `MM/YY`, `DD/MM/YYYY`, `DD-MM-YYYY`, `MMM YYYY`, and `DD MMM YYYY`. Never confuses `MFG` with `EXP`.
  - **Human Verification (`/ocr/verify`):** Editable review form with confidence meter and scan notes. Never auto-submits or auto-approves/rejects. Transfers verified medicine name and expiry date directly into the existing `/returns/new` form.
  - **Security:** `@login_required` on all OCR routes, CSRF validation, strict magic-byte + Pillow decode validation, auto-deleted temporary directories, no persistent image copies, no leaked server file paths.

Admin return management (Step 6) and ESP32/IoT hardware are intentionally **not** implemented yet.

---

## 1. Installing Tesseract OCR on Windows

`pytesseract` is a Python wrapper — it requires the **Tesseract OCR** desktop binary to be installed.

1. Download the Windows installer from UB Mannheim's official Tesseract builds:
   - https://github.com/UB-Mannheim/tesseract/wiki
   - Pick the latest **64-bit** installer (`tesseract-ocr-w64-setup-*.exe`).
2. Run the installer and keep the default install folder:
   ```text
   C:\Program Files\Tesseract-OCR\
   ```
   Make sure the **English (`eng`)** language data is checked.
3. Configure the executable path using **either** method:
   - **Option A — `.env` file (recommended for ELVARA):**
     ```dotenv
     TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
     ```
   - **Option B — Windows System `PATH`:**
     Add `C:\Program Files\Tesseract-OCR` to **Environment Variables → Path**, then reopen your terminal.
4. Verify installation in PowerShell:
   ```powershell
   & "C:\Program Files\Tesseract-OCR\tesseract.exe" --version
   ```
   *(If you leave `TESSERACT_CMD` blank, ELVARA automatically checks `PATH` and standard `Program Files` locations.)*

## 2. Supabase Setup

1. Create a project at [https://supabase.com](https://supabase.com) and wait until **Active / Healthy**.
2. Open **SQL Editor → New query**:
   - New project: run [`sql/schema.sql`](sql/schema.sql).
   - Existing Step 3 project: run [`sql/migrations/001_step4_medicine_returns.sql`](sql/migrations/001_step4_medicine_returns.sql).
3. Verify `public.users` and `public.medicine_returns` have **RLS enabled** and the private **`medicine-images`** Storage bucket exists (`public: false`, 5 MB limit).

> **Hybrid Auth Key Note:** Because Flask currently uses local SQLite sessions rather than Supabase Auth JWTs, set `SUPABASE_KEY` in your server-only `.env` file to a **secret / `service_role` key** (never commit it or expose it to frontend code).

## 3. Environment Configuration

```powershell
Copy-Item .env.example .env
```

Edit `.env` (ignored by Git):

```dotenv
SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_KEY=your-backend-supabase-key
SECRET_KEY=replace-with-a-random-64-char-hex-string
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
FLASK_DEBUG=1
SESSION_COOKIE_SECURE=0
PORT=5000
```

## 4. Local Setup & Startup

```powershell
cd "c:\5th sem\Mini project\ELVARA"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open in your browser:
- Landing page: http://127.0.0.1:5000/
- Signup: http://127.0.0.1:5000/signup
- Login: http://127.0.0.1:5000/login
- User Dashboard: http://127.0.0.1:5000/dashboard
- Scan Medicine (OCR): http://127.0.0.1:5000/ocr
- Submit Medicine Return: http://127.0.0.1:5000/returns/new
- My Requests: http://127.0.0.1:5000/returns
- Admin Dashboard (admin only): http://127.0.0.1:5000/admin
- Health check: http://127.0.0.1:5000/health
