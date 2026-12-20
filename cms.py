import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from werkzeug.utils import secure_filename

from db import get_db

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
PDF_EXTENSIONS = {".pdf"}

MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
}

REORDERABLE_TABLES = {
    "about_highlights": ("sort_order", None),
    "education": ("sort_order", None),
    "skill_categories": ("sort_order", None),
    "skills": ("sort_order", "category_id"),
    "projects": ("sort_order", None),
    "experience": ("sort_order", None),
    "certifications": ("sort_order", None),
    "navigation": ("sort_order", None),
}


def now_iso():
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def parse_int(value, default=0):
    """Safely convert a form value to int."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def is_checked(form, key):
    """Return 1 if a checkbox field is present and truthy, else 0."""
    return 1 if form.get(key) in ("1", "true", "on", "yes") else 0


def is_valid_link(url, allow_anchor=True, allow_mailto=True, allow_tel=False):
    """Validate URLs so unsafe schemes like javascript: are rejected."""
    if not url:
        return True
    value = url.strip()
    if value.startswith(("https://", "http://")):
        return True
    if allow_anchor and value.startswith("#") and len(value) > 1:
        return True
    if value.startswith("/") and not value.startswith("//"):
        return True
    if allow_mailto and value.startswith("mailto:"):
        return True
    if allow_tel and value.startswith("tel:"):
        return True
    return False


def _detect_file_kind(ext, header_bytes):
    """Verify file magic bytes match the claimed extension."""
    if ext == ".pdf":
        return header_bytes.startswith(b"%PDF-")
    if ext == ".png":
        return header_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return header_bytes.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return header_bytes.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WEBP"
    return False


def _upload_dir():
    raw = os.environ.get("UPLOAD_DIR", "").strip()
    if not raw:
        return None
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_uploaded_media(file_storage, allowed_kind="image"):
    """Validate and store an uploaded FileStorage in media_files (and UPLOAD_DIR if set).

    allowed_kind: 'image', 'pdf', or 'any' (image or pdf).
    Returns (storage_key, original_filename, content_type, size_bytes, file_kind).
    Raises ValueError on validation failure.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("Please select a file to upload.")

    safe_name = secure_filename(file_storage.filename)
    if not safe_name:
        raise ValueError("Invalid filename.")

    ext = Path(safe_name).suffix.lower()
    if allowed_kind == "image":
        allowed = IMAGE_EXTENSIONS
        label = "image (PNG, JPG, JPEG, WEBP, GIF)"
    elif allowed_kind == "pdf":
        allowed = PDF_EXTENSIONS
        label = "PDF"
    else:
        allowed = IMAGE_EXTENSIONS | PDF_EXTENSIONS
        label = "image or PDF"

    if ext not in allowed:
        raise ValueError(f"Unsupported file type. Please upload a valid {label} file.")

    data = file_storage.read()
    if not data:
        raise ValueError("Uploaded file is empty.")

    if not _detect_file_kind(ext, data[:16]):
        raise ValueError(f"File content does not match a valid {label} format.")

    storage_key = f"{uuid.uuid4().hex}_{safe_name}"
    content_type = MIME_TYPES.get(ext, "application/octet-stream")
    file_kind = "pdf" if ext == ".pdf" else "image"

    with get_db() as db:
        db.insert(
            """
            INSERT INTO media_files (
                storage_key, original_filename, content_type, data, size_bytes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (storage_key, safe_name, content_type, data, len(data), now_iso()),
        )

    mirror_dir = _upload_dir()
    if mirror_dir is not None:
        (mirror_dir / storage_key).write_bytes(data)

    return storage_key, safe_name, content_type, len(data), file_kind


def delete_media_file(storage_key):
    """Remove a media file by storage_key from media_files and optional disk mirror."""
    if not storage_key:
        return
    with get_db() as db:
        db.execute("DELETE FROM media_files WHERE storage_key = ?", (storage_key,))
    mirror_dir = _upload_dir()
    if mirror_dir is not None:
        target = mirror_dir / storage_key
        if target.exists():
            target.unlink()


def get_media_file(storage_key, public_only=True):
    """Fetch a stored media file dict; blocks inactive resumes when public_only=True."""
    if not storage_key or not re.fullmatch(r"[A-Za-z0-9._-]+", storage_key):
        return None
    with get_db() as db:
        if public_only:
            resume_row = db.fetchone(
                "SELECT is_active FROM resumes WHERE storage_key = ?",
                (storage_key,),
            )
            if resume_row is not None and not resume_row["is_active"]:
                return None

        row = db.fetchone(
            "SELECT storage_key, original_filename, content_type, data, size_bytes FROM media_files WHERE storage_key = ?",
            (storage_key,),
        )
    if row is not None:
        row["data"] = bytes(row["data"])
        return row

    mirror_dir = _upload_dir()
    if mirror_dir is not None:
        disk_path = mirror_dir / storage_key
        if disk_path.exists():
            ext = disk_path.suffix.lower()
            raw = disk_path.read_bytes()
            return {
                "storage_key": storage_key,
                "original_filename": storage_key.split("_", 1)[-1],
                "content_type": MIME_TYPES.get(ext, "application/octet-stream"),
                "data": raw,
                "size_bytes": len(raw),
            }
    return None


def reorder_record(table_name, record_id, direction):
    """Swap sort_order of record_id with its adjacent neighbor in the requested direction."""
    if table_name not in REORDERABLE_TABLES or direction not in ("up", "down"):
        return False
    order_col, scope_col = REORDERABLE_TABLES[table_name]

    with get_db() as db:
        current = db.fetchone(f"SELECT * FROM {table_name} WHERE id = ?", (record_id,))
        if not current:
            return False

        if scope_col:
            rows = db.fetchall(
                f"SELECT id, {order_col} FROM {table_name} WHERE {scope_col} = ? ORDER BY {order_col} ASC, id ASC",
                (current[scope_col],),
            )
        else:
            rows = db.fetchall(
                f"SELECT id, {order_col} FROM {table_name} ORDER BY {order_col} ASC, id ASC"
            )

        # Normalize sort_order values sequentially so swaps always work cleanly
        for idx, r in enumerate(rows, start=1):
            if r[order_col] != idx:
                db.execute(f"UPDATE {table_name} SET {order_col} = ? WHERE id = ?", (idx, r["id"]))
                r[order_col] = idx

        pos = next((i for i, r in enumerate(rows) if r["id"] == record_id), None)
        if pos is None:
            return False

        swap_idx = pos - 1 if direction == "up" else pos + 1
        if swap_idx < 0 or swap_idx >= len(rows):
            return False

        a = rows[pos]
        b = rows[swap_idx]
        db.execute(f"UPDATE {table_name} SET {order_col} = ? WHERE id = ?", (b[order_col], a["id"]))
        db.execute(f"UPDATE {table_name} SET {order_col} = ? WHERE id = ?", (a[order_col], b["id"]))
        return True


def next_sort_order(db, table_name, scope_col=None, scope_val=None):
    """Return max(sort_order) + 1 for inserting new ordered items."""
    if scope_col:
        row = db.fetchone(
            f"SELECT COALESCE(MAX(sort_order), 0) AS m FROM {table_name} WHERE {scope_col} = ?",
            (scope_val,),
        )
    else:
        row = db.fetchone(f"SELECT COALESCE(MAX(sort_order), 0) AS m FROM {table_name}")
    return (row["m"] if row else 0) + 1


def _parse_json_list(raw):
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def _load_skill_groups(db, only_visible=False):
    cat_where = "WHERE is_visible = 1" if only_visible else ""
    categories = db.fetchall(
        f"SELECT * FROM skill_categories {cat_where} ORDER BY sort_order ASC, id ASC"
    )
    skill_where = "WHERE is_visible = 1" if only_visible else ""
    all_skills = db.fetchall(
        f"SELECT * FROM skills {skill_where} ORDER BY sort_order ASC, id ASC"
    )
    by_cat = {}
    for s in all_skills:
        by_cat.setdefault(s["category_id"], []).append(s)
    for cat in categories:
        cat["items"] = by_cat.get(cat["id"], [])
    return categories


def get_public_portfolio_context():
    """Load all visible CMS content for the public portfolio page."""
    with get_db() as db:
        site = db.fetchone("SELECT * FROM site_settings ORDER BY id ASC LIMIT 1") or {}
        profile = db.fetchone("SELECT * FROM profile ORDER BY id ASC LIMIT 1") or {}
        about = db.fetchone("SELECT * FROM about ORDER BY id ASC LIMIT 1") or {}
        about_highlights = db.fetchall(
            "SELECT * FROM about_highlights WHERE is_visible = 1 ORDER BY sort_order ASC, id ASC"
        )
        education_list = db.fetchall(
            "SELECT * FROM education WHERE is_visible = 1 ORDER BY sort_order ASC, id ASC"
        )
        skill_categories = _load_skill_groups(db, only_visible=True)
        projects = db.fetchall(
            """
            SELECT * FROM projects
            WHERE is_visible = 1
            ORDER BY featured DESC, sort_order ASC, id DESC
            """
        )
        experience_list = db.fetchall(
            "SELECT * FROM experience WHERE is_visible = 1 ORDER BY sort_order ASC, id ASC"
        )
        active_resume = db.fetchone(
            "SELECT * FROM resumes WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
        )
        resume_meta = active_resume or db.fetchone("SELECT * FROM resumes ORDER BY id DESC LIMIT 1")
        certifications = db.fetchall(
            "SELECT * FROM certifications WHERE is_visible = 1 ORDER BY sort_order ASC, id ASC"
        )
        contact = db.fetchone("SELECT * FROM contact ORDER BY id ASC LIMIT 1") or {}
        nav_items = db.fetchall(
            "SELECT * FROM navigation WHERE is_visible = 1 ORDER BY sort_order ASC, id ASC"
        )
        footer = db.fetchone("SELECT * FROM footer ORDER BY id ASC LIMIT 1") or {}

    contact["other_links"] = _parse_json_list(contact.get("other_links_json"))
    footer["social_links"] = _parse_json_list(footer.get("social_links_json"))

    about_paragraphs = []
    if about.get("intro_paragraph"):
        about_paragraphs.append(about["intro_paragraph"])
    if about.get("description"):
        for block in about["description"].replace("\r\n", "\n").split("\n\n"):
            cleaned = block.strip()
            if cleaned:
                about_paragraphs.append(cleaned)

    return {
        "site": site,
        "profile": profile,
        "about": about,
        "about_paragraphs": about_paragraphs,
        "about_highlights": about_highlights,
        "education_list": education_list,
        "skill_categories": skill_categories,
        "projects": projects,
        "experience_list": experience_list,
        "active_resume": active_resume,
        "resume_meta": resume_meta,
        "certifications": certifications,
        "contact": contact,
        "nav_items": nav_items,
        "footer": footer,
    }


def get_admin_dashboard_context():
    """Load all CMS records (visible and hidden) for the Admin Dashboard."""
    with get_db() as db:
        site = db.fetchone("SELECT * FROM site_settings ORDER BY id ASC LIMIT 1") or {}
        profile = db.fetchone("SELECT * FROM profile ORDER BY id ASC LIMIT 1") or {}
        about = db.fetchone("SELECT * FROM about ORDER BY id ASC LIMIT 1") or {}
        about_highlights = db.fetchall(
            "SELECT * FROM about_highlights ORDER BY sort_order ASC, id ASC"
        )
        education_list = db.fetchall(
            "SELECT * FROM education ORDER BY sort_order ASC, id ASC"
        )
        skill_categories = _load_skill_groups(db, only_visible=False)
        projects = db.fetchall(
            "SELECT * FROM projects ORDER BY sort_order ASC, id DESC"
        )
        experience_list = db.fetchall(
            "SELECT * FROM experience ORDER BY sort_order ASC, id ASC"
        )
        resumes = db.fetchall("SELECT * FROM resumes ORDER BY is_active DESC, id DESC")
        active_resume = next((r for r in resumes if r["is_active"]), resumes[0] if resumes else None)
        certifications = db.fetchall(
            "SELECT * FROM certifications ORDER BY sort_order ASC, id ASC"
        )
        contact = db.fetchone("SELECT * FROM contact ORDER BY id ASC LIMIT 1") or {}
        nav_items = db.fetchall("SELECT * FROM navigation ORDER BY sort_order ASC, id ASC")
        footer = db.fetchone("SELECT * FROM footer ORDER BY id ASC LIMIT 1") or {}

    contact["other_links"] = _parse_json_list(contact.get("other_links_json"))
    footer["social_links"] = _parse_json_list(footer.get("social_links_json"))

    all_skills = [s for cat in skill_categories for s in cat["items"]]
    stats = {
        "projects": len(projects),
        "skills": len(all_skills),
        "categories": len(skill_categories),
        "education": len(education_list),
        "experience": len(experience_list),
        "certifications": len(certifications),
        "resumes": len(resumes),
        "nav_visible": sum(1 for n in nav_items if n["is_visible"]),
    }

    return {
        "site": site,
        "profile": profile,
        "about": about,
        "about_highlights": about_highlights,
        "education_list": education_list,
        "skill_categories": skill_categories,
        "all_skills": all_skills,
        "projects": projects,
        "experience_list": experience_list,
        "resumes": resumes,
        "active_resume": active_resume,
        "certifications": certifications,
        "contact": contact,
        "nav_items": nav_items,
        "footer": footer,
        "stats": stats,
    }
