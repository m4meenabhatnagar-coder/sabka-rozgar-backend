$file = "C:\MyAppFactory\Android_Apps\Sabka_Rozgar\backend_clean\app\main.py"
Copy-Item $file "$file.bak_smtp_$(Get-Date -Format 'yyyyMMdd_HHmmss')" -Force

$py = @'
import re

path = r"C:\MyAppFactory\Android_Apps\Sabka_Rozgar\backend_clean\app\main.py"
with open(path, "r", encoding="utf-8") as f:
    code = f.read()

# Replace send_otp_email to return (bool, error_str) and try both SSL 465 and STARTTLS 587
smtp_pat = re.compile(r'def send_otp_email\(.*?\):.*?(?=\n@app\.|\ndef )', re.DOTALL)
new_smtp = '''def send_otp_email(to_email: str, otp: str):
    smtp_user = os.getenv("SMTP_EMAIL", "").strip()
    smtp_pass = os.getenv("SMTP_PASSWORD", "").replace(" ", "").strip()
    if not smtp_user or not smtp_pass:
        return False, "ENV_MISSING: Render par SMTP_EMAIL ya SMTP_PASSWORD set nahi hai"
    msg = MIMEMultipart()
    msg["From"] = f"Sabka Rozgar <{smtp_user}>"
    msg["To"] = to_email
    msg["Subject"] = f"{otp} is your Sabka Rozgar verification code"
    body = f"Namaste,\\n\\nAapka Sabka Rozgar OTP code hai: {otp}\\nYeh code 10 minute tak valid hai.\\n\\n- Team Sabka Rozgar"
    msg.attach(MIMEText(body, "plain"))
    errs = []
    # Try Port 465 (SSL)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True, "OK_465"
    except Exception as e1:
        errs.append(f"465:{type(e1).__name__}:{e1}")
    # Fallback Port 587 (STARTTLS)
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True, "OK_587"
    except Exception as e2:
        errs.append(f"587:{type(e2).__name__}:{e2}")
    return False, " | ".join(errs)

'''
code, c1 = smtp_pat.subn(new_smtp, code, count=1)

# Replace register_user to catch all exceptions and surface exact SMTP/DB error
reg_pat = re.compile(r'@app\.post\("/api/v1/auth/register"\).*?(?=\n@app\.post\("/api/v1/auth/)', re.DOTALL)
new_reg = '''@app.post("/api/v1/auth/register")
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
        sent, info = send_otp_email(email, otp)
        if not sent:
            raise HTTPException(status_code=500, detail=f"SMTP_ERR: {info}")
        return {"status": "otp_sent", "message": "Aapke email par 6-ankon ka OTP bhej diya gaya hai.", "email": email, "user_id": str(user_id)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"REG_ERR: {type(e).__name__}: {str(e)}")

'''
code, c2 = reg_pat.subn(new_reg, code, count=1)

with open(path, "w", encoding="utf-8") as f:
    f.write(code)
print(f"PATCHED: smtp={c1}, reg={c2}")
'@

$tmp = "$env:TEMP\patch_smtp_fix.py"
Set-Content -Path $tmp -Value $py -Encoding UTF8
python $tmp
python -m py_compile $file
if ($LASTEXITCODE -eq 0) {
    Get-Content $file -Raw | Set-Clipboard
    Write-Host "SUCCESS: Patched main.py copied to Clipboard!" -ForegroundColor Green
}
