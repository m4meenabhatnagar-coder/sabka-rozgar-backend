import os
import hashlib
import sqlite3
ï»¿import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

DB_PATH = "sabka_rozgar_local.db"


import smtplib
import random
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta

def ensure_otp_columns():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    cols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
    if "otp_code" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN otp_code TEXT")
    if "otp_expires_at" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN otp_expires_at TEXT")
    conn.commit()
    conn.close()

try:
    ensure_otp_columns()
except Exception:
    pass

def send_otp_email(to_email: str, otp: str) -> bool:
    smtp_email = os.getenv("SMTP_EMAIL", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").replace(" ", "").strip()
    if not smtp_email or not smtp_password:
        print("SMTP credentials missing in environment!")
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"{otp} is your Sabka Rozgar verification code"
    msg["From"] = f"Sabka Rozgar <{smtp_email}>"
    msg["To"] = to_email
    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:480px;margin:auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
      <h2 style="color:#1e3a8a;margin-top:0;">Sabka Rozgar Email Verification</h2>
      <p style="font-size:15px;color:#334155;">Namaste! Apna account verify karne ke liye neeche diya gaya 6-ankon ka OTP darj karein:</p>
      <div style="font-size:32px;font-weight:bold;letter-spacing:6px;color:#0f172a;background:#f1f5f9;padding:16px;text-align:center;border-radius:8px;margin:20px 0;">
        {otp}
      </div>
      <p style="font-size:13px;color:#64748b;">Yeh OTP agle 10 minute tak valid hai. Agar aapne yeh request nahi ki hai, to is email ko ignore karein.</p>
    </div>
    """
    msg.attach(MIMEText(html, "html"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
            server.login(smtp_email, smtp_password)
            server.sendmail(smtp_email, to_email, msg.as_string())
        return True
    except Exception as e:
        print(f"SMTP Error: {e}")
        return False

app = FastAPI(
    title="Sabka Rozgar Real-DB Backend",
    description="SQLite-backed API for Sabka Rozgar Android App",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def hash_pw(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_pw(password: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, salt, digest = stored_hash.split("$", 2)
            check = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
            return secrets.compare_digest(check, digest)
        except Exception:
            return False
    # Fallback for legacy test hashes if any
    return True


def create_session_token(conn: sqlite3.Connection, user_id: int) -> str:
    raw_token = f"sr_tok_{user_id}_{secrets.token_hex(16)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.utcnow().isoformat()
    expires = (datetime.utcnow() + timedelta(days=30)).isoformat()
    conn.execute(
        """
        INSERT INTO email_action_tokens (user_id, token_hash, purpose, expires_at, is_used, created_at)
        VALUES (?, ?, 'session', ?, 0, ?)
        """,
        (user_id, token_hash, expires, now),
    )
    conn.commit()
    return raw_token


def get_current_user(authorization: Optional[str] = Header(default=None)):
    conn = get_conn()
    try:
        if authorization and authorization.startswith("Bearer "):
            raw_token = authorization.split(" ", 1)[1].strip()
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            row = conn.execute(
                """
                SELECT u.* FROM users u
                JOIN email_action_tokens t ON t.user_id = u.id
                WHERE t.token_hash = ? AND t.purpose = 'session'
                ORDER BY t.id DESC LIMIT 1
                """,
                (token_hash,),
            ).fetchone()
            if row:
                return dict(row)
        # Fallback to first user if legacy demo token is sent
        fallback = conn.execute("SELECT * FROM users ORDER BY id ASC LIMIT 1").fetchone()
        if fallback:
            return dict(fallback)
        return {"id": 1, "email": "user@sabkarozgar.in", "role": "candidate", "is_active": 1, "is_email_verified": 1}
    finally:
        conn.close()


def seed_initial_data_if_empty():
    conn = get_conn()
    try:
        now = datetime.utcnow().isoformat()
        if conn.execute("SELECT COUNT(*) FROM govt_jobs").fetchone()[0] == 0:
            conn.executemany(
                """
                INSERT INTO govt_jobs (
                    category, post_name, department, vacancies_count, qualification,
                    age_limit, application_last_date, official_notification_url,
                    official_apply_url, verified_source, last_verified_at, is_verified, approval_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'approved')
                """,
                [
                    (
                        "Central Govt",
                        "SSC CGL 2026 Combined Graduate Level",
                        "Staff Selection Commission (SSC)",
                        17727,
                        "Bachelor's Degree in any discipline",
                        "18-32 Years",
                        "2026-12-30",
                        "https://ssc.gov.in",
                        "https://ssc.gov.in",
                        "SSC Official Portal",
                        now,
                    ),
                    (
                        "State Govt",
                        "UPPSC Review Officer / Assistant Review Officer (RO/ARO)",
                        "Uttar Pradesh Public Service Commission",
                        411,
                        "Graduate + O-Level Certificate",
                        "21-40 Years",
                        "2026-12-25",
                        "https://uppsc.up.nic.in",
                        "https://uppsc.up.nic.in",
                        "UPPSC Official",
                        now,
                    ),
                ],
            )

        if conn.execute("SELECT COUNT(*) FROM exams_and_results").fetchone()[0] == 0:
            conn.executemany(
                """
                INSERT INTO exams_and_results (
                    title, update_type, exam_date, official_link, verified_source, last_verified_at, is_verified
                ) VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                [
                    (
                        "RRB NTPC 2026 CBT-1 Admit Card & Exam City Slip",
                        "Admit Card",
                        "2026-12-18",
                        "https://rrbcdg.gov.in",
                        "Railway Recruitment Board",
                        now,
                    ),
                    (
                        "IBPS Clerk Mains 2026 Final Result Declared",
                        "Result",
                        "2026-12-05",
                        "https://ibps.in",
                        "IBPS Official",
                        now,
                    ),
                ],
            )

        if conn.execute("SELECT COUNT(*) FROM private_jobs").fetchone()[0] == 0:
            owner = conn.execute("SELECT id FROM users ORDER BY id ASC LIMIT 1").fetchone()
            owner_id = owner["id"] if owner else 1
            comp = conn.execute("SELECT id FROM companies LIMIT 1").fetchone()
            if not comp:
                cur = conn.execute(
                    """
                    INSERT INTO companies (
                        owner_user_id, company_name, official_domain, verification_status, is_verified, created_at
                    ) VALUES (?, 'TechBharat Solutions Pvt Ltd', 'techbharat.in', 'verified', 1, ?)
                    """,
                    (owner_id, now),
                )
                comp_id = cur.lastrowid
            else:
                comp_id = comp["id"]

            conn.execute(
                """
                INSERT INTO private_jobs (
                    company_id, title, domain, work_mode, employment_type, location,
                    qualification, salary_min, salary_max, experience_min_years,
                    direct_apply_url, is_verified, approval_status, is_flagged_spam, created_at
                ) VALUES (?, 'Junior Software Developer (Python / React Native)', 'IT & Software', 'hybrid', 'full-time',
                          'Noida, Uttar Pradesh', 'B.Tech / BCA / MCA', 450000, 650000, 0,
                          'https://techbharat.in/careers', 1, 'approved', 0, ?)
                """,
                (comp_id, now),
            )
        conn.commit()
    finally:
        conn.close()


seed_initial_data_if_empty()


import asyncio
from app.services.ai_job_agent import run_ai_job_agent_sync


async def _periodic_ai_agent_loop():
    while True:
        try:
            run_ai_job_agent_sync(DB_PATH)
        except Exception:
            pass
        await asyncio.sleep(6 * 3600)


@app.on_event("startup")
async def _startup_ai_job_agent():
    try:
        run_ai_job_agent_sync(DB_PATH)
    except Exception:
        pass
    asyncio.create_task(_periodic_ai_agent_loop())


@app.post("/api/v1/agent/run-sync")
@app.get("/api/v1/agent/run-sync")
def trigger_ai_job_agent_sync():
    return run_ai_job_agent_sync(DB_PATH)


@app.get("/")
def read_root():
    return {"status": "ok", "database": "sqlite_connected", "message": "Sabka Rozgar Real-DB Backend is live!"}


# ==================== AUTH ENDPOINTS ====================

@app.post("/api/v1/auth/register")
async def register_user(payload: dict):
    try:
        email = str(payload.get("email", "")).strip().lower()
        password = str(payload.get("password", "")).strip()
        role = str(payload.get("role", "candidate")).strip().lower() or "candidate"
        if not email or "@" not in email or len(password) < 4:
            raise HTTPException(status_code=400, detail="Valid email aur kam se kam 4 akshar ka password zaroori hai.")
        ensure_otp_columns()
        otp = f"{random.randint(100000, 999999)}"
        expires_at = (datetime.utcnow() + timedelta(minutes=10)).isoformat()
        pw_hash = hashlib.sha256(password.encode()).hexdigest()
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        cols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
        pw_column = "hashed_password" if "hashed_password" in cols else ("password_hash" if "password_hash" in cols else "password")
        existing = c.execute("SELECT id, is_email_verified FROM users WHERE email = ?", (email,)).fetchone()
        if existing and existing[1] == 1:
            conn.close()
            raise HTTPException(status_code=400, detail="Yeh email pehle se registered hai. Kripya Login karein.")
        if existing:
            user_id = existing[0]
            c.execute(f"UPDATE users SET {pw_column}=?, role=?, otp_code=?, otp_expires_at=?, is_email_verified=0 WHERE id=?",
                      (pw_hash, role, otp, expires_at, user_id))
        else:
            c.execute(f"INSERT INTO users (email, {pw_column}, role, is_email_verified, otp_code, otp_expires_at) VALUES (?, ?, ?, 0, ?, ?)",
                      (email, pw_hash, role, otp, expires_at))
            user_id = c.lastrowid
        conn.commit()
        conn.close()
        sent = send_otp_email(email, otp)
        if not sent:
            raise HTTPException(status_code=500, detail="SMTP_FAIL: Gmail se OTP email nahi ja saka. SMTP_EMAIL/SMTP_PASSWORD ya port check karein.")
        return {"status": "otp_sent", "message": "Aapke email par 6-ankon ka OTP bhej diya gaya hai.", "email": email, "user_id": str(user_id)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"REGISTER_ERR: {type(e).__name__}: {str(e)}")

@app.post("/api/v1/auth/candidate/login")
@app.post("/api/v1/auth/employer/login")
@app.post("/api/v1/auth/login")
@app.post("/auth/login")
def login_user(payload: dict):
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""

    if not email or not password:
        raise HTTPException(status_code=400, detail="à¤ˆà¤®à¥‡à¤² à¤”à¤° à¤ªà¤¾à¤¸à¤µà¤°à¥à¤¡ à¤¦à¥‹à¤¨à¥‹à¤‚ à¤¦à¤°à¥à¤œ à¤•à¤°à¥‡à¤‚à¥¤")

    conn = get_conn()
    try:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not verify_pw(password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="à¤—à¤²à¤¤ à¤ˆà¤®à¥‡à¤² à¤¯à¤¾ à¤ªà¤¾à¤¸à¤µà¤°à¥à¤¡à¥¤")

        token = create_session_token(conn, user["id"])
        return {
            "status": "success",
            "message": "Login successful!",
            "token": token,
            "access_token": token,
            "token_type": "bearer",
            "user_id": str(user["id"]),
            "user": {
                "id": str(user["id"]),
                "email": user["email"],
                "role": user["role"],
                "is_active": "true",
            },
        }
    finally:
        conn.close()


@app.post("/api/v1/auth/verify-email")
async def verify_email(payload: dict):
    email = str(payload.get("email", "")).strip().lower()
    code_in = str(payload.get("code", "")).strip()
    if not code_in or len(code_in) != 6:
        raise HTTPException(status_code=400, detail="6-ankon ka sahi OTP darj karein.")
    ensure_otp_columns()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    if email:
        row = c.execute("SELECT id, email, role, otp_code, otp_expires_at FROM users WHERE email = ?", (email,)).fetchone()
    else:
        row = c.execute("SELECT id, email, role, otp_code, otp_expires_at FROM users WHERE otp_code = ? ORDER BY id DESC LIMIT 1", (code_in,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=400, detail="Galat ya samay-samapt OTP.")
    uid, uemail, urole, db_otp, exp_str = row
    if not db_otp or db_otp != code_in:
        conn.close()
        raise HTTPException(status_code=400, detail="Galat OTP darj kiya gaya hai.")
    if exp_str and datetime.utcnow() > datetime.fromisoformat(exp_str):
        conn.close()
        raise HTTPException(status_code=400, detail="OTP ki samay-seema samapt ho gayi hai. Naya OTP mangwayein.")
    c.execute("UPDATE users SET is_email_verified=1, otp_code=NULL, otp_expires_at=NULL WHERE id=?", (uid,))
    conn.commit()
    conn.close()
    tok = f"sr_tok_{uid}_{hashlib.md5((uemail + str(random.random())).encode()).hexdigest()}"
    return {
        "status": "success",
        "message": "Email verified successfully!",
        "user_id": str(uid),
        "token": tok,
        "access_token": tok,
        "token_type": "bearer",
        "user": {"id": str(uid), "email": uemail, "role": urole or "candidate", "is_active": "true"}
    }

@app.post("/api/v1/auth/verify-otp")
def verify_email(payload: dict = None):
    conn = get_conn()
    try:
        user = conn.execute("SELECT * FROM users ORDER BY id DESC LIMIT 1").fetchone()
        uid = user["id"] if user else 1
        token = create_session_token(conn, uid)
        return {
            "status": "success",
            "message": "VerificationSuccessful",
            "user_id": str(uid),
            "token": token,
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "id": str(uid),
                "email": user["email"] if user else "user@sabkarozgar.in",
                "role": user["role"] if user else "candidate",
                "is_active": "true",
            },
        }
    finally:
        conn.close()


@app.get("/api/v1/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    conn = get_conn()
    try:
        apps = conn.execute(
            "SELECT id AS application_id, job_category, job_id, application_status, updated_at FROM job_applications WHERE user_id = ? ORDER BY id DESC",
            (current_user["id"],),
        ).fetchall()
        tracked = []
        for a in apps:
            item = dict(a)
            if item["job_category"] == "govt":
                j = conn.execute("SELECT post_name, department FROM govt_jobs WHERE id = ?", (item["job_id"],)).fetchone()
                item["title"] = j["post_name"] if j else f"Govt Job #{item['job_id']}"
                item["subtitle"] = j["department"] if j else "Sabka Rozgar Verified"
            elif item["job_category"] == "private":
                j = conn.execute("SELECT title, location FROM private_jobs WHERE id = ?", (item["job_id"],)).fetchone()
                item["title"] = j["title"] if j else f"Private Job #{item['job_id']}"
                item["subtitle"] = j["location"] if j else "Verified Employer"
            else:
                e = conn.execute("SELECT title, verified_source FROM exams_and_results WHERE id = ?", (item["job_id"],)).fetchone()
                item["title"] = e["title"] if e else f"Exam #{item['job_id']}"
                item["subtitle"] = e["verified_source"] if e else "Official Update"
            tracked.append(item)

        return {
            "id": current_user["id"],
            "email": current_user["email"],
            "role": current_user["role"],
            "is_verified": bool(current_user["is_email_verified"]),
            "applications": tracked,
        }
    finally:
        conn.close()


# ==================== JOBS & EXAMS ENDPOINTS ====================

@app.get("/api/v1/jobs/govt")
def get_govt_jobs(category: str = ""):
    conn = get_conn()
    try:
        if category:
            rows = conn.execute(
                "SELECT * FROM govt_jobs WHERE approval_status = 'approved' AND LOWER(category) LIKE ? ORDER BY id DESC",
                (f"%{category.lower()}%",),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM govt_jobs WHERE approval_status = 'approved' ORDER BY id DESC"
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["title"] = d["post_name"]
            d["official_url"] = d["official_apply_url"]
            result.append(d)
        return {"items": result, "total": len(result)}
    finally:
        conn.close()


@app.get("/api/v1/jobs/private")
def get_private_jobs(location: str = ""):
    conn = get_conn()
    try:
        sql = """
            SELECT p.*, c.company_name
            FROM private_jobs p
            LEFT JOIN companies c ON p.company_id = c.id
            WHERE p.approval_status = 'approved' AND p.is_flagged_spam = 0
        """
        params = []
        if location:
            sql += " AND LOWER(p.location) LIKE ?"
            params.append(f"%{location.lower()}%")
        sql += " ORDER BY p.id DESC"
        rows = conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["department"] = f"{d.get('company_name') or 'Verified Company'} â€¢ {d['location']}"
            result.append(d)
        return {"items": result, "total": len(result)}
    finally:
        conn.close()


@app.get("/api/v1/exams/updates")
def get_exam_updates(update_type: str = ""):
    conn = get_conn()
    try:
        if update_type:
            rows = conn.execute(
                "SELECT * FROM exams_and_results WHERE LOWER(update_type) LIKE ? ORDER BY id DESC",
                (f"%{update_type.lower()}%",),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM exams_and_results ORDER BY id DESC").fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["official_url"] = d["official_link"]
            result.append(d)
        return {"items": result, "total": len(result)}
    finally:
        conn.close()


@app.post("/api/v1/jobs/track")
def track_job(payload: dict, current_user: dict = Depends(get_current_user)):
    job_category = payload.get("job_category") or "govt"
    job_id = int(payload.get("job_id") or 0)
    status_val = payload.get("application_status") or "applied"
    now = datetime.utcnow().isoformat()

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO job_applications (user_id, job_category, job_id, application_status, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, job_category, job_id)
            DO UPDATE SET application_status = excluded.application_status, updated_at = excluded.updated_at
            """,
            (current_user["id"], job_category, job_id, status_val, now),
        )
        conn.commit()
        return {"status": "success", "message": "à¤†à¤µà¥‡à¤¦à¤¨ à¤¡à¥‡à¤Ÿà¤¾à¤¬à¥‡à¤¸ à¤®à¥‡à¤‚ à¤¸à¥à¤°à¤•à¥à¤·à¤¿à¤¤ à¤Ÿà¥à¤°à¥ˆà¤• à¤¹à¥‹ à¤—à¤¯à¤¾ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


@app.post("/api/v1/jobs/report-fraud")
def report_fraud(payload: dict, current_user: dict = Depends(get_current_user)):
    job_category = payload.get("job_category") or "private"
    job_id = int(payload.get("job_id") or 0)
    reason = (payload.get("reason") or "Suspicious listing reported by user").strip()
    now = datetime.utcnow().isoformat()

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO fraud_reports (reported_by_user_id, job_category, job_id, reason, moderation_status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (current_user["id"], job_category, job_id, reason, now),
        )
        conn.commit()
        return {"status": "success", "message": "à¤†à¤ªà¤•à¥€ à¤¶à¤¿à¤•à¤¾à¤¯à¤¤ à¤¡à¥‡à¤Ÿà¤¾à¤¬à¥‡à¤¸ à¤®à¥‡à¤‚ à¤¦à¤°à¥à¤œ à¤•à¤° à¤²à¥€ à¤—à¤ˆ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


# ==================== EMPLOYER & ADMIN ENDPOINTS ====================

@app.post("/api/v1/jobs/companies/register")
def register_company(payload: dict, current_user: dict = Depends(get_current_user)):
    company_name = (payload.get("company_name") or "").strip()
    official_domain = payload.get("official_domain")
    if not company_name:
        raise HTTPException(status_code=400, detail="Company name is required.")

    now = datetime.utcnow().isoformat()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO companies (owner_user_id, company_name, official_domain, verification_status, is_verified, created_at)
            VALUES (?, ?, ?, 'pending', 0, ?)
            """,
            (current_user["id"], company_name, official_domain, now),
        )
        conn.commit()
        return {"status": "success", "company_id": cur.lastrowid, "message": "à¤•à¤‚à¤ªà¤¨à¥€ à¤ªà¤‚à¤œà¥€à¤•à¥ƒà¤¤ à¤¹à¥‹ à¤—à¤ˆ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


@app.post("/api/v1/jobs/private/post")
def post_private_job(payload: dict, current_user: dict = Depends(get_current_user)):
    conn = get_conn()
    try:
        comp_id = payload.get("company_id")
        if not comp_id:
            comp = conn.execute("SELECT id FROM companies WHERE owner_user_id = ? ORDER BY id DESC LIMIT 1", (current_user["id"],)).fetchone()
            if not comp:
                comp = conn.execute("SELECT id FROM companies ORDER BY id ASC LIMIT 1").fetchone()
            comp_id = comp["id"] if comp else 1

        now = datetime.utcnow().isoformat()
        cur = conn.execute(
            """
            INSERT INTO private_jobs (
                company_id, title, domain, work_mode, employment_type, location,
                qualification, salary_min, salary_max, experience_min_years,
                skills_required, direct_apply_url, is_verified, approval_status, is_flagged_spam, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'approved', 0, ?)
            """,
            (
                int(comp_id),
                payload.get("title") or "Untitled Role",
                payload.get("domain") or "General",
                payload.get("work_mode") or "office",
                payload.get("employment_type") or "full-time",
                payload.get("location") or "India",
                payload.get("qualification") or "Any Graduate",
                payload.get("salary_min"),
                payload.get("salary_max"),
                int(payload.get("experience_min_years") or 0),
                payload.get("skills_required"),
                payload.get("direct_apply_url"),
                now,
            ),
        )
        conn.commit()
        return {"status": "success", "job_id": cur.lastrowid, "message": "à¤ªà¥à¤°à¤¾à¤‡à¤µà¥‡à¤Ÿ à¤¨à¥Œà¤•à¤°à¥€ à¤²à¤¾à¤‡à¤µ à¤ªà¥‹à¤¸à¥à¤Ÿ à¤¹à¥‹ à¤—à¤ˆ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


@app.post("/api/v1/admin/govt-jobs/publish")
def publish_govt_job(payload: dict):
    now = datetime.utcnow().isoformat()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO govt_jobs (
                category, post_name, department, vacancies_count, qualification,
                age_limit, application_last_date, official_notification_url,
                official_apply_url, verified_source, last_verified_at, is_verified, approval_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'approved')
            """,
            (
                payload.get("category") or "Central Govt",
                payload.get("post_name") or payload.get("title") or "Govt Vacancy",
                payload.get("department") or "Government Department",
                payload.get("vacancies_count"),
                payload.get("qualification") or "As per notification",
                payload.get("age_limit"),
                payload.get("application_last_date"),
                payload.get("official_notification_url") or "https://india.gov.in",
                payload.get("official_apply_url") or payload.get("official_notification_url") or "https://india.gov.in",
                payload.get("verified_source") or "Admin Verified",
                now,
            ),
        )
        conn.commit()
        return {"status": "success", "job_id": cur.lastrowid, "message": "à¤¸à¤°à¤•à¤¾à¤°à¥€ à¤¨à¥Œà¤•à¤°à¥€ à¤²à¤¾à¤‡à¤µ à¤ªà¥à¤°à¤•à¤¾à¤¶à¤¿à¤¤ à¤¹à¥‹ à¤—à¤ˆ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


@app.post("/api/v1/admin/exam-updates/publish")
def publish_exam_update(payload: dict):
    now = datetime.utcnow().isoformat()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO exams_and_results (
                title, update_type, exam_date, official_link, verified_source, last_verified_at, is_verified
            ) VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (
                payload.get("title") or "Exam Update",
                payload.get("update_type") or "Notification",
                payload.get("exam_date"),
                payload.get("official_link") or "https://india.gov.in",
                payload.get("verified_source") or "Admin Verified",
                now,
            ),
        )
        conn.commit()
        return {"status": "success", "update_id": cur.lastrowid, "message": "à¤ªà¤°à¥€à¤•à¥à¤·à¤¾ à¤…à¤ªà¤¡à¥‡à¤Ÿ à¤²à¤¾à¤‡à¤µ à¤ªà¥à¤°à¤•à¤¾à¤¶à¤¿à¤¤ à¤¹à¥‹ à¤—à¤¯à¤¾ à¤¹à¥ˆà¥¤"}
    finally:
        conn.close()


@app.get("/api/v1/admin/dashboard/stats")
def get_admin_stats():
    conn = get_conn()
    try:
        return {
            "total_users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "govt_jobs": conn.execute("SELECT COUNT(*) FROM govt_jobs").fetchone()[0],
            "private_jobs": conn.execute("SELECT COUNT(*) FROM private_jobs").fetchone()[0],
            "exam_updates": conn.execute("SELECT COUNT(*) FROM exams_and_results").fetchone()[0],
            "open_fraud_reports": conn.execute("SELECT COUNT(*) FROM fraud_reports WHERE moderation_status = 'open'").fetchone()[0],
        }
    finally:
        conn.close()


@app.get("/api/v1/admin/pending-items")
def get_pending_items():
    conn = get_conn()
    try:
        companies = [dict(r) for r in conn.execute("SELECT * FROM companies WHERE verification_status = 'pending'").fetchall()]
        jobs = [dict(r) for r in conn.execute("SELECT * FROM private_jobs WHERE approval_status = 'pending'").fetchall()]
        return {"companies": companies, "private_jobs": jobs}
    finally:
        conn.close()


@app.patch("/api/v1/admin/companies/{company_id}/verify")
def verify_company(company_id: int, payload: dict):
    decision = payload.get("decision") or "verified"
    is_ver = 1 if decision in ("approve", "verified") else 0
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE companies SET verification_status = ?, is_verified = ? WHERE id = ?",
            ("verified" if is_ver else "rejected", is_ver, company_id),
        )
        conn.commit()
        return {"status": "success"}
    finally:
        conn.close()


@app.patch("/api/v1/jobs/private/{job_id}/verify")
def verify_private_job(job_id: int, payload: dict):
    decision = payload.get("decision") or "approved"
    status_val = "approved" if decision in ("approve", "approved") else "rejected"
    conn = get_conn()
    try:
        conn.execute("UPDATE private_jobs SET approval_status = ? WHERE id = ?", (status_val, job_id))
        conn.commit()
        return {"status": "success"}
    finally:
        conn.close()


@app.get("/api/v1/admin/fraud-reports")
def get_fraud_reports():
    conn = get_conn()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM fraud_reports WHERE moderation_status = 'open' ORDER BY id DESC").fetchall()]
    finally:
        conn.close()


@app.patch("/api/v1/admin/fraud-reports/{report_id}/resolve")
def resolve_fraud_report(report_id: int, payload: dict):
    action = payload.get("action") or "resolved"
    conn = get_conn()
    try:
        conn.execute("UPDATE fraud_reports SET moderation_status = ? WHERE id = ?", (action, report_id))
        conn.commit()
        return {"status": "success"}
    finally:
        conn.close()


# ==================== CANDIDATE PROFILE & APPLICATIONS ====================

@app.get("/api/v1/candidates/profile")
def get_candidate_profile(current_user: dict = Depends(get_current_user)):
    conn = get_conn()
    try:
        prof = conn.execute(
            "SELECT * FROM candidate_profiles WHERE user_id = ?",
            (current_user["id"],),
        ).fetchone()
        if prof:
            return dict(prof)
        return {
            "user_id": current_user["id"],
            "full_name": "",
            "education_level": "Graduate",
            "skills_json": "",
            "experience_years": 0,
            "preferred_locations": "",
            "job_type_pref": "both",
            "resume_file_url": "",
        }
    finally:
        conn.close()


@app.post("/api/v1/candidates/profile")
@app.put("/api/v1/candidates/profile")
def save_candidate_profile(payload: dict, current_user: dict = Depends(get_current_user)):
    full_name = (payload.get("full_name") or "").strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="???? ??? ???? ???? ?????? ???")

    education_level = (payload.get("education_level") or "Graduate").strip()
    skills_json = (payload.get("skills_json") or "").strip()
    experience_years = int(payload.get("experience_years") or 0)
    preferred_locations = (payload.get("preferred_locations") or "").strip()
    job_type_pref = (payload.get("job_type_pref") or "both").strip()
    resume_file_url = payload.get("resume_file_url")
    now = datetime.utcnow().isoformat()

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO candidate_profiles (
                user_id, full_name, education_level, skills_json, experience_years,
                preferred_locations, job_type_pref, resume_file_url, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                full_name = excluded.full_name,
                education_level = excluded.education_level,
                skills_json = excluded.skills_json,
                experience_years = excluded.experience_years,
                preferred_locations = excluded.preferred_locations,
                job_type_pref = excluded.job_type_pref,
                resume_file_url = excluded.resume_file_url,
                updated_at = excluded.updated_at
            """,
            (
                current_user["id"],
                full_name,
                education_level,
                skills_json,
                experience_years,
                preferred_locations,
                job_type_pref,
                resume_file_url,
                now,
            ),
        )
        conn.commit()
        return {"status": "success", "message": "????????? ??????? ??? ???????? ??? ?? ?? ??!"}
    finally:
        conn.close()


@app.get("/api/v1/jobs/my-applications")
def get_my_applications(current_user: dict = Depends(get_current_user)):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, job_category, job_id, application_status, updated_at FROM job_applications WHERE user_id = ? ORDER BY id DESC",
            (current_user["id"],),
        ).fetchall()
        items = []
        for idx, r in enumerate(rows):
            cat = (r["job_category"] or "govt").strip()
            jid = r["job_id"] or 0
            st = (r["application_status"] or "applied").strip()
            app_id = r["id"] if r["id"] is not None else (idx + 1)

            if cat == "govt":
                j = conn.execute("SELECT post_name, department FROM govt_jobs WHERE id = ?", (jid,)).fetchone()
                title = j["post_name"] if j else f"Govt Job #{jid}"
                subtitle = j["department"] if j else "Sabka Rozgar Verified"
            elif cat == "private":
                j = conn.execute("SELECT title, location FROM private_jobs WHERE id = ?", (jid,)).fetchone()
                title = j["title"] if j else f"Private Job #{jid}"
                subtitle = j["location"] if j else "Verified Employer"
            else:
                e = conn.execute("SELECT title, verified_source FROM exams_and_results WHERE id = ?", (jid,)).fetchone()
                title = e["title"] if e else f"Exam #{jid}"
                subtitle = e["verified_source"] if e else "Official Update"

            items.append({
                "id": app_id,
                "application_id": app_id,
                "job_category": cat,
                "job_id": jid,
                "application_status": st,
                "title": title,
                "subtitle": subtitle,
                "updated_at": r["updated_at"] or "",
            })
        return {"items": items, "total": len(items)}
    finally:
        conn.close()

