"""Sistema de captura y cotizaciones - Geotecnia Control de Calidad y Construcciones S.A. de C.V."""
import os
import secrets
import sqlite3
from datetime import date, datetime
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("GEO_DB", os.path.join(BASE, "geotecnia.db"))
IVA = 0.16

app = Flask(__name__)


def _secret_key():
    env = os.environ.get("GEO_SECRET")
    if env:
        return env
    path = os.path.join(BASE, ".secret_key")
    if not os.path.exists(path):
        with open(path, "w") as fh:
            fh.write(secrets.token_hex(32))
        os.chmod(path, 0o600)
    with open(path) as fh:
        return fh.read().strip()


app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

# ---------------------------------------------------------------- permisos
ROLES = {
    "cotizaciones_inventario": {
        "nombre": "Cotizaciones e inventario",
        "perms": {"cot_ver", "cot_edit", "cap_crear", "cap_ver", "inv_ver", "inv_edit", "esp_ver"},
    },
    "supervisor": {
        "nombre": "Supervisor",
        "perms": {"cot_ver", "esp_ver", "cap_ver", "cap_validar", "cap_corregir", "inv_ver", "bitacora"},
    },
    "captura": {
        "nombre": "Captura de datos",
        "perms": {"cap_crear", "cap_ver"},
    },
    "cotizaciones": {
        "nombre": "Cotizaciones",
        "perms": {"cot_ver", "cot_edit"},
    },
    "consulta_especimenes": {
        "nombre": "Consulta de especímenes",
        "perms": {"esp_ver"},
    },
    "seguimiento_especimenes": {
        "nombre": "Seguimiento de especímenes",
        "perms": {"esp_ver", "esp_edit"},
    },
}

USUARIOS_INICIALES = [
    ("monica", "Mónica", "cotizaciones_inventario"),
    ("amadeo", "Ing. Amadeo", "supervisor"),
    ("pedro", "Pedro", "captura"),
    ("eduardo", "Eduardo", "cotizaciones"),
    ("terw", "Ing. Terw", "consulta_especimenes"),
    ("erika", "Erika", "seguimiento_especimenes"),
]

MATERIALES_INICIALES = [
    ("Cemento", "kg"),
    ("Arena", "m³"),
    ("Grava", "m³"),
    ("Aditivo", "L"),
    ("Moldes cilíndricos 15x30", "pza"),
]

ESTATUS_COT = ["borrador", "enviada", "aprobada", "rechazada"]
SEGUIMIENTO = {
    "pendiente_ensaye": "Pendiente de ensaye",
    "ensayado": "Ensayado",
    "informe_emitido": "Informe emitido",
}
VALIDACION = {"pendiente": "Pendiente", "validado": "Validado", "corregir": "Por corregir"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT UNIQUE NOT NULL,
    nombre TEXT NOT NULL,
    rol TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    must_change INTEGER NOT NULL DEFAULT 1,
    activo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS cotizaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero TEXT UNIQUE NOT NULL,
    clave_obra TEXT,
    cliente TEXT NOT NULL,
    obra TEXT,
    contacto TEXT,
    telefono TEXT,
    correo TEXT,
    fecha TEXT NOT NULL,
    estatus TEXT NOT NULL DEFAULT 'borrador',
    notas TEXT,
    subtotal REAL NOT NULL DEFAULT 0,
    iva REAL NOT NULL DEFAULT 0,
    total REAL NOT NULL DEFAULT 0,
    creado_por INTEGER REFERENCES usuarios(id),
    actualizado_por INTEGER REFERENCES usuarios(id),
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cotizacion_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cotizacion_id INTEGER NOT NULL REFERENCES cotizaciones(id) ON DELETE CASCADE,
    concepto TEXT NOT NULL,
    resistencia TEXT,
    edad_dias INTEGER,
    cilindros INTEGER NOT NULL DEFAULT 1,
    precio_unitario REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS especimenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cotizacion_id INTEGER NOT NULL REFERENCES cotizaciones(id),
    clave TEXT,
    informe_no TEXT NOT NULL,
    ensaye_no INTEGER NOT NULL,
    fecha_colado TEXT NOT NULL,
    elemento TEXT NOT NULL,
    fecha_ensaye TEXT,
    revenimiento_cm REAL,
    peso_kg REAL,
    edad_dias INTEGER,
    tipo_concreto TEXT,
    diam1 REAL, diam2 REAL, prom_diam REAL,
    alt1 REAL, alt2 REAL, prom_alt REAL,
    validacion TEXT NOT NULL DEFAULT 'pendiente',
    comentario_supervisor TEXT,
    validado_por INTEGER REFERENCES usuarios(id),
    validado_en TEXT,
    seguimiento TEXT NOT NULL DEFAULT 'pendiente_ensaye',
    seguimiento_nota TEXT,
    capturado_por INTEGER REFERENCES usuarios(id),
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS materiales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT UNIQUE NOT NULL,
    unidad TEXT NOT NULL,
    existencia REAL NOT NULL DEFAULT 0,
    minimo REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS movimientos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER NOT NULL REFERENCES materiales(id),
    tipo TEXT NOT NULL,
    cantidad REAL NOT NULL,
    cotizacion_id INTEGER REFERENCES cotizaciones(id),
    nota TEXT,
    usuario_id INTEGER REFERENCES usuarios(id),
    fecha TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER REFERENCES usuarios(id),
    accion TEXT NOT NULL,
    entidad TEXT,
    entidad_id INTEGER,
    detalle TEXT,
    fecha TEXT NOT NULL
);
"""


# ---------------------------------------------------------------- base de datos
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, args=(), one=False):
    rows = get_db().execute(sql, args).fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def ex(sql, args=()):
    cur = get_db().execute(sql, args)
    get_db().commit()
    return cur.lastrowid


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hoy():
    return date.today().isoformat()


def init_db():
    """Crea tablas y usuarios iniciales. Devuelve {usuario: contraseña_temporal} si los creó."""
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    creds = {}
    if db.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0:
        for usuario, nombre, rol in USUARIOS_INICIALES:
            temp = secrets.token_urlsafe(9)
            creds[usuario] = temp
            db.execute(
                "INSERT INTO usuarios (usuario, nombre, rol, password_hash, must_change) VALUES (?,?,?,?,1)",
                (usuario, nombre, rol, generate_password_hash(temp)),
            )
    if db.execute("SELECT COUNT(*) FROM materiales").fetchone()[0] == 0:
        db.executemany("INSERT INTO materiales (nombre, unidad) VALUES (?,?)", MATERIALES_INICIALES)
    db.commit()
    db.close()
    return creds


def log(accion, entidad=None, entidad_id=None, detalle=None):
    ex(
        "INSERT INTO bitacora (usuario_id, accion, entidad, entidad_id, detalle, fecha) VALUES (?,?,?,?,?,?)",
        (session.get("uid"), accion, entidad, entidad_id, detalle, now()),
    )


# ---------------------------------------------------------------- utilidades
def num(valor):
    if valor is None:
        return None
    valor = str(valor).strip().replace(",", "")
    if valor == "":
        return None
    try:
        return float(valor)
    except ValueError:
        return None


def entero(valor, defecto=None):
    n = num(valor)
    return int(n) if n is not None else defecto


def fecha_valida(valor):
    try:
        return date.fromisoformat(valor).isoformat() if valor else None
    except ValueError:
        return None


def siguiente_numero_cotizacion():
    anio = date.today().year
    prefijo = f"COT-{anio}-"
    ultimo = q("SELECT numero FROM cotizaciones WHERE numero LIKE ? ORDER BY id DESC LIMIT 1", (prefijo + "%",), one=True)
    n = int(ultimo["numero"].split("-")[-1]) + 1 if ultimo else 1
    return f"{prefijo}{n:04d}"


# ---------------------------------------------------------------- sesión y permisos
def usuario_actual():
    if "user" not in g:
        uid = session.get("uid")
        g.user = q("SELECT * FROM usuarios WHERE id=? AND activo=1", (uid,), one=True) if uid else None
    return g.user


def can(perm):
    u = usuario_actual()
    return bool(u and perm in ROLES.get(u["rol"], {}).get("perms", set()))


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not usuario_actual():
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return wrapper


def permiso(*perms):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if not any(can(p) for p in perms):
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def proteger():
    if request.method == "POST":
        enviado = request.form.get("csrf", "")
        if not enviado or not secrets.compare_digest(enviado, session.get("csrf", "")):
            abort(400, "Token de seguridad inválido. Recarga la página e inténtalo de nuevo.")
    u = usuario_actual()
    if u and u["must_change"] and request.endpoint not in ("cambiar_password", "logout", "static"):
        return redirect(url_for("cambiar_password"))


@app.context_processor
def inyectar():
    logo_png = os.path.join(BASE, "static", "img", "logo.png")
    logo = "img/logo.png" if os.path.exists(logo_png) else "img/logo.svg"
    return {
        "can": can,
        "csrf_token": csrf_token,
        "user": usuario_actual(),
        "rol_nombre": ROLES.get(usuario_actual()["rol"], {}).get("nombre", "") if usuario_actual() else "",
        "logo_url": url_for("static", filename=logo),
        "VALIDACION": VALIDACION,
        "SEGUIMIENTO": SEGUIMIENTO,
        "ESTATUS_COT": ESTATUS_COT,
        "empresa": "Geotecnia Control de Calidad y Construcciones S.A. de C.V.",
    }


@app.template_filter("money")
def money(v):
    return f"${(v or 0):,.2f}"


@app.errorhandler(403)
def prohibido(_e):
    return render_template("error.html", codigo=403, mensaje="Tu perfil no tiene permiso para esta sección."), 403


@app.errorhandler(404)
def no_encontrado(_e):
    return render_template("error.html", codigo=404, mensaje="No encontramos lo que buscas."), 404


@app.errorhandler(400)
def mala_peticion(e):
    return render_template("error.html", codigo=400, mensaje=getattr(e, "description", "Solicitud inválida.")), 400


# ---------------------------------------------------------------- acceso
@app.route("/login", methods=["GET", "POST"])
def login():
    if usuario_actual():
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip().lower()
        pw = request.form.get("password", "")
        fila = q("SELECT * FROM usuarios WHERE usuario=? AND activo=1", (usuario,), one=True)
        if fila and check_password_hash(fila["password_hash"], pw):
            session.clear()
            session["uid"] = fila["id"]
            csrf_token()
            log("login", "usuario", fila["id"])
            destino = request.args.get("next", "")
            return redirect(destino if destino.startswith("/") and not destino.startswith("//") else url_for("dashboard"))
        flash("Usuario o contraseña incorrectos.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/cuenta/password", methods=["GET", "POST"])
@login_required
def cambiar_password():
    u = usuario_actual()
    if request.method == "POST":
        actual = request.form.get("actual", "")
        nueva = request.form.get("nueva", "")
        repetir = request.form.get("repetir", "")
        if not check_password_hash(u["password_hash"], actual):
            flash("La contraseña actual no es correcta.", "error")
        elif len(nueva) < 8:
            flash("La nueva contraseña debe tener al menos 8 caracteres.", "error")
        elif nueva != repetir:
            flash("Las contraseñas nuevas no coinciden.", "error")
        elif nueva == actual:
            flash("La nueva contraseña debe ser distinta a la actual.", "error")
        else:
            ex("UPDATE usuarios SET password_hash=?, must_change=0 WHERE id=?", (generate_password_hash(nueva), u["id"]))
            log("cambio_password", "usuario", u["id"])
            flash("Contraseña actualizada.", "ok")
            return redirect(url_for("dashboard"))
    return render_template("password.html")


# ---------------------------------------------------------------- inicio
@app.route("/")
@login_required
def dashboard():
    datos = {}
    if can("cot_ver"):
        datos["cot_por_estatus"] = q("SELECT estatus, COUNT(*) n FROM cotizaciones GROUP BY estatus")
        datos["cot_recientes"] = q("SELECT * FROM cotizaciones ORDER BY id DESC LIMIT 5")
    if can("cap_validar"):
        datos["por_validar"] = q("SELECT COUNT(*) n FROM especimenes WHERE validacion='pendiente'", one=True)["n"]
    if can("esp_ver"):
        datos["esp_pend"] = q("SELECT COUNT(*) n FROM especimenes WHERE seguimiento='pendiente_ensaye'", one=True)["n"]
        datos["proximos"] = q(
            "SELECT e.*, c.numero FROM especimenes e JOIN cotizaciones c ON c.id=e.cotizacion_id "
            "WHERE e.seguimiento='pendiente_ensaye' AND e.fecha_ensaye IS NOT NULL "
            "ORDER BY e.fecha_ensaye LIMIT 6"
        )
    if can("cap_ver") and not can("cap_validar"):
        datos["mis_capturas"] = q("SELECT COUNT(*) n FROM especimenes WHERE capturado_por=?", (usuario_actual()["id"],), one=True)["n"]
    if can("inv_ver"):
        datos["stock_bajo"] = q("SELECT * FROM materiales WHERE existencia <= minimo AND minimo > 0")
    return render_template("dashboard.html", d=datos, hoy=hoy())


# ---------------------------------------------------------------- cotizaciones
def leer_items(form):
    conceptos = form.getlist("concepto")
    resist = form.getlist("resistencia")
    edades = form.getlist("edad_dias")
    cils = form.getlist("cilindros")
    precios = form.getlist("precio_unitario")
    items = []
    for i, concepto in enumerate(conceptos):
        concepto = concepto.strip()
        if not concepto:
            continue
        items.append({
            "concepto": concepto,
            "resistencia": (resist[i] if i < len(resist) else "").strip(),
            "edad_dias": entero(edades[i]) if i < len(edades) else None,
            "cilindros": max(entero(cils[i], 1) if i < len(cils) else 1, 1),
            "precio_unitario": max(num(precios[i]) or 0.0, 0.0) if i < len(precios) else 0.0,
        })
    return items


def guardar_cotizacion(cot_id=None):
    f = request.form
    items = leer_items(f)
    errores = []
    if not f.get("cliente", "").strip():
        errores.append("El cliente es obligatorio.")
    if not items:
        errores.append("Agrega al menos un concepto con uno o más cilindros.")
    fecha = fecha_valida(f.get("fecha", "")) or hoy()
    estatus = f.get("estatus") if f.get("estatus") in ESTATUS_COT else "borrador"
    if errores:
        for e in errores:
            flash(e, "error")
        return None, items
    subtotal = round(sum(i["cilindros"] * i["precio_unitario"] for i in items), 2)
    iva = round(subtotal * IVA, 2)
    total = round(subtotal + iva, 2)
    campos = (
        f.get("clave_obra", "").strip(), f["cliente"].strip(), f.get("obra", "").strip(),
        f.get("contacto", "").strip(), f.get("telefono", "").strip(), f.get("correo", "").strip(),
        fecha, estatus, f.get("notas", "").strip(), subtotal, iva, total,
    )
    uid = usuario_actual()["id"]
    if cot_id is None:
        cot_id = ex(
            "INSERT INTO cotizaciones (numero, clave_obra, cliente, obra, contacto, telefono, correo, fecha, estatus, notas, "
            "subtotal, iva, total, creado_por, actualizado_por, creado_en, actualizado_en) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (siguiente_numero_cotizacion(),) + campos + (uid, uid, now(), now()),
        )
        log("crear_cotizacion", "cotizacion", cot_id)
    else:
        ex(
            "UPDATE cotizaciones SET clave_obra=?, cliente=?, obra=?, contacto=?, telefono=?, correo=?, fecha=?, estatus=?, "
            "notas=?, subtotal=?, iva=?, total=?, actualizado_por=?, actualizado_en=? WHERE id=?",
            campos + (uid, now(), cot_id),
        )
        ex("DELETE FROM cotizacion_items WHERE cotizacion_id=?", (cot_id,))
        log("editar_cotizacion", "cotizacion", cot_id)
    for it in items:
        ex(
            "INSERT INTO cotizacion_items (cotizacion_id, concepto, resistencia, edad_dias, cilindros, precio_unitario) VALUES (?,?,?,?,?,?)",
            (cot_id, it["concepto"], it["resistencia"], it["edad_dias"], it["cilindros"], it["precio_unitario"]),
        )
    return cot_id, items


@app.route("/cotizaciones")
@permiso("cot_ver")
def cotizaciones():
    estatus = request.args.get("estatus", "")
    buscar = request.args.get("q", "").strip()
    sql = ("SELECT c.*, (SELECT COALESCE(SUM(cilindros),0) FROM cotizacion_items WHERE cotizacion_id=c.id) cilindros "
           "FROM cotizaciones c WHERE 1=1")
    args = []
    if estatus in ESTATUS_COT:
        sql += " AND c.estatus=?"
        args.append(estatus)
    if buscar:
        sql += " AND (c.numero LIKE ? OR c.cliente LIKE ? OR c.obra LIKE ? OR c.clave_obra LIKE ?)"
        args += [f"%{buscar}%"] * 4
    sql += " ORDER BY c.id DESC"
    return render_template("cotizaciones.html", filas=q(sql, args), estatus=estatus, buscar=buscar)


@app.route("/cotizaciones/nueva", methods=["GET", "POST"])
@permiso("cot_edit")
def cotizacion_nueva():
    if request.method == "POST":
        cot_id, items = guardar_cotizacion()
        if cot_id:
            flash("Cotización guardada.", "ok")
            return redirect(url_for("cotizacion_detalle", cot_id=cot_id))
        return render_template("cotizacion_form.html", c=request.form, items=items or [{}], numero=None, hoy=hoy())
    return render_template("cotizacion_form.html", c={"fecha": hoy(), "estatus": "borrador"}, items=[{"cilindros": 1}],
                           numero=siguiente_numero_cotizacion(), hoy=hoy())


@app.route("/cotizaciones/<int:cot_id>")
@permiso("cot_ver")
def cotizacion_detalle(cot_id):
    c = q("SELECT c.*, u.nombre creador, a.nombre editor FROM cotizaciones c "
          "LEFT JOIN usuarios u ON u.id=c.creado_por LEFT JOIN usuarios a ON a.id=c.actualizado_por WHERE c.id=?",
          (cot_id,), one=True) or abort(404)
    items = q("SELECT * FROM cotizacion_items WHERE cotizacion_id=?", (cot_id,))
    esp = q("SELECT * FROM especimenes WHERE cotizacion_id=? ORDER BY informe_no, ensaye_no", (cot_id,)) if can("esp_ver") or can("cap_ver") else []
    movs = q("SELECT m.*, mat.nombre, mat.unidad FROM movimientos m JOIN materiales mat ON mat.id=m.material_id "
             "WHERE m.cotizacion_id=? ORDER BY m.id DESC", (cot_id,)) if can("inv_ver") else []
    total_cil = sum(i["cilindros"] for i in items)
    return render_template("cotizacion_detalle.html", c=c, items=items, esp=esp, movs=movs, total_cil=total_cil)


@app.route("/cotizaciones/<int:cot_id>/editar", methods=["GET", "POST"])
@permiso("cot_edit")
def cotizacion_editar(cot_id):
    c = q("SELECT * FROM cotizaciones WHERE id=?", (cot_id,), one=True) or abort(404)
    if request.method == "POST":
        ok, items = guardar_cotizacion(cot_id)
        if ok:
            flash("Cambios guardados.", "ok")
            return redirect(url_for("cotizacion_detalle", cot_id=cot_id))
        return render_template("cotizacion_form.html", c=request.form, items=items or [{}], numero=c["numero"], hoy=hoy(), cot_id=cot_id)
    items = [dict(i) for i in q("SELECT * FROM cotizacion_items WHERE cotizacion_id=?", (cot_id,))]
    return render_template("cotizacion_form.html", c=dict(c), items=items or [{"cilindros": 1}], numero=c["numero"], hoy=hoy(), cot_id=cot_id)


# ---------------------------------------------------------------- especímenes / captura
def puede_editar_especimen(e):
    if can("esp_edit") or can("cap_corregir"):
        return True
    return can("cap_crear") and e["capturado_por"] == usuario_actual()["id"] and e["validacion"] != "validado"


def calcular_especimen(f):
    d1, d2 = num(f.get("diam1")), num(f.get("diam2"))
    a1, a2 = num(f.get("alt1")), num(f.get("alt2"))
    colado = fecha_valida(f.get("fecha_colado", ""))
    ensaye = fecha_valida(f.get("fecha_ensaye", ""))
    edad = (date.fromisoformat(ensaye) - date.fromisoformat(colado)).days if colado and ensaye else None
    return {
        "colado": colado, "ensaye": ensaye, "edad": edad,
        "d1": d1, "d2": d2, "a1": a1, "a2": a2,
        "prom_d": round((d1 + d2) / 2, 2) if d1 is not None and d2 is not None else None,
        "prom_a": round((a1 + a2) / 2, 2) if a1 is not None and a2 is not None else None,
    }


@app.route("/captura")
@permiso("cap_ver")
def captura():
    sql = ("SELECT e.*, c.numero, u.nombre capturista FROM especimenes e JOIN cotizaciones c ON c.id=e.cotizacion_id "
           "LEFT JOIN usuarios u ON u.id=e.capturado_por WHERE 1=1")
    args = []
    if not can("cap_validar") and usuario_actual()["rol"] == "captura":
        sql += " AND e.capturado_por=?"
        args.append(usuario_actual()["id"])
    val = request.args.get("validacion", "")
    if val in VALIDACION:
        sql += " AND e.validacion=?"
        args.append(val)
    sql += " ORDER BY e.id DESC LIMIT 300"
    return render_template("captura.html", filas=q(sql, args), val=val)


@app.route("/especimenes")
@permiso("esp_ver")
def especimenes():
    sql = ("SELECT e.*, c.numero, c.cliente FROM especimenes e JOIN cotizaciones c ON c.id=e.cotizacion_id WHERE 1=1")
    args = []
    seg = request.args.get("seguimiento", "")
    if seg in SEGUIMIENTO:
        sql += " AND e.seguimiento=?"
        args.append(seg)
    buscar = request.args.get("q", "").strip()
    if buscar:
        sql += " AND (e.clave LIKE ? OR e.informe_no LIKE ? OR e.elemento LIKE ? OR c.numero LIKE ?)"
        args += [f"%{buscar}%"] * 4
    sql += " ORDER BY e.fecha_ensaye IS NULL, e.fecha_ensaye, e.id DESC LIMIT 500"
    return render_template("especimenes.html", filas=q(sql, args), seg=seg, buscar=buscar)


def form_especimen(e=None):
    cots = q("SELECT id, numero, cliente, obra FROM cotizaciones ORDER BY id DESC")
    return cots


@app.route("/captura/nueva", methods=["GET", "POST"])
@permiso("cap_crear")
def especimen_nuevo():
    cots = form_especimen()
    if request.method == "POST":
        if procesar_especimen(None):
            return redirect(url_for("captura"))
        return render_template("especimen_form.html", e=request.form, cots=cots, nuevo=True)
    return render_template("especimen_form.html", e={"fecha_colado": hoy()}, cots=cots, nuevo=True)


@app.route("/especimenes/<int:esp_id>/editar", methods=["GET", "POST"])
@login_required
def especimen_editar(esp_id):
    e = q("SELECT * FROM especimenes WHERE id=?", (esp_id,), one=True) or abort(404)
    if not puede_editar_especimen(e):
        abort(403)
    cots = form_especimen()
    if request.method == "POST":
        if procesar_especimen(e):
            return redirect(request.form.get("volver") or url_for("captura" if can("cap_ver") else "especimenes"))
        return render_template("especimen_form.html", e=request.form, cots=cots, nuevo=False, esp=e)
    e = dict(e)
    return render_template("especimen_form.html", e=e, cots=cots, nuevo=False, esp=e)


def procesar_especimen(actual):
    f = request.form
    c = calcular_especimen(f)
    cot = q("SELECT id FROM cotizaciones WHERE id=?", (entero(f.get("cotizacion_id")),), one=True)
    informe = f.get("informe_no", "").strip()
    ensaye_no = entero(f.get("ensaye_no"))
    errores = []
    if not cot:
        errores.append("Selecciona una cotización.")
    if not informe:
        errores.append("El número de informe es obligatorio.")
    if ensaye_no is None or ensaye_no < 1:
        errores.append("El número de ensaye debe ser 1 o mayor.")
    if not c["colado"]:
        errores.append("La fecha de colado es obligatoria (AAAA-MM-DD).")
    if not f.get("elemento", "").strip():
        errores.append("El elemento muestreado es obligatorio.")
    if c["ensaye"] and c["colado"] and c["edad"] < 0:
        errores.append("La fecha de ensaye no puede ser anterior al colado.")
    if errores:
        for er in errores:
            flash(er, "error")
        return False
    clave = f"{informe}-{ensaye_no}"
    duplicado = q("SELECT id FROM especimenes WHERE clave=? AND id<>?", (clave, actual["id"] if actual else 0), one=True)
    if duplicado:
        flash(f"Ya existe un espécimen con la clave {clave}.", "error")
        return False
    valores = (cot["id"], clave, informe, ensaye_no, c["colado"], f["elemento"].strip(), c["ensaye"],
               num(f.get("revenimiento_cm")), num(f.get("peso_kg")), c["edad"], f.get("tipo_concreto", "").strip(),
               c["d1"], c["d2"], c["prom_d"], c["a1"], c["a2"], c["prom_a"])
    if actual is None:
        esp_id = ex(
            "INSERT INTO especimenes (cotizacion_id, clave, informe_no, ensaye_no, fecha_colado, elemento, fecha_ensaye, "
            "revenimiento_cm, peso_kg, edad_dias, tipo_concreto, diam1, diam2, prom_diam, alt1, alt2, prom_alt, "
            "capturado_por, creado_en, actualizado_en) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            valores + (usuario_actual()["id"], now(), now()),
        )
        log("capturar_especimen", "especimen", esp_id, clave)
        flash(f"Espécimen {clave} capturado.", "ok")
    else:
        esp_id = actual["id"]
        ex(
            "UPDATE especimenes SET cotizacion_id=?, clave=?, informe_no=?, ensaye_no=?, fecha_colado=?, elemento=?, "
            "fecha_ensaye=?, revenimiento_cm=?, peso_kg=?, edad_dias=?, tipo_concreto=?, diam1=?, diam2=?, prom_diam=?, "
            "alt1=?, alt2=?, prom_alt=?, actualizado_en=? WHERE id=?",
            valores + (now(), esp_id),
        )
        # Si quien captura corrige un registro observado, regresa a revisión del supervisor.
        if actual["validacion"] == "corregir" and not can("cap_corregir"):
            ex("UPDATE especimenes SET validacion='pendiente' WHERE id=?", (esp_id,))
        if can("esp_edit"):
            seg = f.get("seguimiento") if f.get("seguimiento") in SEGUIMIENTO else actual["seguimiento"]
            ex("UPDATE especimenes SET seguimiento=?, seguimiento_nota=? WHERE id=?", (seg, f.get("seguimiento_nota", "").strip(), esp_id))
        log("editar_especimen", "especimen", esp_id, clave)
        flash(f"Espécimen {clave} actualizado.", "ok")
    return True


@app.route("/captura/<int:esp_id>/revisar", methods=["POST"])
@permiso("cap_validar")
def especimen_revisar(esp_id):
    e = q("SELECT * FROM especimenes WHERE id=?", (esp_id,), one=True) or abort(404)
    accion = request.form.get("accion")
    comentario = request.form.get("comentario", "").strip()
    if accion == "validar":
        ex("UPDATE especimenes SET validacion='validado', comentario_supervisor=?, validado_por=?, validado_en=? WHERE id=?",
           (comentario or e["comentario_supervisor"], usuario_actual()["id"], now(), esp_id))
        log("validar_especimen", "especimen", esp_id, e["clave"])
        flash(f"{e['clave']} validado.", "ok")
    elif accion == "observar":
        if not comentario:
            flash("Escribe un comentario para devolver el registro a corrección.", "error")
        else:
            ex("UPDATE especimenes SET validacion='corregir', comentario_supervisor=?, validado_por=?, validado_en=? WHERE id=?",
               (comentario, usuario_actual()["id"], now(), esp_id))
            log("observar_especimen", "especimen", esp_id, comentario)
            flash(f"{e['clave']} devuelto para corrección.", "ok")
    return redirect(request.form.get("volver") or url_for("captura"))


# ---------------------------------------------------------------- inventario
@app.route("/inventario")
@permiso("inv_ver")
def inventario():
    mats = q("SELECT * FROM materiales ORDER BY nombre")
    movs = q("SELECT m.*, mat.nombre, mat.unidad, c.numero, u.nombre usuario FROM movimientos m "
             "JOIN materiales mat ON mat.id=m.material_id LEFT JOIN cotizaciones c ON c.id=m.cotizacion_id "
             "LEFT JOIN usuarios u ON u.id=m.usuario_id ORDER BY m.id DESC LIMIT 100")
    cots = q("SELECT id, numero, cliente FROM cotizaciones ORDER BY id DESC") if can("inv_edit") else []
    return render_template("inventario.html", mats=mats, movs=movs, cots=cots)


@app.route("/inventario/movimiento", methods=["POST"])
@permiso("inv_edit")
def inventario_movimiento():
    f = request.form
    mat = q("SELECT * FROM materiales WHERE id=?", (entero(f.get("material_id")),), one=True)
    tipo = f.get("tipo")
    cantidad = num(f.get("cantidad"))
    if not mat or tipo not in ("entrada", "uso", "asignacion") or not cantidad or cantidad <= 0:
        flash("Revisa material, tipo y cantidad (mayor a cero).", "error")
        return redirect(url_for("inventario"))
    cot_id = entero(f.get("cotizacion_id"))
    if tipo == "asignacion" and not q("SELECT id FROM cotizaciones WHERE id=?", (cot_id,), one=True):
        flash("Para asignar material elige la cotización destino.", "error")
        return redirect(url_for("inventario"))
    delta = cantidad if tipo == "entrada" else -cantidad
    if mat["existencia"] + delta < 0:
        flash(f"Existencia insuficiente de {mat['nombre']} (hay {mat['existencia']:g} {mat['unidad']}).", "error")
        return redirect(url_for("inventario"))
    db = get_db()
    db.execute("UPDATE materiales SET existencia = existencia + ? WHERE id=?", (delta, mat["id"]))
    db.execute("INSERT INTO movimientos (material_id, tipo, cantidad, cotizacion_id, nota, usuario_id, fecha) VALUES (?,?,?,?,?,?,?)",
               (mat["id"], tipo, cantidad, cot_id if tipo == "asignacion" else None, f.get("nota", "").strip(), usuario_actual()["id"], now()))
    db.commit()
    log("movimiento_inventario", "material", mat["id"], f"{tipo} {cantidad:g} {mat['unidad']}")
    flash("Movimiento registrado.", "ok")
    return redirect(url_for("inventario"))


@app.route("/inventario/material", methods=["POST"])
@permiso("inv_edit")
def material_nuevo():
    nombre = request.form.get("nombre", "").strip()
    unidad = request.form.get("unidad", "").strip()
    minimo = max(num(request.form.get("minimo")) or 0, 0)
    if not nombre or not unidad:
        flash("Nombre y unidad son obligatorios.", "error")
    elif q("SELECT id FROM materiales WHERE nombre=?", (nombre,), one=True):
        flash("Ese material ya existe.", "error")
    else:
        mid = ex("INSERT INTO materiales (nombre, unidad, minimo) VALUES (?,?,?)", (nombre, unidad, minimo))
        log("crear_material", "material", mid, nombre)
        flash("Material agregado.", "ok")
    return redirect(url_for("inventario"))


# ---------------------------------------------------------------- bitácora
@app.route("/bitacora")
@permiso("bitacora")
def bitacora():
    filas = q("SELECT b.*, u.nombre usuario FROM bitacora b LEFT JOIN usuarios u ON u.id=b.usuario_id ORDER BY b.id DESC LIMIT 200")
    return render_template("bitacora.html", filas=filas)


if __name__ == "__main__":
    nuevas = init_db()
    if nuevas:
        print("\n=== Contraseñas temporales (se piden cambiar en el primer ingreso) ===")
        for u, p in nuevas.items():
            print(f"  {u:10s} {p}")
        print("=== Anótalas ahora: no se vuelven a mostrar. ===\n")
    app.run(host=os.environ.get("GEO_HOST", "127.0.0.1"), port=int(os.environ.get("GEO_PORT", "5000")), debug=False)
