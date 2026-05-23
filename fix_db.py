"""
Run this ONCE to fix the existing users.db:
  python3 fix_db.py
"""
import sqlite3, os

db_path = "users.db"
if not os.path.exists(db_path):
    print(f"Database '{db_path}' not found. Nothing to do.")
else:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("ALTER TABLE exposure_logs ADD COLUMN activity TEXT DEFAULT 'light'")
        conn.commit()
        print("✅ Added 'activity' column to exposure_logs.")
    except sqlite3.OperationalError as e:
        if "duplicate column" in str(e):
            print("ℹ️  Column 'activity' already exists. No changes needed.")
        else:
            print(f"⚠ Error: {e}")
    conn.close()
