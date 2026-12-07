import tkinter as tk
from tkinter import font, filedialog, messagebox
import requests

# ---------------- Globals ---------------- #
selected_file = None
API_BASE = "http://127.0.0.1:5000"  # Flask backend

# ---------------- Functions ---------------- #

def add_certificate():
    global selected_file
    selected_file = filedialog.askopenfilename(
        title="Select Certificate",
        filetypes=[("PDF files", "*.pdf"), ("Image files", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")]
    )
    if selected_file:
        with open(selected_file, "rb") as f:
            res = requests.post(f"{API_BASE}/verify", files={"file": f})
        if res.status_code == 200:
            msg = res.json().get("message", "Uploaded successfully")
            messagebox.showinfo("✅ Success", msg)
        else:
            messagebox.showerror("❌ Error", f"Upload failed: {res.text}")

def verify_authenticity():
    if not selected_file:
        messagebox.showwarning("⚠️ No File", "Please upload a certificate first.")
        return

    with open(selected_file, "rb") as f:
        res = requests.post(f"{API_BASE}/verify", files={"file": f})

    if res.status_code == 200:
        data = res.json()
        status = data['status'].upper()
        ml_label = data['ml_label']
        ml_score = round(data['ml_score'], 3)
        confidence = data.get('confidence', 'Unknown')
        cert_id = data.get('certificate_id', 'Unknown')
        mismatches = data.get('mismatches', [])
        mismatch_text = f"\nConflicting Fields: {', '.join(mismatches)}" if mismatches else ""

        icon = "✅" if status == "REAL" else "❌"

        messagebox.showinfo("Verification Result", f"""
{icon} Certificate Status: {status}

Certificate ID: {cert_id}
ML Label: {ml_label}
ML Score: {ml_score}
Layout Confidence: {confidence}{mismatch_text}

Extracted Fields:
- Name: {data['fields']['name']}
- Course: {data['fields']['course']}
- Year: {data['fields']['year']}
- Institution: {data['fields']['institution']}
""")
    else:
        messagebox.showerror("❌ Error", f"Verification failed: {res.text}")

def view_past_records():
    res = requests.get(f"{API_BASE}/records")
    if res.status_code == 200:
        records = res.json().get("records", [])
        if not records:
            msg = "No records found yet."
        else:
            msg = "\n".join([f"ID:{r[0]} | File:{r[2]} | Status:{r[7]}" for r in records])
        messagebox.showinfo("📜 Past Records", msg)
    else:
        messagebox.showerror("❌ Error", f"Could not fetch records: {res.text}")

# ---------------- Main Window ---------------- #

root = tk.Tk()
root.title("Nuera")

# Load background image
bg_image = tk.PhotoImage(file=r"C:\Authenticity Validator\n1.png")  # Update path if needed

canvas = tk.Canvas(root, width=bg_image.width(), height=bg_image.height(),
                   highlightthickness=0, bd=0)
canvas.pack(fill="both", expand=True)
canvas.create_image(0, 0, image=bg_image, anchor="nw")

# Title
neura_font = font.Font(family="Impact", size=28, weight="bold")
canvas.create_text(bg_image.width() // 2, 40,
                   text="Authenticity Verifier",
                   font=neura_font, fill="white")

# Buttons
def create_button(text, x, y, command=None):
    button = tk.Button(root, text=text, font=("Arial", 12, "bold"),
                       bg="black", fg="white",
                       activebackground="gray20", activeforeground="white",
                       relief="flat", bd=0,
                       command=command)
    canvas.create_window(x, y, window=button)

create_button("Add Certificate", bg_image.width() // 4, bg_image.height() - 40, add_certificate)
create_button("Verify Authenticity", bg_image.width() // 2, bg_image.height() - 40, verify_authenticity)
create_button("View Past Records", (bg_image.width() // 4) * 3, bg_image.height() - 40, view_past_records)

# ---------------- Run ---------------- #
root.mainloop()
