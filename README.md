# ELVARA — Smart Medicine Return & Safe Disposal Platform

ELVARA is a web-based platform designed to facilitate the responsible return and safe disposal of unused, expired, or unwanted medicines. It provides a streamlined process for medicine return requests, medicine information extraction through OCR, and request tracking.

The platform combines image-based medicine information scanning with a secure return management system to support more organized medicine disposal.

> **Safety Notice:** ELVARA helps coordinate responsible medicine returns. Medicine identification and expiry-date information, including OCR-generated results, must be verified by a human and does not determine whether a medicine is safe to use.

## Features

### Medicine Return Management
- Submit medicine return requests with relevant details.
- Upload medicine packaging images.
- Track return request status: Pending, Approved, Rejected, or Collected.
- View request history and detailed information.
- Securely access uploaded images through short-lived signed URLs.

### OCR-Based Medicine Information Extraction
- Scan medicine packaging using uploaded images.
- Extract candidate medicine names, expiry dates, manufacturing dates, and batch numbers.
- Image preprocessing using OpenCV to improve OCR readability.
- Confidence indicators and scan diagnostics.
- Editable OCR results with human verification.
- Transfer verified medicine information into the return request form.
- No paid external OCR APIs required.

### User Authentication & Security
- User registration and login.
- Werkzeug password hashing.
- Session-based authentication.
- Role-based access control for student and admin users.
- CSRF protection.
- User-scoped medicine return requests.
- Private Supabase Storage with signed URLs.
- Server-side environment variable configuration.

### Admin Management
- Admin dashboard for managing medicine return requests.
- Review, approve, or reject requests.
- Manage medicine collection status.
- Search and filter return requests.
- Monitor request statistics and analytics.

## Technology Stack

| Category | Technologies |
|---|---|
| Backend | Python, Flask |
| Database | Supabase PostgreSQL |
| Storage | Supabase Storage |
| Authentication | Flask Sessions, SQLite, Werkzeug |
| OCR | Tesseract OCR, pytesseract |
| Image Processing | OpenCV, Pillow |
| Frontend | HTML5, CSS3, Vanilla JavaScript |
| Security | CSRF Protection, RBAC, RLS, Signed URLs |
| Configuration | Environment Variables |

## Project Structure

```text
ELVARA/
├── app.py
├── auth.py
├── returns.py
├── ocr.py
├── admin.py
├── database.py
├── supabase_config.py
├── supabase_service.py
├── returns_service.py
├── ocr_service.py
├── admin_service.py
├── sql/
│   ├── schema.sql
│   └── migrations/
├── templates/
│   ├── auth/
│   ├── returns/
│   ├── ocr/
│   └── admin/
├── static/
│   ├── css/
│   ├── js/
│   └── images/
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Prerequisites

Ensure the following are installed:

- Python 3.10 or later
- Git
- Tesseract OCR
- A Supabase project

## Installation & Setup

### 1. Clone the Repository

```bash
git clone https://github.com/NaveenHarlapur/ELVARA.git
cd ELVARA
```

### 2. Create a Virtual Environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Install Tesseract OCR

Download and install Tesseract OCR for Windows:

https://github.com/UB-Mannheim/tesseract/wiki

Verify the installation:

```powershell
tesseract --version
```

If Tesseract is not available in the system PATH, configure its executable path in the environment file.

### 5. Configure Environment Variables

Create a local `.env` file from the provided template:

```powershell
Copy-Item .env.example .env
```

Configure the required environment variables:

```env
SUPABASE_URL=your-supabase-project-url
SUPABASE_KEY=your-server-side-supabase-key
SECRET_KEY=your-secure-random-secret
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
FLASK_DEBUG=1
SESSION_COOKIE_SECURE=0
PORT=5000
```

**Important:** Never commit the `.env` file or expose Supabase secret keys in frontend code or public repositories.

### 6. Configure Supabase

1. Create a Supabase project.
2. Open the Supabase SQL Editor.
3. Execute the database schema from `sql/schema.sql` for a fresh setup.
4. Apply the required migrations for an existing database.
5. Ensure Row Level Security (RLS) is enabled.
6. Configure the private `medicine-images` Storage bucket.

The application uses Supabase PostgreSQL for user profiles and medicine return records, and Supabase Storage for medicine packaging images.

### 7. Run the Application

```bash
python app.py
```

Open the application in your browser:

http://127.0.0.1:5000/

## Application Routes

| Route | Description |
|---|---|
| `/` | Landing page |
| `/signup` | User registration |
| `/login` | User login |
| `/dashboard` | User dashboard |
| `/ocr` | Medicine packaging scanner |
| `/returns/new` | Submit a medicine return request |
| `/returns` | View medicine return requests |
| `/admin` | Admin dashboard |
| `/health` | Application health check |

## Security & Data Handling

- Passwords are hashed using Werkzeug.
- Authentication credentials are stored in a local SQLite database.
- User profile and medicine return data are managed through Supabase PostgreSQL.
- Uploaded medicine images are stored in a private Supabase Storage bucket.
- Signed URLs provide temporary access to uploaded images.
- OCR processing uses local Tesseract OCR.
- Temporary OCR files are automatically cleaned up.
- Sensitive configuration values are managed through environment variables.

## Future Enhancements

- ELVACORE smart medicine collection bin integration.
- ESP32-based IoT monitoring.
- Ultrasonic sensor-based bin capacity monitoring.
- Load cell-based weight measurement.
- Automated collection capacity alerts.
- Enhanced analytics and collection monitoring.

## License

No open-source license has been specified yet.
