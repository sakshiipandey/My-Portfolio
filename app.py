import json
import os
import secrets
from functools import wraps
from urllib.parse import quote

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from cms import (
    delete_media_file,
    get_admin_dashboard_context,
    get_media_file,
    get_public_portfolio_context,
    is_checked,
    is_valid_link,
    next_sort_order,
    now_iso,
    parse_int,
    reorder_record,
    save_uploaded_media,
)
from db import get_db, init_db, is_postgres, seed_defaults

# ==========================================
# FLASK CONFIGURATION
# ==========================================

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB upload limit
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("RENDER", "").lower() == "true"
    or os.environ.get("SESSION_COOKIE_SECURE", "").lower() == "true"
)

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "")
ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "")


# ==========================================
# CSRF PROTECTION & AUTHENTICATION
# ==========================================


def csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


def verify_csrf():
    token = request.form.get("_csrf_token", "")
    saved = session.get("_csrf_token", "")
    if not token or not saved or not secrets.compare_digest(token, saved):
        abort(400, description="Security token expired. Please refresh and try again.")


def admin_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return function(*args, **kwargs)

    return wrapper


def _dashboard_redirect(tab="overview"):
    return redirect(url_for("admin_dashboard", tab=tab) + f"#{tab}")


def _serve_binary_response(media, disposition="inline", no_cache=False):
    filename = media["original_filename"] or "file"
    headers = {
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
        "X-Content-Type-Options": "nosniff",
    }
    if no_cache:
        headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        headers["Pragma"] = "no-cache"
        headers["Expires"] = "0"
    else:
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return Response(media["data"], mimetype=media["content_type"], headers=headers)


# ==========================================
# PUBLIC PORTFOLIO ROUTES & HEALTH CHECK
# ==========================================


@app.route("/health")
def health():
    try:
        with get_db() as db:
            db.fetchone("SELECT 1 AS ok")
        return jsonify({
            "status": "ok",
            "database": "postgres" if is_postgres() else "sqlite",
        }), 200
    except Exception as exc:
        return jsonify({"status": "error", "detail": str(exc)}), 500


@app.route("/")
def home():
    context = get_public_portfolio_context()
    return render_template("index.html", **context)


@app.route("/media/<path:storage_key>")
def serve_media(storage_key):
    media = get_media_file(storage_key, public_only=True)
    if not media:
        abort(404)
    is_pdf = media["content_type"] == "application/pdf"
    return _serve_binary_response(media, disposition="inline", no_cache=is_pdf)


@app.route("/resume/view")
def view_resume():
    with get_db() as db:
        active = db.fetchone(
            "SELECT * FROM resumes WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
        )
    if not active:
        abort(404)
    media = get_media_file(active["storage_key"], public_only=True)
    if not media:
        abort(404)
    return _serve_binary_response(media, disposition="inline", no_cache=True)


@app.route("/resume/download")
def download_resume():
    with get_db() as db:
        active = db.fetchone(
            "SELECT * FROM resumes WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
        )
    if not active:
        abort(404)
    media = get_media_file(active["storage_key"], public_only=True)
    if not media:
        abort(404)
    return _serve_binary_response(media, disposition="attachment", no_cache=True)


# ==========================================
# ADMIN AUTHENTICATION
# ==========================================


@app.route("/admin", methods=["GET", "POST"])
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        verify_csrf()
        username = request.form.get("username", "")
        password = request.form.get("password", "")

        if not ADMIN_USERNAME or not ADMIN_PASSWORD_HASH:
            flash("Admin credentials are not configured on the server.", "error")
        elif secrets.compare_digest(username, ADMIN_USERNAME) and check_password_hash(
            ADMIN_PASSWORD_HASH, password
        ):
            session.clear()
            session["is_admin"] = True
            session["_csrf_token"] = secrets.token_urlsafe(32)
            return redirect(url_for("admin_dashboard"))
        else:
            flash("Invalid username or password.", "error")

    return render_template("admin_login.html")


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    verify_csrf()
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    active_tab = request.args.get("tab", "overview")
    context = get_admin_dashboard_context()
    return render_template("admin_dashboard.html", active_tab=active_tab, **context)


# ==========================================
# SITE SETTINGS & NAVBAR MANAGEMENT
# ==========================================


@app.route("/admin/site/save", methods=["POST"])
@admin_required
def save_site_settings():
    verify_csrf()
    site_title = request.form.get("site_title", "").strip()
    meta_author = request.form.get("meta_author", "").strip()
    meta_description = request.form.get("meta_description", "").strip()
    theme_color = request.form.get("theme_color", "#090b10").strip() or "#090b10"
    brand_text = request.form.get("brand_text", "").strip()
    brand_accent = request.form.get("brand_accent", "").strip()

    if not site_title or not brand_text:
        flash("Site title and brand text are required.", "error")
        return _dashboard_redirect("navbar-cms")

    with get_db() as db:
        row = db.fetchone("SELECT id FROM site_settings ORDER BY id ASC LIMIT 1")
        fields = (
            site_title,
            meta_author,
            meta_description,
            theme_color,
            brand_text,
            brand_accent,
            is_checked(request.form, "show_home"),
            is_checked(request.form, "show_about"),
            is_checked(request.form, "show_education"),
            is_checked(request.form, "show_skills"),
            is_checked(request.form, "show_projects"),
            is_checked(request.form, "show_experience"),
            is_checked(request.form, "show_resume"),
            is_checked(request.form, "show_certifications"),
            is_checked(request.form, "show_contact"),
            is_checked(request.form, "show_footer"),
        )
        if row:
            db.execute(
                """
                UPDATE site_settings SET
                    site_title = ?, meta_author = ?, meta_description = ?, theme_color = ?,
                    brand_text = ?, brand_accent = ?,
                    show_home = ?, show_about = ?, show_education = ?, show_skills = ?,
                    show_projects = ?, show_experience = ?, show_resume = ?,
                    show_certifications = ?, show_contact = ?, show_footer = ?
                WHERE id = ?
                """,
                fields + (row["id"],),
            )
    flash("Site settings & section visibility updated!", "success")
    return _dashboard_redirect("navbar-cms")


@app.route("/admin/navbar/save", methods=["POST"])
@admin_required
def save_nav_item():
    verify_csrf()
    item_id = request.form.get("nav_id", "").strip()
    label = request.form.get("label", "").strip()
    href = request.form.get("href", "").strip()
    visible = is_checked(request.form, "is_visible")

    if not label or not href:
        flash("Navigation label and link are required.", "error")
        return _dashboard_redirect("navbar-cms")
    if not is_valid_link(href, allow_anchor=True, allow_mailto=False):
        flash("Navigation link must be a section anchor (#...) or valid URL.", "error")
        return _dashboard_redirect("navbar-cms")

    with get_db() as db:
        if item_id:
            db.execute(
                "UPDATE navigation SET label = ?, href = ?, is_visible = ? WHERE id = ?",
                (label, href, visible, parse_int(item_id)),
            )
            flash("Navigation link updated!", "success")
        else:
            order = next_sort_order(db, "navigation")
            db.insert(
                "INSERT INTO navigation (label, href, sort_order, is_visible) VALUES (?, ?, ?, ?)",
                (label, href, order, visible),
            )
            flash("Navigation link added!", "success")
    return _dashboard_redirect("navbar-cms")


@app.route("/admin/navbar/<int:item_id>/toggle", methods=["POST"])
@admin_required
def toggle_nav_item(item_id):
    verify_csrf()
    with get_db() as db:
        row = db.fetchone("SELECT is_visible FROM navigation WHERE id = ?", (item_id,))
        if row:
            db.execute(
                "UPDATE navigation SET is_visible = ? WHERE id = ?",
                (0 if row["is_visible"] else 1, item_id),
            )
    flash("Navigation visibility updated.", "success")
    return _dashboard_redirect("navbar-cms")


@app.route("/admin/navbar/<int:item_id>/move", methods=["POST"])
@admin_required
def move_nav_item(item_id):
    verify_csrf()
    direction = request.form.get("direction", "")
    reorder_record("navigation", item_id, direction)
    return _dashboard_redirect("navbar-cms")


@app.route("/admin/navbar/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_nav_item(item_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM navigation WHERE id = ?", (item_id,))
    flash("Navigation item deleted.", "success")
    return _dashboard_redirect("navbar-cms")


# ==========================================
# HOME / PROFILE MANAGEMENT
# ==========================================


@app.route("/admin/profile/save", methods=["POST"])
@admin_required
def save_profile():
    verify_csrf()
    name = request.form.get("name", "").strip()
    if not name:
        flash("Name is required.", "error")
        return _dashboard_redirect("home-cms")

    cta_primary_url = request.form.get("cta_primary_url", "#projects").strip()
    cta_secondary_url = request.form.get("cta_secondary_url", "").strip()
    profile_image_url = request.form.get("profile_image_url", "").strip()

    for label, url_val in [
        ("Primary CTA link", cta_primary_url),
        ("Secondary CTA link", cta_secondary_url),
        ("Profile image URL", profile_image_url),
    ]:
        if not is_valid_link(url_val):
            flash(f"{label} must be a valid URL or section anchor.", "error")
            return _dashboard_redirect("home-cms")

    with get_db() as db:
        existing = db.fetchone("SELECT * FROM profile ORDER BY id ASC LIMIT 1")
        image_key = existing["profile_image_key"] if existing else ""

    if is_checked(request.form, "remove_profile_image") and image_key:
        delete_media_file(image_key)
        image_key = ""

    uploaded = request.files.get("profile_image_file")
    if uploaded and uploaded.filename:
        try:
            new_key, *_ = save_uploaded_media(uploaded, allowed_kind="image")
            if image_key:
                delete_media_file(image_key)
            image_key = new_key
        except ValueError as exc:
            flash(str(exc), "error")
            return _dashboard_redirect("home-cms")

    values = (
        name,
        request.form.get("eyebrow", "").strip(),
        request.form.get("headline_prefix", "").strip(),
        request.form.get("headline_accent", "").strip(),
        request.form.get("headline_suffix", "").strip(),
        request.form.get("hero_description", "").strip(),
        request.form.get("cta_primary_text", "").strip(),
        cta_primary_url,
        request.form.get("cta_secondary_text", "").strip(),
        cta_secondary_url,
        image_key,
        profile_image_url,
        request.form.get("profile_eyebrow", "").strip(),
        request.form.get("profile_subtitle", "").strip(),
        request.form.get("detail_1_label", "").strip(),
        request.form.get("detail_1_value", "").strip(),
        request.form.get("detail_2_label", "").strip(),
        request.form.get("detail_2_value", "").strip(),
        request.form.get("detail_3_label", "").strip(),
        request.form.get("detail_3_value", "").strip(),
        request.form.get("stat_1_value", "").strip(),
        request.form.get("stat_1_label", "").strip(),
        request.form.get("stat_2_value", "").strip(),
        request.form.get("stat_2_label", "").strip(),
        request.form.get("stat_3_value", "").strip(),
        request.form.get("stat_3_label", "").strip(),
        is_checked(request.form, "show_eyebrow"),
        is_checked(request.form, "show_description"),
        is_checked(request.form, "show_cta_primary"),
        is_checked(request.form, "show_cta_secondary"),
        is_checked(request.form, "show_socials"),
        is_checked(request.form, "show_profile_card"),
        is_checked(request.form, "show_profile_photo"),
        is_checked(request.form, "show_stats"),
    )

    with get_db() as db:
        if existing:
            db.execute(
                """
                UPDATE profile SET
                    name = ?, eyebrow = ?, headline_prefix = ?, headline_accent = ?,
                    headline_suffix = ?, hero_description = ?,
                    cta_primary_text = ?, cta_primary_url = ?,
                    cta_secondary_text = ?, cta_secondary_url = ?,
                    profile_image_key = ?, profile_image_url = ?,
                    profile_eyebrow = ?, profile_subtitle = ?,
                    detail_1_label = ?, detail_1_value = ?,
                    detail_2_label = ?, detail_2_value = ?,
                    detail_3_label = ?, detail_3_value = ?,
                    stat_1_value = ?, stat_1_label = ?,
                    stat_2_value = ?, stat_2_label = ?,
                    stat_3_value = ?, stat_3_label = ?,
                    show_eyebrow = ?, show_description = ?,
                    show_cta_primary = ?, show_cta_secondary = ?,
                    show_socials = ?, show_profile_card = ?,
                    show_profile_photo = ?, show_stats = ?
                WHERE id = ?
                """,
                values + (existing["id"],),
            )
    flash("Home section updated!", "success")
    return _dashboard_redirect("home-cms")


# ==========================================
# ABOUT & HIGHLIGHTS MANAGEMENT
# ==========================================


@app.route("/admin/about/save", methods=["POST"])
@admin_required
def save_about():
    verify_csrf()
    heading = request.form.get("heading", "").strip() or "About Me"
    with get_db() as db:
        existing = db.fetchone("SELECT id FROM about ORDER BY id ASC LIMIT 1")
        params = (
            request.form.get("eyebrow", "").strip(),
            heading,
            request.form.get("subheading", "").strip(),
            request.form.get("intro_paragraph", "").strip(),
            request.form.get("description", "").strip(),
            request.form.get("profile_info", "").strip(),
            is_checked(request.form, "is_visible"),
        )
        if existing:
            db.execute(
                """
                UPDATE about SET
                    eyebrow = ?, heading = ?, subheading = ?, intro_paragraph = ?,
                    description = ?, profile_info = ?, is_visible = ?
                WHERE id = ?
                """,
                params + (existing["id"],),
            )
    flash("About section updated!", "success")
    return _dashboard_redirect("about-cms")


@app.route("/admin/about/highlight/save", methods=["POST"])
@admin_required
def save_about_highlight():
    verify_csrf()
    item_id = request.form.get("highlight_id", "").strip()
    title = request.form.get("title", "").strip()
    if not title:
        flash("Highlight title is required.", "error")
        return _dashboard_redirect("about-cms")

    badge = request.form.get("badge_number", "").strip() or "01"
    description = request.form.get("description", "").strip()
    visible = is_checked(request.form, "is_visible")

    with get_db() as db:
        if item_id:
            db.execute(
                """
                UPDATE about_highlights
                SET badge_number = ?, title = ?, description = ?, is_visible = ?
                WHERE id = ?
                """,
                (badge, title, description, visible, parse_int(item_id)),
            )
            flash("About highlight updated!", "success")
        else:
            order = next_sort_order(db, "about_highlights")
            db.insert(
                """
                INSERT INTO about_highlights (badge_number, title, description, sort_order, is_visible)
                VALUES (?, ?, ?, ?, ?)
                """,
                (badge, title, description, order, visible),
            )
            flash("About highlight added!", "success")
    return _dashboard_redirect("about-cms")


@app.route("/admin/about/highlight/<int:item_id>/move", methods=["POST"])
@admin_required
def move_about_highlight(item_id):
    verify_csrf()
    reorder_record("about_highlights", item_id, request.form.get("direction", ""))
    return _dashboard_redirect("about-cms")


@app.route("/admin/about/highlight/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_about_highlight(item_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM about_highlights WHERE id = ?", (item_id,))
    flash("Highlight deleted.", "success")
    return _dashboard_redirect("about-cms")


# ==========================================
# EDUCATION MANAGEMENT
# ==========================================


@app.route("/admin/education/save", methods=["POST"])
@admin_required
def save_education():
    verify_csrf()
    item_id = request.form.get("education_id", "").strip()
    degree = request.form.get("degree", "").strip()
    if not degree:
        flash("Degree name is required.", "error")
        return _dashboard_redirect("education-cms")

    params = (
        request.form.get("marker", "").strip() or "Degree",
        degree,
        request.form.get("institution", "").strip(),
        request.form.get("field_of_study", "").strip(),
        request.form.get("duration", "").strip(),
        request.form.get("cgpa", "").strip(),
        request.form.get("description", "").strip(),
        is_checked(request.form, "is_visible"),
    )

    with get_db() as db:
        if item_id:
            db.execute(
                """
                UPDATE education SET
                    marker = ?, degree = ?, institution = ?, field_of_study = ?,
                    duration = ?, cgpa = ?, description = ?, is_visible = ?
                WHERE id = ?
                """,
                params + (parse_int(item_id),),
            )
            flash("Education entry updated!", "success")
        else:
            order = next_sort_order(db, "education")
            db.insert(
                """
                INSERT INTO education (
                    marker, degree, institution, field_of_study, duration,
                    cgpa, description, sort_order, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params[:7] + (order, params[7]),
            )
            flash("Education entry added!", "success")
    return _dashboard_redirect("education-cms")


@app.route("/admin/education/<int:item_id>/move", methods=["POST"])
@admin_required
def move_education(item_id):
    verify_csrf()
    reorder_record("education", item_id, request.form.get("direction", ""))
    return _dashboard_redirect("education-cms")


@app.route("/admin/education/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_education(item_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM education WHERE id = ?", (item_id,))
    flash("Education entry deleted.", "success")
    return _dashboard_redirect("education-cms")


# ==========================================
# SKILLS & CATEGORIES MANAGEMENT
# ==========================================


@app.route("/admin/skills/category/save", methods=["POST"])
@admin_required
def save_skill_category():
    verify_csrf()
    cat_id = request.form.get("category_id", "").strip()
    name = request.form.get("name", "").strip()
    if not name:
        flash("Category name is required.", "error")
        return _dashboard_redirect("skills-cms")

    badge = request.form.get("badge_number", "").strip() or "01"
    visible = is_checked(request.form, "is_visible")

    with get_db() as db:
        if cat_id:
            db.execute(
                "UPDATE skill_categories SET badge_number = ?, name = ?, is_visible = ? WHERE id = ?",
                (badge, name, visible, parse_int(cat_id)),
            )
            flash("Skill category updated!", "success")
        else:
            order = next_sort_order(db, "skill_categories")
            db.insert(
                "INSERT INTO skill_categories (badge_number, name, sort_order, is_visible) VALUES (?, ?, ?, ?)",
                (badge, name, order, visible),
            )
            flash("Skill category added!", "success")
    return _dashboard_redirect("skills-cms")


@app.route("/admin/skills/category/<int:cat_id>/move", methods=["POST"])
@admin_required
def move_skill_category(cat_id):
    verify_csrf()
    reorder_record("skill_categories", cat_id, request.form.get("direction", ""))
    return _dashboard_redirect("skills-cms")


@app.route("/admin/skills/category/<int:cat_id>/delete", methods=["POST"])
@admin_required
def delete_skill_category(cat_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM skills WHERE category_id = ?", (cat_id,))
        db.execute("DELETE FROM skill_categories WHERE id = ?", (cat_id,))
    flash("Skill category and its skills deleted.", "success")
    return _dashboard_redirect("skills-cms")


@app.route("/admin/skills/item/save", methods=["POST"])
@admin_required
def save_skill_item():
    verify_csrf()
    skill_id = request.form.get("skill_id", "").strip()
    category_id = parse_int(request.form.get("category_id"))
    name = request.form.get("name", "").strip()
    proficiency = request.form.get("proficiency", "").strip()
    icon = request.form.get("icon", "").strip()
    visible = is_checked(request.form, "is_visible")

    if not name or not category_id:
        flash("Skill name and category are required.", "error")
        return _dashboard_redirect("skills-cms")

    with get_db() as db:
        if skill_id:
            db.execute(
                """
                UPDATE skills SET category_id = ?, name = ?, proficiency = ?, icon = ?, is_visible = ?
                WHERE id = ?
                """,
                (category_id, name, proficiency, icon, visible, parse_int(skill_id)),
            )
            flash("Skill updated!", "success")
        else:
            order = next_sort_order(db, "skills", "category_id", category_id)
            db.insert(
                """
                INSERT INTO skills (category_id, name, proficiency, icon, sort_order, is_visible)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (category_id, name, proficiency, icon, order, visible),
            )
            flash("Skill added!", "success")
    return _dashboard_redirect("skills-cms")


@app.route("/admin/skills/item/<int:skill_id>/move", methods=["POST"])
@admin_required
def move_skill_item(skill_id):
    verify_csrf()
    reorder_record("skills", skill_id, request.form.get("direction", ""))
    return _dashboard_redirect("skills-cms")


@app.route("/admin/skills/item/<int:skill_id>/delete", methods=["POST"])
@admin_required
def delete_skill_item(skill_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
    flash("Skill deleted.", "success")
    return _dashboard_redirect("skills-cms")


# ==========================================
# PROJECT MANAGEMENT (PRESERVED + EXTENDED)
# ==========================================


@app.route("/admin/project/save", methods=["POST"])
@admin_required
def save_project():
    verify_csrf()
    project_id = request.form.get("project_id", "").strip()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    tech = request.form.get("tech", "").strip()
    github_url = request.form.get("github_url", "").strip()
    live_url = request.form.get("live_url", "").strip()
    image_url = request.form.get("image_url", "").strip()
    featured = is_checked(request.form, "featured")
    is_visible = is_checked(request.form, "is_visible")

    if not title or not description:
        flash("Project name and description are required.", "error")
        return _dashboard_redirect("projects-cms")

    for label, val in [
        ("GitHub", github_url),
        ("Live Demo", live_url),
        ("Image", image_url),
    ]:
        if val and not val.startswith(("https://", "http://")):
            flash(f"{label} link must be a valid http(s) URL.", "error")
            return _dashboard_redirect("projects-cms")

    image_file_key = ""
    if project_id:
        with get_db() as db:
            old = db.fetchone(
                "SELECT image_file_key FROM projects WHERE id = ?",
                (parse_int(project_id),),
            )
            if old:
                image_file_key = old.get("image_file_key") or ""

    if is_checked(request.form, "remove_project_image") and image_file_key:
        delete_media_file(image_file_key)
        image_file_key = ""

    uploaded = request.files.get("image_file")
    if uploaded and uploaded.filename:
        try:
            new_key, *_ = save_uploaded_media(uploaded, allowed_kind="image")
            if image_file_key:
                delete_media_file(image_file_key)
            image_file_key = new_key
        except ValueError as exc:
            flash(str(exc), "error")
            return _dashboard_redirect("projects-cms")

    with get_db() as db:
        if project_id:
            db.execute(
                """
                UPDATE projects SET
                    title = ?, description = ?, tech = ?,
                    github_url = ?, live_url = ?, image_url = ?,
                    featured = ?, image_file_key = ?, is_visible = ?
                WHERE id = ?
                """,
                (
                    title,
                    description,
                    tech,
                    github_url,
                    live_url,
                    image_url,
                    featured,
                    image_file_key,
                    is_visible,
                    parse_int(project_id),
                ),
            )
            flash("Project updated successfully!", "success")
        else:
            order = next_sort_order(db, "projects")
            db.insert(
                """
                INSERT INTO projects (
                    title, description, tech, github_url, live_url, image_url,
                    featured, image_file_key, sort_order, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    description,
                    tech,
                    github_url,
                    live_url,
                    image_url,
                    featured,
                    image_file_key,
                    order,
                    is_visible,
                ),
            )
            flash("New project added successfully!", "success")

    return _dashboard_redirect("projects-cms")


@app.route("/admin/project/<int:project_id>/move", methods=["POST"])
@admin_required
def move_project(project_id):
    verify_csrf()
    reorder_record("projects", project_id, request.form.get("direction", ""))
    return _dashboard_redirect("projects-cms")


@app.route("/admin/project/<int:project_id>/delete", methods=["POST"])
@admin_required
def delete_project(project_id):
    verify_csrf()
    with get_db() as db:
        row = db.fetchone("SELECT image_file_key FROM projects WHERE id = ?", (project_id,))
        key = row.get("image_file_key") if row else ""
        db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    if key:
        delete_media_file(key)
    flash("Project deleted.", "success")
    return _dashboard_redirect("projects-cms")


# ==========================================
# EXPERIENCE MANAGEMENT
# ==========================================


@app.route("/admin/experience/save", methods=["POST"])
@admin_required
def save_experience():
    verify_csrf()
    item_id = request.form.get("experience_id", "").strip()
    organization = request.form.get("organization", "").strip()
    designation = request.form.get("designation", "").strip()
    if not organization or not designation:
        flash("Organization and designation are required.", "error")
        return _dashboard_redirect("experience-cms")

    params = (
        organization,
        designation,
        request.form.get("duration", "").strip(),
        request.form.get("description", "").strip(),
        is_checked(request.form, "is_visible"),
    )
    with get_db() as db:
        if item_id:
            db.execute(
                """
                UPDATE experience SET
                    organization = ?, designation = ?, duration = ?, description = ?, is_visible = ?
                WHERE id = ?
                """,
                params + (parse_int(item_id),),
            )
            flash("Experience updated!", "success")
        else:
            order = next_sort_order(db, "experience")
            db.insert(
                """
                INSERT INTO experience (
                    organization, designation, duration, description, sort_order, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                params[:4] + (order, params[4]),
            )
            flash("Experience added!", "success")
    return _dashboard_redirect("experience-cms")


@app.route("/admin/experience/<int:item_id>/move", methods=["POST"])
@admin_required
def move_experience(item_id):
    verify_csrf()
    reorder_record("experience", item_id, request.form.get("direction", ""))
    return _dashboard_redirect("experience-cms")


@app.route("/admin/experience/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_experience(item_id):
    verify_csrf()
    with get_db() as db:
        db.execute("DELETE FROM experience WHERE id = ?", (item_id,))
    flash("Experience deleted.", "success")
    return _dashboard_redirect("experience-cms")


# ==========================================
# RESUME MANAGEMENT
# ==========================================


@app.route("/admin/resume/upload", methods=["POST"])
@admin_required
def upload_resume():
    verify_csrf()
    title = request.form.get("title", "").strip() or "Portfolio Resume"
    replace_existing = is_checked(request.form, "replace_existing")
    uploaded = request.files.get("resume_file")

    try:
        storage_key, safe_name, _, file_size, _ = save_uploaded_media(uploaded, allowed_kind="pdf")
    except ValueError as exc:
        flash(str(exc), "error")
        return _dashboard_redirect("resume-cms")

    old_keys_to_delete = []
    with get_db() as db:
        prev = db.fetchone("SELECT * FROM resumes WHERE is_active = 1 ORDER BY id DESC LIMIT 1")
        eyebrow = prev["section_eyebrow"] if prev else "MY RESUME"
        heading = prev["section_heading"] if prev else "Interested in my journey?"
        desc = prev["section_description"] if prev else (
            "Explore my education, technical skills and project experience in my resume."
        )
        view_btn = prev["button_view_text"] if prev else "View Resume ↗"
        dl_btn = prev["button_download_text"] if prev else "Download Resume ↓"

        if replace_existing:
            rows = db.fetchall("SELECT id, storage_key FROM resumes")
            old_keys_to_delete = [r["storage_key"] for r in rows]
            db.execute("DELETE FROM resumes")
        else:
            db.execute("UPDATE resumes SET is_active = 0")

        db.insert(
            """
            INSERT INTO resumes (
                title, original_filename, storage_key, file_size, is_active,
                section_eyebrow, section_heading, section_description,
                button_view_text, button_download_text, uploaded_at
            ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (title, safe_name, storage_key, file_size, eyebrow, heading, desc, view_btn, dl_btn, now_iso()),
        )

    for old_key in old_keys_to_delete:
        delete_media_file(old_key)

    flash("New resume uploaded and set as active!", "success")
    return _dashboard_redirect("resume-cms")


@app.route("/admin/resume/settings", methods=["POST"])
@admin_required
def save_resume_settings():
    verify_csrf()
    eyebrow = request.form.get("section_eyebrow", "").strip() or "MY RESUME"
    heading = request.form.get("section_heading", "").strip() or "Interested in my journey?"
    description = request.form.get("section_description", "").strip()
    view_btn = request.form.get("button_view_text", "").strip() or "View Resume ↗"
    dl_btn = request.form.get("button_download_text", "").strip() or "Download Resume ↓"

    with get_db() as db:
        db.execute(
            """
            UPDATE resumes SET
                section_eyebrow = ?, section_heading = ?, section_description = ?,
                button_view_text = ?, button_download_text = ?
            """,
            (eyebrow, heading, description, view_btn, dl_btn),
        )
    flash("Resume section text & button labels updated!", "success")
    return _dashboard_redirect("resume-cms")


@app.route("/admin/resume/<int:resume_id>/activate", methods=["POST"])
@admin_required
def activate_resume(resume_id):
    verify_csrf()
    with get_db() as db:
        target = db.fetchone("SELECT id FROM resumes WHERE id = ?", (resume_id,))
        if target:
            db.execute("UPDATE resumes SET is_active = 0")
            db.execute("UPDATE resumes SET is_active = 1 WHERE id = ?", (resume_id,))
            flash("Active resume switched!", "success")
    return _dashboard_redirect("resume-cms")


@app.route("/admin/resume/<int:resume_id>/preview")
@admin_required
def admin_preview_resume(resume_id):
    with get_db() as db:
        row = db.fetchone("SELECT * FROM resumes WHERE id = ?", (resume_id,))
    if not row:
        abort(404)
    media = get_media_file(row["storage_key"], public_only=False)
    if not media:
        abort(404)
    return _serve_binary_response(media, disposition="inline", no_cache=True)


@app.route("/admin/resume/<int:resume_id>/download")
@admin_required
def admin_download_resume(resume_id):
    with get_db() as db:
        row = db.fetchone("SELECT * FROM resumes WHERE id = ?", (resume_id,))
    if not row:
        abort(404)
    media = get_media_file(row["storage_key"], public_only=False)
    if not media:
        abort(404)
    return _serve_binary_response(media, disposition="attachment", no_cache=True)


@app.route("/admin/resume/<int:resume_id>/delete", methods=["POST"])
@admin_required
def delete_resume(resume_id):
    verify_csrf()
    with get_db() as db:
        row = db.fetchone("SELECT * FROM resumes WHERE id = ?", (resume_id,))
        if not row:
            return _dashboard_redirect("resume-cms")
        was_active = bool(row["is_active"])
        key = row["storage_key"]
        db.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))
        if was_active:
            fallback = db.fetchone("SELECT id FROM resumes ORDER BY id DESC LIMIT 1")
            if fallback:
                db.execute("UPDATE resumes SET is_active = 1 WHERE id = ?", (fallback["id"],))
    delete_media_file(key)
    flash("Resume deleted.", "success")
    return _dashboard_redirect("resume-cms")


# ==========================================
# CERTIFICATIONS MANAGEMENT
# ==========================================


@app.route("/admin/certification/save", methods=["POST"])
@admin_required
def save_certification():
    verify_csrf()
    item_id = request.form.get("certification_id", "").strip()
    title = request.form.get("title", "").strip()
    if not title:
        flash("Certification title is required.", "error")
        return _dashboard_redirect("certifications-cms")

    credential_url = request.form.get("credential_url", "").strip()
    if not is_valid_link(credential_url, allow_anchor=False, allow_mailto=False):
        flash("Credential URL must be a valid http(s) link.", "error")
        return _dashboard_redirect("certifications-cms")

    file_key = ""
    file_type = ""
    if item_id:
        with get_db() as db:
            old = db.fetchone(
                "SELECT file_key, file_type FROM certifications WHERE id = ?",
                (parse_int(item_id),),
            )
            if old:
                file_key = old.get("file_key") or ""
                file_type = old.get("file_type") or ""

    if is_checked(request.form, "remove_certificate_file") and file_key:
        delete_media_file(file_key)
        file_key = ""
        file_type = ""

    uploaded = request.files.get("certificate_file")
    if uploaded and uploaded.filename:
        try:
            new_key, _, _, _, detected_kind = save_uploaded_media(uploaded, allowed_kind="any")
            if file_key:
                delete_media_file(file_key)
            file_key = new_key
            file_type = detected_kind
        except ValueError as exc:
            flash(str(exc), "error")
            return _dashboard_redirect("certifications-cms")

    params = (
        title,
        request.form.get("issuer", "").strip(),
        request.form.get("issue_date", "").strip(),
        credential_url,
        file_key,
        file_type,
        is_checked(request.form, "is_visible"),
    )

    with get_db() as db:
        if item_id:
            db.execute(
                """
                UPDATE certifications SET
                    title = ?, issuer = ?, issue_date = ?, credential_url = ?,
                    file_key = ?, file_type = ?, is_visible = ?
                WHERE id = ?
                """,
                params + (parse_int(item_id),),
            )
            flash("Certification updated!", "success")
        else:
            order = next_sort_order(db, "certifications")
            db.insert(
                """
                INSERT INTO certifications (
                    title, issuer, issue_date, credential_url, file_key, file_type, sort_order, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params[:6] + (order, params[6]),
            )
            flash("Certification added!", "success")
    return _dashboard_redirect("certifications-cms")


@app.route("/admin/certification/<int:item_id>/move", methods=["POST"])
@admin_required
def move_certification(item_id):
    verify_csrf()
    reorder_record("certifications", item_id, request.form.get("direction", ""))
    return _dashboard_redirect("certifications-cms")


@app.route("/admin/certification/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_certification(item_id):
    verify_csrf()
    with get_db() as db:
        row = db.fetchone("SELECT file_key FROM certifications WHERE id = ?", (item_id,))
        key = row.get("file_key") if row else ""
        db.execute("DELETE FROM certifications WHERE id = ?", (item_id,))
    if key:
        delete_media_file(key)
    flash("Certification deleted.", "success")
    return _dashboard_redirect("certifications-cms")


# ==========================================
# CONTACT & FOOTER MANAGEMENT
# ==========================================


@app.route("/admin/contact/save", methods=["POST"])
@admin_required
def save_contact():
    verify_csrf()
    github_url = request.form.get("github_url", "").strip()
    linkedin_url = request.form.get("linkedin_url", "").strip()
    if not is_valid_link(github_url, allow_anchor=False, allow_mailto=False) or not is_valid_link(
        linkedin_url, allow_anchor=False, allow_mailto=False
    ):
        flash("GitHub and LinkedIn URLs must be valid http(s) links.", "error")
        return _dashboard_redirect("contact-cms")

    labels = request.form.getlist("other_label[]")
    urls = request.form.getlist("other_url[]")
    subtitles = request.form.getlist("other_subtitle[]")
    other_links = []
    for lbl, url_val, sub in zip(labels, urls, subtitles):
        lbl_clean = lbl.strip()
        url_clean = url_val.strip()
        sub_clean = sub.strip()
        if lbl_clean and url_clean:
            if not is_valid_link(url_clean, allow_anchor=False, allow_mailto=True, allow_tel=True):
                flash(f"Invalid URL for social link '{lbl_clean}'.", "error")
                return _dashboard_redirect("contact-cms")
            other_links.append({"label": lbl_clean, "url": url_clean, "subtitle": sub_clean})

    with get_db() as db:
        row = db.fetchone("SELECT id FROM contact ORDER BY id ASC LIMIT 1")
        params = (
            request.form.get("eyebrow", "").strip() or "LET'S CONNECT",
            request.form.get("heading", "").strip() or "Contact Me",
            request.form.get("subheading", "").strip(),
            request.form.get("email", "").strip(),
            request.form.get("phone", "").strip(),
            request.form.get("location", "").strip(),
            github_url,
            linkedin_url,
            json.dumps(other_links),
            is_checked(request.form, "is_visible"),
        )
        if row:
            db.execute(
                """
                UPDATE contact SET
                    eyebrow = ?, heading = ?, subheading = ?, email = ?, phone = ?,
                    location = ?, github_url = ?, linkedin_url = ?,
                    other_links_json = ?, is_visible = ?
                WHERE id = ?
                """,
                params + (row["id"],),
            )
    flash("Contact section updated!", "success")
    return _dashboard_redirect("contact-cms")


@app.route("/admin/footer/save", methods=["POST"])
@admin_required
def save_footer():
    verify_csrf()
    labels = request.form.getlist("footer_social_label[]")
    urls = request.form.getlist("footer_social_url[]")
    social_links = []
    for lbl, url_val in zip(labels, urls):
        lbl_clean = lbl.strip()
        url_clean = url_val.strip()
        if lbl_clean and url_clean:
            if not is_valid_link(url_clean, allow_anchor=False, allow_mailto=True, allow_tel=True):
                flash(f"Invalid URL for footer link '{lbl_clean}'.", "error")
                return _dashboard_redirect("contact-cms")
            social_links.append({"label": lbl_clean, "url": url_clean})

    with get_db() as db:
        row = db.fetchone("SELECT id FROM footer ORDER BY id ASC LIMIT 1")
        params = (
            request.form.get("brand_description", "").strip(),
            request.form.get("copyright_text", "").strip(),
            is_checked(request.form, "show_brand"),
            is_checked(request.form, "show_quick_links"),
            is_checked(request.form, "show_connect"),
            is_checked(request.form, "show_copyright"),
            is_checked(request.form, "show_back_to_top"),
            json.dumps(social_links),
        )
        if row:
            db.execute(
                """
                UPDATE footer SET
                    brand_description = ?, copyright_text = ?,
                    show_brand = ?, show_quick_links = ?, show_connect = ?,
                    show_copyright = ?, show_back_to_top = ?,
                    social_links_json = ?
                WHERE id = ?
                """,
                params + (row["id"],),
            )
    flash("Footer settings updated!", "success")
    return _dashboard_redirect("contact-cms")


# ==========================================
# ERROR HANDLERS
# ==========================================


@app.errorhandler(400)
def bad_request(error):
    return str(error.description), 400


@app.errorhandler(413)
def file_too_large(_error):
    flash("Uploaded file exceeds the 10 MB size limit.", "error")
    return redirect(request.referrer or url_for("admin_dashboard"))


# ==========================================
# START APPLICATION
# ==========================================

init_db()
seed_defaults()


if __name__ == "__main__":
    app.run(debug=False)
