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


def safe_folder_path(folder_path):
    """Validate and sanitize a folder path. Returns None if invalid."""
    if not folder_path or folder_path == "/":
        return ""
    # Remove leading/trailing slashes and sanitize each component
    parts = [p for p in folder_path.split("/") if p and p != ".."]
    sanitized = []
    for part in parts:
        part = part.replace("\x00", "")
        part = re.sub(r'[<>:"/\\|?*]', '', part)
        part = part.strip()
        if part and part != ".":
            sanitized.append(part)
    return "/".join(sanitized)


def get_folder_abs_path(folder_path):
    """Get the absolute path for a folder, ensuring it's within DEMO_DIR."""
    folder_path = safe_folder_path(folder_path)
    if folder_path:
        abs_path = DEMO_DIR / folder_path
    else:
        abs_path = DEMO_DIR
    # Ensure path is within DEMO_DIR
    try:
        abs_path.resolve().relative_to(DEMO_DIR.resolve())
    except ValueError:
        return None
    return abs_path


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


def get_folders(folder_path=""):
    """List all subfolders in a folder, sorted alphabetically."""
    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        return []
    folders = []
    for f in abs_path.iterdir():
        if f.is_dir():
            stat = f.stat()
            folders.append({
                "name": f.name,
                "path": f"{folder_path}/{f.name}".lstrip("/"),
                "date": datetime.fromtimestamp(stat.st_mtime),
                "date_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    folders.sort(key=lambda f: f["name"].lower())
    return folders


def get_tracks(folder_path=""):
    """List all tracks in a folder, sorted by modification time (newest first)."""
    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        return []
    tracks = []
    for f in abs_path.iterdir():
        if f.is_file() and f.suffix.lower() == ".mp3":
            stat = f.stat()
            tracks.append({
                "filename": f.name,
                "folder": folder_path,
                "size_mb": round(stat.st_size / (1024 * 1024), 1),
                "date": datetime.fromtimestamp(stat.st_mtime),
                "date_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    tracks.sort(key=lambda t: t["date"], reverse=True)
    return tracks


def get_breadcrumbs(folder_path):
    """Generate breadcrumb navigation for a folder path."""
    if not folder_path:
        return []
    parts = folder_path.split("/")
    breadcrumbs = []
    for i, part in enumerate(parts):
        breadcrumbs.append({
            "name": part,
            "path": "/".join(parts[:i+1])
        })
    return breadcrumbs


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated


# ── Public routes ──────────────────────────────────────────

@app.route("/")
@app.route("/folder/")
@app.route("/folder/<path:folder_path>")
def home(folder_path=""):
    folder_path = safe_folder_path(folder_path)
    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        return redirect(url_for("home"))
    folders = get_folders(folder_path)
    tracks = get_tracks(folder_path)
    breadcrumbs = get_breadcrumbs(folder_path)
    return render_template("home.html",
                           folders=folders,
                           tracks=tracks,
                           current_folder=folder_path,
                           breadcrumbs=breadcrumbs)


@app.route("/stream/<path:filepath>")
def stream(filepath):
    """Stream an mp3 from the demos dir."""
    # filepath can be "filename.mp3" or "folder/subfolder/filename.mp3"
    parts = filepath.rsplit("/", 1)
    if len(parts) == 2:
        folder_path, filename = parts
        folder_path = safe_folder_path(folder_path)
    else:
        folder_path = ""
        filename = parts[0]
    filename = safe_filename(filename)
    abs_folder = get_folder_abs_path(folder_path)
    if abs_folder is None:
        return "Not found", 404
    path = abs_folder / filename
    if not path.exists():
        return "Not found", 404
    return send_file(path, mimetype="audio/mpeg")


@app.route("/download/<path:filepath>")
def download(filepath):
    """Download an mp3 from the demos dir."""
    parts = filepath.rsplit("/", 1)
    if len(parts) == 2:
        folder_path, filename = parts
        folder_path = safe_folder_path(folder_path)
    else:
        folder_path = ""
        filename = parts[0]
    filename = safe_filename(filename)
    abs_folder = get_folder_abs_path(folder_path)
    if abs_folder is None:
        return "Not found", 404
    path = abs_folder / filename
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
@app.route("/admin/folder/")
@app.route("/admin/folder/<path:folder_path>")
@admin_required
def admin_panel(folder_path=""):
    folder_path = safe_folder_path(folder_path)
    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        return redirect(url_for("admin_panel"))
    folders = get_folders(folder_path)
    tracks = get_tracks(folder_path)
    breadcrumbs = get_breadcrumbs(folder_path)
    return render_template("admin.html",
                           folders=folders,
                           tracks=tracks,
                           current_folder=folder_path,
                           breadcrumbs=breadcrumbs)


@app.route("/admin/upload", methods=["POST"])
@admin_required
def admin_upload():
    folder_path = safe_folder_path(request.form.get("folder", ""))
    abs_folder = get_folder_abs_path(folder_path)
    if abs_folder is None or not abs_folder.exists():
        flash("Invalid folder")
        return redirect(url_for("admin_panel"))

    files = request.files.getlist("files")
    uploaded = 0
    for f in files:
        if f and f.filename and allowed_file(f.filename):
            name = safe_filename(f.filename)
            save_path = abs_folder / name
            f.save(save_path)
            try:
                convert_to_mp3(save_path)
                uploaded += 1
            except subprocess.CalledProcessError:
                save_path.unlink(missing_ok=True)
                flash(f"Failed to convert {name}")
    flash(f"Uploaded {uploaded} file(s)")
    if folder_path:
        return redirect(url_for("admin_panel", folder_path=folder_path))
    return redirect(url_for("admin_panel"))


@app.route("/admin/rename/<path:filepath>", methods=["POST"])
@admin_required
def admin_rename(filepath):
    parts = filepath.rsplit("/", 1)
    if len(parts) == 2:
        folder_path, filename = parts
        folder_path = safe_folder_path(folder_path)
    else:
        folder_path = ""
        filename = parts[0]
    filename = safe_filename(filename)
    abs_folder = get_folder_abs_path(folder_path)
    if abs_folder is None:
        return redirect(url_for("admin_panel"))
    path = abs_folder / filename
    new_name = request.form.get("new_name", "").strip()
    if path.exists() and new_name:
        new_name = safe_filename(new_name)
        if not new_name.lower().endswith(".mp3"):
            new_name += ".mp3"
        new_path = abs_folder / new_name
        if new_path.exists() and new_path != path:
            flash(f"A file named {new_name} already exists")
        else:
            path.rename(new_path)
            flash(f"Renamed to {new_name}")
    if folder_path:
        return redirect(url_for("admin_panel", folder_path=folder_path))
    return redirect(url_for("admin_panel"))


@app.route("/admin/delete/<path:filepath>", methods=["POST"])
@admin_required
def admin_delete(filepath):
    parts = filepath.rsplit("/", 1)
    if len(parts) == 2:
        folder_path, filename = parts
        folder_path = safe_folder_path(folder_path)
    else:
        folder_path = ""
        filename = parts[0]
    filename = safe_filename(filename)
    abs_folder = get_folder_abs_path(folder_path)
    if abs_folder is None:
        return redirect(url_for("admin_panel"))
    path = abs_folder / filename
    if path.exists():
        path.unlink()
        flash(f"Deleted {filename}")
    if folder_path:
        return redirect(url_for("admin_panel", folder_path=folder_path))
    return redirect(url_for("admin_panel"))


# ── Folder management routes ───────────────────────────────

@app.route("/admin/folder/create", methods=["POST"])
@admin_required
def admin_create_folder():
    parent_folder = safe_folder_path(request.form.get("parent_folder", ""))
    folder_name = request.form.get("folder_name", "").strip()
    folder_name = safe_filename(folder_name)  # Use same sanitization

    if not folder_name:
        flash("Folder name is required")
        if parent_folder:
            return redirect(url_for("admin_panel", folder_path=parent_folder))
        return redirect(url_for("admin_panel"))

    parent_abs = get_folder_abs_path(parent_folder)
    if parent_abs is None:
        flash("Invalid parent folder")
        return redirect(url_for("admin_panel"))

    new_folder = parent_abs / folder_name
    if new_folder.exists():
        flash(f"Folder '{folder_name}' already exists")
    else:
        new_folder.mkdir(parents=True, exist_ok=True)
        flash(f"Created folder '{folder_name}'")

    if parent_folder:
        return redirect(url_for("admin_panel", folder_path=parent_folder))
    return redirect(url_for("admin_panel"))


@app.route("/admin/folder/rename/<path:folder_path>", methods=["POST"])
@admin_required
def admin_rename_folder(folder_path):
    folder_path = safe_folder_path(folder_path)
    if not folder_path:
        flash("Cannot rename root folder")
        return redirect(url_for("admin_panel"))

    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        flash("Folder not found")
        return redirect(url_for("admin_panel"))

    new_name = request.form.get("new_name", "").strip()
    new_name = safe_filename(new_name)
    if not new_name:
        flash("New folder name is required")
        return redirect(url_for("admin_panel"))

    parent_path = "/".join(folder_path.split("/")[:-1])
    parent_abs = get_folder_abs_path(parent_path)
    new_path = parent_abs / new_name

    if new_path.exists() and new_path != abs_path:
        flash(f"Folder '{new_name}' already exists")
    else:
        abs_path.rename(new_path)
        flash(f"Renamed folder to '{new_name}'")

    if parent_path:
        return redirect(url_for("admin_panel", folder_path=parent_path))
    return redirect(url_for("admin_panel"))


@app.route("/admin/folder/delete/<path:folder_path>", methods=["POST"])
@admin_required
def admin_delete_folder(folder_path):
    folder_path = safe_folder_path(folder_path)
    if not folder_path:
        flash("Cannot delete root folder")
        return redirect(url_for("admin_panel"))

    abs_path = get_folder_abs_path(folder_path)
    if abs_path is None or not abs_path.exists():
        flash("Folder not found")
        return redirect(url_for("admin_panel"))

    # Check if folder is empty
    contents = list(abs_path.iterdir())
    if contents:
        flash(f"Cannot delete folder: it contains {len(contents)} item(s)")
    else:
        abs_path.rmdir()
        flash(f"Deleted folder")

    parent_path = "/".join(folder_path.split("/")[:-1])
    if parent_path:
        return redirect(url_for("admin_panel", folder_path=parent_path))
    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")
