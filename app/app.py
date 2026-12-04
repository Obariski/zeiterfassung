"""SAII Zeiterfassung – einfache Stempel-App (Flask + PostgreSQL).

Funktionen:
  - Login (Benutzer in der Datenbank, Passwörter gehasht)
  - Arbeitsbeginn / Arbeitsende stempeln
  - Eigene Stempelungen anzeigen
  - Adminbereich mit allen Stempelungen
  - /health für Monitoring (prüft die Datenbank)
Alle Ereignisse werden als JSON-Zeile auf stdout geloggt (für Filebeat/ELK).
"""
import json
import logging
import os
import sys
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, redirect, render_template_string, request, session, url_for
from sqlalchemy import (Column, DateTime, ForeignKey, Integer, MetaData, String, Table,
                        create_engine, insert, select, text)
from werkzeug.security import check_password_hash, generate_password_hash

# ---------- Konfiguration (alles über Umgebungsvariablen, keine Secrets im Code) ----------
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///zeiterfassung.db")
SECRET_KEY = os.environ.get("SECRET_KEY", "nur-fuer-lokale-tests")
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")          # wird beim ersten Start angelegt
DEMO_USER = os.environ.get("DEMO_USER", "mitarbeiter")
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD")
APP_VERSION = os.environ.get("APP_VERSION", "dev")

# ---------- Logging als JSON ----------
class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": "zeiterfassung",
            "message": record.getMessage(),
        }
        entry.update(getattr(record, "extra_fields", {}))
        return json.dumps(entry, ensure_ascii=False)

handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
log = logging.getLogger("zeiterfassung")
log.setLevel(logging.INFO)
log.addHandler(handler)
log.propagate = False

def event(level, message, **fields):
    log.log(level, message, extra={"extra_fields": fields})

# ---------- Datenbank ----------
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
meta = MetaData()
users = Table("users", meta,
              Column("id", Integer, primary_key=True),
              Column("username", String(50), unique=True, nullable=False),
              Column("password_hash", String(255), nullable=False),
              Column("role", String(10), nullable=False, default="user"))
stamps = Table("stamps", meta,
               Column("id", Integer, primary_key=True),
               Column("user_id", Integer, ForeignKey("users.id"), nullable=False),
               Column("kind", String(10), nullable=False),          # "kommen" / "gehen"
               Column("ts", DateTime(timezone=True), nullable=False))

def init_db():
    meta.create_all(engine)
    with engine.begin() as con:
        for name, pw, role in ((ADMIN_USER, ADMIN_PASSWORD, "admin"), (DEMO_USER, DEMO_PASSWORD, "user")):
            if not pw:
                continue
            exists = con.execute(select(users.c.id).where(users.c.username == name)).first()
            if not exists:
                con.execute(insert(users).values(username=name, password_hash=generate_password_hash(pw), role=role))
                event(logging.INFO, "Benutzer angelegt", event_action="user-created", user_name=name, role=role)

# ---------- Web ----------
app = Flask(__name__)
app.secret_key = SECRET_KEY

PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>SAII Zeiterfassung</title>
<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;color:#222}
h1{font-size:1.5rem}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px;text-align:left}
th{background:#eef3fb}button{padding:10px 18px;margin-right:8px;font-size:1rem;cursor:pointer}
.msg{padding:8px;background:#e5f4e4;border:1px solid #9c9}.err{background:#fbebeb;border-color:#d99}
nav a{margin-right:12px}input{padding:6px;margin:4px 0;width:240px}</style></head><body>
<h1>SAII Zeiterfassung</h1>
{% if session.get('user') %}<nav>Angemeldet als <b>{{ session['user'] }}</b> ({{ session['role'] }}) ·
<a href="{{ url_for('index') }}">Stempeln</a>{% if session['role']=='admin' %}<a href="{{ url_for('admin') }}">Adminbereich</a>{% endif %}
<a href="{{ url_for('logout') }}">Abmelden</a></nav><hr>{% endif %}
{% if msg %}<p class="msg {{ 'err' if err else '' }}">{{ msg }}</p>{% endif %}
{{ body|safe }}
<p style="color:#888;font-size:.8rem">Version {{ version }}</p></body></html>"""

def page(body, msg=None, err=False):
    return render_template_string(PAGE, body=body, msg=msg, err=err, version=APP_VERSION)

def login_required(role=None):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            if not session.get("user"):
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                event(logging.WARNING, "Zugriff verweigert", event_action="access-denied",
                      user_name=session.get("user"), path=request.path)
                return page("<p>Kein Zugriff.</p>", "Nur für Administratoren.", True), 403
            return f(*a, **kw)
        return wrapper
    return deco

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = request.form.get("username", "")
        pw = request.form.get("password", "")
        with engine.connect() as con:
            row = con.execute(select(users).where(users.c.username == name)).mappings().first()
        if row and check_password_hash(row["password_hash"], pw):
            session.update(user=row["username"], uid=row["id"], role=row["role"])
            event(logging.INFO, "Login erfolgreich", event_action="app-login", event_outcome="success",
                  user_name=name, source_ip=request.remote_addr)
            return redirect(url_for("index"))
        event(logging.WARNING, "Login fehlgeschlagen", event_action="app-login", event_outcome="failure",
              user_name=name, source_ip=request.remote_addr)
        return page(LOGIN_FORM, "Benutzername oder Passwort falsch.", True), 401
    return page(LOGIN_FORM)

LOGIN_FORM = """<form method="post"><label>Benutzername<br><input name="username" autofocus></label><br>
<label>Passwort<br><input name="password" type="password"></label><br><button>Anmelden</button></form>"""

@app.route("/logout")
def logout():
    event(logging.INFO, "Logout", event_action="app-logout", user_name=session.get("user"))
    session.clear()
    return redirect(url_for("login"))

def stamp_table(rows, with_user=False):
    head = "<tr>" + ("<th>Benutzer</th>" if with_user else "") + "<th>Art</th><th>Zeit (UTC)</th></tr>"
    body = "".join("<tr>" + (f"<td>{r['username']}</td>" if with_user else "") +
                   f"<td>{'Arbeitsbeginn' if r['kind']=='kommen' else 'Arbeitsende'}</td>"
                   f"<td>{r['ts']:%d.%m.%Y %H:%M:%S}</td></tr>" for r in rows)
    return f"<table>{head}{body or '<tr><td colspan=3>Noch keine Stempelungen.</td></tr>'}</table>"

@app.route("/", methods=["GET", "POST"])
@login_required()
def index():
    msg = None
    if request.method == "POST":
        kind = request.form.get("kind")
        if kind in ("kommen", "gehen"):
            with engine.begin() as con:
                con.execute(insert(stamps).values(user_id=session["uid"], kind=kind, ts=datetime.now(timezone.utc)))
            event(logging.INFO, "Stempelung erfasst", event_action="stamp", stamp_kind=kind, user_name=session["user"])
            msg = "Arbeitsbeginn gestempelt." if kind == "kommen" else "Arbeitsende gestempelt."
    with engine.connect() as con:
        rows = con.execute(select(stamps.c.kind, stamps.c.ts).where(stamps.c.user_id == session["uid"])
                           .order_by(stamps.c.ts.desc()).limit(20)).mappings().all()
    body = ("<form method='post'><button name='kind' value='kommen'>Arbeitsbeginn</button>"
            "<button name='kind' value='gehen'>Arbeitsende</button></form><h2>Meine Stempelungen</h2>" + stamp_table(rows))
    return page(body, msg)

@app.route("/admin")
@login_required(role="admin")
def admin():
    with engine.connect() as con:
        rows = con.execute(select(users.c.username, stamps.c.kind, stamps.c.ts)
                           .join(users, users.c.id == stamps.c.user_id)
                           .order_by(stamps.c.ts.desc()).limit(200)).mappings().all()
    return page("<h2>Adminbereich – alle Stempelungen</h2>" + stamp_table(rows, with_user=True))

@app.route("/health")
def health():
    try:
        with engine.connect() as con:
            con.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok", "version": APP_VERSION}, 200
    except Exception as exc:  # Datenbank nicht erreichbar
        event(logging.ERROR, "Health-Check fehlgeschlagen: Datenbank nicht erreichbar",
              event_action="health", event_outcome="failure", error=str(exc)[:200])
        return {"status": "error", "database": "down", "version": APP_VERSION}, 503

def wait_for_db(attempts=30, delay=2):
    """Beim Start von Kubernetes kann PostgreSQL noch nicht bereit sein – kurz warten."""
    import time
    for i in range(1, attempts + 1):
        try:
            init_db()
            return
        except Exception as exc:
            event(logging.WARNING, "Datenbank noch nicht bereit", event_action="startup",
                  attempt=i, error=str(exc)[:200])
            time.sleep(delay)
    raise SystemExit("Datenbank nicht erreichbar")

wait_for_db()
event(logging.INFO, "Zeiterfassung gestartet", event_action="startup", version=APP_VERSION)
