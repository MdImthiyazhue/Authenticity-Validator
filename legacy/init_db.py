import sqlite3

DB_PATH = "certificates.sqlite"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DROP TABLE IF EXISTS certificates")
    # Table for storing certificates
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS certificates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        certificate_id TEXT UNIQUE NOT NULL,
        filename TEXT NOT NULL,
        student_name TEXT,
        course TEXT,
        year TEXT,
        institution TEXT,
        status TEXT
    )
""")


    conn.commit()
    conn.close()
    print("✅ Database initialized successfully.")

if __name__ == "__main__":
    init_db()
