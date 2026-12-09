$file = "C:\MyAppFactory\Android_Apps\Sabka_Rozgar\backend_clean\app\main.py"
Copy-Item $file "$file.bak_fix_$(Get-Date -Format 'yyyyMMdd_HHmmss')" -Force

$fixPy = @'
import re

path = r"C:\MyAppFactory\Android_Apps\Sabka_Rozgar\backend_clean\app\main.py"
with open(path, "r", encoding="utf-8") as f:
    code = f.read()

# Ensure os, hashlib, sqlite3 are imported at top
header_imports = "import os\nimport hashlib\nimport sqlite3\n"
if "import os" not in code.splitlines()[:25]:
    code = header_imports + code

# Detect actual password column name in users table
pw_col = "password_hash"
if "hashed_password" in code:
    pw_col = "hashed_password"
elif "password" in code and "password_hash" not in code:
    pw_col = "password"

# Replace register_user with column-safe, detailed-error version
reg_pattern = re.compile(r'@app\.post\("/api/v1/auth/register"\).*?(?=@app\.post\("/api/v1/auth/)', re.DOTALL)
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
        sent = send_otp_email(email, otp)
        if not sent:
            raise HTTPException(status_code=500, detail="SMTP_FAIL: Gmail se OTP email nahi ja saka. SMTP_EMAIL/SMTP_PASSWORD ya port check karein.")
        return {"status": "otp_sent", "message": "Aapke email par 6-ankon ka OTP bhej diya gaya hai.", "email": email, "user_id": str(user_id)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"REGISTER_ERR: {type(e).__name__}: {str(e)}")

'''
code, count = reg_pattern.subn(new_reg, code, count=1)
with open(path, "w", encoding="utf-8") as f:
    f.write(code)
print(f"UPDATED_REGISTER={count}")
'@

$tmp = "$env:TEMP\fix_reg.py"
Set-Content -Path $tmp -Value $fixPy -Encoding UTF8
python $tmp
python -m py_compile $file
if ($LASTEXITCODE -eq 0) {
    Get-Content $file -Raw | Set-Clipboard
    Write-Host "READY: Fixed main.py copied to Clipboard!" -ForegroundColor Green
}
