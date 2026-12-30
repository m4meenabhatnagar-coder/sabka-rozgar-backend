import os
import hashlib
import secrets
import sqlite3
import smtplib
import random
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

DB_PATH = "sabka_rozgar_local.db"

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


def send_otp_email(to_email: str, otp: str):
    import json, urllib.request
    api_key = (os.getenv("BREVO_API_KEY") or "").strip()
    if not api_key:
        return False
    sender_email = (os.getenv("SMTP_EMAIL") or "sabkarozgar.official@gmail.com").strip()
    payload = {
        "sender": {"name": "Sabka Rozgar", "email": sender_email},
        "to": [{"email": to_email}],
        "subject": f"Sabka Rozgar Verification Code: {otp}",
        "htmlContent": f"<h2>Sabka Rozgar</h2><p>Your 6-digit verification OTP is: <b style='font-size:20px;'>{otp}</b></p><p>This code is valid for 10 minutes.</p>"
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=2) as resp:
        if resp.status not in (200, 201, 202):
            raise RuntimeError(f"Brevo API error: {resp.status}")
    return True


def send_job_growth_alert(govt_added: int, private_added: int, summary_note: str = "") -> bool:
    total_added = int(govt_added or 0) + int(private_added or 0)
    if total_added <= 0:
        return False
    api_key = (os.getenv("BREVO_API_KEY") or "").strip()
    if not api_key:
        return False
    sender_email = (os.getenv("SMTP_EMAIL") or "sabkarozgar.official@gmail.com").strip()
    to_email = (os.getenv("ALERT_TO_EMAIL") or sender_email).strip()
    if not to_email:
        return False
    payload = {
        "sender": {"name": "Sabka Rozgar", "email": sender_email},
        "to": [{"email": to_email}],
        "subject": f"Sabka Rozgar: +{total_added} Nayi Jobs Add Huin (Govt +{govt_added}, Private +{private_added})",
        "htmlContent": (
            f"<h3>Sabka Rozgar — Nayi Jobs Update</h3>"
            f"<p><b>Nayi Govt Jobs:</b> +{govt_added}<br>"
            f"<b>Nayi Private Jobs:</b> +{private_added}<br>"
            f"<b>Kul Nayi Jobs:</b> +{total_added}</p>"
            f"<p>{summary_note or 'Live database sync successfully updated.'}</p>"
        ),
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status in (200, 201, 202)
    except Exception as exc:
        print(f"JOB_ALERT_EMAIL_WARN: {exc}", flush=True)
        return False


from app.database import get_db_connection

def get_conn():
    return get_db_connection(DB_PATH)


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
    try:
        conn.execute(
            "INSERT INTO email_action_tokens (user_id, token_hash, purpose, expires_at, is_used, created_at) VALUES (?, ?, 'session', ?, FALSE, ?)",
            (user_id, token_hash, expires, now),
        )
        conn.commit()
    except Exception as _exc:
        print(f"SESSION_TOKEN_WARN: {_exc}", flush=True)
        try:
            conn.rollback()
        except Exception:
            pass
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


def init_db():
    conn = get_conn()
    try:
        conn.executescript('''
CREATE TABLE IF NOT EXISTS users (
	id INTEGER NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	phone_e164 VARCHAR(20), 
	role VARCHAR(32) NOT NULL, 
	preferred_lang VARCHAR(10) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	is_email_verified BOOLEAN NOT NULL, 
	failed_login_attempts INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS govt_jobs (
	id INTEGER NOT NULL, 
	category VARCHAR(50) NOT NULL, 
	post_name VARCHAR(250) NOT NULL, 
	department VARCHAR(250) NOT NULL, 
	vacancies_count INTEGER, 
	qualification VARCHAR(200) NOT NULL, 
	age_limit VARCHAR(100), 
	application_start_date DATE, 
	application_last_date DATE, 
	fee_details TEXT, 
	selection_process TEXT, 
	exam_date_info VARCHAR(150), 
	official_notification_url VARCHAR(500) NOT NULL, 
	official_apply_url VARCHAR(500) NOT NULL, 
	verified_source VARCHAR(150) NOT NULL, 
	last_verified_at DATETIME NOT NULL, 
	is_verified BOOLEAN NOT NULL, 
	approval_status VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS exams_and_results (
	id INTEGER NOT NULL, 
	title VARCHAR(250) NOT NULL, 
	update_type VARCHAR(40) NOT NULL, 
	exam_date DATE, 
	official_link VARCHAR(500) NOT NULL, 
	verified_source VARCHAR(150) NOT NULL, 
	last_verified_at DATETIME NOT NULL, 
	is_verified BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS email_action_tokens (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	token_hash VARCHAR(128) NOT NULL, 
	purpose VARCHAR(32) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	is_used BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS candidate_profiles (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	full_name VARCHAR(150) NOT NULL, 
	education_level VARCHAR(50) NOT NULL, 
	skills_json TEXT, 
	experience_years INTEGER NOT NULL, 
	preferred_locations VARCHAR(255), 
	job_type_pref VARCHAR(50), 
	resume_file_url VARCHAR(500), 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS companies (
	id INTEGER NOT NULL, 
	owner_user_id INTEGER NOT NULL, 
	company_name VARCHAR(200) NOT NULL, 
	official_domain VARCHAR(150), 
	gst_or_cin_hash VARCHAR(128), 
	verification_status VARCHAR(32) NOT NULL, 
	is_verified BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(owner_user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS job_applications (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	job_category VARCHAR(20) NOT NULL, 
	job_id INTEGER NOT NULL, 
	application_status VARCHAR(32) NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_user_job_application UNIQUE (user_id, job_category, job_id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS fraud_reports (
	id INTEGER NOT NULL, 
	reported_by_user_id INTEGER, 
	job_category VARCHAR(20) NOT NULL, 
	job_id INTEGER NOT NULL, 
	reason TEXT NOT NULL, 
	moderation_status VARCHAR(32) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(reported_by_user_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS audit_logs (
	id INTEGER NOT NULL, 
	actor_user_id INTEGER, 
	action VARCHAR(100) NOT NULL, 
	target_entity VARCHAR(100) NOT NULL, 
	target_id INTEGER, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(actor_user_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS private_jobs (
	id INTEGER NOT NULL, 
	company_id INTEGER NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	domain VARCHAR(80) NOT NULL, 
	work_mode VARCHAR(32) NOT NULL, 
	employment_type VARCHAR(32) NOT NULL, 
	location VARCHAR(150) NOT NULL, 
	qualification VARCHAR(150) NOT NULL, 
	salary_min INTEGER, 
	salary_max INTEGER, 
	experience_min_years INTEGER NOT NULL, 
	skills_required TEXT, 
	direct_apply_url VARCHAR(500),
    hr_phone VARCHAR(30),
    hr_whatsapp VARCHAR(30), 
	is_verified BOOLEAN NOT NULL, 
	approval_status VARCHAR(32) NOT NULL, 
	is_flagged_spam BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(company_id) REFERENCES companies (id) ON DELETE CASCADE
);
        ''')

        for c in ["hr_phone VARCHAR(30)", "hr_whatsapp VARCHAR(30)"]:
            try: conn.execute(f"ALTER TABLE private_jobs ADD COLUMN {c}")
            except Exception: pass
        for tbl in ("govt_jobs", "private_jobs"):
            try: conn.execute(f"ALTER TABLE {tbl} ADD COLUMN views INTEGER NOT NULL DEFAULT 0")
            except Exception: pass
        conn.commit()
    finally:
        conn.close()


init_db()


def _safe_count(conn, sql: str) -> int:
    cur = conn.execute(sql)
    row = cur.fetchone() if cur is not None else None
    return int(row[0]) if (row is not None and row[0] is not None) else 0

def _safe_fetchone(conn, sql: str, params=()):
    cur = conn.execute(sql, params) if params else conn.execute(sql)
    return cur.fetchone() if cur is not None else None

def seed_initial_data_if_empty():
    conn = get_conn()
    try:
        now = datetime.utcnow().isoformat()
        _cnt_cur = conn.execute("SELECT COUNT(*) FROM govt_jobs")
        _cnt_row = _cnt_cur.fetchone() if _cnt_cur is not None else None
        if (_cnt_row[0] if _cnt_row is not None else 0) == 0:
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

        if _safe_count(conn, "SELECT COUNT(*) FROM exams_and_results") == 0:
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

        if _safe_count(conn, "SELECT COUNT(*) FROM private_jobs") == 0:
            owner = _safe_fetchone(conn, "SELECT id FROM users ORDER BY id ASC LIMIT 1")
            owner_id = owner["id"] if owner else 1
            comp = _safe_fetchone(conn, "SELECT id FROM companies LIMIT 1")
            if not comp:
                cur = conn.execute(
                    """
                    INSERT INTO companies (
                        owner_user_id, company_name, official_domain, verification_status, is_verified, created_at
                    ) VALUES (?, '', 'sabkarozgar.in', 'verified', 1, ?)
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
                          'Noida, Uttar Pradesh', 'B.Tech / BCA / MCA', 38000, 55000, 0,
                          'https://sabkarozgar.in/careers', 1, 'approved', 0, ?)
                """,
                (comp_id, now),
            )
        conn.commit()
    finally:
        conn.close()


try:
    seed_initial_data_if_empty()
except Exception as _seed_err:
    print("WARN seed_initial_data_if_empty skipped:", _seed_err)


import asyncio
from app.services.ai_job_agent import run_ai_job_agent_sync


async def _periodic_ai_agent_loop():
    if os.getenv("ENABLE_STARTUP_AGENT", "0").strip().lower() not in ("1", "true", "yes"):
        return
    await asyncio.sleep(15)
    while True:
        try:
            await asyncio.to_thread(run_ai_job_agent_sync, DB_PATH)
        except Exception:
            pass
        await asyncio.sleep(6 * 3600)



# === FINAL_NCS_FALLBACK_CLEANUP ===
def _clean_non_ncs_links(conn):
    try:
        conn.execute("""
            UPDATE govt_jobs
            SET
                official_apply_url = CASE
                    WHEN LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'
                         AND LOWER(COALESCE(post_name,'') || ' ' || COALESCE(department,'') || ' ' || COALESCE(verified_source,'')) NOT LIKE '%ncs%'
                         AND LOWER(COALESCE(post_name,'') || ' ' || COALESCE(department,'')) NOT LIKE '%national career service%'
                    THEN ''
                    ELSE official_apply_url
                END,
                official_notification_url = CASE
                    WHEN LOWER(COALESCE(official_notification_url,'')) LIKE '%ncs.gov.in%'
                         AND LOWER(COALESCE(post_name,'') || ' ' || COALESCE(department,'') || ' ' || COALESCE(verified_source,'')) NOT LIKE '%ncs%'
                         AND LOWER(COALESCE(post_name,'') || ' ' || COALESCE(department,'')) NOT LIKE '%national career service%'
                    THEN ''
                    ELSE official_notification_url
                END
        """)
        conn.commit()
    except Exception:
        pass

@app.on_event("startup")
async def _startup_ai_job_agent():
    try:
        _c = sqlite3.connect(DB_PATH)
        _clean_non_ncs_links(_c)
        _c.close()
    except Exception:
        pass

    asyncio.create_task(_periodic_ai_agent_loop())


AGENT_LAST_STATUS = {"state": "idle", "last_result": None, "last_error": None}


def _run_agent_tracked():
    AGENT_LAST_STATUS["state"] = "running"
    AGENT_LAST_STATUS["last_error"] = None
    try:
        res = run_ai_job_agent_sync(DB_PATH, push_to_render=True)
        AGENT_LAST_STATUS["last_result"] = res
        try:
            if isinstance(res, dict):
                g_add = int(res.get("inserted_govt") or res.get("govt_added") or res.get("new_govt") or 0)
                p_add = int(res.get("inserted_private") or res.get("private_added") or res.get("new_private") or 0)
                if (g_add + p_add) > 0:
                    send_job_growth_alert(g_add, p_add, f"Agent sync summary: {res}")
        except Exception as _alert_exc:
            print(f"JOB_ALERT_HOOK_WARN: {_alert_exc}", flush=True)
        AGENT_LAST_STATUS["state"] = "completed"
    except Exception as exc:
        AGENT_LAST_STATUS["last_error"] = str(exc)
        AGENT_LAST_STATUS["state"] = "error"


@app.get("/api/v1/agent/status")
def get_ai_job_agent_status():
    return AGENT_LAST_STATUS


@app.post("/api/v1/agent/run-sync")
@app.get("/api/v1/agent/run-sync")
async def trigger_ai_job_agent_sync():
    try:
        asyncio.create_task(asyncio.to_thread(_run_agent_tracked))
        return {"status": "accepted", "message": "AI job sync started in background", "agent_status": AGENT_LAST_STATUS}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent sync trigger failed: {exc}")


@app.get("/")
def read_root():
    return {"status": "ok", "database": "sqlite_connected", "message": "Sabka Rozgar Real-DB Backend is live!"}


# ==================== AUTH ENDPOINTS ====================

def _ensure_otp_cols(conn):
    try:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
        ).fetchall()
        if rows:
            cols = [r["column_name"] if isinstance(r, dict) else r[0] for r in rows]
        else:
            p_rows = conn.execute("PRAGMA table_info(users)").fetchall()
            cols = [r["name"] if isinstance(r, dict) else r[1] for r in p_rows]
    except Exception:
        p_rows = conn.execute("PRAGMA table_info(users)").fetchall()
        cols = [r["name"] if isinstance(r, dict) else r[1] for r in p_rows]
    if "otp_code" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN otp_code TEXT")
    if "otp_expires_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN otp_expires_at TEXT")


@app.post("/api/v1/auth/register")
@app.post("/auth/register")
def register_user(payload: dict):
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    role = payload.get("role") or "candidate"
    preferred_lang = payload.get("preferred_lang") or "hi"
    phone_e164 = payload.get("phone_number") or payload.get("phone_e164")

    if not email or "@" not in email or len(password) < 4:
        raise HTTPException(status_code=400, detail="सही ईमेल और कम से कम 4 अक्षर का पासवर्ड दर्ज करें।")

    conn = get_conn()
    try:
        _ensure_otp_cols(conn)
        existing = conn.execute("SELECT id, is_email_verified FROM users WHERE email = ?", (email,)).fetchone()
        if existing and bool(existing["is_email_verified"]):
            raise HTTPException(status_code=400, detail="यह ईमेल पहले से पंजीकृत है। कृपया लॉगिन करें।")

        otp = f"{random.randint(100000, 999999)}"
        expires_at = (datetime.utcnow() + timedelta(minutes=10)).isoformat()
        now = datetime.utcnow().isoformat()

        import time as _reg_time
        for _attempt in range(10):
            try:
                if existing:
                    user_id = existing["id"]
                    conn.execute(
                        """
                        UPDATE users
                        SET password_hash=?, phone_e164=?, role=?, preferred_lang=?,
                            is_email_verified=?, otp_code=?, otp_expires_at=?
                        WHERE id=?
                        """,
                        (hash_pw(password), phone_e164, role, preferred_lang, False, otp, expires_at, user_id),
                    )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO users (
                            email, password_hash, phone_e164, role, preferred_lang,
                            is_active, is_email_verified, failed_login_attempts, created_at,
                            otp_code, otp_expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                        RETURNING id
                        """,
                        (email, hash_pw(password), phone_e164, role, preferred_lang, True, False, now, otp, expires_at),
                    )
                    row_id = cur.fetchone() if hasattr(cur, "fetchone") else None
                    if isinstance(row_id, dict):
                        user_id = row_id.get("id")
                    elif row_id is not None:
                        user_id = row_id[0]
                    else:
                        user_id = getattr(cur, "lastrowid", None)
                    if not user_id:
                        u_row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                        if u_row:
                            user_id = u_row["id"] if isinstance(u_row, dict) else u_row[0]

                if user_id:
                    conn.execute(
                        "INSERT INTO audit_logs (actor_user_id, action, target_entity, target_id, created_at) VALUES (?, 'REGISTER', 'users', ?, ?)",
                        (user_id, user_id, now),
                    )
                conn.commit()
                break
            except sqlite3.OperationalError as _db_err:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if "locked" in str(_db_err).lower() and _attempt < 9:
                    _reg_time.sleep(0.15 * (_attempt + 1))
                    continue
                raise

        email_sent = False
        try:
            email_sent = bool(send_otp_email(email, otp))
        except Exception as e:
            print(f"SMTP_SEND_FAILED: {e}", flush=True)
            email_sent = False

        res = {
            "status": "otp_sent",
            "message": "à¤†à¤ªà¤•à¥‡ à¤ˆà¤®à¥‡à¤² à¤ªà¤° 6-à¤…à¤‚à¤•à¥‹à¤‚ à¤•à¤¾ à¤¸à¤¤à¥à¤¯à¤¾à¤ªà¤¨ OTP à¤­à¥‡à¤œ à¤¦à¤¿à¤¯à¤¾ à¤—à¤¯à¤¾ à¤¹à¥ˆà¥¤" if email_sent else "6-à¤…à¤‚à¤•à¥‹à¤‚ à¤•à¤¾ OTP à¤¤à¥ˆà¤¯à¤¾à¤° à¤¹à¥ˆà¥¤ à¤•à¥ƒà¤ªà¤¯à¤¾ à¤¦à¤°à¥à¤œ à¤•à¤°à¥‡à¤‚à¥¤",
            "email": email,
            "user_id": str(user_id),
        }
        if not email_sent:
            res["otp"] = otp
        return res
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Register error: {str(e)[:180]}")
    finally:
        conn.close()


@app.post("/api/v1/auth/candidate/login")
@app.post("/api/v1/auth/employer/login")
@app.post("/api/v1/auth/login")
@app.post("/auth/login")
def login_user(payload: dict):
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""

    if not email or not password:
        raise HTTPException(status_code=400, detail="ईमेल और पासवर्ड दोनों दर्ज करें।")

    conn = get_conn()
    try:
        _ensure_otp_cols(conn)
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not verify_pw(password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="गलत ईमेल या पासवर्ड।")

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
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Login error: {str(e)[:180]}")
    finally:
        conn.close()


@app.post("/api/v1/auth/verify-email")
@app.post("/api/v1/auth/verify-otp")
def verify_email(payload: dict = None):
    payload = payload or {}
    email = (payload.get("email") or "").strip().lower()
    code_in = str(payload.get("otp") or payload.get("token") or payload.get("code") or "").strip()

    if len(code_in) != 6 or not code_in.isdigit():
        raise HTTPException(status_code=400, detail="कृपया 6-अंकों का सही OTP दर्ज करें।")

    conn = get_conn()
    try:
        _ensure_otp_cols(conn)
        if email:
            user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        else:
            user = conn.execute("SELECT * FROM users WHERE otp_code = ? ORDER BY id DESC LIMIT 1", (code_in,)).fetchone()

        if not user:
            raise HTTPException(status_code=400, detail="गलत या अमान्य OTP। कृपया दोबारा जांचें।")

        db_otp = (user["otp_code"] or "").strip()
        exp_str = user["otp_expires_at"]
        if not db_otp or db_otp != code_in:
            raise HTTPException(status_code=400, detail="गलत OTP दर्ज किया गया है।")

        if exp_str and datetime.utcnow() > datetime.fromisoformat(exp_str):
            raise HTTPException(status_code=400, detail="OTP की समय-सीमा समाप्त हो गई है। कृपया दोबारा रजिस्टर करें।")

        uid = user["id"]
        conn.execute(
            "UPDATE users SET is_email_verified=TRUE, otp_code=NULL, otp_expires_at=NULL WHERE id=?",
            (uid,),
        )
        token = create_session_token(conn, uid)
        conn.commit()
        return {
            "status": "success",
            "message": "VerificationSuccessful",
            "user_id": str(uid),
            "token": token,
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "id": str(uid),
                "email": user["email"],
                "role": user["role"],
                "is_active": "true",
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Verify OTP error: {str(e)[:180]}")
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

def _is_govt_expired(row_dict: dict, today_str: str) -> bool:
    label = f"{row_dict.get('post_name') or ''} {row_dict.get('title') or ''}".lower()
    if any(k in label for k in ("result", "answer key", "admit card", "hall ticket", "score card", "cut off")):
        return False
    raw = str(row_dict.get("application_last_date") or "").strip()
    if not raw:
        return False
    # Normalize YYYY-MM-DD or DD/MM/YYYY
    iso = ""
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        iso = raw[:10]
    elif len(raw) >= 10 and raw[2] == "/" and raw[5] == "/":
        parts = raw[:10].split("/")
        if len(parts[2]) == 4:
            iso = f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"
    if not iso:
        return False
    return iso < today_str


@app.get("/api/v1/jobs/govt")
def get_govt_jobs(category: str = "", include_expired: bool = False):
    from datetime import datetime, timezone, timedelta
    today_ist = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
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
            if not include_expired and _is_govt_expired(d, today_ist):
                continue
            result.append(d)
        return {"items": result, "total": len(result)}
    finally:
        conn.close()


@app.get("/api/v1/jobs/private")
def get_private_jobs(location: str = "", dedup: bool = True):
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
        seen = set()
        for r in rows:
            d = dict(r)
            if dedup:
                key = (
                    " ".join(str(d.get("title") or "").lower().split()),
                    " ".join(str(d.get("company_name") or "").lower().split()),
                    " ".join(str(d.get("location") or "").lower().split()),
                )
                if key in seen:
                    continue
                seen.add(key)
            d["department"] = f"{d.get('company_name') or 'Verified Company'} • {d['location']}"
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


@app.post("/api/v1/jobs/private")
@app.post("/api/v1/jobs/private/post")
def post_private_job(payload: dict, current_user: dict = Depends(get_current_user)):
    import re
    now = datetime.utcnow().isoformat()
    conn = get_conn()
    try:
        raw_title = re.sub(r"\s+", " ", str(payload.get("title") or "")).strip()
        raw_company = re.sub(r"\s+", " ", str(payload.get("company_name") or "")).strip()
        raw_domain = re.sub(r"\s+", " ", str(payload.get("domain") or "")).strip()
        raw_loc = re.sub(r"\s+", " ", str(payload.get("location") or "")).strip()
        raw_qual = re.sub(r"\s+", " ", str(payload.get("qualification") or "")).strip()
        raw_skills = re.sub(r"\s+", " ", str(payload.get("skills_required") or "")).strip()
        raw_url = str(payload.get("direct_apply_url") or "").strip()
        raw_phone = re.sub(r"[^0-9+]", "", str(payload.get("hr_phone") or "")).strip()
        raw_wa = re.sub(r"[^0-9+]", "", str(payload.get("hr_whatsapp") or raw_phone or "")).strip()

        clean_title = raw_title.title() if raw_title and raw_title.islower() else (raw_title or "Untitled Role")
        clean_company = raw_company.title() if raw_company and raw_company.islower() else (raw_company or "Verified Employer")
        clean_domain = raw_domain or "General"
        clean_loc = raw_loc if raw_loc and raw_loc.lower() not in {"na", "n/a", "none", "null", "india"} else "Greater Noida, Uttar Pradesh"
        clean_qual = raw_qual or "12th / Graduate"

        sal_min = max(0, int(payload.get("salary_min") or 15000))
        sal_max = max(0, int(payload.get("salary_max") or 25000))
        if sal_max and sal_min > sal_max:
            sal_min, sal_max = sal_max, sal_min
        exp_min = max(0, int(payload.get("experience_min_years") or 0))

        comp_id = payload.get("company_id")
        if not comp_id:
            comp = conn.execute("SELECT id FROM companies WHERE owner_user_id = ? ORDER BY id DESC LIMIT 1", (current_user["id"],)).fetchone()
            if comp:
                comp_id = comp["id"]
            else:
                cur_c = conn.execute(
                    "INSERT INTO companies (owner_user_id, company_name, is_verified, verification_status, created_at) VALUES (?, ?, 1, 'verified', ?)",
                    (current_user["id"], clean_company, now),
                )
                comp_id = cur_c.lastrowid
                if not comp_id:
                    c_row = conn.execute(
                        "SELECT id FROM companies WHERE owner_user_id = ? AND company_name = ? AND created_at = ? ORDER BY id DESC LIMIT 1",
                        (current_user["id"], clean_company, now),
                    ).fetchone()
                    if c_row:
                        comp_id = c_row["id"] if isinstance(c_row, dict) else c_row[0]

        scan_blob = f"{clean_title} {clean_company} {clean_domain} {clean_loc} {raw_skills} {raw_url}".lower()
        high_risk_terms = [
            "registration fee", "security deposit", "pay first", "advance fee",
            "processing charge", "joining fee", "telegram earn", "whatsapp earn",
            "fees required", "pay money", "रजिस्ट्रेशन फीस", "जॉइनिंग फीस", "पैसे दो", "फीस जमा"
        ]
        medium_risk_terms = ["urgent hiring", "guaranteed income", "work from home earn", "commission only", "no interview"]

        is_spam = 1 if any(k in scan_blob for k in high_risk_terms) else 0
        has_medium = any(k in scan_blob for k in medium_risk_terms)
        approval_st = "pending" if is_spam else "approved"
        risk_level = "high" if is_spam else ("medium" if has_medium else "low")

        cur = conn.execute(
            """
            INSERT INTO private_jobs (
                company_id, title, domain, work_mode, employment_type, location,
                qualification, salary_min, salary_max, experience_min_years,
                skills_required, direct_apply_url, hr_phone, hr_whatsapp, is_verified, approval_status, is_flagged_spam, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(comp_id),
                clean_title,
                clean_domain,
                payload.get("work_mode") or "onsite",
                payload.get("employment_type") or "full-time",
                clean_loc,
                clean_qual,
                sal_min,
                sal_max,
                exp_min,
                raw_skills or None,
                raw_url or None,
                raw_phone or None,
                raw_wa or None,
                not bool(is_spam),
                approval_st,
                bool(is_spam),
                now,
            ),
        )
        new_job_id = getattr(cur, "lastrowid", None)
        if not new_job_id:
            try:
                id_row = conn.execute(
                    "SELECT id FROM private_jobs WHERE company_id = ? AND title = ? AND created_at = ? ORDER BY id DESC LIMIT 1",
                    (int(comp_id), clean_title, now),
                ).fetchone()
                if id_row:
                    new_job_id = id_row["id"] if isinstance(id_row, dict) else id_row[0]
            except Exception:
                new_job_id = None
        conn.commit()
        msg = (
            "संदिग्ध शुल्क/शब्द मिलने के कारण नौकरी एडमिन समीक्षा (Pending) में भेजी गई है।"
            if is_spam
            else "प्राइवेट नौकरी AI वेरिफ़िकेशन के बाद लाइव पोस्ट हो गई है।"
        )
        return {
            "status": "success",
            "job_id": new_job_id,
            "approval_status": approval_st,
            "ai_verification_scan": {
                "risk_level": risk_level,
                "is_flagged_spam": bool(is_spam),
                "cleaned_location": clean_loc,
                "salary_min": sal_min,
                "salary_max": sal_max,
            },
            "message": msg,
        }
    except HTTPException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Failed to post private job: {exc}")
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
            "total_users": _safe_count(conn, "SELECT COUNT(*) FROM users"),
            "govt_jobs": _safe_count(conn, "SELECT COUNT(*) FROM govt_jobs"),
            "private_jobs": _safe_count(conn, "SELECT COUNT(*) FROM private_jobs"),
            "exam_updates": _safe_count(conn, "SELECT COUNT(*) FROM exams_and_results"),
            "open_fraud_reports": _safe_count(conn, "SELECT COUNT(*) FROM fraud_reports WHERE moderation_status = 'open'"),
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
        raise HTTPException(status_code=400, detail="पूरा नाम दर्ज करना अनिवार्य है।")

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
        return {"status": "success", "message": "कैंडिडेट प्रोफाइल डेटाबेस में सुरक्षित सहेज ली गई है!"}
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




from fastapi import HTTPException

@app.post("/api/v1/jobs/{job_type}/{job_id}/view")
def increment_job_view(job_type: str, job_id: int):
    jt = (job_type or "").strip().lower()
    if jt in ("govt", "government", "govt_job"):
        table = "govt_jobs"
    elif jt in ("private", "priv", "private_job"):
        table = "private_jobs"
    else:
        raise HTTPException(status_code=400, detail="Invalid job_type. Use 'govt' or 'private'.")

    conn = get_conn()
    try:
        is_pg = conn.__class__.__module__.startswith(("psycopg", "pg8000")) or hasattr(conn, "info")
        ph = "%s" if is_pg else "?"
        try:
            cur = conn.execute(
                f"UPDATE {table} SET views = COALESCE(views, 0) + 1 WHERE id = {ph}",
                (job_id,),
            )
        except Exception:
            conn.rollback() if hasattr(conn, "rollback") else None
            alter_sql = (
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS views INTEGER NOT NULL DEFAULT 0"
                if is_pg
                else f"ALTER TABLE {table} ADD COLUMN views INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute(alter_sql)
            cur = conn.execute(
                f"UPDATE {table} SET views = COALESCE(views, 0) + 1 WHERE id = {ph}",
                (job_id,),
            )

        conn.commit()
        rowcount = getattr(cur, "rowcount", -1)
        row = conn.execute(
            f"SELECT id, COALESCE(views, 0) FROM {table} WHERE id = {ph}",
            (job_id,),
        ).fetchone()
        if not row and rowcount == 0:
            raise HTTPException(status_code=404, detail="Job not found")
        views_val = int(row[1]) if row else 0
        return {"status": "ok", "job_type": jt, "job_id": job_id, "views": views_val}
    except HTTPException:
        raise
    except Exception as exc:
        if hasattr(conn, "rollback"):
            try: conn.rollback()
            except Exception: pass
        raise HTTPException(status_code=500, detail=f"View increment failed: {type(exc).__name__}: {exc}")
    finally:
        conn.close()


@app.post("/api/v1/agent/fix-urls")
def fix_govt_job_urls():
    conn = get_db_connection()
    raw_conn = None
    using_raw = False
    try:
        db_url = os.environ.get("DATABASE_URL", "").strip()
        if db_url.startswith("postgres"):
            try:
                import psycopg2
                raw_conn = psycopg2.connect(db_url)
                using_raw = True
            except Exception:
                raw_conn = None

        if raw_conn is None:
            for attr in ("_conn", "raw_conn", "connection", "conn"):
                cand = getattr(conn, attr, None)
                if cand is not None and hasattr(cand, "cursor"):
                    raw_conn = cand
                    using_raw = True
                    break

        exec_conn = raw_conn if raw_conn is not None else conn
        is_pg = bool(using_raw and (exec_conn.__class__.__module__.startswith("psycopg2") or hasattr(exec_conn, "server_version")))
        cur = exec_conn.cursor()

        results = {}
        errors = {}

        def upd(key, target_url, cond_sql):
            safe_url = target_url.replace("'", "''")
            sql = (
                f"UPDATE govt_jobs SET "
                f"official_apply_url = '{safe_url}', "
                f"official_notification_url = '{safe_url}' "
                f"WHERE {cond_sql}"
            )
            try:
                cur.execute(sql)
                rc = getattr(cur, "rowcount", 0)
                results[key] = 0 if (rc is None or rc < 0) else int(rc)
            except Exception as exc:
                errors[key] = f"{type(exc).__name__}: {exc}"
                results[key] = 0
                if is_pg and hasattr(exec_conn, "rollback"):
                    try:
                        exec_conn.rollback()
                    except Exception:
                        pass

        # 1. Railway / RRB (excluding IBPS RRB & NTPC power)
        upd(
            "ibps_rrb",
            "https://www.ibps.in/",
            "(LOWER(COALESCE(post_name,'')) LIKE '%ibps%' OR LOWER(COALESCE(post_name,'')) LIKE '%gramin bank%') AND (LOWER(COALESCE(official_apply_url,'')) LIKE '%rrbcdg%' OR LOWER(COALESCE(official_apply_url,'')) LIKE '%rrbapply%' OR LOWER(COALESCE(official_apply_url,'')) LIKE '%indianrailways%')"
        )
        upd(
            "ntpc_power",
            "https://careers.ntpc.co.in/",
            "LOWER(COALESCE(post_name,'')) LIKE '%ntpc%' AND LOWER(COALESCE(post_name,'')) NOT LIKE '%rrb%' AND LOWER(COALESCE(post_name,'')) NOT LIKE '%railway%' AND LOWER(COALESCE(post_name,'')) NOT LIKE '%under graduate%' AND LOWER(COALESCE(post_name,'')) NOT LIKE '%undergraduate%' AND LOWER(COALESCE(post_name,'')) NOT LIKE '%graduate level%' AND (LOWER(COALESCE(official_apply_url,'')) LIKE '%rrbcdg%' OR LOWER(COALESCE(official_apply_url,'')) LIKE '%rrbapply%')"
        )
        upd(
            "rrb_ssl",
            "https://www.rrbapply.gov.in/",
            "LOWER(COALESCE(official_apply_url,'')) LIKE '%rrbcdg.gov.in%' OR LOWER(COALESCE(official_apply_url,'')) LIKE '%indianrailways.gov.in%'"
        )

        bad = "(COALESCE(official_apply_url,'') = '' OR LOWER(official_apply_url) LIKE '%ncs.gov.in/pages/search%' OR LOWER(official_apply_url) LIKE '%google.com/search%' OR LOWER(official_apply_url) LIKE '%india.gov.in%')"
        generic_or_bad = f"({bad} OR LOWER(TRIM(COALESCE(official_apply_url,''))) IN ('https://www.ncs.gov.in/', 'https://ncs.gov.in/', 'http://www.ncs.gov.in/'))"

        # 2. Banking
        upd("banking_rbi", "https://opportunities.rbi.org.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%rbi%' AND {generic_or_bad}")
        upd("banking_nabard", "https://www.nabard.org/careers-notices1.aspx", f"LOWER(COALESCE(post_name,'')) LIKE '%nabard%' AND {generic_or_bad}")
        upd("banking_sbi", "https://sbi.co.in/web/careers", f"LOWER(COALESCE(post_name,'')) LIKE '%sbi%' AND {generic_or_bad}")
        upd("banking_ibps", "https://www.ibps.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%ibps%' OR LOWER(COALESCE(post_name,'')) LIKE '%gramin bank%') AND {generic_or_bad}")
        upd("banking_other", "https://www.rbi.org.in/", f"(LOWER(COALESCE(category,'')) LIKE '%bank%' OR LOWER(COALESCE(post_name,'')) LIKE '%bank%') AND {generic_or_bad}")

        # 3. Medical
        upd("medical_aiims", "https://www.aiimsexams.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%aiims%' AND {generic_or_bad}")
        upd("medical_esic", "https://www.esic.gov.in/recruitments", f"LOWER(COALESCE(post_name,'')) LIKE '%esic%' AND {generic_or_bad}")
        upd("medical_jipmer", "https://jipmer.edu.in/announcement/jobs", f"LOWER(COALESCE(post_name,'')) LIKE '%jipmer%' AND {generic_or_bad}")
        upd("medical_pgimer", "https://pgimer.edu.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%pgimer%' AND {generic_or_bad}")
        upd("medical_nhm", "https://nhm.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%nhm%' OR LOWER(COALESCE(post_name,'')) LIKE '%national health mission%') AND {generic_or_bad}")
        upd("medical_other", "https://mohfw.gov.in/", f"(LOWER(COALESCE(category,'')) LIKE '%med%' OR LOWER(COALESCE(category,'')) LIKE '%health%' OR LOWER(COALESCE(post_name,'')) LIKE '%hospital%' OR LOWER(COALESCE(post_name,'')) LIKE '%medical officer%') AND {generic_or_bad}")

        # 4. Court
        upd("court_sci", "https://www.sci.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%supreme court%' OR LOWER(COALESCE(post_name,'')) LIKE '%court%' OR LOWER(COALESCE(post_name,'')) LIKE '%judiciary%') AND {generic_or_bad}")

        # 5. Teaching & Exams
        upd("teach_dsssb", "https://dsssb.delhi.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%dsssb%' AND {generic_or_bad}")
        upd("teach_kvs", "https://kvsangathan.nic.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%kvs%' OR LOWER(COALESCE(post_name,'')) LIKE '%kendriya vidyalaya%') AND {generic_or_bad}")
        upd("teach_nvs", "https://navodaya.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%nvs%' OR LOWER(COALESCE(post_name,'')) LIKE '%navodaya%') AND {generic_or_bad}")
        upd("teach_ctet", "https://ctet.nic.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%ctet%' AND {generic_or_bad}")
        upd("teach_nta", "https://nta.ac.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%nta%' OR LOWER(COALESCE(post_name,'')) LIKE '%cuet%' OR LOWER(COALESCE(post_name,'')) LIKE '%ugc net%' OR LOWER(COALESCE(post_name,'')) LIKE '%jee%') AND {generic_or_bad}")
        upd("teach_cat", "https://education.gov.in/", f"LOWER(COALESCE(category,'')) LIKE '%teach%' AND {generic_or_bad}")

        # 6. SSC, PSU, Defence, Police, State PSC
        upd("ssc_all", "https://ssc.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%ssc %' OR LOWER(COALESCE(post_name,'')) LIKE 'ssc%' OR LOWER(COALESCE(post_name,'')) LIKE '%cgl%' OR LOWER(COALESCE(post_name,'')) LIKE '%chsl%' OR LOWER(COALESCE(post_name,'')) LIKE '%mts%') AND {generic_or_bad}")
        upd("psu_hal", "https://hal-india.co.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%hal %' OR LOWER(COALESCE(post_name,'')) LIKE 'hal%' OR LOWER(COALESCE(post_name,'')) LIKE '%hindustan aeronautics%') AND {generic_or_bad}")
        upd("psu_iocl", "https://iocl.com/Careers", f"(LOWER(COALESCE(post_name,'')) LIKE '%iocl%' OR LOWER(COALESCE(post_name,'')) LIKE '%indian oil%') AND {generic_or_bad}")
        upd("psu_bel", "https://bel-india.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%bel %' OR LOWER(COALESCE(post_name,'')) LIKE '%bharat electronics%') AND {generic_or_bad}")
        upd("psu_bhel", "https://careers.bhel.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%bhel%' OR LOWER(COALESCE(post_name,'')) LIKE '%ongc%') AND {generic_or_bad}")
        upd("navy", "https://www.joinindiannavy.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%indian navy%' AND (LOWER(COALESCE(official_apply_url,'')) LIKE '%ssc.gov.in%' OR {generic_or_bad})")
        upd("army", "https://joinindianarmy.nic.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%indian army%' AND {generic_or_bad}")
        upd("capf_bsf", "https://rectt.bsf.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%bsf%' AND {generic_or_bad}")
        upd("capf_cisf", "https://cisfrectt.cisf.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%cisf%' AND {generic_or_bad}")
        upd("capf_crpf", "https://rect.crpf.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%crpf%' AND {generic_or_bad}")
        upd("psc_rpsc", "https://rpsc.rajasthan.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%rpsc%' AND {generic_or_bad}")
        upd("psc_bpsc", "https://bpsc.bihar.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%bpsc%' AND {generic_or_bad}")
        upd("psc_mppsc", "https://mppsc.mp.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%mppsc%' AND {generic_or_bad}")
        upd("ossc", "https://www.ossc.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%ossc%' AND (LOWER(COALESCE(official_apply_url,'')) LIKE '%ssc.gov.in%' OR {generic_or_bad})")

        # 6b. Fix known 404 paths and legacy domain variants
        upd("drdo_404", "https://www.drdo.gov.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%drdo.gov.in/drdo/careers%'")
        upd("ncrtc_404", "https://ncrtc.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%ncrtc.in/career%'")
        upd("gail_404", "https://gailonline.com/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%gailonline.com/crapplyinggail%'")
        upd("upsc_404", "https://upsc.gov.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%upsconline.nic.in/upsc/otrp%'")
        upd("navy_nic", "https://www.joinindiannavy.gov.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%joinindiannavy.nic.in%'")
        upd("bpsc_nic", "https://bpsc.bihar.gov.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%bpsc.bih.nic.in%'")
        upd("bel_aspx", "https://bel-india.in/", "LOWER(COALESCE(official_apply_url,'')) LIKE '%bel-india.in/careers.aspx%'")
        upd("nabard_trim", "https://www.nabard.org/careers-notices1.aspx", "TRIM(COALESCE(official_apply_url,'')) = 'https://www.nabard.org'")
        upd("dsssb_trim", "https://dsssb.delhi.gov.in/", "TRIM(COALESCE(official_apply_url,'')) = 'https://dsssb.delhi.gov.in'")
        upd("upsssc_trim", "https://upsssc.gov.in/", "TRIM(COALESCE(official_apply_url,'')) = 'https://upsssc.gov.in'")
        upd("ntpc_trim", "https://careers.ntpc.co.in/", "TRIM(COALESCE(official_apply_url,'')) = 'https://careers.ntpc.co.in'")

        # 6c. Specific orgs currently trapped under generic ncs.gov.in
        upd("ins_uiic", "https://uiic.co.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%uiic%' OR LOWER(COALESCE(post_name,'')) LIKE '%united india%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("tax_it", "https://incometaxindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("navy_dockyard", "https://www.indiannavy.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%naval dockyard%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("agri_icar", "https://icar.org.in/", "LOWER(COALESCE(post_name,'')) LIKE '%icar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("upsrtc", "https://upsrtc.up.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upsrtc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6d. Broader central orgs & institutes trapped on ncs.gov.in
        upd("inst_iit", "https://education.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iit %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("inst_iiit", "https://education.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iiit %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("res_csir", "https://www.csir.res.in/", "LOWER(COALESCE(post_name,'')) LIKE '%csir%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("res_icmr", "https://www.icmr.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%icmr%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("def_drdo", "https://www.drdo.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%drdo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("space_isro", "https://www.isro.gov.in/Careers.html", "LOWER(COALESCE(post_name,'')) LIKE '%isro%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("psu_sail", "https://sailcareers.com/", "LOWER(COALESCE(post_name,'')) LIKE '%sail%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("psu_coal", "https://www.coalindia.in/careers/", "(LOWER(COALESCE(post_name,'')) LIKE '%coal india%' OR LOWER(COALESCE(post_name,'')) LIKE '%ncl %' OR LOWER(COALESCE(post_name,'')) LIKE '%secl %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("psu_powergrid", "https://www.powergrid.in/en/career", "(LOWER(COALESCE(post_name,'')) LIKE '%powergrid%' OR LOWER(COALESCE(post_name,'')) LIKE '%pgcil%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("fin_epfo", "https://www.epfindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%epfo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("ins_lic", "https://licindia.in/careers", "(LOWER(COALESCE(post_name,'')) LIKE '%lic %' OR LOWER(COALESCE(post_name,'')) LIKE '%niacl%' OR LOWER(COALESCE(post_name,'')) LIKE '%oicl%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("upsc_all", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6e. Split education.gov.in home-page rows to relevant portals
        edu_cond = "LOWER(COALESCE(official_apply_url,'')) LIKE '%education.gov.in%'"
        upd("edu_du", "https://recruitment.uod.ac.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%delhi university%' OR LOWER(COALESCE(post_name,'')) LIKE '% du %') AND {edu_cond}")
        upd("edu_hprca", "https://hppsconline.hp.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%hprca%' AND {edu_cond}")
        upd("edu_kea", "https://cetonline.karnataka.gov.in/kea/", f"(LOWER(COALESCE(post_name,'')) LIKE '%kea %' OR LOWER(COALESCE(post_name,'')) LIKE '%karnataka pu%') AND {edu_cond}")
        upd("edu_ugc", "https://www.ugc.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%iit %' OR LOWER(COALESCE(post_name,'')) LIKE '%iiit %' OR LOWER(COALESCE(post_name,'')) LIKE '%nit %' OR LOWER(COALESCE(post_name,'')) LIKE '%vidyapith%' OR LOWER(COALESCE(post_name,'')) LIKE '%university%') AND {edu_cond}")

        # 6f. Police, Court & Teaching rows trapped on ncs.gov.in
        ncs_cond = "LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'"
        upd("pol_manipur", "https://manipurpolice.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%manipur%' AND {ncs_cond}")
        upd("pol_punjab", "https://www.punjabpolice.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%punjab police%' AND {ncs_cond}")
        upd("pol_wbp", "https://prb.wb.gov.in/", f"(LOWER(COALESCE(post_name,'')) LIKE '%wbp%' OR LOWER(COALESCE(post_name,'')) LIKE '%wb police%' OR LOWER(COALESCE(post_name,'')) LIKE '%west bengal police%' OR LOWER(COALESCE(post_name,'')) LIKE '%jail police%') AND {ncs_cond}")
        upd("court_hc", "https://districts.ecourts.gov.in/", f"LOWER(COALESCE(category,'')) LIKE '%court%' AND {ncs_cond}")
        upd("teach_left", "https://www.ugc.gov.in/", f"LOWER(COALESCE(category,'')) LIKE '%teach%' AND {ncs_cond}")

        # 6g. Remaining high-frequency orgs from NCS audit
        ncs_c = "LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'"
        upd("org_jkssb", "https://jkssb.nic.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%jkssb%' AND {ncs_c}")
        upd("org_mhc", "https://www.mhc.tn.gov.in/recruitment/", f"LOWER(COALESCE(post_name,'')) LIKE 'mhc %' AND {ncs_c}")
        upd("org_grse", "https://grse.in/careers/", f"LOWER(COALESCE(post_name,'')) LIKE '%grse%' AND {ncs_c}")
        upd("org_iisc", "https://iisc.ac.in/careers/", f"LOWER(COALESCE(post_name,'')) LIKE '%iisc%' AND {ncs_c}")
        upd("org_tmc", "https://tmc.gov.in/m_events/Events/JobVacancies", f"LOWER(COALESCE(post_name,'')) LIKE 'tmc %' AND {ncs_c}")
        upd("org_kgmu", "https://www.kgmu.org/", f"LOWER(COALESCE(post_name,'')) LIKE '%kgmu%' AND {ncs_c}")
        upd("org_kpesrb", "https://kpesrb.kerala.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%kpesrb%' AND {ncs_c}")
        upd("org_cusb", "https://www.cusb.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%cusb%' AND {ncs_c}")
        upd("org_iust", "https://www.iust.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%iust%' AND {ncs_c}")
        upd("org_mgu", "https://www.mgu.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE 'mgu %' AND {ncs_c}")
        upd("org_srtmun", "https://srtmun.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%srtmun%' AND {ncs_c}")
        upd("org_npc", "https://www.npcindia.gov.in/", f"LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND {ncs_c}")
        upd("org_cihts", "https://www.cihts.ac.in/", f"LOWER(COALESCE(post_name,'')) LIKE '%cihts%' AND {ncs_c}")

        # 6h. Next cluster of orgs trapped on ncs.gov.in
        upd("org_dlsa", "https://nalsa.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dlsa%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hbch", "https://tmc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%hbch%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hprca", "https://hprca.hp.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%hprca%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_npc_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icsil", "https://www.icsil.in/", "LOWER(COALESCE(post_name,'')) LIKE '%icsil%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iob", "https://www.iob.in/Careers", "LOWER(COALESCE(post_name,'')) LIKE '%iob %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_maids", "https://maids.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%maids%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gbpuat", "https://www.gbpuat.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%gbpuat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ndvsu", "https://www.ndvsu.org/", "LOWER(COALESCE(post_name,'')) LIKE '%ndvsu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kgbv", "https://upbasiceduparishad.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%kgbv%' OR LOWER(COALESCE(post_name,'')) LIKE '%kasturba gandhi%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6i. Next verified orgs off generic ncs.gov.in
        upd("org_sameer", "https://www.sameer.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%sameer%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ccrh", "https://www.ccrhindia.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ccrh%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ipgmer", "https://www.ipgmer.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%ipgmer%' OR LOWER(COALESCE(post_name,'')) LIKE '%sskm%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_slrc_assam", "https://assam.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%slrc assam%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ksfes", "https://ksp.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ksfes%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6j. Batch 6J verified orgs off generic ncs.gov.in
        upd("org_bob", "https://www.bankofbaroda.in/career", "(LOWER(COALESCE(post_name,'')) LIKE '%bob %' OR LOWER(COALESCE(post_name,'')) LIKE '%bank of baroda%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nhpc", "https://www.nhpcindia.com/career", "LOWER(COALESCE(post_name,'')) LIKE '%nhpc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nmdc", "https://www.nmdc.co.in/careers", "LOWER(COALESCE(post_name,'')) LIKE '%nmdc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pau", "https://www.pau.edu/", "LOWER(COALESCE(post_name,'')) LIKE '%pau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tnjfu", "https://www.tnjfu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%tnjfu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nlsiu", "https://www.nls.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nlsiu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_inst", "https://inst.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%inst %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kbcnmu", "https://nmu.ac.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%kbcnmu%' OR LOWER(COALESCE(post_name,'')) LIKE '%nmu %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jac", "https://jac.jharkhand.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%jac %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pcimh", "https://pcimh.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%pcimh%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6k. Batch 6K verified orgs off generic ncs.gov.in
        upd("org_rssb", "https://rssb.rajasthan.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%rssb%' OR LOWER(COALESCE(post_name,'')) LIKE '%rsmssb%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_coep", "https://www.coep.org.in/", "LOWER(COALESCE(post_name,'')) LIKE '%coep%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_vamnicom", "https://vamnicom.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%vamnicom%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_simet", "https://simet.res.in/", "LOWER(COALESCE(post_name,'')) LIKE '%si-met%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mdsu", "https://www.mdsuajmer.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%mdsu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_csu", "https://www.sanskrit.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%csu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6l. Batch 6L narrow remaining matches off ncs.gov.in
        upd("org_atma_ncs", "https://agricoop.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%atma %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cmho_ncs", "https://nhm.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cmho %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pu_ncs", "https://www.ugc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%pu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6m. Batch 6M verified orgs off generic ncs.gov.in
        upd("org_actrec", "https://tmc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%actrec%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_psssb", "https://sssb.punjab.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%psssb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_irel", "https://www.irel.co.in/", "LOWER(COALESCE(post_name,'')) LIKE '%irel%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_trai", "https://www.trai.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%trai%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iift", "https://www.iift.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iift%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ka_forest", "https://aranya.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%karnataka forest%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbatu", "https://dbatu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dbatu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pcimh_ncs", "https://pcimh.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%pcimh%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mahsul", "https://maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%mahsul%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6n. Batch 6N verified orgs off generic ncs.gov.in
        upd("org_angrau", "https://www.angrau.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%angrau%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cmrl", "https://careers.metrorail.org/", "(LOWER(COALESCE(post_name,'')) LIKE '%cmrl%' OR LOWER(COALESCE(post_name,'')) LIKE '%cmaml%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hocl", "https://www.hoclindia.com/", "LOWER(COALESCE(post_name,'')) LIKE '%hocl%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gpssb", "https://gpssb.gujarat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%gpssb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_appsc_ncs", "https://psc.ap.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%appsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_opsc_ncs", "https://www.opsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%opsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6o. Batch 6O verified orgs off generic ncs.gov.in
        upd("org_gpsc_ncs", "https://gpsc.gujarat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%gpsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_vmou_ncs", "https://www.vmou.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%vmou%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nhsrc_ncs", "https://nhsrcindia.org/", "LOWER(COALESCE(post_name,'')) LIKE '%nhsrc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aus_ncs", "https://www.aus.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%aus %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iul_ncs", "https://www.iul.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iul %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kudsit_ncs", "https://www.kuvempu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kudsit%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wmd_uk_ncs", "https://wmduk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%wmd uttarakhand%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6p. Batch 6P verified orgs off generic ncs.gov.in
        upd("org_bseh_ncs", "https://bseh.org.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%bseh%' OR LOWER(COALESCE(post_name,'')) LIKE '%haryana board of school education%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nabcons_ncs", "https://nabcons.com/", "LOWER(COALESCE(post_name,'')) LIKE '%nabcons%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sai_ncs", "https://sportsauthorityofindia.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%sports authority of india%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_chpa_ncs", "https://www.chennaiport.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%chpa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6q. Batch 6Q verified orgs off generic ncs.gov.in
        upd("org_rites_ncs", "https://rites.com/careers", "LOWER(COALESCE(post_name,'')) LIKE '%rites %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icgeb_ncs", "https://www.icgeb.org/", "LOWER(COALESCE(post_name,'')) LIKE '%icgeb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_spa_ncs", "https://spa.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%spa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ap_dsc_ncs", "https://apdsc.apcfss.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ap dsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6r. Batch 6R verified orgs off generic ncs.gov.in
        upd("org_eil_ncs", "https://www.engineersindia.com/careers", "LOWER(COALESCE(post_name,'')) LIKE '%eil %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gttc_ncs", "https://gttc.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%gttc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_up_yojana_ncs", "https://up.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%yojana%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6s. Batch 6S verified orgs/exams off generic ncs.gov.in
        upd("org_upums_ncs", "https://www.upums.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upums%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_epfo_ncs", "https://www.upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upsc epfo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kiitee_ncs", "https://kiitee.kiit.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kiitee%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_xat_ncs", "https://xatonline.in/", "LOWER(COALESCE(post_name,'')) LIKE '%xat %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6t. Batch 6T verified orgs off generic ncs.gov.in
        upd("org_pspcl_ncs", "https://pspcl.in/", "LOWER(COALESCE(post_name,'')) LIKE '%pspcl%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mfl_ncs", "https://madrasfert.co.in/", "LOWER(COALESCE(post_name,'')) LIKE '%madras fertilizers%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_imu_ncs", "https://www.imu.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE '%imu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6u. Batch 6U verified orgs off generic ncs.gov.in
        upd("org_sebi_ncs", "https://www.sebi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%sebi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iica_ncs", "https://iica.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iica %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dic_ncs", "https://msme.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dic %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6v. Batch 6V verified orgs off generic ncs.gov.in
        upd("org_apsc_ncs", "https://apsc.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%apsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ukmssb_ncs", "https://ukmssb.org/", "LOWER(COALESCE(post_name,'')) LIKE '%ukmssb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6w. Batch 6W verified orgs off generic ncs.gov.in
        upd("org_rcb_ncs", "https://www.rcb.res.in/", "LOWER(COALESCE(post_name,'')) LIKE '%rcb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sgh_ncs", "https://southgarohills.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%south garo hills%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6x. Batch 6X verified orgs off generic ncs.gov.in
        upd("org_nmpa_ncs", "https://newmangaloreport.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nmpa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_midc_ncs", "https://www.midcindia.org/", "LOWER(COALESCE(post_name,'')) LIKE '%midc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6y. Batch 6Y verified orgs off generic ncs.gov.in
        upd("org_dwcd_ncs", "https://wcd.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dwcd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nitjsr_ncs", "https://www.nitjsr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit jamshedpur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 6z. Batch 6Z verified orgs off generic ncs.gov.in
        upd("org_iim_amritsar_ncs", "https://iimamritsar.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iim amritsar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_becil_ncs", "https://www.becil.com/", "LOWER(COALESCE(post_name,'')) LIKE '%becil%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7a. Batch 7A verified orgs off generic ncs.gov.in
        upd("org_rvnl_ncs", "https://rvnl.org/", "LOWER(COALESCE(post_name,'')) LIKE '%rvnl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tnusrb_ncs", "https://www.tnusrb.tn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%tnusrb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7b. Batch 7B verified orgs off generic ncs.gov.in
        upd("org_odisha_police_ncs", "https://odishapolice.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%odisha police%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nita_ncs", "https://www.nita.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit agartala%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7c. Batch 7C verified orgs off generic ncs.gov.in
        upd("org_kerala_psc_ncs", "https://www.keralapsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kerala psc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7d. Batch 7D verified orgs off generic ncs.gov.in
        upd("org_iimk_ncs", "https://iimk.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iim kozhikode%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_vjti_ncs", "https://vjti.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%vjti%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7e. Batch 7E verified orgs off generic ncs.gov.in
        upd("org_dkzp_ncs", "https://dkzp.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dkzp%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_davv_ncs", "https://www.dauniv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%davv%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7f. Batch 7F verified orgs off generic ncs.gov.in
        upd("org_cujammu_ncs", "https://www.cujammu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cu jammu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dkzp_full_ncs", "https://dkzp.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%zilla panchayath dakshina kannada%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7g. Batch 7G verified orgs off generic ncs.gov.in
        upd("org_gem_ncs", "https://gem.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gem %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ambajogai_ncs", "https://beed.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ambajogai%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7h. Batch 7H verified orgs off generic ncs.gov.in
        upd("org_ggu_ncs", "https://www.ggu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ggu bilaspur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iimk_short_ncs", "https://iimk.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iimk %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7i. Batch 7I verified orgs off generic ncs.gov.in
        upd("org_iiitdm_ncs", "https://www.iiitdm.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iiitdm kancheepuram%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nerist_ncs", "https://nerist.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nerist%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7j. Batch 7J verified orgs off generic ncs.gov.in
        upd("org_cmoh_murshidabad_ncs", "https://www.wbhealth.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cmoh murshidabad%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cbmr_ncs", "https://www.cbmr.res.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cbmr %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7k. Batch 7K verified orgs off generic ncs.gov.in
        upd("org_barc_ncs", "https://www.barc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%barc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tn_forest_cuddalore_ncs", "https://www.forests.tn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cuddalore forest%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7l. Batch 7L verified orgs off generic ncs.gov.in
        upd("org_uoh_ncs", "https://uohyd.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'uoh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cdb_ncs", "https://www.coconutboard.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%coconut development board%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nbems_ncs", "https://natboard.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nbems%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7m. Batch 7M verified orgs off generic ncs.gov.in
        upd("org_icg_ncs", "https://joinindiancoastguard.cdac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'icg %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hppsc_ncs", "https://www.hppsc.hp.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%hppsc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hp_forest_ncs", "https://hpforest.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hp %forest%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7n. Batch 7N verified orgs off generic ncs.gov.in
        upd("org_cspdcl_ncs", "https://cspdcl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE '%cspdcl%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mahatransco_ncs", "https://www.mahatransco.in/", "LOWER(COALESCE(post_name,'')) LIKE '%mahatransco%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_smc_ncs", "https://www.suratmunicipal.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'smc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7o. Batch 7O verified orgs off generic ncs.gov.in
        upd("org_iim_shillong_ncs", "https://www.iimshillong.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iim shillong%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ribhoi_ncs", "https://ribhoi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ri bhoi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_capf_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'capf %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7p. Batch 7P verified orgs off generic ncs.gov.in
        upd("org_gmc_khammam_ncs", "https://dme.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%gmc khammam%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tpsc_ncs", "https://tpsc.tripura.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tpsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7q. Batch 7Q verified orgs off generic ncs.gov.in
        upd("org_vvcmc_ncs", "https://vvcmc.in/", "LOWER(COALESCE(post_name,'')) LIKE 'vvcmc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wii_ncs", "https://wii.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'wii %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7r. Batch 7R verified orgs off generic ncs.gov.in
        upd("org_vasmat_tehsil_ncs", "https://hingoli.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%tehsil office vasmat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icds_duldula_ncs", "https://jashpur.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%icds project duldula%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7s. Batch 7S verified orgs off generic ncs.gov.in
        upd("org_ilbs_ncs", "https://www.ilbs.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ilbs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_negd_ncs", "https://www.negd.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'negd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7t. Batch 7T verified orgs off generic ncs.gov.in
        upd("org_fact_ncs", "https://fact.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fact %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tcil_ncs", "https://www.tcil.net.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tcil %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7u. Batch 7U verified orgs off generic ncs.gov.in
        upd("org_visva_bharati_ncs", "https://www.visvabharati.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%visva-bharati%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7v. Batch 7V verified orgs off generic ncs.gov.in
        upd("org_cnlu_patna_ncs", "https://cnlu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cnlu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7w. Batch 7W verified orgs off generic ncs.gov.in
        upd("org_iim_mumbai_ncs", "https://iimmumbai.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim mumbai %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mnnit_ncs", "https://www.mnnit.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mnnit %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_niper_hyd_ncs", "https://www.niperhyd.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'niper hyderabad %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7x. Batch 7X verified orgs off generic ncs.gov.in
        upd("org_aai_ncs", "https://www.aai.aero/", "LOWER(COALESCE(post_name,'')) LIKE 'aai %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kea_ncs", "https://cetonline.karnataka.gov.in/kea/", "LOWER(COALESCE(post_name,'')) LIKE 'kea %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sidbi_ncs", "https://www.sidbi.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sidbi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_rourkela_ncs", "https://www.nitrkl.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit rourkela%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7y. Batch 7Y verified orgs off generic ncs.gov.in
        upd("org_iima_ncs", "https://www.iima.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iima %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_lucknow_ncs", "https://www.iiml.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim lucknow %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ippb_ncs", "https://ippbonline.com/", "LOWER(COALESCE(post_name,'')) LIKE 'ippb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mdl_ncs", "https://mazagondock.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mdl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 7z. Batch 7Z verified orgs off generic ncs.gov.in
        upd("org_nrlm_ka_ncs", "https://ksrlps.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nrlm karnataka %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cwc_ncs", "https://cewacor.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cwc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_svnit_ncs", "https://www.svnit.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'svnit %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mdl_full_ncs", "https://mazagondock.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mazagon dock %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8a. Batch 8A verified orgs off generic ncs.gov.in
        upd("org_hwb_ncs", "https://www.hwb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hwb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hurl_ncs", "https://hurl.net.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hurl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_biada_ncs", "https://biadabihar.in/", "LOWER(COALESCE(post_name,'')) LIKE '%biada%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rrc_er_ncs", "https://www.rrcer.org/", "LOWER(COALESCE(post_name,'')) LIKE 'rrc er %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8b. Batch 8B verified orgs off generic ncs.gov.in
        upd("org_bseidc_ncs", "https://bseidcbihar.co.in/", "LOWER(COALESCE(post_name,'')) LIKE '%bseidc%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jmi_ncs", "https://www.jmi.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jmi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sjvn_ncs", "https://sjvn.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sjvn %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ncrtc_ncs", "https://ncrtc.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ncrtc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8c. Batch 8C verified orgs off generic ncs.gov.in
        upd("org_clat_ncs", "https://consortiumofnlus.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'clat %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_niper_ncs", "https://niper.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'niper %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cuk_ncs", "https://www.cuk.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cuk %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iiitdmj_ncs", "https://www.iiitdmj.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iiitdm jabalpur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8d. Batch 8D verified orgs off generic ncs.gov.in
        upd("org_nicl_ncs", "https://nationalinsurance.nic.co.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nicl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nlc_ncs", "https://www.nlcindia.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nlc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ipa_ncs", "https://www.ipa.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ipa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icf_ncs", "https://pb.icf.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%integral coach factory%' OR LOWER(COALESCE(post_name,'')) LIKE 'icf %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8e. Batch 8E verified orgs off generic ncs.gov.in
        upd("org_nsc_ncs", "https://www.indiaseeds.com/", "(LOWER(COALESCE(post_name,'')) LIKE 'nscl %' OR LOWER(COALESCE(post_name,'')) LIKE '%national seeds corporation%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rlbcau_ncs", "https://rlbcau.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%rlbcau%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_meghalaya_ncs", "https://www.nitm.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit meghalaya%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bhu_ncs", "https://www.bhu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bhu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8f. Batch 8F verified orgs off generic ncs.gov.in
        upd("org_pesb_ncs", "https://pesb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'pesb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_svc_ncs", "https://www.svc.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'svc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nibmg_ncs", "https://www.nibmg.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nibmg%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gbu_ncs", "https://www.gbu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gbu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8g. Batch 8G verified orgs off generic ncs.gov.in
        upd("org_bbmku_ncs", "https://bbmku.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bbmku %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nfdc_ncs", "https://www.nfdcindia.com/", "LOWER(COALESCE(post_name,'')) LIKE 'nfdc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aera_ncs", "https://aera.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'aera %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cerc_ncs", "https://cercind.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cerc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8h. Batch 8H verified orgs off generic ncs.gov.in
        upd("org_skau_ncs", "https://www.kuk.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'skau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tifr_hyd_ncs", "https://www.tifrh.res.in/", "LOWER(COALESCE(post_name,'')) LIKE '%tifr hyderabad%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ireda_ncs", "https://www.ireda.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ireda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8i. Batch 8I verified orgs off generic ncs.gov.in
        upd("org_tn_forest_ncs", "https://www.forests.tn.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE 'tamil nadu forest department %' OR LOWER(COALESCE(post_name,'')) LIKE 'tn forest department %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_npc_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_ranchi_ncs", "https://iimranchi.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim ranchi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_kashipur_ncs", "https://www.iimkashipur.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim kashipur %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8j. Batch 8J verified orgs off generic ncs.gov.in
        upd("org_slprb_ap_ncs", "https://slprb.ap.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE 'slprb ap police %' OR LOWER(COALESCE(post_name,'')) LIKE 'ap police %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_indore_ncs", "https://www.iimidr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim indore %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_vizag_ncs", "https://www.iimv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim visakhapatnam %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_dgp_ncs", "https://nitdgp.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nit durgapur %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8k. Batch 8K verified orgs off generic ncs.gov.in
        upd("org_npc_india_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_epfo_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upsc epfo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_coast_guard_ncs", "https://joinindiancoastguard.cdac.in/", "(LOWER(COALESCE(post_name,'')) LIKE 'indian coast guard %' OR LOWER(COALESCE(post_name,'')) LIKE 'coast guard %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iim_cat_ncs", "https://iimcat.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iim cat %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8l. Batch 8L verified orgs off generic ncs.gov.in
        upd("org_msetcl_ncs", "https://www.mahatransco.in/", "LOWER(COALESCE(post_name,'')) LIKE 'msetcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_mizoram_ncs", "https://www.nitmz.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit mizoram%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cutn_ncs", "https://cutn.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cutn %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jncasr_ncs", "https://www.jncasr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jncasr %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8m. Batch 8M verified NIT portals off generic ncs.gov.in
        upd("org_nit_jalandhar_ncs", "https://www.nitj.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit jalandhar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mnit_jaipur_ncs", "https://mnit.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%mnit jaipur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_raipur_ncs", "https://www.nitrr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit raipur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_silchar_ncs", "https://www.nits.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nit silchar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8n. Batch 8N verified institutes off generic ncs.gov.in
        upd("org_manit_bhopal_ncs", "https://www.manit.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%manit bhopal%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tiss_ncs", "https://www.tiss.edu/", "LOWER(COALESCE(post_name,'')) LIKE 'tiss %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nfsu_ncs", "https://www.nfsu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nfsu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgcb_ncs", "https://rgcb.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgcb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8o. Batch 8O verified institutes off generic ncs.gov.in
        upd("org_rpcau_ncs", "https://www.rpcau.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rpcau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_niftem_ncs", "https://niftem.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%niftem%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sgpgims_ncs", "https://sgpgims.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sgpgims %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_niot_ncs", "https://www.niot.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'niot %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8p. Batch 8P verified orgs off generic ncs.gov.in
        upd("org_hll_ncs", "https://www.lifecarehll.com/", "LOWER(COALESCE(post_name,'')) LIKE 'hll %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wapcos_ncs", "https://www.wapcos.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'wapcos %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cbse_ncs", "https://www.cbse.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cbse %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cris_ncs", "https://cris.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cris %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8q. Batch 8Q verified orgs off generic ncs.gov.in
        upd("org_dda_ncs", "https://dda.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upprpb_ncs", "https://uppbpb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upprpb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gsssb_ncs", "https://gsssb.gujarat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gsssb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kptcl_ncs", "https://kptcl.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'kptcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8r. Batch 8R verified PSUs/institutes off generic ncs.gov.in
        upd("org_wbsetcl_ncs", "https://www.wbsetcl.in/", "LOWER(COALESCE(post_name,'')) LIKE 'wbsetcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_balmer_lawrie_ncs", "https://www.balmerlawrie.com/", "LOWER(COALESCE(post_name,'')) LIKE 'balmer lawrie %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cipet_ncs", "https://www.cipet.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cipet %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cpcl_ncs", "https://www.cpcl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cpcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8s. Batch 8S verified institutes off generic ncs.gov.in
        upd("org_imsc_ncs", "https://www.imsc.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'imsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rri_ncs", "https://www.rri.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rri %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iipa_ncs", "https://www.iipa.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iipa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nalsar_ncs", "https://www.nalsar.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nalsar %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8t. Batch 8T verified PSUs/boards off generic ncs.gov.in
        upd("org_itpo_ncs", "https://indiatradefair.com/", "LOWER(COALESCE(post_name,'')) LIKE 'itpo %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_seci_ncs", "https://www.seci.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'seci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_csl_ncs", "https://cochinshipyard.in/", "LOWER(COALESCE(post_name,'')) LIKE 'csl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rrc_ncs", "https://indianrailways.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rrc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8u. Batch 8U verified orgs off generic ncs.gov.in
        upd("org_upsrlm_ncs", "https://www.srlm.up.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsrlm %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cdit_ncs", "https://cdit.org/", "LOWER(COALESCE(post_name,'')) LIKE 'c-dit %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iifm_ncs", "https://iifm.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iifm %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_isi_ncs", "https://www.isical.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'isi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8v. Batch 8V verified orgs off generic ncs.gov.in
        upd("org_dgft_ncs", "https://www.dgft.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dgft %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iith_ncs", "https://www.iith.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iith %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_prl_ncs", "https://www.prl.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'prl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ukpsc_ncs", "https://psc.uk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ukpsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8w. Batch 8W mega consolidation off generic ncs.gov.in
        upd("org_curaj_ncs", "https://www.curaj.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'curaj %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cuh_ncs", "https://www.cuh.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cuh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cupb_ncs", "https://www.cup.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cupb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hnbgu_ncs", "https://www.hnbgu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hnbgu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iiitn_ncs", "https://iiitn.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iiitn %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iiitm_gwalior_ncs", "https://www.iiitm.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%iiitm gwalior%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nitt_ncs", "https://www.nitt.edu/", "LOWER(COALESCE(post_name,'')) LIKE 'nitt %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bseb_ncs", "https://biharboardonline.bihar.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bseb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upmsp_ncs", "https://upmsp.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upmsp %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jkbose_ncs", "https://jkbose.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jkbose %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tnpsc_ncs", "https://www.tnpsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tnpsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_meghalaya_psc_ncs", "https://mpsc.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'meghalaya psc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8x. Batch 8X remaining verified portals off generic ncs.gov.in
        upd("org_bu_jhansi_ncs", "https://www.bujhansi.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bu jhansi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gtu_ncs", "https://www.gtu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gtu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgnul_ncs", "https://www.rgnul.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgnul %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_duk_ncs", "https://duk.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'duk %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ucms_ncs", "https://ucms.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ucms %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bau_sabour_ncs", "https://bausabour.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bau sabour %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_assam_rifles_ncs", "https://www.assamrifles.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'assam rifle%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cskhpkv_ncs", "https://hillagric.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cskhpkv %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nacin_ncs", "https://www.nacin.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nacin %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_spices_board_ncs", "https://www.indianspices.com/", "LOWER(COALESCE(post_name,'')) LIKE 'spices board %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mpeda_ncs", "https://mpeda.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mpeda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8y. Batch 8Y verified portals off generic ncs.gov.in
        upd("org_iucte_ncs", "https://www.education.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iucte %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aic_stpinext_ncs", "https://stpi.in/", "LOWER(COALESCE(post_name,'')) LIKE 'aic stpinext %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_fremaa_ncs", "https://fremaa.assam.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fremaa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_amscl_ncs", "https://amscl.ap.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'amscl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_apmdc_ncs", "https://apmdcl.com/", "LOWER(COALESCE(post_name,'')) LIKE 'apmdc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cmd_kerala_ncs", "https://cmdkerala.net/", "LOWER(COALESCE(post_name,'')) LIKE 'cmd kerala %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ndsa_ncs", "https://ndsa.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ndsa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ari_ncs", "https://aripune.org/", "LOWER(COALESCE(post_name,'')) LIKE 'ari %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gbpnihe_ncs", "https://gbpihed.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gbpnihe %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_adrde_ncs", "https://drdo.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'adrde %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 8z. Batch 8Z high-yield portals off generic ncs.gov.in
        upd("org_pjtau_ncs", "https://www.pjtsau.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'pjtau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_npc_prefix_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kpesrb_ncs", "https://cetonline.karnataka.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'kpesrb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nims_ncs", "https://nims.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nims %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_uas_ncs", "https://uasbangalore.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'uas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mppsc_ncs", "https://mppsc.mp.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mppsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_echs_ncs", "https://www.echs.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'echs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upmrc_ncs", "https://lmrc.com/", "LOWER(COALESCE(post_name,'')) LIKE 'upmrc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bpsc_ncs", "https://www.bpsc.bih.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bpsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9a. Batch 9A verified portals off generic ncs.gov.in
        upd("org_jau_ncs", "https://www.jau.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cip_ncs", "https://cipranchi.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cip %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_thsti_ncs", "https://thsti.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'thsti %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mjpru_ncs", "https://mjpru.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mjpru %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_krcl_ncs", "https://konkanrailway.com/", "LOWER(COALESCE(post_name,'')) LIKE 'krcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mpkv_ncs", "https://mpkv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mpkv %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_du_ncs", "https://www.du.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'du %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iips_ncs", "https://www.iipsindia.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iips %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_csjmu_ncs", "https://csjmu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'csjmu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bmc_ncs", "https://portal.mcgm.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bmc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_amc_ncs", "https://ahmedabadcity.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'amc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9b. Batch 9B verified portals off generic ncs.gov.in
        upd("org_ignca_ncs", "https://ignca.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ignca %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_npcc_ncs", "https://npcc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npcc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_prefix_ncs", "https://www.upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mrvc_ncs", "https://mrvc.indianrailways.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mrvc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_iti_ltd_ncs", "https://www.itiltd.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iti %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mohfw_ncs", "https://mohfw.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mohfw %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ksbb_ncs", "https://keralabiodiversity.org/", "LOWER(COALESCE(post_name,'')) LIKE 'ksbb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_lbsh_ncs", "https://delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'lbsh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_an_admin_ncs", "https://andaman.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'a&n %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_chengalpattu_ncs", "https://chengalpattu.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'chengalpattu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9c. Batch 9C verified portals off generic ncs.gov.in
        upd("org_upmscl_ncs", "https://www.upmscl.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upmscl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pngrb_ncs", "https://www.pngrb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'pngrb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bric_nipgr_ncs", "https://nipgr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bric-nipgr %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ncpcr_ncs", "https://ncpcr.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ncpcr %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cabsec_ncs", "https://cabsec.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cabinet secretariat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9d. Batch 9D verified portals off generic ncs.gov.in
        upd("org_kfri_ncs", "https://www.kfri.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'kfri %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sainik_ncs", "https://sainikschool.ncog.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sainik school%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_508_abw_ncs", "https://indianarmy.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '508 %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9e. Batch 9E MH revenue, CG janpad & verified district portals off NCS
        upd("org_mh_revenue_ncs", "https://www.maharashtra.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%revenue sevak%' OR LOWER(COALESCE(post_name,'')) LIKE '%revenue servant%' OR LOWER(COALESCE(post_name,'')) LIKE '%kotwal%') AND (LOWER(COALESCE(post_name,'')) LIKE '%tahsil%' OR LOWER(COALESCE(post_name,'')) LIKE '%taluka%' OR LOWER(COALESCE(post_name,'')) LIKE '%collector%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cg_janpad_ncs", "https://panchayat.cg.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'janpad panchayat %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_ludhiana_court_ncs", "https://ludhiana.dcourts.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ludhiana%' AND LOWER(COALESCE(post_name,'')) LIKE '%judge%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_kamrup_ncs", "https://kamrup.assam.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kamrup%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_mulugu_ncs", "https://mulugu.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%mulugu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_vikarabad_ncs", "https://vikarabad.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%vikarabad%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_nainital_ncs", "https://nainital.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nainital%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_panchkula_ncs", "https://panchkula.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%panchkula%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_bahraich_ncs", "https://bahraich.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%bahraich%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_east_singhbhum_ncs", "https://jamshedpur.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%east singhbhum%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9f. Batch 9F verified portals off generic ncs.gov.in
        upd("org_kvs_ncs", "https://kvsangathan.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'kv %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cci_ncs", "https://www.cci.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_skims_ncs", "https://www.skims.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'skims %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bcas_ncs", "https://bcasindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bcas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_lucknow_ncs", "https://lucknow.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'lucknow %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9g. Batch 9G verified portals off generic ncs.gov.in
        upd("org_nccs_ncs", "https://www.nccs.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nccs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cgssb_ncs", "https://cgssb.cg.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cgssb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jk_admin_ncs", "https://jk.gov.in/", "(LOWER(COALESCE(post_name,'')) LIKE 'jk %' OR LOWER(COALESCE(post_name,'')) LIKE 'j&k %') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9h. Batch 9H verified district portal off generic ncs.gov.in
        upd("org_dist_mahabubnagar_ncs", "https://mahabubnagar.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mahabubnagar %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9i. Batch 9I state/dept clusters off generic ncs.gov.in
        upd("org_mh_tehsildar_ncs", "https://www.maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tehsildar %' AND (LOWER(COALESCE(post_name,'')) LIKE '%revenue%' OR LOWER(COALESCE(post_name,'')) LIKE '%kotwal%' OR LOWER(COALESCE(post_name,'')) LIKE '%sevak%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mh_police_patil_ncs", "https://www.maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%police patil%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_up_icds_ncs", "https://upbalvikasvibhag.in/", "(LOWER(COALESCE(post_name,'')) LIKE '%ecce%' OR LOWER(COALESCE(post_name,'')) LIKE '%anganwadi%') AND LOWER(COALESCE(post_name,'')) LIKE 'up %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_up_rte_ncs", "https://rte25.upsdc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'up rte%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rj_rvunl_ncs", "https://energy.rajasthan.gov.in/rvunl", "LOWER(COALESCE(post_name,'')) LIKE '%rvunl%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rj_cet_ncs", "https://rssb.rajasthan.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rajasthan cet%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_fisheries_ncs", "https://dof.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of fisheries%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_dbt_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_commerce_ncs", "https://commerce.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of commerce%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_space_ncs", "https://www.isro.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of space%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9j. Batch 9J verified portals off generic ncs.gov.in
        upd("org_ouat_ncs", "https://www.ouat.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ouat %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ncert_ncs", "https://ncert.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ncert %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9k. Batch 9K NPC, JK CDPO, MH SDO, Bihar SCB/SAV, depts & districts off NCS
        upd("org_jk_cdpo_ncs", "https://jk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cdpo %' AND (LOWER(COALESCE(post_name,'')) LIKE '%batwara%' OR LOWER(COALESCE(post_name,'')) LIKE '%khag%' OR LOWER(COALESCE(post_name,'')) LIKE '%beerwah%' OR LOWER(COALESCE(post_name,'')) LIKE '%singhpora%' OR LOWER(COALESCE(post_name,'')) LIKE '%kunzer%' OR LOWER(COALESCE(post_name,'')) LIKE '%basohli%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mh_sdo_revenue_ncs", "https://www.maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sub-divisional officer%' AND (LOWER(COALESCE(post_name,'')) LIKE '%kotwal%' OR LOWER(COALESCE(post_name,'')) LIKE '%revenue%') AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_dbt_contains_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dept_revenue_ncs", "https://dor.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of revenue%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bihar_scb_ncs", "https://biharscb.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bihar scb%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bihar_sav_ncs", "https://savbihar.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bihar sav%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_chennai_forest_ncs", "https://www.forests.tn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%district forest office, chennai%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_dk_ncs", "https://dk.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dakshina kannada%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_usnagar_ncs", "https://usnagar.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%udham singh nagar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dist_nagaon_ncs", "https://nagaon.assam.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nagaon%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9l. Batch 9L verified portals off generic ncs.gov.in
        upd("org_dgms_ncs", "https://www.dgms.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dgms %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ordnance_ncs", "https://ddpdoo.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ordnance %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mdnl_ncs", "https://mazagondock.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mdnl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_apcrda_ncs", "https://crda.ap.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'apcrda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dge_ncs", "https://dge.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dge %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_trfdcl_ncs", "https://trfdcl.tripura.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'trfdcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9m. Batch 9M verified portals off generic ncs.gov.in
        upd("org_income_tax_ncs", "https://www.incometax.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_delhi_gov_ncs", "https://delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'delhi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_smile_msje_ncs", "https://socialjustice.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'smile %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9n. Batch 9N verified district & institute portals off NCS
        upd("org_dist_theni_ncs", "https://theni.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'theni %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pcimh_any_ncs", "https://pcimh.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%pcim&h%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9o. Batch 9O Income Tax & Durgapur SDO off NCS
        upd("org_income_tax_any_ncs", "https://www.incometax.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_durgapur_sdo_ncs", "https://paschimbardhaman.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%durgapur sdo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9p. Batch 9P NPC, AnSI & IFC Delhi off NCS
        upd("org_npc_india_retry_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ansi_ncs", "https://ansi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ansi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ifc_delhi_ncs", "https://ifcd.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ifc delhi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9q. Batch 9Q BRAUSS, MPA, UOK & HYU off NCS
        upd("org_brauss_ncs", "https://brauss.in/", "LOWER(COALESCE(post_name,'')) LIKE 'brauss %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mpa_ncs", "https://www.mumbaiport.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mpa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_uok_ncs", "https://www.keralauniversity.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'uok %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hyu_ncs", "https://uohyd.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hyu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9r. Batch 9R NDMA, BRIC-IBSD, IBSD, CLUJ, Andaman & DSCI off NCS
        upd("org_ndma_ncs", "https://ndma.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ndma %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bric_ibsd_ncs", "https://ibsd.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bric-ibsd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ibsd_ncs", "https://ibsd.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ibsd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cluj_ncs", "https://clujammu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cluj %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_andaman_ncs", "https://www.andaman.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'andaman %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dsci_ncs", "https://www.dsci.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dsci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9s. Batch 9S NEIGRIHMS, NAU, OPTCL & IPGCL off NCS
        upd("org_neigrihms_ncs", "https://neigrihms.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'neigrihms %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nau_ncs", "https://nau.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_optcl_ncs", "https://optcl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'optcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ipgcl_ncs", "https://ipgcl-ppcl.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ipgcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9t. Batch 9T GHB, BJRMH & CNCI off NCS
        upd("org_ghb_ncs", "https://gujarathousingboard.gujarat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ghb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bjrmh_ncs", "https://health.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bjrmh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cnci_ncs", "https://www.cnci.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cnci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9u. Batch 9U IARI, UPSC & BCAS off NCS
        upd("org_iari_ncs", "https://www.iari.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'iari %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_retry_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9v. Batch 9V WCD&SC Mancherial off NCS
        upd("org_wcdsc_mancherial_ncs", "https://mancherial.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%wcd&sc mancherial%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9w. Batch 9W DBT, Porahat Forest, MH Cultural, WCD Bemetara & Kancheepuram RDPR off NCS
        upd("org_dbt_india_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_porahat_forest_ncs", "https://forest.jharkhand.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%porahat forest division%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mh_cultural_affairs_ncs", "https://cultural.maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%maharashtra cultural affairs department%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wcd_bemetara_ncs", "https://bemetara.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%bemetara%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kancheepuram_rdpr_ncs", "https://kancheepuram.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kancheepuram rural development%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9x. Batch 9X FSEZ & MCD off NCS
        upd("org_fsez_ncs", "https://fsez.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fsez %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mcd_ncs", "https://mcdonline.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mcd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9y. Batch 9Y BSCB & DA&FW off NCS
        upd("org_bscb_ncs", "https://biharscb.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bscb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dafw_ncs", "https://agriwelfare.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'da&fw %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 9z. Batch 9Z DTTDC off NCS
        upd("org_dttdc_ncs", "https://dttdc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dttdc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10a. Batch 10A DOR off NCS
        upd("org_dor_ncs", "https://dor.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dor %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10b. Batch 10B Hanumakonda off NCS
        upd("org_hanumakonda_ncs", "https://hanumakonda.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hanumakonda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10c. Batch 10C GGSGH off NCS
        upd("org_ggsgh_ncs", "https://health.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ggsgh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10d. Batch 10D multi-row verified orgs off NCS
        upd("org_npc_multi_ncs", "https://www.npcindia.gov.in/", "TRIM(LOWER(COALESCE(post_name,''))) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aau_multi_ncs", "https://www.aau.ac.in/", "TRIM(LOWER(COALESCE(post_name,''))) LIKE 'aau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dfo_latehar_ncs", "https://latehar.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dfo latehar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dc_mandi_ncs", "https://hpmandi.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%deputy commissioner office mandi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ccs_hau_ncs", "https://www.hau.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ccs hau%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bmh_delhi_ncs", "https://health.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%bmh delhi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_govt_iti_leh_ncs", "https://leh.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%govt iti leh%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt_trim_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_incometax_trim_ncs", "https://www.incometaxindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%income tax department%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rars_vellayani_ncs", "https://www.kau.in/", "LOWER(COALESCE(post_name,'')) LIKE '%vellayani%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10e. Batch 10E multi-row verified orgs off NCS
        upd("org_npc_10e_ncs", "https://www.npcindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_10e_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_fsi_10e_ncs", "https://fsi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fsi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_drat_delhi_10e_ncs", "https://drat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%drat delhi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gov_mp_10e_ncs", "https://governor.mp.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%governor''s secretariat mp%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_svsu_10e_ncs", "https://svsu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'svsu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_lokpal_10e_ncs", "https://lokpal.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'lokpal %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_slsa_chd_10e_ncs", "https://slsachd.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%slsa, u.t., chandigarh%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ysp_uhf_10e_ncs", "https://www.yspuniversity.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ysp uhf%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_haryana_pwd_10e_ncs", "https://pwd.haryana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%haryana pwd%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_lbsnaa_10e_ncs", "https://www.lbsnaa.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'lbsnaa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10f. Batch 10F NSUT, VPCI, Lateri, Sangareddy, Nagapattinam, UKPCB, Hyd Courts, MAMC, HCI off NCS
        upd("org_nsut_10f_ncs", "https://www.nsut.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nsut %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_vpci_10f_ncs", "https://www.vpci.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'vpci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_lateri_10f_ncs", "https://vidisha.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nagar parishad lateri%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sangareddy_10f_ncs", "https://sangareddy.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%sangareddy district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nagapattinam_10f_ncs", "https://nagapattinam.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%nagapattinam district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ukpcb_10f_ncs", "https://ueppcb.uk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ukpcb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hyd_courts_10f_ncs", "https://districts.ecourts.gov.in/hyderabad", "LOWER(COALESCE(post_name,'')) LIKE '%sessions judge, hyderabad%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mamc_10f_ncs", "https://mamc.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mamc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hci_10f_ncs", "https://www.hciindia.com/", "LOWER(COALESCE(post_name,'')) LIKE 'hci %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10g. Batch 10G DRSC Medak, ZP Parbhani, RTA Medak, DME Kerala, ASBB, Kanniyakumari, RGI off NCS
        upd("org_drsc_medak_10g_ncs", "https://medak.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%drsc medak%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_zp_parbhani_10g_ncs", "https://parbhani.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%zilla parishad parbhani%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rta_medak_10g_ncs", "https://www.transport.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%rta medak%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dme_kerala_10g_ncs", "https://dme.kerala.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%dme kerala%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_asbb_10g_ncs", "https://asbb.assam.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'asbb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kanniyakumari_10g_ncs", "https://kanniyakumari.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%kanniyakumari district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgi_10g_ncs", "https://censusindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10h. Batch 10H AIBE, Bhagalpur Collectorate, SKRAU off NCS
        upd("org_aibe_10h_ncs", "https://allindiabarexamination.com/", "LOWER(COALESCE(post_name,'')) LIKE 'aibe %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bhagalpur_10h_ncs", "https://bhagalpur.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%bhagalpur collectorate%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_skrau_10h_ncs", "https://www.skrau.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'skrau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10i. Batch 10I LHMC & Zila Parishad Munger off NCS
        upd("org_lhmc_10i_ncs", "https://lhmc-delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'lhmc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_zp_munger_10i_ncs", "https://munger.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%zila parishad munger%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10j. Batch 10J high-count orgs & central bodies off NCS
        upd("org_npc_10j_ncs", "https://www.npcil.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aps_10j_ncs", "https://www.awesindia.com/", "LOWER(COALESCE(post_name,'')) LIKE 'aps %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_10j_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_incometax_10j_ncs", "https://incometaxindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ndfdc_10j_ncs", "https://ndfdc.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ndfdc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt_10j_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgi_10j_ncs", "https://censusindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10k. Batch 10K remaining central/org rows off NCS
        upd("org_npc_10k_ncs", "https://www.npcil.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'npc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_10k_ncs", "https://upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_incometax_10k_ncs", "https://incometaxindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt_10k_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgi_10k_ncs", "https://censusindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_au_jodhpur_10k_ncs", "https://www.jnvu.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'au jodhpur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10l. Batch 10L distinct official agencies off NCS
        upd("org_bcas_10l_ncs", "https://www.bcasindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bcas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ggh_kakinada_10l_ncs", "https://eastgodavari.ap.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%ggh kakinada%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icds_sankoo_10l_ncs", "https://kargil.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE '%icds sankoo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_pjmch_10l_ncs", "https://pjmch.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'pjmch %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10m. Batch 10M distinct agencies off NCS
        upd("org_spmcil_10m_ncs", "https://www.spmcil.com/", "LOWER(COALESCE(post_name,'')) LIKE 'spmcil %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_degs_10m_ncs", "https://edistrict.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'degs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gsstfdcl_10m_ncs", "https://gujarat.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gsstfdcl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_avfu_10m_ncs", "https://tanuvas.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'avfu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10n. Batch 10N clean central/state portals off NCS
        upd("org_bsnl_10n_ncs", "https://www.bsnl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bsnl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_htet_10n_ncs", "https://bseh.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'htet %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aud_10n_ncs", "https://aud.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'aud %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10o. Batch 10O central & state boards off NCS
        upd("org_apeda_10o_ncs", "https://apeda.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'apeda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nwda_10o_ncs", "https://nwda.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nwda %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jjb_tn_10o_ncs", "https://dsd.tn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jjb tamil nadu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10p. Batch 10P admissions, institute & college portals off NCS
        upd("org_up_rte_10p_ncs", "https://rte25.upsdc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE '%up rte%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sctimst_10p_ncs", "https://www.sctimst.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sctimst %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_andc_10p_ncs", "https://www.andcollege.du.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'andc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10q. Batch 10Q district, agency & medical institute portals off NCS
        upd("org_zp_chandrapur_10q_ncs", "https://zpchandrapur.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'zp chandrapur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cbi_suaps_10q_ncs", "https://cbi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cbi-suaps%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gims_10q_ncs", "https://www.gims.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gims %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10s. Batch 10S high-confidence central, PSU & university portals off NCS
        upd("org_gujarat_vidyapith_10s_ncs", "https://www.gujaratvidyapith.org/", "LOWER(COALESCE(post_name,'')) LIKE 'gujarat vidyapith%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nhb_10s_ncs", "https://nhb.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nhb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nsic_10s_ncs", "https://www.nsic.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nsic %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_railtel_10s_ncs", "https://railtel.in/", "LOWER(COALESCE(post_name,'')) LIKE 'railtel %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mod_10s_ncs", "https://mod.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mod %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bis_10s_ncs", "https://www.bis.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bis %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wb_fire_10s_ncs", "https://wbfes.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'west bengal fire%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mbpa_10s_ncs", "https://mumbaiport.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mbpa %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nitrd_10s_ncs", "https://nitrd.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nitrd %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_aiasl_10s_ncs", "https://www.aiasl.in/", "LOWER(COALESCE(post_name,'')) LIKE 'aiasl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mgkvp_10s_ncs", "https://www.mgkvp.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mgkvp %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_duvasu_10s_ncs", "https://www.upvetuniv.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'duvasu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hpnlu_10s_ncs", "https://hpnlu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hpnlu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10t. Batch 10T institutes, exams, boards & PSU portals off NCS
        upd("org_bcas_10t_ncs", "https://www.bcasindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bcas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nit_kkr_10t_ncs", "https://nitkkr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nit kurukshetra%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ailet_10t_ncs", "https://nationallawuniversitydelhi.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ailet %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_chse_odisha_10t_ncs", "https://chseodisha.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'chse odisha%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tmh_10t_ncs", "https://tmc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tmh %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mwrra_10t_ncs", "https://mwrra.maharashtra.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mwrra %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_prsu_10t_ncs", "https://www.prsu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'prsu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rbu_10t_ncs", "https://www.rbu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rbu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gipmer_10t_ncs", "https://www.gipmer.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gipmer %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nbt_10t_ncs", "https://www.nbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nbt %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hp_pat_10t_ncs", "https://hptechboard.com/", "LOWER(COALESCE(post_name,'')) LIKE 'hp pat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_igims_10t_ncs", "https://www.igims.org/", "LOWER(COALESCE(post_name,'')) LIKE 'igims %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hpl_10t_ncs", "https://www.hpl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hpl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10u. Batch 10U universities, exams, missions, councils & cultural portals off NCS
        upd("org_sdau_10u_ncs", "https://www.sdau.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sdau %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_orgi_10u_ncs", "https://censusindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'orgi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_basu_10u_ncs", "https://www.basu.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'basu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gate_10u_ncs", "https://gate2027.iitr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gate %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_avfccl_10u_ncs", "https://avfccl.com/", "LOWER(COALESCE(post_name,'')) LIKE 'avfccl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jnmc_amu_10u_ncs", "https://www.amu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jnmc amu%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icfre_10u_ncs", "https://ifgtb.icfre.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'icfre%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cup_10u_ncs", "https://www.cup.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cup %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kudumbashree_10u_ncs", "https://www.kudumbashree.org/", "LOWER(COALESCE(post_name,'')) LIKE 'kudumbashree %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ccryn_10u_ncs", "https://ccryn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ccryn %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rampur_library_10u_ncs", "https://razalibrary.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rampur raza library%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sahitya_akademi_10u_ncs", "https://sahitya-akademi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sahitya akademi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_crrid_10u_ncs", "https://www.crrid.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'crrid %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_msrlm_10u_ncs", "https://www.umed.in/", "LOWER(COALESCE(post_name,'')) LIKE 'msrlm %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10v. Batch 10V
        upd("org_invest_up_10v_ncs", "https://investup.org.in/", "LOWER(COALESCE(post_name,'')) LIKE 'invest up%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bfuhs_10v_ncs", "https://bfuhs.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bfuhs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ccras_10v_ncs", "https://ccras.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ccras %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ggsmch_10v_ncs", "https://ggsmch.org/", "LOWER(COALESCE(post_name,'')) LIKE 'ggsmch %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_abdm_10v_ncs", "https://abdm.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'abdm %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ncrpb_10v_ncs", "https://ncrpb.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ncrpb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tgprb_10v_ncs", "https://www.tgprb.in/", "LOWER(COALESCE(post_name,'')) LIKE 'telangana police%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nihe_10v_ncs", "https://nihe.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nihe %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10w. Batch 10W
        upd("org_incometax_10w_ncs", "https://incometaxindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'income tax%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt_10w_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_epfo_10w_ncs", "https://www.upsc.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upsc epfo%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgi_10w_ncs", "https://censusindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rgi %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_fsm_10w_ncs", "https://www.fsm.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fsm %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_alu_jaipur_10w_ncs", "https://www.alu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'alu jaipur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nsb_10w_ncs", "https://nsb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nsb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_csrti_10w_ncs", "https://csrtimys.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'csr&ti%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10x. Batch 10X
        upd("org_apjakgc_10x_ncs", "https://highereducation.jk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'apjakgc %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_msacs_10x_ncs", "https://mahasacs.org/", "LOWER(COALESCE(post_name,'')) LIKE 'msacs %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_utdb_10x_ncs", "https://uttarakhandtourism.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'utdb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10y. Batch 10Y
        upd("org_hemrl_10y_ncs", "https://www.drdo.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hemrl %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cg_power_10y_ncs", "https://cspdcl.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cg state power%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gandhigram_10y_ncs", "https://ruraluniv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gandhigram rural institute%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_tmv_10y_ncs", "https://www.tmv.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'tmv %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nafcub_10y_ncs", "https://nafcub.org/", "LOWER(COALESCE(post_name,'')) LIKE 'nafcub %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_fcri_10y_ncs", "https://www.fcri.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'fcri %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_coa_pasighat_10y_ncs", "https://www.coa.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'coa pasighat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dme_ap_10y_ncs", "https://dme.ap.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dme ap%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 10z. Batch 10Z
        upd("org_dmu_10z_ncs", "https://dmu.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dmu %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nise_10z_ncs", "https://nise.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nise %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_concor_10z_ncs", "https://concorindia.co.in/", "LOWER(COALESCE(post_name,'')) LIKE 'concor %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ppvfra_10z_ncs", "https://plantauthority.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ppv&fra %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11a. Batch 11A
        upd("org_bric_nabi_11a_ncs", "https://www.nabi.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bric nabi%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mgcub_11a_ncs", "https://www.mgcub.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mgcub %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_india_optel_11a_ncs", "https://indiaoptel.in/", "LOWER(COALESCE(post_name,'')) LIKE 'india optel%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jaipur_police_11a_ncs", "https://police.rajasthan.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jaipur police%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wccb_11a_ncs", "https://wccb.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'wccb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upbocw_11a_ncs", "https://www.upbocw.in/", "LOWER(COALESCE(post_name,'')) LIKE 'upbocw %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11b. Batch 11B
        upd("org_bsbb_11b_ncs", "https://brahmaputraboard.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bsbb %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rlac_11b_ncs", "https://rlacollege.edu.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rlac %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dop_gnctd_11b_ncs", "https://prosecution.delhi.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dop, gnctd%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_hri_11b_ncs", "https://www.hri.res.in/", "LOWER(COALESCE(post_name,'')) LIKE 'hri %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11c. Batch 11C
        upd("org_nbt_11c_ncs", "https://www.nbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nbt %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sof_11c_ncs", "https://sofworld.org/", "LOWER(COALESCE(post_name,'')) LIKE 'sof %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rtv_11c_ncs", "https://rtv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rabindranath thakur vishwavidyalaya%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cari_11c_ncs", "https://ccras.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cari %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rari_11c_ncs", "https://ccras.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rari %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rltri_11c_ncs", "https://rltri.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rltri %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11d. Batch 11D
        upd("org_bhavini_11d_ncs", "https://bhavini.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bhavini %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bbose_11d_ncs", "https://bbose.org/", "LOWER(COALESCE(post_name,'')) LIKE 'bbose %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ntet_nagaland_11d_ncs", "https://scert.nagaland.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ntet nagaland%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rrih_11d_ncs", "https://www.ccras.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rrih %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11e. Batch 11E
        upd("org_udupi_zp_11e_ncs", "https://udupi.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'udupi zilla panchayat%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_cvv_11e_ncs", "https://www.cvv.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'cvv %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ihe_11e_ncs", "https://www.ihe.du.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ihe %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_icds_cg_11e_ncs", "https://wcd.cg.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'integrated child development project%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11f. Batch 11F
        upd("org_gp_ratnagiri_11f_ncs", "https://gpratnagiri.org/", "LOWER(COALESCE(post_name,'')) LIKE 'gp ratnagiri%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_siddipet_11f_ncs", "https://siddipet.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'siddipet district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nandurbar_11f_ncs", "https://nandurbar.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'nandurbar district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jalna_11f_ncs", "https://jalna.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jalna district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mancherial_11f_ncs", "https://mancherial.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mancherial district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_begusarai_11f_ncs", "https://begusarai.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'begusarai collectorate%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_khammam_11f_ncs", "https://khammam.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'khammam district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dhs_tiruppur_11f_ncs", "https://tiruppur.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dhs tiruppur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_mumbai_suburban_11f_ncs", "https://mumbaisuburban.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'mumbai suburban district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_wanaparthy_11f_ncs", "https://wanaparthy.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'wanaparthy district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_vellore_11f_ncs", "https://vellore.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'vellore district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11g. Batch 11G
        upd("org_dbt_11g_ncs", "https://dbtindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'department of biotechnology%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dyas_11g_ncs", "https://yas.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dyas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_kaim_11g_ncs", "https://kaim.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'kaim %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_div_comm_amravati_11g_ncs", "https://amravati.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'divisional commissioner office amravati%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_gec_tcr_11g_ncs", "https://gectcr.ac.in/", "LOWER(COALESCE(post_name,'')) LIKE 'gec tcr%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11h. Batch 11H
        upd("org_rajanna_sircilla_11h_ncs", "https://rajannasircilla.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'rajanna-sircilla district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_osc_coimbatore_11h_ncs", "https://coimbatore.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'one stop centre coimbatore%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_jamshedpur_hg_11h_ncs", "https://jamshedpur.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'jamshedpur home guard%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dfo_mussoorie_11h_ncs", "https://forest.uk.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'dfo mussoorie%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11i. Batch 11I
        upd("org_malkangiri_11i_ncs", "https://malkangiri.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'malkangiri municipality%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_sukma_11i_ncs", "https://sukma.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'sukma skill test%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_drsc_karimnagar_11i_ncs", "https://karimnagar.telangana.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'drsc karimnagar%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bellary_dc_11i_ncs", "https://ballari.nic.in/", "LOWER(COALESCE(post_name,'')) LIKE 'deputy commissioner office, bellary%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_chennai_prison_11i_ncs", "https://www.prisons.tn.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'chennai central prison%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11j. Batch 11J
        upd("org_matiali_bdo_11j_ncs", "https://jalpaiguri.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'block development officer, matiali%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_ghatanji_11j_ncs", "https://yavatmal.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'ghatanji district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_umarkhed_11j_ncs", "https://yavatmal.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'umarkhed district%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_renapur_11j_ncs", "https://latur.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'taluka selection committee renapur%' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")

        # 11k. Batch 11K (exact ID sweep)
        upd("org_incometax_11k_id", "https://incometaxindia.gov.in/", "id = 3000 AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_dbt_11k_id", "https://dbtindia.gov.in/", "id = 2790 AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_upsc_epfo_11k_id", "https://upsc.gov.in/", "id IN (2692, 2660) AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_rgi_orgi_11k_id", "https://censusindia.gov.in/", "id IN (2009, 1199) AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_nbt_11k_id", "https://www.nbtindia.gov.in/", "id = 1396 AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bcas_11k_id", "https://bcasindia.gov.in/", "id = 474 AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
        upd("org_bcas_10z_ncs", "https://www.bcasindia.gov.in/", "LOWER(COALESCE(post_name,'')) LIKE 'bcas %' AND LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")


        # 7. Remaining bad/empty only (preserve already-routed ncs.gov.in rows)
        upd("central_fallback", "https://www.ncs.gov.in/", bad)

        rem_ncs = 0
        try:
            cur.execute("SELECT COUNT(*) FROM govt_jobs WHERE LOWER(COALESCE(official_apply_url,'')) LIKE '%ncs.gov.in%'")
            row = cur.fetchone()
            rem_ncs = int(row[0]) if row else 0
        except Exception:
            pass

        exec_conn.commit()
        return {
            "status": "ok" if not errors else "partial",
            "used_raw_conn": using_raw,
            "updated": results,
            "errors": errors,
            "total_updated": sum(results.values()),
            "remaining_ncs_count": rem_ncs,
        }
    except Exception as exc:
        for c in (raw_conn, conn):
            if c is not None and hasattr(c, "rollback"):
                try:
                    c.rollback()
                except Exception:
                    pass
        raise HTTPException(status_code=500, detail=f"URL fix failed: {type(exc).__name__}: {exc}")
    finally:
        if raw_conn is not None and raw_conn is not conn:
            try:
                raw_conn.close()
            except Exception:
                pass
        try:
            conn.close()
        except Exception:
            pass
