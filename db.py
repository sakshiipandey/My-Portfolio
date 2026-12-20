import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SQLITE_PATH = BASE_DIR / "portfolio.db"


def get_database_url():
    """Return configured Postgres DATABASE_URL if set, otherwise empty string."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def is_postgres():
    """Return True when configured to use PostgreSQL via DATABASE_URL."""
    url = get_database_url()
    return url.startswith("postgresql://")


def get_sqlite_path():
    """Return resolved Path for local SQLite database."""
    path = Path(os.environ.get("DATABASE_PATH", str(DEFAULT_SQLITE_PATH)))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _adapt_query(sql):
    """Convert SQLite '?' placeholders to '%s' when using PostgreSQL."""
    if is_postgres():
        return sql.replace("?", "%s")
    return sql


class DatabaseSession:
    """Thin database wrapper providing uniform row-dict queries across SQLite and PostgreSQL."""

    def __init__(self, conn, postgres=False):
        self.conn = conn
        self.postgres = postgres

    def execute(self, sql, params=()):
        adapted = _adapt_query(sql)
        cur = self.conn.cursor()
        cur.execute(adapted, params)
        return cur

    def fetchone(self, sql, params=()):
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self, sql, params=()):
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]

    def insert(self, sql, params=()):
        if self.postgres:
            adapted = _adapt_query(sql).rstrip().rstrip(";") + " RETURNING id"
            cur = self.conn.cursor()
            cur.execute(adapted, params)
            row = cur.fetchone()
            return row["id"] if row else None
        cur = self.execute(sql, params)
        return cur.lastrowid


@contextmanager
def get_db():
    """Yield an auto-committing DatabaseSession for SQLite or PostgreSQL."""
    if is_postgres():
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(get_database_url(), row_factory=dict_row)
        session = DatabaseSession(conn, postgres=True)
        try:
            yield session
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(get_sqlite_path())
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        session = DatabaseSession(conn, postgres=False)
        try:
            yield session
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _pk_col():
    return "SERIAL PRIMARY KEY" if is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"


def _blob_col():
    return "BYTEA" if is_postgres() else "BLOB"


def _existing_columns(db, table_name):
    if is_postgres():
        rows = db.fetchall(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (table_name,),
        )
        return {r["column_name"] for r in rows}
    rows = db.fetchall(f"PRAGMA table_info({table_name})")
    return {r["name"] for r in rows}


def _ensure_column(db, table_name, column_name, column_def):
    if column_name not in _existing_columns(db, table_name):
        db.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def init_db():
    """Create all CMS tables if missing and migrate existing tables safely."""
    pk = _pk_col()
    blob = _blob_col()

    with get_db() as db:
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS media_files (
                id {pk},
                storage_key TEXT UNIQUE NOT NULL,
                original_filename TEXT NOT NULL,
                content_type TEXT NOT NULL,
                data {blob} NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS site_settings (
                id {pk},
                site_title TEXT NOT NULL,
                meta_author TEXT NOT NULL,
                meta_description TEXT NOT NULL,
                theme_color TEXT NOT NULL DEFAULT '#090b10',
                brand_text TEXT NOT NULL DEFAULT 'Sakshi',
                brand_accent TEXT NOT NULL DEFAULT '.',
                show_home INTEGER NOT NULL DEFAULT 1,
                show_about INTEGER NOT NULL DEFAULT 1,
                show_education INTEGER NOT NULL DEFAULT 1,
                show_skills INTEGER NOT NULL DEFAULT 1,
                show_projects INTEGER NOT NULL DEFAULT 1,
                show_experience INTEGER NOT NULL DEFAULT 1,
                show_resume INTEGER NOT NULL DEFAULT 1,
                show_certifications INTEGER NOT NULL DEFAULT 1,
                show_contact INTEGER NOT NULL DEFAULT 1,
                show_footer INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS profile (
                id {pk},
                name TEXT NOT NULL,
                eyebrow TEXT NOT NULL DEFAULT '',
                headline_prefix TEXT NOT NULL DEFAULT '',
                headline_accent TEXT NOT NULL DEFAULT '',
                headline_suffix TEXT NOT NULL DEFAULT '',
                hero_description TEXT NOT NULL DEFAULT '',
                cta_primary_text TEXT NOT NULL DEFAULT '',
                cta_primary_url TEXT NOT NULL DEFAULT '#projects',
                cta_secondary_text TEXT NOT NULL DEFAULT '',
                cta_secondary_url TEXT NOT NULL DEFAULT '',
                profile_image_key TEXT NOT NULL DEFAULT '',
                profile_image_url TEXT NOT NULL DEFAULT '',
                profile_eyebrow TEXT NOT NULL DEFAULT '',
                profile_subtitle TEXT NOT NULL DEFAULT '',
                detail_1_label TEXT NOT NULL DEFAULT '',
                detail_1_value TEXT NOT NULL DEFAULT '',
                detail_2_label TEXT NOT NULL DEFAULT '',
                detail_2_value TEXT NOT NULL DEFAULT '',
                detail_3_label TEXT NOT NULL DEFAULT '',
                detail_3_value TEXT NOT NULL DEFAULT '',
                stat_1_value TEXT NOT NULL DEFAULT '',
                stat_1_label TEXT NOT NULL DEFAULT '',
                stat_2_value TEXT NOT NULL DEFAULT '',
                stat_2_label TEXT NOT NULL DEFAULT '',
                stat_3_value TEXT NOT NULL DEFAULT '',
                stat_3_label TEXT NOT NULL DEFAULT '',
                show_eyebrow INTEGER NOT NULL DEFAULT 1,
                show_description INTEGER NOT NULL DEFAULT 1,
                show_cta_primary INTEGER NOT NULL DEFAULT 1,
                show_cta_secondary INTEGER NOT NULL DEFAULT 1,
                show_socials INTEGER NOT NULL DEFAULT 1,
                show_profile_card INTEGER NOT NULL DEFAULT 1,
                show_profile_photo INTEGER NOT NULL DEFAULT 1,
                show_stats INTEGER NOT NULL DEFAULT 0
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS about (
                id {pk},
                eyebrow TEXT NOT NULL DEFAULT '',
                heading TEXT NOT NULL DEFAULT '',
                subheading TEXT NOT NULL DEFAULT '',
                intro_paragraph TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                profile_info TEXT NOT NULL DEFAULT '',
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS about_highlights (
                id {pk},
                badge_number TEXT NOT NULL DEFAULT '01',
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS education (
                id {pk},
                marker TEXT NOT NULL DEFAULT 'Degree',
                degree TEXT NOT NULL,
                institution TEXT NOT NULL DEFAULT '',
                field_of_study TEXT NOT NULL DEFAULT '',
                duration TEXT NOT NULL DEFAULT '',
                cgpa TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS skill_categories (
                id {pk},
                badge_number TEXT NOT NULL DEFAULT '01',
                name TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS skills (
                id {pk},
                category_id INTEGER NOT NULL REFERENCES skill_categories(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                proficiency TEXT NOT NULL DEFAULT '',
                icon TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS projects (
                id {pk},
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                tech TEXT DEFAULT '',
                github_url TEXT DEFAULT '',
                live_url TEXT DEFAULT '',
                image_url TEXT DEFAULT '',
                featured INTEGER DEFAULT 0,
                image_file_key TEXT DEFAULT '',
                sort_order INTEGER DEFAULT 0,
                is_visible INTEGER DEFAULT 1
            )
        """)
        _ensure_column(db, "projects", "image_file_key", "TEXT DEFAULT ''")
        _ensure_column(db, "projects", "sort_order", "INTEGER DEFAULT 0")
        _ensure_column(db, "projects", "is_visible", "INTEGER DEFAULT 1")

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS experience (
                id {pk},
                organization TEXT NOT NULL,
                designation TEXT NOT NULL,
                duration TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS resumes (
                id {pk},
                title TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                storage_key TEXT NOT NULL,
                file_size INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 0,
                section_eyebrow TEXT NOT NULL DEFAULT 'MY RESUME',
                section_heading TEXT NOT NULL DEFAULT 'Interested in my journey?',
                section_description TEXT NOT NULL DEFAULT '',
                button_view_text TEXT NOT NULL DEFAULT 'View Resume ↗',
                button_download_text TEXT NOT NULL DEFAULT 'Download Resume ↓',
                uploaded_at TEXT NOT NULL
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS certifications (
                id {pk},
                title TEXT NOT NULL,
                issuer TEXT NOT NULL DEFAULT '',
                issue_date TEXT NOT NULL DEFAULT '',
                credential_url TEXT NOT NULL DEFAULT '',
                file_key TEXT NOT NULL DEFAULT '',
                file_type TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS contact (
                id {pk},
                eyebrow TEXT NOT NULL DEFAULT 'LET''S CONNECT',
                heading TEXT NOT NULL DEFAULT 'Contact Me',
                subheading TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                github_url TEXT NOT NULL DEFAULT '',
                linkedin_url TEXT NOT NULL DEFAULT '',
                other_links_json TEXT NOT NULL DEFAULT '[]',
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS navigation (
                id {pk},
                label TEXT NOT NULL,
                href TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_visible INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execute(f"""
            CREATE TABLE IF NOT EXISTS footer (
                id {pk},
                brand_description TEXT NOT NULL DEFAULT '',
                copyright_text TEXT NOT NULL DEFAULT '',
                show_brand INTEGER NOT NULL DEFAULT 1,
                show_quick_links INTEGER NOT NULL DEFAULT 1,
                show_connect INTEGER NOT NULL DEFAULT 1,
                show_copyright INTEGER NOT NULL DEFAULT 1,
                show_back_to_top INTEGER NOT NULL DEFAULT 1,
                social_links_json TEXT NOT NULL DEFAULT '[]'
            )
        """)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _seed_file(db, file_path, content_type):
    """Store a repository static asset into media_files and return its storage_key."""
    if not file_path.exists():
        return ""
    data = file_path.read_bytes()
    storage_key = f"{uuid.uuid4().hex}_{file_path.name}"
    db.insert(
        """
        INSERT INTO media_files (
            storage_key, original_filename, content_type, data, size_bytes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (storage_key, file_path.name, content_type, data, len(data), _now_iso()),
    )
    return storage_key


def seed_defaults():
    """Populate initial CMS tables non-destructively when empty."""
    with get_db() as db:
        if db.fetchone("SELECT COUNT(*) AS cnt FROM site_settings")["cnt"] == 0:
            db.insert(
                """
                INSERT INTO site_settings (
                    site_title, meta_author, meta_description, theme_color,
                    brand_text, brand_accent
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "Sakshi Pandey | Data Science & Machine Learning",
                    "Sakshi Pandey",
                    "Sakshi Pandey's portfolio in Data Science, Machine Learning and Artificial Intelligence.",
                    "#090b10",
                    "Sakshi",
                    ".",
                ),
            )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM profile")["cnt"] == 0:
            profile_img_path = BASE_DIR / "static" / "images" / "profile.jpeg"
            profile_key = _seed_file(db, profile_img_path, "image/jpeg")
            db.insert(
                """
                INSERT INTO profile (
                    name, eyebrow, headline_prefix, headline_accent, headline_suffix,
                    hero_description, cta_primary_text, cta_primary_url,
                    cta_secondary_text, cta_secondary_url,
                    profile_image_key, profile_image_url,
                    profile_eyebrow, profile_subtitle,
                    detail_1_label, detail_1_value,
                    detail_2_label, detail_2_value,
                    detail_3_label, detail_3_value,
                    stat_1_value, stat_1_label,
                    stat_2_value, stat_2_label,
                    stat_3_value, stat_3_label,
                    show_stats
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Sakshi Pandey",
                    "HELLO, I'M SAKSHI PANDEY",
                    "Data Science &",
                    "Machine Learning",
                    "Enthusiast",
                    (
                        "I'm a Computer Science Engineering student interested in "
                        "Data Science, Machine Learning and Artificial Intelligence. "
                        "I enjoy building data-driven applications and exploring "
                        "practical solutions to real-world problems."
                    ),
                    "Explore My Work ↗",
                    "#projects",
                    "View Resume",
                    "",
                    profile_key,
                    "",
                    "COMPUTER SCIENCE",
                    "Data Science & Machine Learning",
                    "Programming",
                    "Python · Java",
                    "Areas of Interest",
                    "AI · ML · Data Science",
                    "Current Focus",
                    "Learning through Projects",
                    "7+",
                    "ML & AI Projects",
                    "2028",
                    "B.Tech CSE",
                    "100%",
                    "Hands-on Learning",
                    0,
                ),
            )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM about")["cnt"] == 0:
            db.insert(
                """
                INSERT INTO about (
                    eyebrow, heading, subheading, intro_paragraph, description, profile_info, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "GET TO KNOW ME",
                    "About Me",
                    "My background, interests and the areas I'm exploring.",
                    (
                        "I am a third-year Computer Science Engineering student "
                        "with a strong interest in Data Science, Machine Learning "
                        "and Artificial Intelligence."
                    ),
                    (
                        "I enjoy working with data, understanding algorithms and building "
                        "applications that apply machine learning techniques to practical problems.\n\n"
                        "Through personal projects, I am developing my programming, analytical "
                        "thinking and problem-solving skills while continuously exploring new technologies."
                    ),
                    "",
                    1,
                ),
            )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM about_highlights")["cnt"] == 0:
            highlights = [
                ("01", "Data Science", "Analysing data, preprocessing datasets and discovering useful patterns.", 1),
                ("02", "Machine Learning", "Building and evaluating predictive models using data.", 2),
                ("03", "Artificial Intelligence", "Exploring AI, neural networks and intelligent solutions to real-world problems.", 3),
            ]
            for badge, title, desc, order in highlights:
                db.insert(
                    """
                    INSERT INTO about_highlights (badge_number, title, description, sort_order, is_visible)
                    VALUES (?, ?, ?, ?, 1)
                    """,
                    (badge, title, desc, order),
                )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM education")["cnt"] == 0:
            db.insert(
                """
                INSERT INTO education (
                    marker, degree, institution, field_of_study, duration, cgpa, description, sort_order, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    "B.Tech",
                    "Bachelor of Technology",
                    "",
                    "Computer Science and Engineering",
                    "2024 – 2028",
                    "",
                    (
                        "Currently pursuing undergraduate studies with a focus "
                        "on programming, data science, machine learning and "
                        "artificial intelligence."
                    ),
                    1,
                ),
            )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM skill_categories")["cnt"] == 0:
            categories = [
                ("01", "Programming", ["Python", "Java", "SQL"]),
                ("02", "Data Science", ["NumPy", "Pandas", "Data Analysis", "Visualization"]),
                ("03", "Machine Learning", ["Scikit-learn", "Classification", "Model Evaluation", "XGBoost"]),
                ("04", "AI & Deep Learning", ["NLP", "Neural Networks", "LLMs"]),
                ("05", "Web Technologies", ["HTML", "CSS", "JavaScript", "Flask"]),
                ("06", "Tools & Technologies", ["Git", "GitHub", "Jupyter Notebook", "VS Code"]),
            ]
            for cat_idx, (badge, cat_name, items) in enumerate(categories, start=1):
                cat_id = db.insert(
                    """
                    INSERT INTO skill_categories (badge_number, name, sort_order, is_visible)
                    VALUES (?, ?, ?, 1)
                    """,
                    (badge, cat_name, cat_idx),
                )
                for skill_idx, skill_name in enumerate(items, start=1):
                    db.insert(
                        """
                        INSERT INTO skills (category_id, name, proficiency, icon, sort_order, is_visible)
                        VALUES (?, ?, '', '', ?, 1)
                        """,
                        (cat_id, skill_name, skill_idx),
                    )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM projects")["cnt"] == 0:
            default_projects = [
                (
                    "Anomalous User Detection",
                    "Detects unusual user activity using machine learning and login behavior analysis.",
                    "Python, XGBoost, Flask, Scikit-learn",
                    "https://github.com/sakshiipandey/anomalous-user-detection",
                    "",
                    "",
                    0,
                    1,
                ),
                (
                    "Zepto Support Assistant",
                    "An AI support assistant using RAG to retrieve information from support documents.",
                    "Python, RAG, LLMs, ChromaDB",
                    "https://github.com/sakshiipandey/zepto-support-assistant",
                    "",
                    "",
                    0,
                    2,
                ),
                (
                    "Heart Disease Prediction",
                    "A machine learning project for predicting heart disease using health-related features.",
                    "Python, Pandas, Machine Learning",
                    "https://github.com/sakshiipandey",
                    "",
                    "",
                    0,
                    3,
                ),
                (
                    "Plant Disease Detection",
                    "Detects plant diseases using image processing and deep learning techniques.",
                    "Python, Deep Learning, Image Processing",
                    "https://github.com/sakshiipandey",
                    "",
                    "",
                    0,
                    4,
                ),
                (
                    "AI Text Summarizer",
                    "Summarizes text using natural language processing techniques.",
                    "Python, NLP, Transformers",
                    "https://github.com/sakshiipandey",
                    "",
                    "",
                    0,
                    5,
                ),
                (
                    "Snake Game with Reinforcement Learning",
                    "A Snake game project exploring reinforcement learning and reward-based learning.",
                    "Python, Reinforcement Learning",
                    "https://github.com/sakshiipandey",
                    "",
                    "",
                    0,
                    6,
                ),
            ]
            for proj in default_projects:
                db.insert(
                    """
                    INSERT INTO projects (
                        title, description, tech, github_url, live_url, image_url,
                        featured, image_file_key, sort_order, is_visible
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, 1)
                    """,
                    proj,
                )
        else:
            # Ensure existing projects stay visible and ordered cleanly
            db.execute("UPDATE projects SET is_visible = 1 WHERE is_visible IS NULL")
            db.execute("UPDATE projects SET sort_order = id WHERE sort_order IS NULL OR sort_order = 0")

        if db.fetchone("SELECT COUNT(*) AS cnt FROM resumes")["cnt"] == 0:
            resume_path = BASE_DIR / "static" / "documents" / "resume.pdf"
            resume_key = _seed_file(db, resume_path, "application/pdf")
            file_size = resume_path.stat().st_size if resume_path.exists() else 0
            if resume_key:
                db.insert(
                    """
                    INSERT INTO resumes (
                        title, original_filename, storage_key, file_size, is_active,
                        section_eyebrow, section_heading, section_description,
                        button_view_text, button_download_text, uploaded_at
                    ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "Sakshi Pandey Resume",
                        "resume.pdf",
                        resume_key,
                        file_size,
                        "MY RESUME",
                        "Interested in my journey?",
                        "Explore my education, technical skills and project experience in my resume.",
                        "View Resume ↗",
                        "Download Resume ↓",
                        _now_iso(),
                    ),
                )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM contact")["cnt"] == 0:
            db.insert(
                """
                INSERT INTO contact (
                    eyebrow, heading, subheading, email, phone, location,
                    github_url, linkedin_url, other_links_json, is_visible
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    "LET'S CONNECT",
                    "Contact Me",
                    "Feel free to connect with me about projects and opportunities.",
                    "16sakshy@gmail.com",
                    "",
                    "",
                    "https://github.com/sakshiipandey",
                    "https://linkedin.com/in/sakshi-pandey-a6077735b",
                    json.dumps([]),
                ),
            )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM navigation")["cnt"] == 0:
            nav_items = [
                ("Home", "#home", 1, 1),
                ("About", "#about", 2, 1),
                ("Education", "#education", 3, 1),
                ("Skills", "#skills", 4, 1),
                ("Projects", "#projects", 5, 1),
                ("Experience", "#experience", 6, 0),
                ("Certifications", "#certifications", 7, 0),
                ("Resume", "#resume", 8, 1),
                ("Contact", "#contact", 9, 1),
            ]
            for label, href, order, vis in nav_items:
                db.insert(
                    """
                    INSERT INTO navigation (label, href, sort_order, is_visible)
                    VALUES (?, ?, ?, ?)
                    """,
                    (label, href, order, vis),
                )

        if db.fetchone("SELECT COUNT(*) AS cnt FROM footer")["cnt"] == 0:
            db.insert(
                """
                INSERT INTO footer (
                    brand_description, copyright_text,
                    show_brand, show_quick_links, show_connect, show_copyright, show_back_to_top,
                    social_links_json
                ) VALUES (?, ?, 1, 1, 1, 1, 1, ?)
                """,
                (
                    "Exploring data. Building solutions. Learning something new every day.",
                    "Sakshi Pandey. All rights reserved.",
                    json.dumps([]),
                ),
            )
