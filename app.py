"""
Портфолио Дмитрия Степанова — Flask-приложение.

Запуск из корня проекта:
    python app.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import smtplib
import ssl
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from logging.handlers import RotatingFileHandler
from pathlib import Path
from io import BytesIO
from zipfile import BadZipFile
from zoneinfo import ZoneInfo

import requests
import click
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import func, or_
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    send_file,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix

from assistant.answer import MAX_MESSAGE_LEN, answer_question
from assistant.rate_limit import SlidingWindowLimiter, limiter
from cases import FILTERS, get_all_cases, get_case
from project_demos import all_demos, get_demo
from portfolio_showcase import catalog_with_showcases
from clinical_guidelines import (
    GUIDELINE_SPECIALTIES,
    GuidelineValidationError,
    OFFICIAL_SOURCES,
    fetch_minzdrav_page,
    public_guidelines_query,
    sync_guidelines_registry,
    sync_minzdrav,
    upsert_guideline,
)
from config import BASE_DIR, get_config
from docx_reader import read_docx_blocks
from editorial import (
    CONTENT_TYPE_LABELS,
    STATUS_LABELS,
    apply_article_form,
    ensure_editorial_seed,
    published_articles,
    recommended_for_case,
    related_articles,
    sources_as_text,
)
from editorial_workshop import EDITORIAL_SOURCES, EDITORIAL_STEPS
from extensions import csrf, db, login_manager
from forms import TOPIC_CHOICES, ArticleForm, InquiryForm, LoginForm
from inquiry_autoreply import send_price_auto_reply
from inquiry_spam import content_spam_reason
from payments_robokassa import (
    create_refund,
    enabled as robokassa_enabled,
    payment_form,
    refund_state,
    valid_result_signature,
    valid_success_signature,
)
from products import PRODUCTS, PRODUCTS_BY_SLUG
from order_automation import (
    CheckoutConflict, INITIAL_PAYMENT_STATES, NOTICE_LABELS, ORDER_LABELS,
    checkout_request_key, config_for_order, create_checkout, issue_checkout_key,
    now_utc, payment_link, process_notifications, saved_product, smtp_ready,
)
from n8n_orders_api import make_orders_blueprint
from lifeos_import import ImportValidationError, import_lifeos_package
from lifeos_brochure import archive_path, edition_path, is_brochure, is_v41, read_asset, render_brochure
from scripts.aaif_weekly_scan import load_snapshot as load_aaif_watch
from lifeos_workspace import STREAMS, SCIENCE_STREAMS, ALL_STREAMS, save_material, collect_securitylab
from library_content import (
    LIBRARY_CATEGORIES,
    LIBRARY_ITEMS,
    featured_library_items,
    get_library_item,
    grouped_library_items,
    library_items_for_direction,
)
from models import (
    AdminUser,
    Article,
    ArticleView,
    ClinicalGuideline,
    ImportPackage,
    LifeOSMaterial,
    Inquiry,
    InquiryAutoReply,
    InquirySpam,
    Order,
    OrderCheckout,
    OrderNotification,
    PortalVisit,
    Rubric,
    Tag,
)
from portal_content import PROJECT_FILTERS, PROJECTS, SECTIONS, get_section, get_topic
from prompt_library import CATEGORIES as PROMPT_CATEGORIES, CATEGORY_NAMES as PROMPT_CATEGORY_NAMES, all_prompts, find_prompt

logger = logging.getLogger("st8dom")
login_limiter = SlidingWindowLimiter(max_hits=10, window_sec=900)
MOSCOW = ZoneInfo("Europe/Moscow")
BOT_MARKERS = ("bot", "crawler", "spider", "headless", "lighthouse", "preview", "monitor")


def visit_stats() -> dict[str, int]:
    """Визиты, начавшиеся сегодня и за 30 дней по московскому времени."""
    now = datetime.now(MOSCOW)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_utc = today.astimezone(timezone.utc).replace(tzinfo=None)
    month_utc = (today - timedelta(days=29)).astimezone(timezone.utc).replace(tzinfo=None)
    return {
        "today": PortalVisit.query.filter(PortalVisit.started_at >= today_utc).count(),
        "last_30_days": PortalVisit.query.filter(PortalVisit.started_at >= month_utc).count(),
        "total": PortalVisit.query.count(),
    }


def configure_logging(app: Flask) -> None:
    """Пишет основные действия в файл и в консоль."""
    log_path = Path(app.config["LOG_FILE"])
    log_path.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    file_handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(app.config["LOG_LEVEL"])
    if not root.handlers:
        root.addHandler(file_handler)
        root.addHandler(stream_handler)


def hash_ip(ip: str | None) -> str | None:
    """Храним не сырой IP, а хэш — достаточно для антиспама без лишних ПДн."""
    if not ip:
        return None
    return hashlib.sha256(ip.encode("utf-8")).hexdigest()[:32]


def ensure_admin(app: Flask) -> None:
    """Создаёт администратора при пустой таблице пользователей."""
    if AdminUser.query.first():
        return
    username = app.config["ADMIN_USERNAME"]
    password = app.config["ADMIN_PASSWORD"]
    user = AdminUser(username=username)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    logger.info("Создан администратор по умолчанию: %s", username)



def notify_email(inquiry: Inquiry, app: Flask) -> bool:
    """Отправляет заявку владельцу сайта через SMTP; секреты берёт из окружения."""
    recipient = (app.config.get("INQUIRY_EMAIL") or "").strip()
    username = (app.config.get("SMTP_USERNAME") or "").strip()
    password = app.config.get("SMTP_PASSWORD") or ""
    sender = (app.config.get("SMTP_FROM") or username).strip()
    if not recipient or not username or not password or not sender:
        logger.warning(
            "Email-доставка не настроена — заявка #%s сохранена в БД", inquiry.id
        )
        return False

    message = EmailMessage()
    message["Subject"] = f"Новая заявка с st8dom.ru #{inquiry.id}"
    message["From"] = sender
    message["To"] = recipient
    message["Reply-To"] = inquiry.email
    message.set_content(
        "\n".join(
            [
                f"Заявка #{inquiry.id}",
                f"Имя: {inquiry.name}",
                f"Email: {inquiry.email}",
                f"Телефон: {inquiry.phone or '—'}",
                f"Компания: {inquiry.company or '—'}",
                f"Тема: {inquiry.topic}",
                "",
                inquiry.message,
            ]
        )
    )

    try:
        smtp_type = smtplib.SMTP_SSL if app.config.get("SMTP_USE_SSL") else smtplib.SMTP
        tls_options = {"context": ssl.create_default_context()} if app.config.get("SMTP_USE_SSL") else {}
        with smtp_type(
            app.config["SMTP_HOST"], app.config["SMTP_PORT"], timeout=10, **tls_options
        ) as smtp:
            smtp.ehlo()
            if app.config.get("SMTP_USE_TLS", True) and not app.config.get("SMTP_USE_SSL"):
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(message)
        logger.info("Заявка #%s отправлена на email владельца", inquiry.id)
        return True
    except (OSError, smtplib.SMTPException):
        logger.exception(
            "Не удалось отправить заявку #%s на email; копия сохранена в БД",
            inquiry.id,
        )
        return False

def notify_telegram(inquiry: Inquiry, app: Flask) -> None:
    """Опциональная доставка заявки в личный чат. Без токена ничего не вызывает."""
    token = app.config.get("TELEGRAM_BOT_TOKEN") or ""
    chat_id = app.config.get("TELEGRAM_CHAT_ID") or ""
    if not token or not chat_id:
        logger.info("Telegram-адаптер не настроен — заявка #%s только в БД", inquiry.id)
        return
    text = (
        f"Новая заявка #{inquiry.id}\n"
        f"Имя: {inquiry.name}\n"
        f"Email: {inquiry.email}\n"
        f"Телефон: {inquiry.phone or '—'}\n"
        f"Компания: {inquiry.company or '—'}\n"
        f"Тема: {inquiry.topic}\n\n"
        f"{inquiry.message}"
    )
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=8,
        )
        response.raise_for_status()
        logger.info("Заявка #%s отправлена в Telegram", inquiry.id)
    except requests.RequestException:
        logger.exception("Не удалось отправить заявку #%s в Telegram", inquiry.id)


def create_app() -> Flask:
    checkout_limiter = SlidingWindowLimiter(max_hits=20, window_sec=300)
    app = Flask(
        __name__,
        instance_path=str(BASE_DIR / "instance"),
        instance_relative_config=True,
    )
    app.config.from_object(get_config())
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    # За reverse-proxy (Render, Fly) нужны X-Forwarded-* для HTTPS-cookie и IP.
    if os.environ.get("FLASK_ENV", "development") == "production":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
        if app.config["SECRET_KEY"] == "dev-change-me-in-production":
            raise RuntimeError("Задайте SECRET_KEY в окружении перед продакшен-запуском.")
        if app.config["ADMIN_PASSWORD"] == "change-me-now":
            raise RuntimeError("Задайте ADMIN_PASSWORD в окружении перед продакшен-запуском.")

    configure_logging(app)
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    app.register_blueprint(make_orders_blueprint())

    @app.before_request
    def protect_library_files():
        """Не отдаёт исходные DOCX, пока загрузки явно не разрешены."""
        if (
            request.path.startswith("/static/downloads/")
            and not app.config.get("LIBRARY_DOWNLOADS_ENABLED", False)
        ):
            abort(404)

    @app.before_request
    def protect_lifeos_section():
        """Закрывает публичный раздел Life-OS HTTP Basic-аутентификацией."""
        if not request.path.startswith("/directions/life-os"):
            return None
        if current_user.is_authenticated:
            return None

        auth = request.authorization
        expected_user = str(app.config.get("LIFEOS_USERNAME") or "lifeos")
        expected_password = str(app.config.get("LIFEOS_PASSWORD") or "")
        supplied_user = auth.username if auth else ""
        supplied_password = auth.password if auth else ""

        if (
            expected_password
            and hmac.compare_digest((supplied_user or "").encode("utf-8"), expected_user.encode("utf-8"))
            and hmac.compare_digest((supplied_password or "").encode("utf-8"), expected_password.encode("utf-8"))
        ):
            return None

        response = app.make_response(("Требуется пароль для раздела Life-OS.", 401))
        response.headers["WWW-Authenticate"] = 'Basic realm="Life-OS", charset="UTF-8"'
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.before_request
    def count_public_visit():
        """Один визит на 30 минут, независимо от числа просмотренных страниц."""
        endpoint = request.endpoint or ""
        if (
            request.method != "GET"
            or not endpoint
            or endpoint.startswith(("admin_", "static", "api_"))
            or endpoint in {"robots", "sitemap", "order_payment_link"}
            or current_user.is_authenticated
            or any(marker in request.user_agent.string.lower() for marker in BOT_MARKERS)
        ):
            return
        now = datetime.now(timezone.utc)
        if session.get("visit_key") and session.get("visit_until", 0) > now.timestamp():
            return
        key = secrets.token_hex(24)
        session["visit_key"] = key
        session["visit_until"] = (now + timedelta(minutes=30)).timestamp()
        try:
            db.session.add(PortalVisit(visit_key=key, started_at=now.replace(tzinfo=None)))
            db.session.commit()
        except IntegrityError:
            db.session.rollback()

    @app.after_request
    def add_security_headers(response):
        """Добавляет базовые браузерные ограничения ко всем ответам сайта."""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "; ".join(
                [
                    "default-src 'self'",
                    "base-uri 'self'",
                    "object-src 'none'",
                    "frame-ancestors 'none'",
                    (
                        "form-action 'self' https://auth.robokassa.ru"
                        if request.endpoint in {"robokassa_checkout", "order_payment_link"} and response.status_code == 200
                        else "form-action 'self'"
                    ),
                    "script-src 'self' 'unsafe-inline'",
                    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
                    "font-src 'self' https://fonts.gstatic.com data:",
                    "img-src 'self' data:",
                    "media-src 'self'",
                    "connect-src 'self'",
                ]
            ),
        )
        if request.is_secure and not app.debug:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000"
            )
        if request.path.startswith(("/admin/", "/directions/life-os", "/api/life-os/")):
            response.headers["Cache-Control"] = "no-store"
        if request.path.startswith(("/orders/pay/", "/payments/robokassa/")) or request.endpoint == "robokassa_checkout":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @login_manager.user_loader
    def load_user(user_id: str):
        return db.session.get(AdminUser, int(user_id))

    def static_exists(relpath: str) -> bool:
        """Проверяет файл в static/ без обхода каталога. Плеер живёт и без MP4."""
        folder = Path(app.static_folder or "").resolve()
        path = (folder / relpath).resolve()
        try:
            path.relative_to(folder)
        except ValueError:
            return False
        return path.is_file()

    @app.context_processor
    def inject_globals():
        return {
            "site_url": app.config["SITE_URL"],
            "analytics_id": app.config.get("ANALYTICS_ID") or "",
            "telegram_url": url_for("telegram_placeholder"),
            "fl_url": "https://www.fl.ru/users/dimitry8st/",
            "kwork_url": "https://kwork.ru/user/stepanov_craft",
            "email_address": app.config["INQUIRY_EMAIL"],
            "public_contact_emails": tuple(dict.fromkeys((
                "stepanovda@bk.ru",
                "dimitry8st@gmail.com",
                "dimitry.analytix@gmail.com",
                app.config["INQUIRY_EMAIL"],
            ))),
            "static_exists": static_exists,
            "chat_enabled": bool(app.config.get("CHAT_ENABLED")),
            "library_downloads_enabled": bool(
                app.config.get("LIBRARY_DOWNLOADS_ENABLED", False)
            ),
            "visit_stats": visit_stats(),
        }

    @app.route("/")
    def index():
        form = InquiryForm()
        latest_materials = published_articles().order_by(
            Article.published_at.desc()
        ).limit(6).all()
        return render_template(
            "index.html",
            cases=get_all_cases(),
            latest_materials=latest_materials,
            library_preview=featured_library_items(),
            form=form,
            page_id="home",
        )

    @app.get("/about/")
    def about_author():
        return render_template("about_author.html", page_id="about")

    @app.route("/cases/")
    def cases_list():
        return render_template(
            "cases.html",
            cases=get_all_cases(),
            filters=FILTERS,
            page_id="cases",
        )

    @app.route("/directions/<slug>/")
    def direction_detail(slug: str):
        section = get_section(slug)
        if not section:
            abort(404)
        related_projects = [
            project
            for project in PROJECTS
            if slug in project["areas"]
            or (slug == "life-os" and project["name"] == "Life-OS")
        ][:6]
        return render_template(
            "direction.html",
            section=section,
            slug=slug,
            lifeos_streams=STREAMS,
            lifeos_science_streams=SCIENCE_STREAMS,
            aaif_watch=load_aaif_watch() if slug == "ai" else None,
            related_projects=related_projects,
            latest_materials=published_articles()
            .filter_by(section=slug)
            .order_by(Article.published_at.desc())
            .limit(6)
            .all(),
            library_items=library_items_for_direction(slug),
            medical_context=(slug == "medicine"),
            page_id=f"direction-{slug}",
        )

    @app.get("/directions/life-os/dis/oracle/")
    def lifeos_oracle():
        import json

        base = json.loads((BASE_DIR / "data" / "lifeos" / "rune-oracle.json").read_text(encoding="utf-8"))
        query = request.args.get("q", "").strip()[:200]
        traditions = base["traditions"]
        if query:
            traditions = [item for item in traditions if query.casefold() in " ".join(
                item[key] for key in ("title", "context", "history", "limit", "adaptation")
            ).casefold()]
        return render_template("lifeos_oracle.html", base=base, traditions=traditions,
                               sources_by_id={source["id"]: source for source in base["sources"]},
                               query=query, page_id="direction-life-os")

    @app.route("/directions/life-os/dis/<stream>/", methods=["GET", "POST"])
    def lifeos_workspace(stream):
        if stream not in ALL_STREAMS:
            abort(404)
        if request.method == "POST":
            if not current_user.is_authenticated:
                abort(403)
            try:
                item, created = save_material(stream, request.form.get("title", ""), request.form.get("source_url", ""), body=request.form.get("body", ""), summary=request.form.get("summary", ""), evidence=request.form.get("evidence", "Требует проверки"))
                flash("Материал сохранён на портале." if created else "Источник уже сохранён; дубль не создан.", "success")
                return redirect(url_for("lifeos_material", material_id=item.id))
            except ValueError as exc:
                flash(str(exc), "error")
        query = request.args.get("q", "").strip()[:200]
        materials = LifeOSMaterial.query.filter_by(stream=stream)
        if query:
            pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            materials = materials.filter(or_(LifeOSMaterial.title.ilike(pattern, escape="\\"), LifeOSMaterial.body.ilike(pattern, escape="\\"), LifeOSMaterial.summary.ilike(pattern, escape="\\")))
        response = app.make_response(render_template(
            "lifeos_workspace.html", stream=stream, stream_info=ALL_STREAMS[stream],
            materials=materials.order_by(LifeOSMaterial.created_at.desc()).limit(100).all(),
            query=query, page_id="direction-life-os", is_brochure=is_brochure, is_v41=is_v41,
        ))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.route("/directions/life-os/dis/material/<int:material_id>/")
    def lifeos_material(material_id):
        item = db.get_or_404(LifeOSMaterial, material_id)
        brochure = is_brochure(item)
        path = edition_path(archive_path(app), item)
        available = brochure and path.is_file()
        body_html = None
        if brochure:
            try:
                body_html = render_brochure(
                    item.body, lambda name: url_for("lifeos_brochure_asset", material_id=item.id, name=name), path
                )
            except (OSError, BadZipFile):
                available = False
                body_html = render_brochure(
                    item.body, lambda name: "", path.with_name("unavailable.zip")
                )
        response = app.make_response(render_template(
            "lifeos_material.html", item=item, stream_info=ALL_STREAMS[item.stream],
            page_id="direction-life-os", brochure=brochure, brochure_available=available,
            brochure_html=body_html, is_v41=is_v41,
        ))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.get("/directions/life-os/dis/material/<int:material_id>/assets/<path:name>")
    def lifeos_brochure_asset(material_id, name):
        # The existing Life-OS before_request requires admin login or HTTP Basic auth.
        item = db.get_or_404(LifeOSMaterial, material_id)
        if not is_brochure(item):
            abort(404)
        try:
            data, mime = read_asset(edition_path(archive_path(app), item), name)
        except (KeyError, OSError, ValueError, BadZipFile):
            abort(404)
        response = send_file(BytesIO(data), mimetype=mime, download_name=name.rsplit("/", 1)[-1],
                             as_attachment=False, conditional=False, etag=False, max_age=0)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def require_lifeos_ingest_token():
        token = (app.config.get("LIFEOS_INGEST_TOKEN") or "").strip()
        if not token:
            abort(503, description="Импорт Life-OS не настроен.")
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode("utf-8"), f"Bearer {token}".encode("utf-8")):
            abort(401)

    @app.post("/api/life-os/mit/import/")
    @csrf.exempt
    def api_lifeos_mit_import():
        require_lifeos_ingest_token()
        from lifeos_ingest import validate_mit_batch
        try:
            records = validate_mit_batch(request.get_json(silent=True))
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        created = 0
        for fields in records:
            _, added = save_material(**fields)
            created += added
        return jsonify(ok=True, created=created, existing=len(records) - created)

    @app.get("/api/life-os/mit/pending/")
    def api_lifeos_mit_pending():
        require_lifeos_ingest_token()
        items = LifeOSMaterial.query.filter(LifeOSMaterial.stream.in_(SCIENCE_STREAMS), LifeOSMaterial.notion_page_id.is_(None), LifeOSMaterial.source_url.startswith("https://news.mit.edu/")).order_by(LifeOSMaterial.id).limit(100).all()
        return jsonify(reports=[dict(id=item.id, title=item.title, report=item.summary, portal_url=app.config["SITE_URL"] + url_for("lifeos_material", material_id=item.id)) for item in items])

    @app.post("/api/life-os/mit/reports/<int:material_id>/ack/")
    @csrf.exempt
    def api_lifeos_mit_ack(material_id):
        require_lifeos_ingest_token()
        from uuid import UUID
        payload = request.get_json(silent=True)
        try:
            page_id = str(UUID(payload["notion_page_id"]))
        except (ValueError, TypeError, KeyError, AttributeError):
            return jsonify(ok=False, error="Нужен notion_page_id в формате UUID."), 400
        item = db.get_or_404(LifeOSMaterial, material_id)
        if item.stream not in SCIENCE_STREAMS or not item.source_url.startswith("https://news.mit.edu/"):
            abort(404)
        if item.notion_page_id and item.notion_page_id != page_id:
            return jsonify(ok=False, error="Отчёт уже связан с другой страницей."), 409
        item.notion_page_id = page_id
        db.session.commit()
        return jsonify(ok=True, id=item.id)

    @app.route("/directions/life-os/dis/security/collect/", methods=["POST"])
    @login_required
    def lifeos_collect_security():
        created, errors = collect_securitylab()
        flash(f"Добавлено материалов: {created}." + (" Не удалось прочитать ленты: " + ", ".join(errors) if errors else ""), "error" if errors else "success")
        return redirect(url_for("lifeos_workspace", stream="security"))

    @app.route("/directions/life-os/dis/notion-report/<int:material_id>/")
    @login_required
    def lifeos_notion_report(material_id):
        item = db.get_or_404(LifeOSMaterial, material_id)
        return jsonify(title=item.title, report=item.summary, portal_url=app.config["SITE_URL"] + url_for("lifeos_material", material_id=item.id))

    @app.route("/directions/<section_slug>/<topic_slug>/")
    def topic_detail(section_slug: str, topic_slug: str):
        section = get_section(section_slug)
        topic = get_topic(section_slug, topic_slug)
        if not section or not topic:
            abort(404)
        if section_slug == "ai" and topic_slug == "prompts":
            catalog = all_prompts()
            category = request.args.get("category", "").strip()
            if category not in PROMPT_CATEGORY_NAMES:
                category = ""
            search = request.args.get("q", "").strip()
            displayed = [
                item for item in catalog
                if (not category or item["category"] == category)
                and (not search or search.casefold() in " ".join(
                    (item["title"], item["summary"], item["group"], item["body"])
                ).casefold())
            ]
            return render_template(
                "prompts.html", section=section, topic=topic, section_slug=section_slug,
                categories=[{"slug": slug, "name": name, "count": sum(
                    item["category"] == slug for item in catalog
                )} for slug, name in PROMPT_CATEGORIES],
                prompts=displayed, category=category, search=search, total=len(catalog),
                category_names=PROMPT_CATEGORY_NAMES,
                page_id="direction-ai",
            )
        rubric_slugs = [f"{topic_slug}-{slug}" for slug, _name in topic["rubrics"]]
        rubrics = Rubric.query.filter(Rubric.slug.in_(rubric_slugs)).all()
        rubric_by_slug = {rubric.slug: rubric for rubric in rubrics}
        rubric_cards = []
        for short_slug, name in topic["rubrics"]:
            full_slug = f"{topic_slug}-{short_slug}"
            rubric = rubric_by_slug.get(full_slug)
            count = published_articles().filter_by(rubric_id=rubric.id).count() if rubric else 0
            href = url_for("materials_catalog", section=section_slug, rubric=full_slug)
            if topic_slug == "clinical-guidelines" and short_slug in {
                "russian-guidelines",
                "international-guidelines",
            }:
                kind = "russian" if short_slug == "russian-guidelines" else "international"
                count = public_guidelines_query().filter_by(kind=kind).count()
                href = url_for("clinical_guidelines_catalog", kind=kind)
            rubric_cards.append(
                {"slug": full_slug, "name": name, "count": count, "href": href}
            )
        grouped_rubrics = []
        card_by_slug = {card["slug"]: card for card in rubric_cards}
        for group in topic.get("rubric_groups", []):
            cards = []
            for short_slug, label in group["rubrics"]:
                card = card_by_slug[f"{topic_slug}-{short_slug}"].copy()
                card["name"] = label
                cards.append(card)
            grouped_rubrics.append({**group, "cards": cards})
        articles = (
            published_articles()
            .join(Rubric)
            .filter(Rubric.slug.in_(rubric_slugs))
            .order_by(Article.published_at.desc())
            .all()
        )
        guidelines = []
        if topic_slug == "clinical-guidelines":
            guidelines = (
                public_guidelines_query()
                .order_by(ClinicalGuideline.published_on.desc(), ClinicalGuideline.id.desc())
                .limit(8)
                .all()
            )
        elif section_slug == "medicine" and topic_slug == "rehabilitation":
            guidelines = (
                public_guidelines_query()
                .filter(db.or_(
                    ClinicalGuideline.title.ilike("%инсульт%"),
                    ClinicalGuideline.title.ilike("%stroke%"),
                ))
                .order_by(ClinicalGuideline.published_on.desc(), ClinicalGuideline.id.desc())
                .all()
            )
        return render_template(
            "topic.html",
            section=section,
            section_slug=section_slug,
            topic=topic,
            rubrics=rubric_cards,
            grouped_rubrics=grouped_rubrics,
            materials=articles,
            guidelines=guidelines,
            medical_context=(section_slug == "medicine"),
            page_id=f"direction-{section_slug}",
        )

    @app.route("/directions/ai/prompts/<category>/<slug>/")
    def prompt_detail(category: str, slug: str):
        item = find_prompt(category, slug)
        if item is None:
            abort(404)
        return render_template(
            "prompt_detail.html", item=item, category_name=PROMPT_CATEGORY_NAMES[category],
            page_id="direction-ai",
        )

    @app.route("/clinical-guidelines/")
    def clinical_guidelines_catalog():
        kind = request.args.get("kind", "").strip().lower()
        source_key = request.args.get("source", "").strip().lower()
        specialty = request.args.get("specialty", "").strip().lower()
        search = request.args.get("q", "").strip()
        query = public_guidelines_query()
        if kind in {"russian", "international"}:
            query = query.filter(ClinicalGuideline.kind == kind)
        else:
            kind = ""
        if source_key in OFFICIAL_SOURCES:
            query = query.filter(ClinicalGuideline.source_key == source_key)
        else:
            source_key = ""
        if specialty in GUIDELINE_SPECIALTIES:
            query = query.filter(
                ClinicalGuideline.specialty_links.any(specialty_slug=specialty)
            )
        else:
            specialty = ""
        guidelines = query.order_by(
            ClinicalGuideline.published_on.desc(), ClinicalGuideline.id.desc()
        ).all()
        if search:
            # SQLite ILIKE does not fold Cyrillic case. The catalog is small;
            # apply Unicode casefold after the source/kind database filters.
            needle = search.casefold()
            guidelines = [
                item for item in guidelines
                if any(
                    needle in (value or "").casefold()
                    for value in (item.title, item.organization, item.codes)
                )
            ]
        return render_template(
            "clinical_guidelines.html",
            guidelines=guidelines,
            official_sources=OFFICIAL_SOURCES,
            guideline_specialties=GUIDELINE_SPECIALTIES,
            selected={
                "kind": kind,
                "source": source_key,
                "specialty": specialty,
                "q": search,
            },
            medical_context=True,
            page_id="clinical-guidelines",
        )

    def require_guidelines_sync_token() -> None:
        configured = (app.config.get("GUIDELINES_SYNC_TOKEN") or "").strip()
        provided = request.headers.get("Authorization", "")
        if not configured:
            abort(503, description="Синхронизация рекомендаций не настроена.")
        expected = f"Bearer {configured}"
        if not hmac.compare_digest(provided, expected):
            abort(401)

    @app.post("/api/clinical-guidelines/sync/minzdrav/")
    @csrf.exempt
    def api_sync_minzdrav():
        require_guidelines_sync_token()
        try:
            page = max(1, int(request.args.get("page", "1")))
            page_size = min(100, max(5, int(request.args.get("page_size", "25"))))
            source_data = fetch_minzdrav_page(current_page=page, page_size=page_size)
            stats = sync_minzdrav(source_data["Data"])
            stats["page"] = page
            stats["page_size"] = page_size
            stats["total_records"] = int(source_data.get("TotalRecords") or 0)
            stats["total_pages"] = (
                (stats["total_records"] + page_size - 1) // page_size
                if stats["total_records"]
                else 0
            )
        except (requests.RequestException, RuntimeError, ValueError):
            logger.exception("Ошибка синхронизации рекомендаций Минздрава")
            return jsonify({"ok": False, "error": "official_source_unavailable"}), 502
        logger.info("Синхронизация рекомендаций Минздрава: %s", stats)
        return jsonify({"ok": True, **stats})

    @app.post("/api/clinical-guidelines/import/")
    @csrf.exempt
    def api_import_clinical_guideline():
        """Принимает одну карточку от адаптера n8n, но только с официального домена."""
        require_guidelines_sync_token()
        try:
            record, action = upsert_guideline(request.get_json(silent=True))
            db.session.commit()
        except GuidelineValidationError as exc:
            db.session.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
        logger.info(
            "Импорт рекомендации %s:%s — %s",
            record.source_key,
            record.external_id,
            action,
        )
        return jsonify({"ok": True, "action": action, "id": record.id})

    @app.route("/telegram/")
    def telegram_placeholder():
        return render_template("telegram_placeholder.html", page_id="telegram")

    @app.route("/search/")
    def unified_search():
        search = request.args.get("q", "").strip()[:200]
        selected_focus = request.args.get("focus", "").strip()
        selected_group = request.args.get("group", "").strip()

        search_groups = [
            {
                "slug": "ai",
                "label": "AI",
                "keywords": ["AI", "ИИ", "LLM", "agent", "multimodal", "RAG", "reasoning", "machine learning"],
                "items": [
                    ("frontier-ai", "AI Research / Frontier AI", ["AI", "ИИ", "LLM", "foundation model", "reasoning", "frontier"]),
                    ("medical-ai", "AI in Medicine", ["medical AI", "clinical AI", "ИИ в медицине", "диагност", "clinical decision"]),
                    ("neuroai", "NeuroAI / Neuroscience", ["NeuroAI", "neuroscience", "нейро", "brain", "BCI", "мозг"]),
                    ("human-ai", "Human–AI Collaboration", ["human-AI", "human in the loop", "human-in-the-loop", "человек", "collaboration"]),
                    ("ai-safety", "AI Safety / Evaluation", ["AI safety", "evaluation", "benchmark", "hallucination", "reliability", "безопасност"]),
                    ("ai-engineering", "AI Engineering / Systems", ["engineering", "inference", "orchestration", "MCP", "distributed", "RAG", "agent"]),
                ],
            },
            {
                "slug": "medicine-neuro",
                "label": "Medicine & Neuro",
                "keywords": ["medicine", "медицин", "neuro", "нейро", "cognitive", "clinical"],
                "items": [
                    ("cognitive-health", "Cognitive Health / Mental Health", ["cognitive", "когнитив", "mental health", "псих", "депресс", "ADHD", "деменц"]),
                    ("public-health", "Public Health", ["public health", "эпидеми", "профилакти", "population", "WHO", "ECDC"]),
                    ("ai-biology", "AI × Biology / Bioengineering", ["biology", "bioengineering", "биолог", "omics", "organoid", "drug discovery", "synthetic biology"]),
                ],
            },
            {
                "slug": "longevity",
                "label": "Longevity",
                "keywords": ["longevity", "geroscience", "aging", "старен", "rejuvenation"],
                "items": [
                    ("longevity-geroscience", "Longevity / Geroscience / Rejuvenation", ["longevity", "geroscience", "aging", "старен", "rejuvenation", "senescence", "митохонд"]),
                    ("human-performance", "Human Performance", ["human performance", "performance", "fatigue", "resilience", "работоспособ", "усталост"]),
                ],
            },
            {
                "slug": "human-society",
                "label": "Human & Society",
                "keywords": ["history", "истори", "society", "общество", "ideas", "идеи", "defense"],
                "items": [
                    ("defense-open", "Defense Research — open/public only", ["defense", "DARPA", "Bundeswehr", "military medicine", "военн"]),
                    ("history-ideas", "History of Ideas / Initiatic Organizations", ["history of ideas", "история идей", "order", "орден", "инициат", "symbolic"]),
                ],
            },
            {
                "slug": "institutions",
                "label": "Institutions & Sources",
                "keywords": ["MIT", "Stanford", "Max Planck", "Charité", "TUM", "Fraunhofer", "alphaXiv", "arXiv", "OpenReview"],
                "items": [
                    ("germany-radar", "Germany Research Radar", ["Max Planck", "Charité", "Heidelberg", "TUM", "DZNE", "Fraunhofer", "Bundeswehr"]),
                    ("institutions-labs", "Institutions & Labs", ["MIT", "Stanford", "DeepMind", "OpenAI", "Anthropic", "Microsoft Research", "Meta AI", "NVIDIA Research"]),
                    ("preprints", "Preprints / Early Research", ["alphaXiv", "arXiv", "bioRxiv", "medRxiv", "OpenReview", "preprint"]),
                ],
            },
        ]

        focus_index = {}
        group_index = {}
        for group in search_groups:
            group_index[group["slug"]] = group
            for slug, label, keywords in group["items"]:
                focus_index[slug] = {"label": label, "keywords": keywords, "group": group["slug"]}

        if selected_focus not in focus_index:
            selected_focus = ""
        if selected_group not in group_index:
            selected_group = ""
        if selected_focus:
            selected_group = focus_index[selected_focus]["group"]

        query_terms = [term.casefold() for term in search.split() if len(term) >= 2]
        focus_terms = [term.casefold() for term in focus_index.get(selected_focus, {}).get("keywords", [])]
        group_terms = [term.casefold() for term in group_index.get(selected_group, {}).get("keywords", [])] if not selected_focus else []
        filter_terms = focus_terms or group_terms

        def score_text(title, haystack):
            title_cf = title.casefold()
            haystack_cf = haystack.casefold()
            query_score = sum(3 if term in title_cf else 1 for term in query_terms if term in haystack_cf)
            filter_score = sum(2 if term in title_cf else 1 for term in filter_terms if term in haystack_cf)
            if query_terms and not query_score:
                return 0
            if filter_terms and not filter_score:
                return 0
            return query_score + filter_score

        materials = []
        library_items = []
        projects = []
        if search or selected_focus or selected_group:
            for article in published_articles().all():
                tag_text = " ".join(tag.name for tag in article.tags)
                haystack = " ".join([
                    article.title,
                    article.summary,
                    article.body,
                    article.section or "",
                    article.rubric.name,
                    article.rubric.slug,
                    tag_text,
                ])
                score = score_text(article.title, haystack)
                if score:
                    materials.append((score, article))
            materials = [item for _score, item in sorted(
                materials, key=lambda row: (row[0], row[1].published_at), reverse=True
            )]

            for item in LIBRARY_ITEMS:
                haystack = " ".join([item["title"], item["summary"], item["kind"], item.get("category", "")])
                score = score_text(item["title"], haystack)
                if score:
                    library_items.append((score, item))
            library_items = [item for _score, item in sorted(library_items, key=lambda row: row[0], reverse=True)]

            for project in PROJECTS:
                haystack = " ".join([project["name"], project["summary"], *project["areas"]])
                score = score_text(project["name"], haystack)
                if score:
                    projects.append((score, project))
            projects = [item for _score, item in sorted(projects, key=lambda row: row[0], reverse=True)]

        return render_template(
            "search.html",
            query=search,
            materials=materials,
            library_items=library_items,
            projects=projects,
            search_groups=search_groups,
            selected_focus=selected_focus,
            selected_group=selected_group,
            selected_focus_label=focus_index.get(selected_focus, {}).get("label", ""),
            selected_group_label=group_index.get(selected_group, {}).get("label", ""),
            total_results=len(materials) + len(library_items) + len(projects),
            page_id="search",
        )

    @app.route("/materials/")
    def materials_catalog():
        query = published_articles()
        section = request.args.get("section", "").strip()
        rubric = request.args.get("rubric", "").strip()
        content_type = request.args.get("type", "").strip()
        tag = request.args.get("tag", "").strip()
        search = request.args.get("q", "").strip()

        if section in SECTIONS:
            query = query.filter(Article.section == section)
        if rubric:
            query = query.join(Rubric).filter(Rubric.slug == rubric)
        if content_type in CONTENT_TYPE_LABELS:
            query = query.filter(Article.content_type == content_type)
        if tag:
            query = query.join(Article.tags).filter(Tag.slug == tag)
        if search:
            pattern = f"%{search}%"
            query = query.filter(
                or_(
                    Article.title.ilike(pattern),
                    Article.summary.ilike(pattern),
                    Article.body.ilike(pattern),
                )
            )

        materials = query.order_by(Article.published_at.desc()).distinct().all()
        return render_template(
            "materials.html",
            materials=materials,
            rubrics=Rubric.query.order_by(Rubric.name).all(),
            tags=Tag.query.order_by(Tag.name).all(),
            sections=SECTIONS,
            content_type_labels=CONTENT_TYPE_LABELS,
            selected={
                "section": section,
                "rubric": rubric,
                "type": content_type,
                "tag": tag,
                "q": search,
            },
            medical_context=(section == "medicine"),
            page_id="materials",
        )

    @app.route("/library/")
    def library_catalog():
        category = request.args.get("category", "").strip()
        valid_categories = {item["slug"] for item in LIBRARY_CATEGORIES}
        if category not in valid_categories:
            category = ""
        return render_template(
            "library.html",
            groups=grouped_library_items(category),
            categories=LIBRARY_CATEGORIES,
            selected_category=category,
            total=len(LIBRARY_ITEMS),
            published=sum(1 for item in LIBRARY_ITEMS if item["file"] or item.get("article_slug")),
            medical_context=(category == "medicine"),
            page_id="library",
        )

    @app.route("/editorial-workshop/")
    def editorial_workshop():
        return render_template(
            "editorial_workshop.html",
            sources=EDITORIAL_SOURCES,
            steps=EDITORIAL_STEPS,
            page_id="library",
        )

    @app.route("/library/<slug>/")
    def library_detail(slug: str):
        item = get_library_item(slug)
        if item is None or not item["file"]:
            abort(404)
        docx_path = Path(app.static_folder or "") / "downloads" / item["file"]
        try:
            blocks = read_docx_blocks(str(docx_path.resolve()))
        except (FileNotFoundError, ValueError):
            logger.exception("Не удалось открыть онлайн-версию %s", slug)
            abort(404)
        return render_template(
            "library_detail.html",
            item=item,
            blocks=blocks,
            page_id="library",
        )

    @app.route("/materials/<slug>/")
    def material_detail(slug: str):
        article = published_articles().filter_by(slug=slug).first()
        if article is None:
            abort(404)

        # Считаем один просмотр статьи на один визит сайта (окно визита — 30 минут).
        # Администратор и боты в статистику не попадают.
        visit_key = session.get("visit_key")
        if (
            visit_key
            and not current_user.is_authenticated
            and not any(marker in request.user_agent.string.lower() for marker in BOT_MARKERS)
        ):
            try:
                db.session.add(ArticleView(article_id=article.id, visit_key=visit_key))
                db.session.commit()
            except IntegrityError:
                db.session.rollback()

        return render_template(
            "material_detail.html",
            article=article,
            medical_context=article.is_medical,
            related=related_articles(article),
            content_type_labels=CONTENT_TYPE_LABELS,
            preview=False,
            page_id="material",
        )

    @app.route("/projects/")
    def projects_catalog():
        return render_template(
            "projects.html",
            projects=catalog_with_showcases(),
            filters=PROJECT_FILTERS,
            page_id="projects",
        )

    @app.get("/demos/psychologist/")
    def psychologist_demo():
        form = InquiryForm()
        form.project.data = "psychologist-landing"
        form.topic.data = "website"
        form.message.data = "Хочу адаптировать лендинг психолога для своей практики."
        return render_template("demos/psychologist.html", form=form, page_id="psychologist-demo")

    @app.get("/demos/elan-landing/")
    def elan_landing():
        return render_template("demos/elan.html")

    @app.get("/demos/force-team/")
    def force_team_landing():
        return render_template("demos/force-team.html")

    @app.get("/demos/<slug>/")
    def project_demo(slug: str):
        demo = get_demo(slug)
        if not demo or slug == "psychologist-landing":
            abort(404)
        form = InquiryForm()
        form.project.data = slug
        form.topic.data = demo["topic"]
        form.message.data = f"Хочу обсудить проект «{demo['name']}» для своей задачи."
        return render_template("demos/project.html", demo=demo, form=form, page_id="projects")

    @app.route("/cases/<slug>/")
    def case_detail(slug: str):
        case = get_case(slug)
        if not case:
            abort(404)
        demo = get_demo(slug)
        case = {**case, "demo_url": case.get("demo_url") or (demo["url"] if demo else None)}
        others = [item for item in get_all_cases() if item["slug"] != slug]
        return render_template(
            "case_detail.html",
            case=case,
            others=others,
            recommended_materials=recommended_for_case(case),
            page_id="case",
        )

    @app.route("/contact/", methods=["GET", "POST"])
    def contact():
        form = InquiryForm()
        if request.method == "GET":
            topic = request.args.get("topic", "")
            allowed = {value for value, _label in TOPIC_CHOICES}
            if topic in allowed:
                form.topic.data = topic
            demo = get_demo(request.args.get("project", ""))
            if demo:
                form.project.data = demo["slug"]
                form.topic.data = demo["topic"]
                form.message.data = "Хочу адаптировать лендинг психолога для своей практики." if demo["slug"] == "psychologist-landing" else f"Хочу обсудить проект «{demo['name']}» для своей задачи."
        if form.validate_on_submit():
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            client_ip = hash_ip(request.remote_addr)
            email = form.email.data.strip().lower()
            message = form.message.data.strip()
            demo = get_demo(form.project.data or "")
            if demo:
                message = f"[Проект: {demo['slug']} — {demo['name']}]\n{message}"
            # Считаем по БД: лимит общий для всех процессов gunicorn.
            hourly = Inquiry.created_at >= now - timedelta(hours=1)
            too_many_from_ip = bool(client_ip) and Inquiry.query.filter(
                Inquiry.ip_hash == client_ip, hourly
            ).count() >= 3
            too_many_from_email = Inquiry.query.filter(
                Inquiry.email == email, hourly
            ).count() >= 3
            if too_many_from_ip or too_many_from_email:
                flash("Слишком много заявок. Попробуйте через час.", "error")
                return (
                    render_template("contact.html", form=form, page_id="contact"),
                    429,
                    {"Retry-After": "3600"},
                )
            # Сравнение за сутки не требует хранения ещё одного идентификатора.
            recent_messages = db.session.query(Inquiry.message).filter(
                Inquiry.email == email,
                Inquiry.created_at >= now - timedelta(days=1),
            ).all()
            normalized_message = " ".join(message.split()).casefold()
            if any(
                " ".join(saved.split()).casefold() == normalized_message
                for (saved,) in recent_messages
            ):
                flash("Такая заявка уже получена. Отправлять её повторно не нужно.", "info")
                return render_template("contact.html", form=form, page_id="contact"), 409
            inquiry = Inquiry(
                name=form.name.data.strip(),
                email=email,
                phone=(form.phone.data or "").strip() or None,
                company=(form.company.data or "").strip() or None,
                topic=form.topic.data,
                message=message,
                ip_hash=client_ip,
            )
            # Карантин обратим: подозрительные обращения остаются в админке,
            # но не вызывают рассылку владельцу и автоматический ответ отправителю.
            spam_reason = content_spam_reason(form.message.data)
            if not spam_reason and Inquiry.query.filter(
                func.lower(Inquiry.email) == email,
                Inquiry.spam_flag.has(),
            ).first() is not None:
                spam_reason = "previously_flagged_sender"
            if spam_reason:
                inquiry.spam_flag = InquirySpam()
                inquiry.mark_read()
            db.session.add(inquiry)
            db.session.commit()
            if spam_reason:
                logger.info("Заявка #%s помещена в спам: %s", inquiry.id, spam_reason)
                flash("Заявка сохранена для проверки.", "info")
                return redirect(url_for("contact", sent=1))
            logger.info("Новая заявка #%s сохранена", inquiry.id)
            email_sent = notify_email(inquiry, app)
            notify_telegram(inquiry, app)
            send_price_auto_reply(inquiry, app)
            if email_sent:
                flash("Заявка отправлена. Отвечу в рабочее время на указанный email.", "success")
            else:
                flash(
                    "Заявка сохранена, но email-уведомление временно недоступно. "
                    "Я увижу её в панели сайта.",
                    "info",
                )
            return redirect(url_for("contact", sent=1))
        if request.method == "POST":
            logger.warning("Форма заявки не прошла валидацию: %s", form.errors)
        return render_template("contact.html", form=form, page_id="contact")

    @app.post("/chat/")
    def chat():
        if not app.config.get("CHAT_ENABLED"):
            return jsonify({"error": "chat_disabled"}), 503
        client_key = hash_ip(request.remote_addr) or "anon"
        if not limiter.allow(f"chat:{client_key}"):
            return jsonify(
                {
                    "answer": "Слишком много вопросов подряд. Подождите пару минут или оставьте заявку.",
                    "escalated": True,
                    "source": "limit",
                }
            ), 429
        payload = request.get_json(silent=True) or {}
        message = payload.get("message") if isinstance(payload, dict) else ""
        result = answer_question(message if isinstance(message, str) else "", app.config)
        logger.info("Чат: source=%s escalated=%s", result.get("source"), result.get("escalated"))
        return jsonify(result)

    @app.route("/products/")
    def products_catalog():
        return render_template(
            "products.html",
            products=PRODUCTS,
            payment_enabled=robokassa_enabled(app.config),
            payment_test_mode=bool(app.config.get("ROBOKASSA_TEST_MODE")),
            checkout_keys={p["slug"]: issue_checkout_key(p["slug"], app.config) for p in PRODUCTS if p.get("sellable")},
            page_id="products",
        )

    @app.post("/products/<slug>/checkout/")
    def robokassa_checkout(slug):
        product = PRODUCTS_BY_SLUG.get(slug)
        if product is None or not product.get("sellable") or not product.get("price"):
            abort(404)
        if not robokassa_enabled(app.config):
            flash("Онлайн-оплата ещё подключается. Оставьте заявку — я отвечу лично.", "info")
            return redirect(url_for("contact", topic="other"))

        if not checkout_limiter.allow(f"checkout:{hash_ip(request.remote_addr)}"):
            return "Слишком много оформлений подряд. Повторите через несколько минут.", 429

        email = (request.form.get("email") or "").strip().lower()
        name = (request.form.get("name") or "").strip()
        try:
            if len(email) > 255:
                raise ValueError("email too long")
            email = validate_email(email, check_deliverability=False).normalized.lower()
        except (EmailNotValidError, ValueError):
            flash("Укажите корректный email для заказа и чека.", "error")
            return redirect(url_for("products_catalog"))
        contact = (request.form.get("contact") or "").strip()
        comment = (request.form.get("comment") or "").strip()
        if len(contact) > 120 or len(comment) > 3000:
            return "Контакт — до 120 символов, комментарий — до 3000 символов.", 400
        try:
            request_key = checkout_request_key(request.form.get("checkout_key"), slug, app.config)
            order, checkout = create_checkout(product, {
                "email": email, "name": name[:120], "contact": contact, "comment": comment,
            }, app.config, request_key)
        except CheckoutConflict as exc:
            return str(exc), 409
        except ValueError as exc:
            return str(exc), 400
        if checkout.test_mode != bool(app.config.get("ROBOKASSA_TEST_MODE")):
            return "Режим оплаты изменился. Свяжитесь с нами перед оплатой этого заказа.", 409
        product = saved_product(order, checkout)
        payment = payment_form(order, product, config_for_order(order.id, app.config)) if order.status in INITIAL_PAYMENT_STATES else None
        return render_template(
            "payment_redirect.html",
            payment=payment,
            order=order,
            product=product,
            payment_link=payment_link(checkout, app.config),
            order_status=ORDER_LABELS.get(order.status, order.status),
            payment_test_mode=checkout.test_mode,
            page_id="products",
        )

    @app.get("/orders/pay/<token>/")
    def order_payment_link(token):
        if len(token) != 43:
            abort(404)
        checkout = OrderCheckout.query.filter_by(payment_token=token).first_or_404()
        order = db.session.get(Order, checkout.order_id)
        if order is None:
            abort(404)
        if checkout.test_mode != bool(app.config.get("ROBOKASSA_TEST_MODE")):
            return "Режим оплаты изменился. Свяжитесь с нами перед оплатой этого заказа.", 409
        config = config_for_order(order.id, app.config)
        if not robokassa_enabled(config):
            return "Оплата временно недоступна. Ваш заказ сохранён.", 503
        product = saved_product(order, checkout)
        payment = payment_form(order, product, config) if order.status in INITIAL_PAYMENT_STATES else None
        return render_template(
            "payment_redirect.html", order=order, product=product, payment=payment,
            payment_link=payment_link(checkout, app.config),
            order_status=ORDER_LABELS.get(order.status, order.status),
            payment_test_mode=checkout.test_mode, page_id="products",
        )

    @app.post("/payments/robokassa/result/")
    @csrf.exempt
    def robokassa_result():
        out_sum = request.values.get("OutSum", "")
        inv_id = request.values.get("InvId", "")
        signature = request.values.get("SignatureValue", "")
        if not inv_id.isascii() or not inv_id.isdecimal() or len(inv_id) > 18:
            return "bad sign", 400
        if not valid_result_signature(out_sum, inv_id, signature, config_for_order(int(inv_id), app.config)):
            logger.warning("Robokassa: некорректная подпись ResultURL")
            return "bad sign", 400
        order = db.session.get(Order, int(inv_id))
        if order is None:
            return "order not found", 404
        try:
            paid_sum = Decimal(out_sum)
        except InvalidOperation:
            return "bad sum", 400
        if not paid_sum.is_finite() or paid_sum != Decimal(order.amount):
            logger.warning("Robokassa: сумма не совпала для заказа #%s", order.id)
            return "bad sum", 400
        changed = Order.query.filter(
            Order.id == order.id, Order.status.in_(INITIAL_PAYMENT_STATES),
        ).update({"status": "paid", "paid_at": now_utc()}, synchronize_session=False)
        if changed:
            if db.session.get(OrderCheckout, order.id):
                db.session.add(OrderNotification(order_id=order.id, kind="payment_received"))
            # Оплата и событие письма фиксируются одной транзакцией. Ошибка БД
            # не подтверждается OK: Robokassa сможет безопасно повторить callback.
            db.session.commit()
            logger.info("Robokassa: заказ #%s оплачен", order.id)
        else:
            db.session.rollback()
        return f"OK{order.id}"

    @csrf.exempt
    @app.route("/payments/robokassa/success/", methods=["GET", "POST"])
    def robokassa_success():
        out_sum = request.values.get("OutSum", "")
        inv_id = request.values.get("InvId", "")
        signature = request.values.get("SignatureValue", "")
        valid_id = inv_id.isascii() and inv_id.isdecimal() and len(inv_id) <= 18
        verified = bool(valid_id and valid_success_signature(
            out_sum, inv_id, signature, config_for_order(int(inv_id), app.config),
        ))
        order = db.session.get(Order, int(inv_id)) if verified else None
        try:
            verified = bool(order and Decimal(out_sum).is_finite() and Decimal(out_sum) == Decimal(order.amount))
        except InvalidOperation:
            verified = False
        if not verified:
            order = None
        return render_template(
            "payment_success.html",
            order=order,
            verified=verified,
            page_id="products",
        )

    @csrf.exempt
    @app.route("/payments/robokassa/fail/", methods=["GET", "POST"])
    def robokassa_fail():
        # Браузерный переход не подтверждает ни отказ, ни получение денег.
        return render_template("payment_fail.html", order=None, page_id="products")

    @app.route("/admin/orders/")
    @login_required
    def admin_orders():
        orders = Order.query.order_by(Order.created_at.desc()).all()
        return render_template(
            "admin/orders.html",
            orders=orders,
            products=PRODUCTS_BY_SLUG,
            robokassa_ready=robokassa_enabled(app.config),
            refund_ready=bool(app.config.get("ROBOKASSA_PASSWORD3")),
            checkouts={c.order_id: c for c in OrderCheckout.query.all()},
            notifications=OrderNotification.query.order_by(OrderNotification.id).all(),
            order_labels=ORDER_LABELS,
            notice_labels=NOTICE_LABELS,
            order_email_ready=smtp_ready(app.config),
            page_id="admin",
        )

    @app.post("/admin/orders/<int:order_id>/refund-status/")
    @login_required
    def admin_order_refund_status(order_id):
        order = db.session.get(Order, order_id)
        if order is None or not order.refund_request_id:
            abort(404)
        try:
            state = refund_state(order.refund_request_id)
            label = state.get("label") or "unknown"
            order.refund_status = label
            if label == "finished":
                order.status = "refunded"
                order.refunded_at = datetime.now(timezone.utc).replace(tzinfo=None)
            elif label == "canceled":
                order.status = "paid"
            else:
                order.status = "refund_processing"
            db.session.commit()
            flash(f"Статус возврата: {label}.", "success")
        except Exception:
            logger.exception("Robokassa: не удалось проверить возврат #%s", order.id)
            flash("Не удалось проверить статус возврата.", "error")
        return redirect(url_for("admin_orders"))

    @app.post("/admin/orders/<int:order_id>/refund/")
    @login_required
    def admin_order_refund(order_id):
        order = db.session.get(Order, order_id)
        if order is None:
            abort(404)
        if order.status not in {"paid", "refund_failed"}:
            flash("Возврат доступен только для оплаченного заказа.", "error")
            return redirect(url_for("admin_orders"))
        product = PRODUCTS_BY_SLUG.get(order.product_slug)
        if product is None:
            # A paid order remains refundable after removal from the catalog.
            # Portal orders describe services; preserve their recorded name and amount.
            product = {
                "slug": order.product_slug,
                "name": order.product_name,
                "price": order.amount,
                "payment_object": "service",
            }

        raw_amount = (request.form.get("amount") or "").strip().replace(",", ".")
        refund_amount = None
        if raw_amount:
            try:
                refund_amount = Decimal(raw_amount)
            except InvalidOperation:
                flash("Некорректная сумма возврата.", "error")
                return redirect(url_for("admin_orders"))
            if refund_amount <= 0 or refund_amount > Decimal(order.amount):
                flash("Сумма возврата должна быть больше 0 и не больше суммы заказа.", "error")
                return redirect(url_for("admin_orders"))

        try:
            result = create_refund(order, product, app.config, refund_amount)
            order.robokassa_op_key = result["op_key"]
            order.refund_request_id = result["request_id"]
            order.refund_amount = refund_amount or order.amount
            order.refund_status = "processing"
            order.status = "refund_processing"
            db.session.commit()
            flash("Возврат отправлен в Robokassa. Статус: обрабатывается.", "success")
        except Exception:
            db.session.rollback()
            logger.exception("Robokassa: возврат заказа #%s не выполнен", order.id)
            order = db.session.get(Order, order_id)
            order.status = "refund_failed"
            order.refund_status = "error"
            db.session.commit()
            flash("Возврат не выполнен. Проверьте Password3 и доступность функции REFUND.", "error")
        return redirect(url_for("admin_orders"))

    @app.route("/offer/")
    def offer():
        return render_template("offer.html", page_id="legal")

    @app.route("/payment-and-refunds/")
    def payment_and_refunds():
        return render_template("payment_terms.html", page_id="legal")

    @app.route("/privacy/")
    def privacy():
        return render_template("privacy.html", page_id="legal")

    @app.route("/consent/")
    def consent():
        return render_template("consent.html", page_id="legal")

    @app.route("/admin/login/", methods=["GET", "POST"])
    def admin_login():
        if current_user.is_authenticated:
            return redirect(url_for("admin_inquiries"))
        form = LoginForm()
        client_key = hash_ip(request.remote_addr) or "anon"
        if request.method == "POST" and not login_limiter.allow(
            f"admin-login:{client_key}"
        ):
            logger.warning("Лимит попыток входа превышен: %s", client_key)
            flash("Слишком много попыток входа. Повторите через 15 минут.", "error")
            return (
                render_template("admin/login.html", form=form, page_id="admin"),
                429,
                {"Retry-After": "900"},
            )
        if form.validate_on_submit():
            user = AdminUser.query.filter_by(username=form.username.data.strip()).first()
            if user and user.check_password(form.password.data):
                login_user(user)
                logger.info("Вход в админку: %s", user.username)
                return redirect(url_for("admin_inquiries"))
            logger.warning("Неудачный вход: %s", form.username.data)
            flash("Неверный логин или пароль.", "error")
        return render_template("admin/login.html", form=form, page_id="admin")

    @app.route("/admin/logout/")
    @login_required
    def admin_logout():
        logger.info("Выход из админки: %s", current_user.username)
        logout_user()
        flash("Вы вышли из панели.", "info")
        return redirect(url_for("admin_login"))

    @app.route("/admin/")
    @login_required
    def admin_inquiries():
        status = request.args.get("status", "all")
        selected_project = request.args.get("project", "")
        if selected_project and get_demo(selected_project) is None:
            abort(400)
        today = datetime.now(MOSCOW).date()
        start_raw = request.args.get("visits_from", today.replace(day=1).isoformat())
        end_raw = request.args.get("visits_to", today.isoformat())
        range_error = None
        visits_in_range = None
        try:
            start_day = date.fromisoformat(start_raw)
            end_day = date.fromisoformat(end_raw)
            if start_day > end_day or (end_day - start_day).days > 366:
                raise ValueError("Неверный период")
            start_utc = datetime.combine(start_day, datetime.min.time(), MOSCOW).astimezone(timezone.utc).replace(tzinfo=None)
            end_utc = datetime.combine(end_day + timedelta(days=1), datetime.min.time(), MOSCOW).astimezone(timezone.utc).replace(tzinfo=None)
            visits_in_range = PortalVisit.query.filter(
                PortalVisit.started_at >= start_utc,
                PortalVisit.started_at < end_utc,
            ).count()
        except (ValueError, OverflowError):
            range_error = "Выберите даты по порядку; период не длиннее одного года."
        query = Inquiry.query.order_by(Inquiry.created_at.desc())
        if selected_project:
            query = query.filter(Inquiry.message.startswith(f"[Проект: {selected_project} — ", autoescape=True))
        if status == "spam":
            query = query.filter(Inquiry.spam_flag.has())
        else:
            query = query.filter(~Inquiry.spam_flag.has())
        if status == "unread":
            query = query.filter_by(is_read=False)
        elif status == "read":
            query = query.filter_by(is_read=True)
        inquiries = query.all()
        unread_count = Inquiry.query.filter_by(is_read=False).filter(~Inquiry.spam_flag.has()).count()
        spam_count = InquirySpam.query.count()
        auto_reply_today = InquiryAutoReply.query.filter(
            InquiryAutoReply.attempted_at >= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
        )
        return render_template(
            "admin/inquiries.html",
            demo_projects=all_demos(),
            selected_project=selected_project,
            inquiries=inquiries,
            status=status,
            unread_count=unread_count,
            spam_count=spam_count,
            auto_reply_sent=auto_reply_today.filter_by(sent=True).count(),
            auto_reply_failed=auto_reply_today.filter_by(sent=False).count(),
            auto_reply_enabled=bool(app.config.get("INQUIRY_AUTO_REPLY_ENABLED")),
            smtp_ready=bool(app.config.get("SMTP_USERNAME") and app.config.get("SMTP_PASSWORD")),
            visits_from=start_raw,
            visits_to=end_raw,
            visits_in_range=visits_in_range,
            range_error=range_error,
            page_id="admin",
        )

    def prepare_article_form(article: Article | None = None) -> ArticleForm:
        form = ArticleForm(obj=article)
        form.rubric_id.choices = [
            (rubric.id, f"{SECTIONS.get(rubric.section, {}).get('title', rubric.section)} · {rubric.name}")
            for rubric in Rubric.query.order_by(Rubric.section, Rubric.name).all()
        ]
        if article is not None and request.method == "GET":
            form.tags.data = ", ".join(article.tag_names)
            form.sources.data = sources_as_text(article)
            form.reviewed_confirmed.data = article.reviewed_at is not None
        if article is not None and article.is_public:
            form.status.choices = [
                *form.status.choices,
                ("published", "Опубликовано"),
            ]
        return form

    @app.route("/admin/articles/")
    @login_required
    def admin_articles():
        articles = Article.query.order_by(Article.updated_at.desc()).all()
        view_counts = dict(
            db.session.query(ArticleView.article_id, func.count(ArticleView.id))
            .group_by(ArticleView.article_id)
            .all()
        )
        return render_template(
            "admin/articles.html",
            articles=articles,
            view_counts=view_counts,
            status_labels=STATUS_LABELS,
            page_id="admin",
        )

    @app.route("/admin/imports/life-os/", methods=["GET", "POST"])
    @login_required
    def admin_lifeos_import():
        raw = ""
        if request.method == "POST":
            raw = request.form.get("package", "")
            try:
                record, created = import_lifeos_package(raw)
                if created:
                    logger.info("Life-OS: импортирован пакет %s в черновик #%s", record.package_id, record.article_id)
                    flash("Пакет принят. Создан только черновик; публикация требует проверки.", "success")
                else:
                    flash("Этот пакет уже импортирован — дубликат не создан.", "info")
                return redirect(url_for("admin_article_edit", article_id=record.article_id))
            except ImportValidationError as exc:
                db.session.rollback()
                logger.warning("Life-OS: пакет отклонён: %s", exc)
                flash(str(exc), "error")
        imports = ImportPackage.query.order_by(ImportPackage.created_at.desc()).limit(50).all()
        return render_template("admin/lifeos_import.html", package=raw, imports=imports, page_id="admin")

    @app.route("/admin/articles/new/", methods=["GET", "POST"])
    @login_required
    def admin_article_create():
        article = Article()
        form = prepare_article_form()
        if form.validate_on_submit():
            if Article.query.filter_by(slug=form.slug.data.strip().lower()).first():
                form.slug.errors.append("Такой постоянный адрес уже используется.")
            else:
                errors = apply_article_form(article, form)
                if not errors:
                    db.session.add(article)
                    db.session.commit()
                    logger.info("Создан черновик статьи #%s", article.id)
                    flash("Материал сохранён. Проверьте предпросмотр перед публикацией.", "success")
                    return redirect(url_for("admin_article_edit", article_id=article.id))
                for error in errors:
                    flash(error, "error")
        return render_template(
            "admin/article_form.html",
            form=form,
            article=None,
            page_id="admin",
        )

    @app.route("/admin/articles/<int:article_id>/edit/", methods=["GET", "POST"])
    @login_required
    def admin_article_edit(article_id: int):
        article = db.session.get(Article, article_id)
        if article is None:
            abort(404)
        form = prepare_article_form(article)
        if form.validate_on_submit():
            duplicate = Article.query.filter(
                Article.slug == form.slug.data.strip().lower(),
                Article.id != article.id,
            ).first()
            if duplicate:
                form.slug.errors.append("Такой постоянный адрес уже используется.")
            else:
                errors = apply_article_form(article, form)
                if not errors:
                    db.session.commit()
                    logger.info("Статья #%s обновлена", article.id)
                    flash("Изменения сохранены.", "success")
                    return redirect(url_for("admin_article_edit", article_id=article.id))
                for error in errors:
                    flash(error, "error")
        return render_template(
            "admin/article_form.html",
            form=form,
            article=article,
            page_id="admin",
        )

    @app.route("/admin/articles/<int:article_id>/preview/")
    @login_required
    def admin_article_preview(article_id: int):
        article = db.session.get(Article, article_id)
        if article is None:
            abort(404)
        return render_template(
            "material_detail.html",
            article=article,
            related=[],
            content_type_labels=CONTENT_TYPE_LABELS,
            preview=True,
            page_id="admin",
        )

    @app.post("/admin/articles/<int:article_id>/publish/")
    @login_required
    def admin_article_publish(article_id: int):
        article = db.session.get(Article, article_id)
        if article is None:
            abort(404)
        errors = article.publish()
        if errors:
            flash("Публикация заблокирована: " + ", ".join(errors) + ".", "error")
            return redirect(url_for("admin_article_edit", article_id=article.id))
        db.session.commit()
        logger.info("Статья #%s опубликована", article.id)
        flash("Материал опубликован и добавлен в публичный каталог.", "success")
        return redirect(url_for("admin_article_edit", article_id=article.id))

    @app.post("/admin/articles/<int:article_id>/unpublish/")
    @login_required
    def admin_article_unpublish(article_id: int):
        article = db.session.get(Article, article_id)
        if article is None:
            abort(404)
        article.unpublish()
        db.session.commit()
        logger.info("Статья #%s снята с публикации", article.id)
        flash("Материал снят с публикации, публичный URL закрыт.", "info")
        return redirect(url_for("admin_article_edit", article_id=article.id))

    @app.post("/admin/inquiries/<int:inquiry_id>/read/")
    @login_required
    def admin_mark_read(inquiry_id: int):
        inquiry = db.session.get(Inquiry, inquiry_id)
        if not inquiry:
            abort(404)
        inquiry.mark_read()
        db.session.commit()
        logger.info("Заявка #%s отмечена прочитанной", inquiry_id)
        flash("Заявка отмечена как прочитанная.", "success")
        return redirect(url_for("admin_inquiries", status=request.args.get("status", "all")))

    @app.post("/admin/inquiries/<int:inquiry_id>/spam/")
    @login_required
    def admin_mark_spam(inquiry_id: int):
        inquiry = db.session.get(Inquiry, inquiry_id)
        if not inquiry:
            abort(404)
        if inquiry.spam_flag is None:
            inquiry.spam_flag = InquirySpam()
            inquiry.mark_read()
            db.session.commit()
        logger.info("Заявка #%s помечена как спам", inquiry_id)
        flash("Заявка перемещена в спам.", "success")
        return redirect(url_for("admin_inquiries", status=request.args.get("status", "all")))

    @app.post("/admin/inquiries/<int:inquiry_id>/restore/")
    @login_required
    def admin_restore_inquiry(inquiry_id: int):
        inquiry = db.session.get(Inquiry, inquiry_id)
        if not inquiry:
            abort(404)
        if inquiry.spam_flag is not None:
            inquiry.spam_flag = None
            db.session.commit()
        logger.info("Заявка #%s восстановлена из спама", inquiry_id)
        flash("Заявка возвращена в список.", "success")
        return redirect(url_for("admin_inquiries", status=request.args.get("status", "all")))

    @app.post("/admin/inquiries/<int:inquiry_id>/delete/")
    @login_required
    def admin_delete(inquiry_id: int):
        inquiry = db.session.get(Inquiry, inquiry_id)
        if not inquiry:
            abort(404)
        db.session.delete(inquiry)
        db.session.commit()
        logger.info("Заявка #%s удалена", inquiry_id)
        flash("Заявка удалена.", "info")
        return redirect(url_for("admin_inquiries", status=request.args.get("status", "all")))

    @app.route("/robots.txt")
    def robots():
        body = (
            "User-agent: *\n"
            "Allow: /\n"
            "Disallow: /admin/\n"
            f"Sitemap: {app.config['SITE_URL']}/sitemap.xml\n"
        )
        return body, 200, {"Content-Type": "text/plain; charset=utf-8"}

    @app.route("/sitemap.xml")
    def sitemap():
        origin = app.config["SITE_URL"]
        pages = [
            origin + "/",
            origin + url_for("cases_list"),
            origin + url_for("projects_catalog"),
            origin + url_for("psychologist_demo"),
            origin + url_for("library_catalog"),
            origin + url_for("editorial_workshop"),
            origin + url_for("contact"),
            origin + url_for("about_author"),
            origin + url_for("offer"),
            origin + url_for("payment_and_refunds"),
            origin + url_for("privacy"),
            origin + url_for("consent"),
            origin + url_for("clinical_guidelines_catalog"),
            origin + url_for("products_catalog"),
            origin + url_for("force_team_landing"),
            origin + url_for("elan_landing"),
        ]
        pages.extend(origin + demo["url"] for demo in all_demos() if demo["slug"] != "psychologist-landing")
        pages.extend(
            origin + url_for("direction_detail", slug=slug) for slug in SECTIONS
        )
        pages.extend(
            origin + url_for("topic_detail", section_slug=section_slug, topic_slug=topic["slug"])
            for section_slug, section in SECTIONS.items()
            for topic in section["topics"]
        )
        pages.extend(
            origin + url_for("prompt_detail", category=item["category"], slug=item["slug"])
            for item in all_prompts()
        )
        pages.extend(origin + url_for("case_detail", slug=case["slug"]) for case in get_all_cases())
        pages.append(origin + url_for("materials_catalog"))
        pages.extend(
            origin + url_for("material_detail", slug=article.slug)
            for article in published_articles().all()
        )
        pages.extend(
            origin + url_for("library_detail", slug=item["slug"])
            for item in LIBRARY_ITEMS
            if item["file"]
        )
        xml_urls = "".join(f"<url><loc>{page}</loc></url>" for page in pages)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{xml_urls}</urlset>"
        )
        return xml, 200, {"Content-Type": "application/xml; charset=utf-8"}

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html", page_id="error"), 404

    @app.errorhandler(500)
    def server_error(_error):
        logger.exception("Внутренняя ошибка сервера")
        return render_template("errors/500.html", page_id="error"), 500

    @app.cli.command("order-notifications")
    @click.option("--limit", default=5, type=click.IntRange(1, 100), show_default=True)
    def order_notifications_command(limit):
        """Обработать очередь писем; не создаёт платежей и возвратов."""
        click.echo(json.dumps(process_notifications(app.config, limit=limit), ensure_ascii=False))

    @app.cli.command("order-email-status")
    def order_email_status_command():
        """Готовность и счётчики очереди без адресов, ссылок и секретов."""
        counts = dict(db.session.query(OrderNotification.status, func.count(OrderNotification.id)).group_by(OrderNotification.status).all())
        click.echo(json.dumps({
            "enabled": bool(app.config.get("ORDER_EMAIL_ENABLED")),
            "smtp_ready": smtp_ready(app.config),
            "missing": [key for key in ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD") if not app.config.get(key)],
            "ssl_tls_conflict": bool(app.config.get("SMTP_USE_SSL") and app.config.get("SMTP_USE_TLS")),
            "smtp_encryption_missing": not (app.config.get("SMTP_USE_SSL") or app.config.get("SMTP_USE_TLS", True)),
            "queue": counts,
        }, ensure_ascii=False))

    with app.app_context():
        db.create_all()
        ensure_admin(app)
        ensure_editorial_seed()
        try:
            stats = sync_guidelines_registry(BASE_DIR / "data" / "clinical_guidelines.json")
            logger.info("Карточки рекомендаций загружены из GitHub-реестра: %s", stats)
        except (OSError, ValueError, GuidelineValidationError):
            db.session.rollback()
            logger.exception("Не удалось загрузить реестр клинических рекомендаций")

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    # PaaS передаёт PORT — слушаем все интерфейсы. Локально остаёмся на localhost.
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    debug = os.environ.get("FLASK_ENV", "development") != "production"
    logger.info("Запуск сервера на %s:%s", host, port)
    app.run(host=host, port=port, debug=debug)
