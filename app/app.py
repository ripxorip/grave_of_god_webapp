import os
import subprocess
from pathlib import Path
from datetime import datetime
from functools import wraps

from flask import (
    Flask, render_template, request, redirect, url_for,
    send_file, session, flash
)
import re

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key")

DEMO_DIR = Path("/data/demos")
ALLOWED_EXTENSIONS = {".wav", ".aiff", ".aif", ".mp3", ".flac", ".ogg"}
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "changeme")


def ensure_dirs():
    DEMO_DIR.mkdir(parents=True, exist_ok=True)


ensure_dirs()


def safe_filename(filename):
    """Strip path separators and null bytes but keep spaces."""
    filename = filename.replace("\x00", "")
    filename = Path(filename).name  # strip directory components
    filename = re.sub(r'[<>:"/\\|?*]', '', filename)  # strip unsafe chars
    return filename.strip()


def allowed_file(filename):
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def convert_to_mp3(input_path):
    """Convert any audio file to 320kbps mp3. Returns the mp3 path."""
    mp3_path = input_path.with_suffix(".mp3")
    if input_path.suffix.lower() == ".mp3":
        return input_path
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(input_path),
         "-codec:a", "libmp3lame", "-b:a", "320k",
         "-ar", "44100", str(mp3_path)],
        capture_output=True, check=True
    )
    input_path.unlink()
    return mp3_path


def get_tracks():
    """List all tracks sorted by modification time (newest first)."""
    tracks = []
    for f in DEMO_DIR.iterdir():
        if f.is_file() and f.suffix.lower() == ".mp3":
            stat = f.stat()
            tracks.append({
                "filename": f.name,
                "size_mb": round(stat.st_size / (1024 * 1024), 1),
                "date": datetime.fromtimestamp(stat.st_mtime),
                "date_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    tracks.sort(key=lambda t: t["date"], reverse=True)
    return tracks


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated


# ── Public routes ──────────────────────────────────────────

@app.route("/")
def home():
    tracks = get_tracks()
    return render_template("home.html", tracks=tracks)


@app.route("/stream/<filename>")
def stream(filename):
    """Stream an mp3 from the demos dir."""
    filename = safe_filename(filename)
    path = DEMO_DIR / filename
    if not path.exists():
        return "Not found", 404
    return send_file(path, mimetype="audio/mpeg")


@app.route("/download/<filename>")
def download(filename):
    """Download an mp3 from the demos dir."""
    filename = safe_filename(filename)
    path = DEMO_DIR / filename
    if not path.exists():
        return "Not found", 404
    return send_file(path, mimetype="audio/mpeg", as_attachment=True)


# ── Admin routes ───────────────────────────────────────────

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("admin_panel"))
        flash("Wrong password")
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_panel():
    tracks = get_tracks()
    return render_template("admin.html", tracks=tracks)


@app.route("/admin/upload", methods=["POST"])
@admin_required
def admin_upload():
    files = request.files.getlist("files")
    uploaded = 0
    for f in files:
        if f and f.filename and allowed_file(f.filename):
            name = safe_filename(f.filename)
            save_path = DEMO_DIR / name
            f.save(save_path)
            try:
                convert_to_mp3(save_path)
                uploaded += 1
            except subprocess.CalledProcessError:
                save_path.unlink(missing_ok=True)
                flash(f"Failed to convert {name}")
    flash(f"Uploaded {uploaded} file(s)")
    return redirect(url_for("admin_panel"))


@app.route("/admin/rename/<filename>", methods=["POST"])
@admin_required
def admin_rename(filename):
    filename = safe_filename(filename)
    path = DEMO_DIR / filename
    new_name = request.form.get("new_name", "").strip()
    if path.exists() and new_name:
        new_name = safe_filename(new_name)
        if not new_name.lower().endswith(".mp3"):
            new_name += ".mp3"
        new_path = DEMO_DIR / new_name
        if new_path.exists() and new_path != path:
            flash(f"A file named {new_name} already exists")
        else:
            path.rename(new_path)
            flash(f"Renamed to {new_name}")
    return redirect(url_for("admin_panel"))


@app.route("/admin/delete/<filename>", methods=["POST"])
@admin_required
def admin_delete(filename):
    filename = safe_filename(filename)
    path = DEMO_DIR / filename
    if path.exists():
        path.unlink()
        flash(f"Deleted {filename}")
    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")
