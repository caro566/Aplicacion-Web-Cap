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
# obra_ver: ve el panel de Obras · obra_edit: registra y edita obras
ROLES = {
    "cotizaciones_inventario": {
        "nombre": "Cotizaciones e inventario",
        "perms": {"cot_ver", "cot_edit", "cap_crear", "cap_ver", "inv_ver", "inv_edit", "esp_ver", "obra_ver"},
        "funciones": [
            "Genera, edita y guarda cotizaciones.",
            "Agrega información de captura.",
            "Lleva el inventario: uso y asignación de material.",
            "Consulta el panel de obras.",
        ],
    },
    "supervisor": {
        "nombre": "Supervisor",
        "perms": {"cot_ver", "esp_ver", "cap_ver", "cap_validar", "cap_corregir", "inv_ver", "bitacora", "obra_ver"},
        "funciones": [
            "Valida los datos que capturan los demás.",
            "Agrega comentarios o corrige durante la captura.",
            "Consulta cotizaciones, inventario, bitácora y el panel de obras (no edita cotizaciones).",
        ],
    },
    "captura": {
        "nombre": "Captura de datos",
        "perms": {"cap_crear", "cap_ver", "obra_ver"},
        "funciones": [
            "Captura datos de especímenes (solo sus propios registros).",
            "Consulta el panel de obras.",
        ],
    },
    "cotizaciones": {
        "nombre": "Cotizaciones",
        "perms": {"cot_ver", "cot_edit", "obra_ver"},
        "funciones": [
            "Crea y edita cotizaciones.",
            "Consulta el panel de obras.",
        ],
    },
    "consulta_especimenes": {
        "nombre": "Consulta de especímenes",
        "perms": {"esp_ver", "obra_ver"},
        "funciones": [
            "Consulta cómo están los especímenes.",
            "Consulta el panel de obras.",
        ],
    },
    "seguimiento_especimenes": {
        "nombre": "Seguimiento de especímenes",
        "perms": {"esp_ver", "esp_edit", "obra_ver"},
        "funciones": [
            "Edita y da seguimiento a los especímenes.",
            "Consulta el panel de obras.",
        ],
    },
    "obras": {
        "nombre": "Registro de obras",
        "perms": {"obra_ver", "obra_edit"},
        "funciones": [
            "Da de alta y edita las obras (ficha inicial).",
            "Captura No. de licitación, contrato, fechas de ejecución, ejes equivalentes, estatus de verificación y control de calidad, carretera, tramo y descripción.",
        ],
    },
}

# (usuario, nombre, rol, puesto) — el puesto se muestra en "Mi perfil"
USUARIOS_INICIALES = [
    ("monica", "Mónica", "cotizaciones_inventario", "Cotizaciones e inventario"),
    ("amadeo", "Ing. Amadeo", "supervisor", "Ingeniero supervisor"),
    ("pedro", "Pedro", "captura", "Capturista"),
    ("eduardo", "Eduardo", "cotizaciones", "Ingeniero"),
    ("tere", "Ing. Tere", "consulta_especimenes", "Ingeniero"),
    ("erika", "Erika", "seguimiento_especimenes", "Seguimiento de especímenes"),
    ("marisol", "Marisol", "obras", "Registro de obras"),
]

# Módulos que se listan en "Mi perfil": (clave, título, endpoint, permiso para ver, [(permiso, etiqueta)])
MODULOS = [
    ("obras", "Obras", "obras", "obra_ver", [("obra_edit", "Registrar y editar obras")]),
    ("cotizaciones", "Cotizaciones", "cotizaciones", "cot_ver", [("cot_edit", "Crear y editar")]),
    ("captura", "Captura de datos", "captura", "cap_ver",
     [("cap_crear", "Capturar"), ("cap_validar", "Validar"), ("cap_corregir", "Corregir")]),
    ("especimenes", "Especímenes", "especimenes", "esp_ver", [("esp_edit", "Editar y dar seguimiento")]),
    ("inventario", "Inventario", "inventario", "inv_ver", [("inv_edit", "Registrar uso y asignación")]),
    ("bitacora", "Bitácora", "bitacora", "bitacora", []),
]

# ---- Obras (según Manual SIAC 2025, sección 5: Ficha inicial · Información general)
ESTADOS_MX = [
    "Aguascalientes", "Baja California", "Baja California Sur", "Campeche", "Chiapas", "Chihuahua",
    "Ciudad de México", "Coahuila", "Colima", "Durango", "Estado de México", "Guanajuato", "Guerrero",
    "Hidalgo", "Jalisco", "Michoacán", "Morelos", "Nayarit", "Nuevo León", "Oaxaca", "Puebla", "Querétaro",
    "Quintana Roo", "San Luis Potosí", "Sinaloa", "Sonora", "Tabasco", "Tamaulipas", "Tlaxcala", "Veracruz",
    "Yucatán", "Zacatecas",
]
EJES = ["ΣL ≤ 10⁶", "ΣL > 10⁶"]
STATUS_OBRA = ["Capturada", "Proceso de construcción", "Suspendida", "Terminada", "No aplica"]
# Clase de badge (de las ya existentes en app.css) para cada estatus
BADGE_OBRA = {
    "Capturada": "pendiente",
    "Proceso de construcción": "enviada",
    "Suspendida": "corregir",
    "Terminada": "validado",
    "No aplica": "borrador",
}
# Tarjetas del panel: (título, estatus de verificación que cuenta)
PANEL_OBRAS = [
    ("En proceso de construcción", "Proceso de construcción"),
    ("Suspendidas", "Suspendida"),
    ("Capturadas", "Capturada"),
    ("Finalizadas", "Terminada"),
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
    activo INTEGER NOT NULL DEFAULT 1,
    puesto TEXT
);
CREATE TABLE IF NOT EXISTS obras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    no_licitacion TEXT NOT NULL,
    no_contrato TEXT UNIQUE NOT NULL,
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    anio_licitacion INTEGER NOT NULL,
    estado TEXT NOT NULL,
    residencia TEXT,
    ejes_base TEXT NOT NULL,
    ejes_mezclas TEXT NOT NULL,
    contrato_verificacion TEXT,
    empresa_control_calidad TEXT,
    status_verificacion TEXT NOT NULL DEFAULT 'Capturada',
    status_control_calidad TEXT NOT NULL DEFAULT 'Capturada',
    carretera TEXT NOT NULL,
    tramo TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    creado_por INTEGER REFERENCES usuarios(id),
    actualizado_por INTEGER REFERENCES usuarios(id),
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS carreteras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT UNIQUE NOT NULL COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS tramos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT UNIQUE NOT NULL COLLATE NOCASE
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
    # Bases creadas con versiones anteriores: agrega la columna "puesto".
    columnas = [r[1] for r in db.execute("PRAGMA table_info(usuarios)")]
    if "puesto" not in columnas:
        db.execute("ALTER TABLE usuarios ADD COLUMN puesto TEXT")
    # Corrección de ortografía: "terw" -> "tere" (conserva su contraseña).
    if not db.execute("SELECT 1 FROM usuarios WHERE usuario='tere'").fetchone():
        db.execute("UPDATE usuarios SET usuario='tere', nombre='Ing. Tere' WHERE usuario='terw'")
    # Crea los usuarios que falten (así Marisol se agrega también a una base ya existente).
    for usuario, nombre, rol, puesto in USUARIOS_INICIALES:
        existe = db.execute("SELECT id, puesto FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
        if existe is None:
            temp = secrets.token_urlsafe(9)
            creds[usuario] = temp
            db.execute(
                "INSERT INTO usuarios (usuario, nombre, rol, password_hash, must_change, puesto) VALUES (?,?,?,?,1,?)",
                (usuario, nombre, rol, generate_password_hash(temp), puesto),
            )
        elif not existe[1]:
            db.execute("UPDATE usuarios SET puesto=? WHERE id=?", (puesto, existe[0]))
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
    # Usa el primer logo que exista: logo.png, logo.jpg, logo.jpeg y, si no hay, el provisional logo.svg
    logo = next((f"img/{n}" for n in ("logo.png", "logo.jpg", "logo.jpeg")
                 if os.path.exists(os.path.join(BASE, "static", "img", n))), "img/logo.svg")
    return {
        "can": can,
        "csrf_token": csrf_token,
        "user": usuario_actual(),
        "rol_nombre": ROLES.get(usuario_actual()["rol"], {}).get("nombre", "") if usuario_actual() else "",
        "logo_url": url_for("static", filename=logo),
        "VALIDACION": VALIDACION,
        "SEGUIMIENTO": SEGUIMIENTO,
        "ESTATUS_COT": ESTATUS_COT,
        "BADGE_OBRA": BADGE_OBRA,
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
    if can("obra_ver"):
        datos["obras_panel"] = conteo_obras()
    return render_template("dashboard.html", d=datos, hoy=hoy())


# ---------------------------------------------------------------- mi perfil
@app.route("/perfil")
@login_required
def perfil():
    u = usuario_actual()
    rol = ROLES.get(u["rol"], {})
    modulos = []
    for clave, titulo, endpoint, p_ver, acciones in MODULOS:
        hechas = [etq for p, etq in acciones if can(p)]
        if hechas:
            nivel, acceso = ", ".join(hechas), "edita"
        elif can(p_ver):
            nivel, acceso = "Solo consulta", "ver"
        else:
            nivel, acceso = "Sin acceso", "no"
        modulos.append({"clave": clave, "titulo": titulo, "endpoint": endpoint, "nivel": nivel, "acceso": acceso})
    return render_template("perfil.html", rol=rol, modulos=modulos,
                           panel_obras=conteo_obras() if can("obra_ver") else None)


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


# ---------------------------------------------------------------- obras
def conteo_obras():
    """Tarjetas del panel: cuántas obras hay por estatus de verificación."""
    por_status = {r["status_verificacion"]: r["n"] for r in
                  q("SELECT status_verificacion, COUNT(*) n FROM obras GROUP BY status_verificacion")}
    return [{"titulo": t, "status": s, "n": por_status.get(s, 0)} for t, s in PANEL_OBRAS]


def opciones_obra():
    def distintos(col):
        return [r[0] for r in q(f"SELECT DISTINCT {col} FROM obras WHERE {col} IS NOT NULL AND {col}<>'' ORDER BY {col}")]
    anio = date.today().year
    return {
        "estados": ESTADOS_MX, "ejes": EJES, "status": STATUS_OBRA,
        "anios": list(range(anio + 1, 1999, -1)),
        "carreteras": [r["nombre"] for r in q("SELECT nombre FROM carreteras ORDER BY nombre")],
        "tramos": [r["nombre"] for r in q("SELECT nombre FROM tramos ORDER BY nombre")],
        "residencias": distintos("residencia"),
        "contratos": distintos("contrato_verificacion"),
        "empresas": distintos("empresa_control_calidad"),
    }


def leer_obra(f, obra_id=None):
    """Lee y valida el formulario de obra. Devuelve (datos, errores)."""
    txt = lambda k: f.get(k, "").strip()
    carretera = txt("carretera_nuevo") if f.get("carretera") == "__nueva__" else txt("carretera")
    tramo = txt("tramo_nuevo") if f.get("tramo") == "__nueva__" else txt("tramo")
    d = {
        "no_licitacion": txt("no_licitacion"), "no_contrato": txt("no_contrato"),
        "fecha_inicio": fecha_valida(txt("fecha_inicio")), "fecha_fin": fecha_valida(txt("fecha_fin")),
        "anio_licitacion": entero(f.get("anio_licitacion")), "estado": txt("estado"),
        "residencia": txt("residencia"), "ejes_base": txt("ejes_base"), "ejes_mezclas": txt("ejes_mezclas"),
        "contrato_verificacion": txt("contrato_verificacion"), "empresa_control_calidad": txt("empresa_control_calidad"),
        "status_verificacion": txt("status_verificacion"), "status_control_calidad": txt("status_control_calidad"),
        "carretera": carretera, "tramo": tramo, "descripcion": txt("descripcion"),
    }
    e = []
    if not d["no_licitacion"]:
        e.append("El No. de licitación es obligatorio.")
    if not d["no_contrato"]:
        e.append("El No. de contrato de obra es obligatorio.")
    elif q("SELECT id FROM obras WHERE no_contrato=? AND id<>?", (d["no_contrato"], obra_id or 0), one=True):
        e.append(f"Ya existe una obra con el contrato {d['no_contrato']}.")
    if not d["fecha_inicio"]:
        e.append("La fecha de inicio de los trabajos es obligatoria.")
    if not d["fecha_fin"]:
        e.append("La fecha de fin de los trabajos es obligatoria.")
    if d["fecha_inicio"] and d["fecha_fin"] and d["fecha_fin"] < d["fecha_inicio"]:
        e.append("La fecha de fin no puede ser anterior a la de inicio.")
    if d["anio_licitacion"] is None or not 2000 <= d["anio_licitacion"] <= date.today().year + 1:
        e.append("Selecciona el año de licitación.")
    if d["estado"] not in ESTADOS_MX:
        e.append("Selecciona el estado.")
    if d["ejes_base"] not in EJES or d["ejes_mezclas"] not in EJES:
        e.append("Selecciona los ejes equivalentes (subbase/base hidráulica y mezclas asfálticas).")
    if d["status_verificacion"] not in STATUS_OBRA:
        e.append("Selecciona el estatus de verificación.")
    if d["status_control_calidad"] not in STATUS_OBRA:
        e.append("Selecciona el estatus de control de calidad.")
    if not d["carretera"]:
        e.append("Indica la carretera.")
    if not d["tramo"]:
        e.append("Indica el tramo.")
    if not d["descripcion"]:
        e.append("La descripción de la obra es obligatoria.")
    return d, e


def guardar_obra(obra_id=None):
    d, errores = leer_obra(request.form, obra_id)
    if errores:
        for er in errores:
            flash(er, "error")
        return None
    ex("INSERT OR IGNORE INTO carreteras (nombre) VALUES (?)", (d["carretera"],))
    ex("INSERT OR IGNORE INTO tramos (nombre) VALUES (?)", (d["tramo"],))
    uid = usuario_actual()["id"]
    cols = list(d.keys())
    if obra_id is None:
        obra_id = ex(
            f"INSERT INTO obras ({', '.join(cols)}, creado_por, actualizado_por, creado_en, actualizado_en) "
            f"VALUES ({', '.join('?' * len(cols))}, ?, ?, ?, ?)",
            tuple(d.values()) + (uid, uid, now(), now()),
        )
        log("crear_obra", "obra", obra_id, d["no_contrato"])
    else:
        ex(
            f"UPDATE obras SET {', '.join(c + '=?' for c in cols)}, actualizado_por=?, actualizado_en=? WHERE id=?",
            tuple(d.values()) + (uid, now(), obra_id),
        )
        log("editar_obra", "obra", obra_id, d["no_contrato"])
    return obra_id


@app.route("/obras")
@permiso("obra_ver")
def obras():
    status = request.args.get("status", "")
    buscar = request.args.get("q", "").strip()
    sql = "SELECT * FROM obras WHERE 1=1"
    args = []
    if status in STATUS_OBRA:
        sql += " AND status_verificacion=?"
        args.append(status)
    if buscar:
        sql += (" AND (no_licitacion LIKE ? OR no_contrato LIKE ? OR descripcion LIKE ? OR residencia LIKE ? "
                "OR carretera LIKE ? OR tramo LIKE ? OR estado LIKE ?)")
        args += [f"%{buscar}%"] * 7
    sql += " ORDER BY id DESC"
    return render_template("obras.html", filas=q(sql, args), panel=conteo_obras(), status=status, buscar=buscar,
                           total=q("SELECT COUNT(*) n FROM obras", one=True)["n"], STATUS_OBRA=STATUS_OBRA)


@app.route("/obras/nueva", methods=["GET", "POST"])
@permiso("obra_edit")
def obra_nueva():
    if request.method == "POST":
        obra_id = guardar_obra()
        if obra_id:
            flash("Obra guardada.", "ok")
            return redirect(url_for("obra_detalle", obra_id=obra_id))
        return render_template("obra_form.html", o=request.form, op=opciones_obra(), obra_id=None)
    return render_template("obra_form.html", o={"status_verificacion": "Capturada", "status_control_calidad": "Capturada",
                                                "anio_licitacion": date.today().year}, op=opciones_obra(), obra_id=None)


@app.route("/obras/<int:obra_id>")
@permiso("obra_ver")
def obra_detalle(obra_id):
    o = q("SELECT o.*, u.nombre creador, a.nombre editor FROM obras o LEFT JOIN usuarios u ON u.id=o.creado_por "
          "LEFT JOIN usuarios a ON a.id=o.actualizado_por WHERE o.id=?", (obra_id,), one=True) or abort(404)
    return render_template("obra_detalle.html", o=o)


@app.route("/obras/<int:obra_id>/editar", methods=["GET", "POST"])
@permiso("obra_edit")
def obra_editar(obra_id):
    o = q("SELECT * FROM obras WHERE id=?", (obra_id,), one=True) or abort(404)
    if request.method == "POST":
        if guardar_obra(obra_id):
            flash("Cambios guardados.", "ok")
            return redirect(url_for("obra_detalle", obra_id=obra_id))
        return render_template("obra_form.html", o=request.form, op=opciones_obra(), obra_id=obra_id)
    return render_template("obra_form.html", o=dict(o), op=opciones_obra(), obra_id=obra_id)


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
