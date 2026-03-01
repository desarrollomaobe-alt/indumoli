#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IndumOli POS - Versión Web Completa
Backend Flask con API REST - TODOS LOS BUGS CORREGIDOS
Versión: 1.0.0
"""
import os, sys, sqlite3, datetime, hashlib, json, re, csv, io, unicodedata
from functools import wraps
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from pathlib import Path

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURACIÓN
# ─────────────────────────────────────────────────────────────────────────────
APP_NAME = "IndumOli POS Web"
VERSION = "1.0.0"
APP_DIR = os.path.join(os.getenv("APPDATA") or os.path.expanduser("~"), "IndumOliPOS_Web")
os.makedirs(APP_DIR, exist_ok=True)
DB_FILE = os.path.join(APP_DIR, "vestipos.db")

app = Flask(__name__)
app.secret_key = "indumoli_secret_key_2024_change_in_production"
app.config['SESSION_TYPE'] = 'filesystem'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

# ─────────────────────────────────────────────────────────────────────────────
# BASE DE DATOS
# ─────────────────────────────────────────────────────────────────────────────
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT UNIQUE NOT NULL,
    sku TEXT UNIQUE,
    nombre TEXT NOT NULL,
    talle TEXT, color TEXT,
    precio1 REAL NOT NULL DEFAULT 0, precio2 REAL NOT NULL DEFAULT 0,
    precio3 REAL NOT NULL DEFAULT 0, precio4 REAL NOT NULL DEFAULT 0,
    stock INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL, telefono TEXT, email TEXT, doc TEXT,
    saldo REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mov_clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente_id INTEGER NOT NULL,
    creado TEXT NOT NULL,
    concepto TEXT NOT NULL,
    debito REAL NOT NULL DEFAULT 0,
    credito REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ventas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    cliente_id INTEGER,
    total REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS venta_meta (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    venta_id INTEGER NOT NULL,
    forma_pago TEXT,
    lista_precios INTEGER,
    promo_pct REAL,
    nota TEXT
);
CREATE TABLE IF NOT EXISTS venta_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    venta_id INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    precio REAL NOT NULL,
    cantidad INTEGER NOT NULL,
    subtotal REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT UNIQUE NOT NULL,
    pw_hash TEXT NOT NULL,
    rol TEXT NOT NULL DEFAULT 'viewer'
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT
);
CREATE TABLE IF NOT EXISTS gastos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    categoria TEXT NOT NULL,
    descripcion TEXT,
    medio TEXT NOT NULL,
    monto REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS devoluciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    venta_id INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    cantidad INTEGER NOT NULL,
    subtotal REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS proveedores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL, telefono TEXT, email TEXT, cuit TEXT
);
CREATE TABLE IF NOT EXISTS remitos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    creado TEXT NOT NULL,
    cliente_id INTEGER,
    observaciones TEXT
);
CREATE TABLE IF NOT EXISTS remito_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    remito_id INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    cantidad INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stock_movimientos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    creado        TEXT    NOT NULL,
    codigo        TEXT    NOT NULL,
    nombre        TEXT    NOT NULL,
    tipo          TEXT    NOT NULL,
    cantidad      INTEGER NOT NULL,
    stock_antes   INTEGER NOT NULL DEFAULT 0,
    stock_despues INTEGER NOT NULL DEFAULT 0,
    concepto      TEXT,
    usuario       TEXT
);
"""

# Migración segura: agrega stock_minimo si no existe
SCHEMA_MIGRATE = "ALTER TABLE productos ADD COLUMN stock_minimo INTEGER NOT NULL DEFAULT 0;"

def cx():
    c = sqlite3.connect(DB_FILE)
    c.execute("PRAGMA foreign_keys=ON")
    c.row_factory = sqlite3.Row
    return c

def asegurar_db():
    c = cx()
    c.executescript(SCHEMA)
    cur = c.cursor()
    try:
        cur.execute(SCHEMA_MIGRATE)
        c.commit()
    except Exception:
        pass  # columna ya existe
    cur.execute("SELECT count(*) FROM usuarios")
    if cur.fetchone()[0] == 0:
        cur.execute("INSERT INTO usuarios(usuario,pw_hash,rol) VALUES(?,?,?)", 
                   ("admin", generate_password_hash("admin"), "admin"))
    for k,v in (("tema","claro"),("fuente","Segoe UI"),("moneda","ARS"),
                ("recargo_credito","0"),("recargo_debito","0"),
                ("auto_sku","1"),("sku_prefijo","IND")):
        cur.execute("INSERT OR IGNORE INTO ajustes(clave,valor) VALUES(?,?)", (k,v))
    c.commit()
    c.close()

def get_ajuste(clave, default=None):
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT valor FROM ajustes WHERE clave=?", (clave,))
    r = cur.fetchone()
    c.close()
    return r['valor'] if r else default

def set_ajuste(clave, valor):
    c = cx()
    cur = c.cursor()
    cur.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (clave, valor)
    )
    c.commit()
    c.close()

# ─────────────────────────────────────────────────────────────────────────────
# PERMISOS Y ROLES
# ─────────────────────────────────────────────────────────────────────────────
ROLES = ["admin", "cajero", "stock", "viewer"]
PERMS = {
    "admin": {"inicio","productos","clientes","ventas","usuarios","config",
              "gastos","devoluciones","cierre","proveedores","etiquetas",
              "reportes","remitos","stock_control"},
    "cajero": {"inicio","ventas","clientes","devoluciones","cierre","gastos","remitos"},
    "stock": {"inicio","productos","proveedores","etiquetas","stock_control"},
    "viewer": {"inicio"}
}

def puede(rol, modulo):
    return modulo in PERMS.get(rol, set())

# ─────────────────────────────────────────────────────────────────────────────
# DECORADORES
# ─────────────────────────────────────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'usuario' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.context_processor
def inject_perms():
    """Inyecta perms y usuario en todos los templates."""
    if 'rol' in session:
        return dict(
            perms=PERMS.get(session['rol'], set()),
            usuario=session.get('usuario', ''),
            rol=session.get('rol', '')
        )
    return dict(perms=set(), usuario='', rol='')

def permiso_required(modulo):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not puede(session.get('rol', 'viewer'), modulo):
                return jsonify({'error': 'Sin permisos'}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# ─────────────────────────────────────────────────────────────────────────────
# UTILIDADES - AUTO CÓDIGOS CORREGIDOS ✅
# ─────────────────────────────────────────────────────────────────────────────
def fmt_moneda(monto):
    cur = get_ajuste("moneda", "ARS")
    if cur == "USD":
        return f"USD {monto:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"$ {monto:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def _slug_nombre(nombre):
    """Genera slug limpio para códigos automáticos - CORREGIDO"""
    s = unicodedata.normalize("NFKD", nombre or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9]+", " ", s).strip().upper()
    partes = [p for p in s.split() if p]
    # Máximo 6 caracteres para el slug
    base = "".join([p[0] for p in partes[:3]]) or (s[:3] if s else "PRD")
    return base[:6].upper()

def generar_codigo_unico(nombre, prefijo, tabla, col):
    """Genera código único con formato: PREFIJO-SLUG-0001 - CORREGIDO"""
    slug = _slug_nombre(nombre)
    pref = (prefijo or "IND").upper()[:4]  # Máximo 4 caracteres
    base = f"{pref}-{slug}"
    
    c = cx()
    cur = c.cursor()
    # Buscar códigos existentes que comiencen con la base
    cur.execute(f"SELECT {col} FROM {tabla} WHERE {col} LIKE ? ORDER BY {col} DESC", (base + '%',))
    existentes = [r[col] for r in cur.fetchall() if r[col]]
    c.close()
    
    maxn = 0
    for val in existentes:
        # Extraer número al final del código (ej: IND-CAM-0001 → 0001)
        m = re.search(r'-(\d+)$', val or "")
        if m:
            try:
                n = int(m.group(1))
                if n > maxn:
                    maxn = n
            except:
                pass
    
    # Retornar con 4 dígitos
    return f"{base}-{maxn + 1:04d}"

# ─────────────────────────────────────────────────────────────────────────────
# ROUTES - VISTAS
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/')
def index():
    if 'usuario' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        usuario = request.form.get('usuario', '').strip()
        password = request.form.get('password', '')
        
        if not usuario:
            return render_template('login.html', error='Ingresá tu usuario')
        
        c = cx()
        cur = c.cursor()
        cur.execute("SELECT id, usuario, pw_hash, rol FROM usuarios WHERE usuario=?", (usuario,))
        user = cur.fetchone()
        c.close()
        
        if user and check_password_hash(user['pw_hash'], password):
            session['usuario'] = user['usuario']
            session['rol'] = user['rol']
            session['user_id'] = user['id']
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error='Usuario o contraseña incorrectos')
    
    return render_template('login.html', error=None)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'],
                         perms=PERMS.get(session['rol'], set()))

@app.route('/productos')
@login_required
@permiso_required('productos')
def productos():
    return render_template('productos.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/clientes')
@login_required
@permiso_required('clientes')
def clientes():
    return render_template('clientes.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/ventas')
@login_required
@permiso_required('ventas')
def ventas():
    return render_template('ventas.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/gastos')
@login_required
@permiso_required('gastos')
def gastos():
    return render_template('gastos.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/reportes')
@login_required
@permiso_required('reportes')
def reportes():
    return render_template('reportes.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/configuracion')
@login_required
@permiso_required('config')
def configuracion():
    return render_template('configuracion.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/usuarios')
@login_required
@permiso_required('usuarios')
def usuarios():
    return render_template('usuarios.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/proveedores')
@login_required
@permiso_required('proveedores')
def proveedores():
    return render_template('proveedores.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/devoluciones')
@login_required
@permiso_required('devoluciones')
def devoluciones():
    return render_template('devoluciones.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/cierre')
@login_required
@permiso_required('cierre')
def cierre():
    return render_template('cierre.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/etiquetas')
@login_required
@permiso_required('etiquetas')
def etiquetas():
    return render_template('etiquetas.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/remitos')
@login_required
@permiso_required('remitos')
def remitos():
    return render_template('remitos.html', 
                         usuario=session['usuario'], 
                         rol=session['rol'])

@app.route('/stock')
@login_required
@permiso_required('stock_control')
def stock_control():
    return render_template('stock.html',
                         usuario=session['usuario'],
                         rol=session['rol'])

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Dashboard
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/kpi')
@login_required
def api_kpi():
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    c = cx()
    cur = c.cursor()
    
    cur.execute("""SELECT COUNT(*), COALESCE(AVG(total),0), COALESCE(SUM(total),0) 
                   FROM ventas WHERE creado BETWEEN ? AND ?""",
               (today+"T00:00:00", today+"T23:59:59"))
    ops, avg, suma = cur.fetchone()
    
    cur.execute("SELECT COUNT(*) FROM clientes")
    clientes = cur.fetchone()[0]
    
    cur.execute("SELECT COUNT(*) FROM productos WHERE stock < 5")
    stock_bajo = cur.fetchone()[0]
    
    c.close()
    
    return jsonify({
        'ventas': float(suma),
        'ticket_promedio': float(avg),
        'clientes': clientes,
        'stock_bajo': stock_bajo,
        'operaciones': ops
    })

@app.route('/api/ventas/recientes')
@login_required
def api_ventas_recientes():
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT v.id, v.creado,
                          COALESCE(c.nombre,'Consumidor Final') as cliente,
                          COALESCE(vm.forma_pago,'Efectivo') as forma_pago,
                          v.total
                   FROM ventas v
                   LEFT JOIN clientes c ON c.id=v.cliente_id
                   LEFT JOIN venta_meta vm ON vm.venta_id=v.id
                   ORDER BY v.id DESC LIMIT 30""")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/stock/bajo')
@login_required
def api_stock_bajo():
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT codigo,nombre,stock FROM productos WHERE stock < 5 ORDER BY stock ASC LIMIT 50")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Productos (AUTO-CÓDIGOS CORREGIDOS) ✅
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/productos', methods=['GET'])
@login_required
def api_productos_list():
    q = request.args.get('q', '')
    c = cx()
    cur = c.cursor()
    
    if q:
        like = f"%{q}%"
        cur.execute("""SELECT id,codigo,COALESCE(sku,''),nombre,talle,color,
                              precio1,precio2,precio3,precio4,stock 
                       FROM productos 
                       WHERE codigo LIKE ? OR COALESCE(sku,'') LIKE ? OR nombre LIKE ?
                       ORDER BY nombre LIMIT 100""", (like, like, like))
    else:
        cur.execute("""SELECT id,codigo,COALESCE(sku,''),nombre,talle,color,
                              precio1,precio2,precio3,precio4,stock 
                       FROM productos ORDER BY nombre LIMIT 100""")
    
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/productos', methods=['POST'])
@login_required
@permiso_required('productos')
def api_productos_create():
    data = request.json
    codigo = data.get('codigo', '').strip()
    nombre = data.get('nombre', '').strip()
    
    if not nombre:
        return jsonify({'error': 'Nombre obligatorio'}), 400
    
    auto = get_ajuste("auto_sku", "1") == "1"
    pref = get_ajuste("sku_prefijo", "IND")
    
    # Generar código automático si está vacío - CORREGIDO
    if not codigo and auto:
        codigo = generar_codigo_unico(nombre, pref, "productos", "codigo")
    
    # Generar SKU automático si está vacío - CORREGIDO
    sku = data.get('sku', '').strip()
    if not sku and auto:
        sku = generar_codigo_unico(nombre, pref, "productos", "sku")
    
    c = cx()
    cur = c.cursor()
    
    try:
        cur.execute("""INSERT INTO productos 
                      (codigo, sku, nombre, talle, color, precio1, precio2, precio3, precio4, stock)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (codigo, sku or None, nombre, data.get('talle',''), data.get('color',''),
                    float(data.get('precio1',0)), float(data.get('precio2',0)),
                    float(data.get('precio3',0)), float(data.get('precio4',0)),
                    int(data.get('stock',0))))
        c.commit()
        c.close()
        return jsonify({'success': True, 'codigo': codigo})
    except sqlite3.IntegrityError:
        cur.execute("""UPDATE productos SET sku=?, nombre=?, talle=?, color=?,
                              precio1=?, precio2=?, precio3=?, precio4=?, stock=?
                      WHERE codigo=?""",
                   (sku or None, nombre, data.get('talle',''), data.get('color',''),
                    float(data.get('precio1',0)), float(data.get('precio2',0)),
                    float(data.get('precio3',0)), float(data.get('precio4',0)),
                    int(data.get('stock',0)), codigo))
        c.commit()
        c.close()
        return jsonify({'success': True, 'codigo': codigo, 'updated': True})

@app.route('/api/productos/<codigo>', methods=['DELETE'])
@login_required
@permiso_required('productos')
def api_productos_delete(codigo):
    c = cx()
    cur = c.cursor()
    cur.execute("DELETE FROM productos WHERE codigo=?", (codigo,))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Clientes
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/clientes', methods=['GET'])
@login_required
def api_clientes_list():
    q = request.args.get('q', '')
    c = cx()
    cur = c.cursor()
    
    if q:
        like = f"%{q}%"
        cur.execute("""SELECT id,nombre,telefono,email,doc,saldo FROM clientes
                       WHERE nombre LIKE ? OR telefono LIKE ? OR email LIKE ? OR doc LIKE ?
                       ORDER BY nombre""", (like, like, like, like))
    else:
        cur.execute("SELECT id,nombre,telefono,email,doc,saldo FROM clientes ORDER BY nombre")
    
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/clientes', methods=['POST'])
@login_required
@permiso_required('clientes')
def api_clientes_create():
    data = request.json
    nombre = data.get('nombre', '').strip()
    
    if not nombre:
        return jsonify({'error': 'Nombre obligatorio'}), 400
    
    c = cx()
    cur = c.cursor()
    
    if data.get('id'):
        cur.execute("""UPDATE clientes SET nombre=?, telefono=?, email=?, doc=?
                       WHERE id=?""",
                   (nombre, data.get('telefono',''), data.get('email',''),
                    data.get('doc',''), data.get('id')))
    else:
        cur.execute("""INSERT INTO clientes(nombre,telefono,email,doc)
                       VALUES (?,?,?,?)""",
                   (nombre, data.get('telefono',''), data.get('email',''), data.get('doc','')))
    
    c.commit()
    c.close()
    return jsonify({'success': True})

@app.route('/api/clientes/<int:id>', methods=['DELETE'])
@login_required
@permiso_required('clientes')
def api_clientes_delete(id):
    c = cx()
    cur = c.cursor()
    cur.execute("DELETE FROM clientes WHERE id=?", (id,))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Ventas
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/ventas', methods=['POST'])
@login_required
@permiso_required('ventas')
def api_venta_create():
    data = request.json
    items = data.get('items', [])
    
    if not items:
        return jsonify({'error': 'Sin ítems'}), 400
    
    total = sum(item.get('subtotal', 0) for item in items)
    cliente_id = data.get('cliente_id')
    
    c = cx()
    cur = c.cursor()
    
    cur.execute("INSERT INTO ventas(creado, cliente_id, total) VALUES(?,?,?)",
               (datetime.datetime.now().isoformat(), cliente_id, total))
    vid = cur.lastrowid
    
    cur.execute("""INSERT INTO venta_meta(venta_id, forma_pago, lista_precios, promo_pct, nota)
                   VALUES (?,?,?,?,?)""",
               (vid, data.get('forma_pago','Efectivo'), data.get('lista',1),
                data.get('promo_pct',0), data.get('nota','')))
    
    for item in items:
        cur.execute("""INSERT INTO venta_items(venta_id,codigo,nombre,precio,cantidad,subtotal)
                       VALUES (?,?,?,?,?,?)""",
                   (vid, item['codigo'], item['nombre'], item['precio'],
                    item['cantidad'], item['subtotal']))
        cur.execute("UPDATE productos SET stock=stock-? WHERE codigo=? OR sku=?",
                   (item['cantidad'], item['codigo'], item['codigo']))
    
    if cliente_id and data.get('forma_pago') == 'Cuenta Corriente':
        cur.execute("""INSERT INTO mov_clientes(cliente_id,creado,concepto,debito,credito)
                       VALUES (?,?,?,?,?)""",
                   (cliente_id, datetime.datetime.now().isoformat(),
                    f"Venta #{vid}", total, 0))
        cur.execute("UPDATE clientes SET saldo=saldo+? WHERE id=?", (total, cliente_id))
    
    c.commit()
    c.close()
    
    return jsonify({'success': True, 'venta_id': vid, 'total': total})

@app.route('/api/ventas/historial')
@login_required
def api_ventas_historial():
    d1 = request.args.get('d1', '')
    d2 = request.args.get('d2', '')
    c = cx()
    cur = c.cursor()
    
    if d1 and d2:
        cur.execute("""SELECT v.id, v.creado, COALESCE(c.nombre,'Consumidor Final'), 
                              vm.forma_pago, v.total
                       FROM ventas v 
                       LEFT JOIN clientes c ON c.id=v.cliente_id
                       LEFT JOIN venta_meta vm ON vm.venta_id=v.id
                       WHERE v.creado BETWEEN ? AND ?
                       ORDER BY v.id DESC""", (d1+"T00:00:00", d2+"T23:59:59"))
    else:
        cur.execute("""SELECT v.id, v.creado, COALESCE(c.nombre,'Consumidor Final'),
                              vm.forma_pago, v.total
                       FROM ventas v
                       LEFT JOIN clientes c ON c.id=v.cliente_id
                       LEFT JOIN venta_meta vm ON vm.venta_id=v.id
                       ORDER BY v.id DESC LIMIT 100""")
    
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Gastos
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/gastos', methods=['GET'])
@login_required
def api_gastos_list():
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT id,creado,categoria,medio,monto,COALESCE(descripcion,'') as descripcion
                   FROM gastos ORDER BY id DESC LIMIT 100""")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/gastos', methods=['POST'])
@login_required
@permiso_required('gastos')
def api_gastos_create():
    data = request.json
    
    if not data.get('categoria'):
        return jsonify({'error': 'Categoría requerida'}), 400
    
    c = cx()
    cur = c.cursor()
    cur.execute("""INSERT INTO gastos(creado,categoria,descripcion,medio,monto)
                   VALUES (?,?,?,?,?)""",
               (datetime.datetime.now().isoformat(), data['categoria'],
                data.get('descripcion',''), data.get('medio','Efectivo'),
                float(data.get('monto',0))))
    c.commit()
    c.close()
    return jsonify({'success': True})

@app.route('/api/gastos/<int:id>', methods=['DELETE'])
@login_required
@permiso_required('gastos')
def api_gastos_delete(id):
    c = cx()
    cur = c.cursor()
    cur.execute("DELETE FROM gastos WHERE id=?", (id,))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Reportes (CORREGIDOS) ✅
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/reportes/ventas-dia')
@login_required
def api_reportes_ventas_dia():
    dias = int(request.args.get('dias', 14))
    c = cx()
    cur = c.cursor()
    data = []
    for i in range(dias-1, -1, -1):
        d = (datetime.datetime.now()-datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        cur.execute("SELECT COALESCE(SUM(total),0), COUNT(*) FROM ventas WHERE creado BETWEEN ? AND ?",
                   (d+"T00:00:00", d+"T23:59:59"))
        total, ops = cur.fetchone()
        data.append({'fecha': d[-5:], 'total': float(total), 'ops': int(ops)})
    c.close()
    return jsonify(data)

@app.route('/api/reportes/ranking')
@login_required
def api_reportes_ranking():
    d1 = request.args.get('d1', '')
    d2 = request.args.get('d2', '')
    top = int(request.args.get('top', 10))
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT vi.nombre, SUM(vi.cantidad) AS qty, SUM(vi.subtotal) AS total
                   FROM venta_items vi JOIN ventas v ON v.id=vi.venta_id
                   WHERE v.creado BETWEEN ? AND ?
                   GROUP BY vi.nombre ORDER BY qty DESC LIMIT ?""",
               (d1+"T00:00:00", d2+"T23:59:59", top))
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/reportes/mensual')
@login_required
def api_reportes_mensual():
    year = int(request.args.get('year', datetime.datetime.now().year))
    MESES = ["Ene","Feb","Mar","Abr","May","Jun","Jul","Ago","Sep","Oct","Nov","Dic"]
    c = cx()
    cur = c.cursor()
    data = []
    for m in range(1,13):
        d1 = f"{year}-{m:02d}-01T00:00:00"
        d2 = f"{year}-{m:02d}-31T23:59:59"
        cur.execute("SELECT COALESCE(SUM(total),0), COUNT(*) FROM ventas WHERE creado BETWEEN ? AND ?", (d1,d2))
        vtotal, vops = cur.fetchone()
        cur.execute("SELECT COALESCE(SUM(monto),0) FROM gastos WHERE creado BETWEEN ? AND ?", (d1,d2))
        gtotal = cur.fetchone()[0]
        data.append({'mes': MESES[m-1], 'ventas': float(vtotal), 'ops': int(vops), 'gastos': float(gtotal), 'neto': float(vtotal-gtotal)})
    c.close()
    return jsonify(data)

@app.route('/api/reportes/pagos')
@login_required
def api_reportes_pagos():
    d1 = request.args.get('d1', '')
    d2 = request.args.get('d2', '')
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT COALESCE(vm.forma_pago,'Efectivo') as mp, COUNT(*) as ops, SUM(v.total) as total
                   FROM ventas v LEFT JOIN venta_meta vm ON vm.venta_id=v.id
                   WHERE v.creado BETWEEN ? AND ?
                   GROUP BY mp ORDER BY total DESC""", (d1+"T00:00:00", d2+"T23:59:59"))
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/reportes/gastos-categoria')
@login_required
def api_reportes_gastos_categoria():
    d1 = request.args.get('d1', '')
    d2 = request.args.get('d2', '')
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT categoria, SUM(monto) as total, COUNT(*) as ops
                   FROM gastos WHERE creado BETWEEN ? AND ?
                   GROUP BY categoria ORDER BY total DESC""", (d1+"T00:00:00", d2+"T23:59:59"))
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Usuarios
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/usuarios', methods=['GET'])
@login_required
@permiso_required('usuarios')
def api_usuarios_list():
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT id,usuario,rol FROM usuarios ORDER BY usuario")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/usuarios', methods=['POST'])
@login_required
@permiso_required('usuarios')
def api_usuarios_create():
    data = request.json
    usuario = data.get('usuario', '').strip()
    rol = data.get('rol', 'viewer')
    
    if not usuario or rol not in ROLES:
        return jsonify({'error': 'Datos inválidos'}), 400
    
    c = cx()
    cur = c.cursor()
    
    try:
        pw_hash = generate_password_hash(data.get('password', usuario))
        cur.execute("INSERT INTO usuarios(usuario,pw_hash,rol) VALUES(?,?,?)",
                   (usuario, pw_hash, rol))
    except sqlite3.IntegrityError:
        if data.get('password'):
            pw_hash = generate_password_hash(data['password'])
            cur.execute("UPDATE usuarios SET pw_hash=?, rol=? WHERE usuario=?",
                       (pw_hash, rol, usuario))
        else:
            cur.execute("UPDATE usuarios SET rol=? WHERE usuario=?", (rol, usuario))
    
    c.commit()
    c.close()
    return jsonify({'success': True})

@app.route('/api/usuarios/<int:id>', methods=['DELETE'])
@login_required
@permiso_required('usuarios')
def api_usuarios_delete(id):
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT usuario FROM usuarios WHERE id=?", (id,))
    user = cur.fetchone()
    if user and user['usuario'] == 'admin':
        c.close()
        return jsonify({'error': 'No se puede borrar admin'}), 400
    cur.execute("DELETE FROM usuarios WHERE id=?", (id,))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Ajustes/Configuración
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/ajustes', methods=['GET'])
@login_required
def api_ajustes_get():
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT clave, valor FROM ajustes")
    ajustes = {r['clave']: r['valor'] for r in cur.fetchall()}
    c.close()
    return jsonify(ajustes)

@app.route('/api/ajustes', methods=['POST'])
@login_required
@permiso_required('config')
def api_ajustes_save():
    data = request.json
    for clave, valor in data.items():
        set_ajuste(clave, str(valor))
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Proveedores
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/proveedores', methods=['GET'])
@login_required
def api_proveedores_list():
    q = request.args.get('q', '')
    c = cx()
    cur = c.cursor()
    if q:
        like = f"%{q}%"
        cur.execute("""SELECT id,nombre,telefono,email,cuit FROM proveedores
                       WHERE nombre LIKE ? OR telefono LIKE ? OR email LIKE ? OR cuit LIKE ?
                       ORDER BY nombre""", (like, like, like, like))
    else:
        cur.execute("SELECT id,nombre,telefono,email,cuit FROM proveedores ORDER BY nombre")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/proveedores', methods=['POST'])
@login_required
@permiso_required('proveedores')
def api_proveedores_create():
    data = request.json
    nombre = data.get('nombre', '').strip()
    if not nombre:
        return jsonify({'error': 'Nombre obligatorio'}), 400
    c = cx()
    cur = c.cursor()
    if data.get('id'):
        cur.execute("""UPDATE proveedores SET nombre=?, telefono=?, email=?, cuit=? WHERE id=?""",
                   (nombre, data.get('telefono',''), data.get('email',''), data.get('cuit',''), data.get('id')))
    else:
        cur.execute("""INSERT INTO proveedores(nombre,telefono,email,cuit) VALUES (?,?,?,?)""",
                   (nombre, data.get('telefono',''), data.get('email',''), data.get('cuit','')))
    c.commit()
    c.close()
    return jsonify({'success': True})

@app.route('/api/proveedores/<int:id>', methods=['DELETE'])
@login_required
@permiso_required('proveedores')
def api_proveedores_delete(id):
    c = cx()
    cur = c.cursor()
    cur.execute("DELETE FROM proveedores WHERE id=?", (id,))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Devoluciones
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/devoluciones', methods=['GET'])
@login_required
def api_devoluciones_list():
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT id,creado,venta_id,codigo,nombre,cantidad,subtotal FROM devoluciones ORDER BY id DESC LIMIT 100""")
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)

@app.route('/api/devoluciones', methods=['POST'])
@login_required
@permiso_required('devoluciones')
def api_devoluciones_create():
    data = request.json
    try:
        vid = int(data.get('venta_id', 0))
        cant = int(float(data.get('cantidad', 1)))
    except:
        return jsonify({'error': 'Venta/Cantidad inválida'}), 400
    cod = data.get('codigo', '').strip()
    if not cod or cant <= 0:
        return jsonify({'error': 'Datos incompletos'}), 400
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT codigo,nombre,precio,cantidad FROM venta_items WHERE venta_id=? AND codigo=?", (vid, cod))
    row = cur.fetchone()
    if not row:
        c.close()
        return jsonify({'error': 'Ítem no pertenece a la venta'}), 400
    codigo, nombre, precio, cantidad = row
    if cant > cantidad:
        c.close()
        return jsonify({'error': f'Máximo a devolver: {cantidad}'}), 400
    subtotal = round(precio * cant, 2)
    cur.execute("""INSERT INTO devoluciones(creado,venta_id,codigo,nombre,cantidad,subtotal) VALUES (?,?,?,?,?,?)""",
               (datetime.datetime.now().isoformat(), vid, codigo, nombre, cant, subtotal))
    cur.execute("UPDATE productos SET stock=stock+? WHERE codigo=? OR sku=?", (cant, codigo, codigo))
    c.commit()
    c.close()
    return jsonify({'success': True})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Cierre de Caja
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/cierre')
@login_required
def api_cierre():
    d = request.args.get('fecha', datetime.datetime.now().strftime("%Y-%m-%d"))
    c = cx()
    cur = c.cursor()
    cur.execute("""SELECT COALESCE(vm.forma_pago,'Efectivo'), SUM(v.total)
                   FROM ventas v LEFT JOIN venta_meta vm ON vm.venta_id=v.id
                   WHERE v.creado BETWEEN ? AND ?
                   GROUP BY COALESCE(vm.forma_pago,'Efectivo')""", (d+"T00:00:00", d+"T23:59:59"))
    ventas_pago = [(r['forma_pago'], float(r[1])) for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*) FROM ventas WHERE creado BETWEEN ? AND ?", (d+"T00:00:00", d+"T23:59:59"))
    n_ventas = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(medio,'Otro'), SUM(monto) FROM gastos WHERE creado BETWEEN ? AND ? GROUP BY medio",
               (d+"T00:00:00", d+"T23:59:59"))
    gastos_med = [(r['medio'], float(r[1])) for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*), COALESCE(SUM(subtotal),0) FROM devoluciones WHERE creado BETWEEN ? AND ?",
               (d+"T00:00:00", d+"T23:59:59"))
    n_devs, total_devs = cur.fetchone()
    c.close()
    return jsonify({
        'ventas_pago': ventas_pago,
        'n_ventas': n_ventas,
        'gastos_med': gastos_med,
        'n_devs': n_devs,
        'total_devs': float(total_devs),
        'total_ventas': sum(v[1] for v in ventas_pago),
        'total_gastos': sum(g[1] for g in gastos_med),
        'neto': sum(v[1] for v in ventas_pago) - sum(g[1] for g in gastos_med) - float(total_devs)
    })

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Remitos
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/remitos', methods=['POST'])
@login_required
@permiso_required('remitos')
def api_remitos_create():
    data = request.json
    items = data.get('items', [])
    if not items:
        return jsonify({'error': 'Sin ítems'}), 400
    cli = data.get('cliente', '').strip()
    cli_id = None
    if cli:
        try: cli_id = int(cli.split(" - ",1)[0])
        except: cli_id = None
    c = cx()
    cur = c.cursor()
    cur.execute("INSERT INTO remitos(creado,cliente_id,observaciones) VALUES (?,?,?)",
               (datetime.datetime.now().isoformat(), cli_id, data.get('observaciones','')))
    rid = cur.lastrowid
    for item in items:
        cur.execute("""INSERT INTO remito_items(remito_id,codigo,nombre,cantidad) VALUES (?,?,?,?)""",
                   (rid, item['codigo'], item['nombre'], int(item['cantidad'])))
    c.commit()
    c.close()
    return jsonify({'success': True, 'remito_id': rid})

# ─────────────────────────────────────────────────────────────────────────────
# API REST - Exportar CSV
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/export/productos/csv')
@login_required
def api_export_productos_csv():
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT codigo,sku,nombre,talle,color,precio1,precio2,precio3,precio4,stock FROM productos ORDER BY nombre")
    rows = cur.fetchall()
    c.close()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['codigo','sku','nombre','talle','color','precio1','precio2','precio3','precio4','stock'])
    writer.writerows(rows)
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = 'attachment; filename=productos.csv'
    return response

@app.route('/api/export/clientes/csv')
@login_required
def api_export_clientes_csv():
    c = cx()
    cur = c.cursor()
    cur.execute("SELECT nombre,telefono,email,doc,saldo FROM clientes ORDER BY nombre")
    rows = cur.fetchall()
    c.close()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['nombre','telefono','email','doc','saldo'])
    writer.writerows(rows)
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = 'attachment; filename=clientes.csv'
    return response


# ─────────────────────────────────────────────────────────────────────────────
# API REST — Módulo de Control de Stock
# ─────────────────────────────────────────────────────────────────────────────

@app.route('/api/stock/dashboard')
@login_required
def api_stock_dashboard():
    """KPIs generales del inventario."""
    c = cx(); cur = c.cursor()
    cur.execute("""
        SELECT
            COUNT(*)                                    AS total_productos,
            COALESCE(SUM(stock),0)                      AS unidades_totales,
            COALESCE(SUM(stock * precio1),0)            AS valor_total,
            COALESCE(SUM(CASE WHEN stock=0     THEN 1 ELSE 0 END),0) AS sin_stock,
            COALESCE(SUM(CASE WHEN stock>0 AND stock<5 THEN 1 ELSE 0 END),0) AS stock_bajo,
            COALESCE(SUM(CASE WHEN stock_minimo>0 AND stock<=stock_minimo THEN 1 ELSE 0 END),0) AS bajo_minimo
        FROM productos
    """)
    row = dict(cur.fetchone())
    c.close()
    return jsonify(row)


@app.route('/api/stock/listado')
@login_required
def api_stock_listado():
    """Lista de productos con clasificación ABC y estado de alerta."""
    q        = request.args.get('q', '')
    alerta   = request.args.get('alerta', '')   # '' | critico | bajo | minimo
    categoria= request.args.get('abc', '')       # '' | A | B | C

    c = cx(); cur = c.cursor()

    # Total de ventas por producto para ABC
    cur.execute("""
        SELECT vi.codigo, SUM(vi.subtotal) AS total_vendido
        FROM venta_items vi
        GROUP BY vi.codigo
    """)
    ventas_por_codigo = {r['codigo']: float(r['total_vendido']) for r in cur.fetchall()}
    total_ventas = sum(ventas_por_codigo.values()) or 1

    # Calcular ABC: acumular % de ventas ordenado desc
    sorted_v = sorted(ventas_por_codigo.items(), key=lambda x: x[1], reverse=True)
    abc_map  = {}
    acum     = 0.0
    for cod, val in sorted_v:
        acum += val / total_ventas * 100
        if acum <= 80:   abc_map[cod] = 'A'
        elif acum <= 95: abc_map[cod] = 'B'
        else:            abc_map[cod] = 'C'

    # Consulta productos
    cur.execute("""
        SELECT codigo, COALESCE(sku,'') as sku, nombre,
               COALESCE(talle,'') as talle, COALESCE(color,'') as color,
               precio1, stock, COALESCE(stock_minimo,0) as stock_minimo
        FROM productos ORDER BY nombre
    """)
    rows = []
    for r in cur.fetchall():
        cod   = r['codigo']
        stk   = int(r['stock'] or 0)
        smin  = int(r['stock_minimo'] or 0)
        abc   = abc_map.get(cod, 'C')
        valor = float(r['precio1'] or 0) * stk

        if   stk == 0:              estado = 'critico'
        elif smin > 0 and stk <= smin: estado = 'minimo'
        elif stk < 5:               estado = 'bajo'
        else:                       estado = 'ok'

        item = {
            'codigo': cod, 'sku': r['sku'],
            'nombre': r['nombre'], 'talle': r['talle'], 'color': r['color'],
            'precio1': float(r['precio1'] or 0),
            'stock': stk, 'stock_minimo': smin,
            'abc': abc, 'estado': estado, 'valor': valor
        }
        # Filtros
        if q and q.lower() not in cod.lower() and q.lower() not in r['nombre'].lower():
            continue
        if alerta and estado != alerta:
            continue
        if categoria and abc != categoria:
            continue
        rows.append(item)

    c.close()
    return jsonify(rows)


@app.route('/api/stock/movimientos')
@login_required
def api_stock_movimientos():
    """Historial de movimientos de stock."""
    q       = request.args.get('q',  '')
    tipo    = request.args.get('tipo','')
    limit   = int(request.args.get('limit', 100))
    c = cx(); cur = c.cursor()
    sql = """SELECT id,creado,codigo,nombre,tipo,cantidad,
                    stock_antes,stock_despues,concepto,COALESCE(usuario,'') as usuario
             FROM stock_movimientos"""
    conds, params = [], []
    if q:
        conds.append("(codigo LIKE ? OR nombre LIKE ? OR concepto LIKE ?)")
        params += [f'%{q}%', f'%{q}%', f'%{q}%']
    if tipo:
        conds.append("tipo=?"); params.append(tipo)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += f" ORDER BY id DESC LIMIT {limit}"
    cur.execute(sql, params)
    rows = [dict(r) for r in cur.fetchall()]
    c.close()
    return jsonify(rows)


def _registrar_movimiento(cur, codigo, nombre, tipo, cantidad, stock_antes, concepto, usuario=''):
    """Helper interno para insertar un movimiento."""
    stock_despues = stock_antes + cantidad
    cur.execute("""
        INSERT INTO stock_movimientos
            (creado,codigo,nombre,tipo,cantidad,stock_antes,stock_despues,concepto,usuario)
        VALUES (?,?,?,?,?,?,?,?,?)
    """, (datetime.datetime.now().isoformat(), codigo, nombre, tipo,
          cantidad, stock_antes, stock_despues, concepto, usuario))
    return stock_despues


@app.route('/api/stock/ajuste', methods=['POST'])
@login_required
@permiso_required('stock_control')
def api_stock_ajuste():
    """Registra un movimiento manual: entrada, salida o ajuste absoluto."""
    data     = request.json
    codigo   = (data.get('codigo') or '').strip()
    tipo     = data.get('tipo', 'ajuste')        # entrada | salida | ajuste
    cantidad = int(data.get('cantidad', 0))
    concepto = data.get('concepto', '')
    absoluto = data.get('absoluto', False)       # True → ajuste a valor fijo

    if not codigo:
        return jsonify({'error': 'Código requerido'}), 400
    if tipo == 'salida' and cantidad > 0:
        cantidad = -cantidad   # salidas son negativas

    c = cx(); cur = c.cursor()
    cur.execute("SELECT stock, nombre FROM productos WHERE codigo=?", (codigo,))
    prod = cur.fetchone()
    if not prod:
        c.close()
        return jsonify({'error': 'Producto no encontrado'}), 404

    stock_antes = int(prod['stock'] or 0)
    nombre      = prod['nombre']

    if absoluto:
        # Ajuste: lleva el stock a la cantidad indicada
        delta = cantidad - stock_antes
        tipo  = 'ajuste'
    else:
        delta = cantidad

    nuevo_stock = max(0, stock_antes + delta)
    cur.execute("UPDATE productos SET stock=? WHERE codigo=?", (nuevo_stock, codigo))
    _registrar_movimiento(cur, codigo, nombre, tipo, delta, stock_antes, concepto,
                          session.get('usuario', ''))
    c.commit(); c.close()
    return jsonify({'success': True, 'stock_nuevo': nuevo_stock, 'delta': delta})


@app.route('/api/stock/minimo', methods=['POST'])
@login_required
@permiso_required('stock_control')
def api_stock_set_minimo():
    """Establece el stock mínimo de un producto."""
    data    = request.json
    codigo  = (data.get('codigo') or '').strip()
    minimo  = int(data.get('stock_minimo', 0))
    if not codigo:
        return jsonify({'error': 'Código requerido'}), 400
    c = cx(); cur = c.cursor()
    cur.execute("UPDATE productos SET stock_minimo=? WHERE codigo=?", (minimo, codigo))
    c.commit(); c.close()
    return jsonify({'success': True})


@app.route('/api/stock/abc')
@login_required
def api_stock_abc():
    """Resumen del análisis ABC."""
    c = cx(); cur = c.cursor()
    cur.execute("""
        SELECT vi.codigo, p.nombre,
               SUM(vi.subtotal) AS total_vendido,
               SUM(vi.cantidad) AS uds_vendidas,
               p.stock, p.precio1
        FROM venta_items vi
        JOIN productos p ON p.codigo = vi.codigo
        GROUP BY vi.codigo
        ORDER BY total_vendido DESC
    """)
    rows   = [dict(r) for r in cur.fetchall()]
    c.close()
    if not rows: return jsonify({'A':[],'B':[],'C':[],'total_ventas':0})

    total  = sum(r['total_vendido'] for r in rows)
    acum   = 0.0
    result = {'A':[],'B':[],'C':[],'total_ventas': total}
    for r in rows:
        acum += r['total_vendido'] / total * 100
        cat   = 'A' if acum <= 80 else ('B' if acum <= 95 else 'C')
        r['categoria'] = cat
        r['pct']       = round(r['total_vendido'] / total * 100, 2)
        result[cat].append(r)
    return jsonify(result)


@app.route('/api/stock/alertas')
@login_required
def api_stock_alertas():
    """Productos con stock crítico (=0), bajo (<5) o bajo mínimo configurado."""
    c = cx(); cur = c.cursor()
    cur.execute("""
        SELECT codigo, nombre, stock, COALESCE(stock_minimo,0) as stock_minimo, precio1
        FROM productos
        WHERE stock = 0
           OR stock < 5
           OR (stock_minimo > 0 AND stock <= stock_minimo)
        ORDER BY stock ASC, nombre
    """)
    alertas = []
    for r in cur.fetchall():
        stk  = int(r['stock'] or 0)
        smin = int(r['stock_minimo'] or 0)
        if   stk == 0:              nivel = 'critico'
        elif smin > 0 and stk<=smin: nivel = 'minimo'
        else:                        nivel = 'bajo'
        alertas.append({**dict(r), 'nivel': nivel})
    c.close()
    return jsonify(alertas)

# ─────────────────────────────────────────────────────────────────────────────
# EXCEL — openpyxl helper
# ─────────────────────────────────────────────────────────────────────────────
def _require_openpyxl():
    """Intenta importar openpyxl; lanza 503 con mensaje amigable si no está."""
    try:
        import openpyxl
        return openpyxl
    except ImportError:
        from flask import abort
        abort(503, description="openpyxl no instalado. Ejecutá: pip install openpyxl")

# ─────────────────────────────────────────────────────────────────────────────
# API — Exportar Stock a Excel
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/export/stock/xlsx')
@login_required
def api_export_stock_xlsx():
    """Exporta stock completo con formato profesional a .xlsx"""
    filtro   = request.args.get('filtro', 'todos')   # todos | bajo | cero
    listas   = request.args.get('listas', '1,2,3,4') # columnas precio a incluir
    listas_n = [int(x) for x in listas.split(',') if x.strip().isdigit()]

    openpyxl = _require_openpyxl()
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils  import get_column_letter

    # --- consulta ----------------------------------------------------------
    c   = cx(); cur = c.cursor()
    where = {"bajo":"WHERE stock < 5","cero":"WHERE stock = 0"}.get(filtro, "")
    cur.execute(f"""
        SELECT codigo, COALESCE(sku,''), nombre,
               COALESCE(talle,''), COALESCE(color,''),
               precio1, precio2, precio3, precio4, stock
        FROM productos {where} ORDER BY nombre
    """)
    rows = cur.fetchall(); c.close()

    # --- helpers de estilo -------------------------------------------------
    def fill(hex_): return PatternFill("solid", fgColor=hex_.lstrip("#"))
    def font(bold=False, color="000000", size=11):
        return Font(bold=bold, color=color, size=size)
    def border():
        s = Side(style="thin", color="D1D5DB")
        return Border(left=s, right=s, top=s, bottom=s)
    center = Alignment(horizontal="center", vertical="center")
    left_  = Alignment(horizontal="left",   vertical="center", wrap_text=False)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock"

    # --- fila 1: título principal ------------------------------------------
    total_cols = 5 + len(listas_n) + 2            # base + precios + stock + valor
    last_letter = get_column_letter(total_cols)
    ws.merge_cells(f"A1:{last_letter}1")
    ws["A1"] = (f"🏪  IndumOli POS — Stock de Productos  "
                f"({datetime.datetime.now().strftime('%d/%m/%Y %H:%M')})")
    ws["A1"].font      = font(bold=True, color="FFFFFF", size=13)
    ws["A1"].fill      = fill("#4f46e5")
    ws["A1"].alignment = center
    ws.row_dimensions[1].height = 28

    # --- fila 2: subtítulo -------------------------------------------------
    filtro_txt = {"bajo":"Solo stock bajo (< 5 uds.)","cero":"Solo sin stock (= 0)"}.get(filtro,"Todos los productos")
    ws.merge_cells(f"A2:{last_letter}2")
    ws["A2"] = f"Filtro: {filtro_txt}   |   {len(rows)} productos"
    ws["A2"].font      = font(color="374151", size=9)
    ws["A2"].fill      = fill("#ede9fe")
    ws["A2"].alignment = left_
    ws.row_dimensions[2].height = 16

    # --- fila 3: cabeceras -------------------------------------------------
    price_map = {1: 5, 2: 6, 3: 7, 4: 8}   # nro lista → índice en tuple row
    headers = (["Código","SKU","Nombre","Talle","Color"] +
               [f"Precio {n}" for n in listas_n] +
               ["Stock","Valor Total (P1)"])

    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=3, column=ci, value=h)
        cell.font      = font(bold=True, color="FFFFFF", size=10)
        cell.fill      = fill("#1e1b4b")
        cell.alignment = center
        cell.border    = border()
    ws.row_dimensions[3].height = 22

    # --- filas de datos ----------------------------------------------------
    total_valor = 0.0
    for ri, r in enumerate(rows, 4):
        cod, sku, nom, tal, col_, p1, p2, p3, p4, stk = r
        prices_all = [p1, p2, p3, p4]
        valor = float(p1 or 0) * int(stk or 0)
        total_valor += valor

        if   stk == 0:   rfill = fill("fee2e2")
        elif stk < 5:    rfill = fill("fef3c7")
        elif ri % 2 == 0:rfill = fill("f0fdf4")
        else:            rfill = fill("ffffff")

        row_data = ([cod, sku, nom, tal, col_] +
                    [prices_all[n-1] for n in listas_n] +
                    [stk, valor])

        for ci, val in enumerate(row_data, 1):
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.fill   = rfill
            cell.border = border()
            cell.alignment = left_ if ci <= 3 else center
            col_name = headers[ci-1]
            if "Precio" in col_name or "Valor" in col_name:
                cell.number_format = '#,##0.00'
                cell.alignment     = center
        ws.row_dimensions[ri].height = 17

    # --- fila de totales ---------------------------------------------------
    tot_row = len(rows) + 4
    ws.cell(tot_row, 1, "TOTALES").font      = font(bold=True, color="FFFFFF", size=10)
    ws.cell(tot_row, 1).fill      = fill("#4f46e5")
    ws.cell(tot_row, 1).alignment = center

    stk_col = total_cols - 1
    ws.cell(tot_row, stk_col, sum(int(r[9] or 0) for r in rows))
    ws.cell(tot_row, stk_col).font      = font(bold=True)
    ws.cell(tot_row, stk_col).fill      = fill("d1fae5")
    ws.cell(tot_row, stk_col).alignment = center

    ws.cell(tot_row, total_cols, total_valor).number_format = '#,##0.00'
    ws.cell(tot_row, total_cols).font      = font(bold=True, color="15803d", size=11)
    ws.cell(tot_row, total_cols).fill      = fill("d1fae5")
    ws.cell(tot_row, total_cols).alignment = center
    ws.row_dimensions[tot_row].height = 22

    # --- ancho columnas ----------------------------------------------------
    col_widths = [13, 13, 34, 8, 10] + [13]*len(listas_n) + [8, 18]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = "A4"

    # --- respuesta ---------------------------------------------------------
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"stock_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    response = make_response(buf.read())
    response.headers['Content-Type'] = ('application/vnd.openxmlformats-'
                                         'officedocument.spreadsheetml.sheet')
    response.headers['Content-Disposition'] = f'attachment; filename={fname}'
    return response


# ─────────────────────────────────────────────────────────────────────────────
# API — Exportar Ventas a Excel
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/export/ventas/xlsx')
@login_required
def api_export_ventas_xlsx():
    d1 = request.args.get('d1', '')
    d2 = request.args.get('d2', '')
    openpyxl = _require_openpyxl()
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils  import get_column_letter

    c = cx(); cur = c.cursor()
    if d1 and d2:
        cur.execute("""
            SELECT v.id, v.creado,
                   COALESCE(c.nombre,'Consumidor Final') as cliente,
                   COALESCE(vm.forma_pago,'Efectivo')    as forma_pago,
                   v.total
            FROM ventas v
            LEFT JOIN clientes  c  ON c.id  = v.cliente_id
            LEFT JOIN venta_meta vm ON vm.venta_id = v.id
            WHERE v.creado BETWEEN ? AND ?
            ORDER BY v.id DESC
        """, (d1+"T00:00:00", d2+"T23:59:59"))
    else:
        cur.execute("""
            SELECT v.id, v.creado,
                   COALESCE(c.nombre,'Consumidor Final') as cliente,
                   COALESCE(vm.forma_pago,'Efectivo')    as forma_pago,
                   v.total
            FROM ventas v
            LEFT JOIN clientes  c  ON c.id  = v.cliente_id
            LEFT JOIN venta_meta vm ON vm.venta_id = v.id
            ORDER BY v.id DESC LIMIT 5000
        """)
    rows = cur.fetchall(); c.close()

    def fill(h): return PatternFill("solid", fgColor=h.lstrip("#"))
    def font(bold=False, color="000000", sz=10):
        return Font(bold=bold, color=color, size=sz)
    def bord():
        s = Side(style="thin", color="E2E8F0")
        return Border(left=s, right=s, top=s, bottom=s)
    center = Alignment(horizontal="center", vertical="center")
    left_  = Alignment(horizontal="left",   vertical="center")

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Ventas"
    ws.merge_cells("A1:E1")
    period = f"{d1} → {d2}" if d1 else "Todo el historial"
    ws["A1"] = f"🛒  IndumOli POS — Ventas ({period})"
    ws["A1"].font = font(bold=True, color="FFFFFF", sz=12)
    ws["A1"].fill = fill("#4f46e5"); ws["A1"].alignment = center
    ws.row_dimensions[1].height = 26

    headers = ["#Venta", "Fecha", "Cliente", "Forma de Pago", "Total"]
    for ci, h in enumerate(headers, 1):
        cell = ws.cell(2, ci, h)
        cell.font = font(bold=True, color="FFFFFF"); cell.fill = fill("#1e1b4b")
        cell.alignment = center; cell.border = bord()
    ws.row_dimensions[2].height = 20

    total_sum = 0.0
    for ri, r in enumerate(rows, 3):
        vid, creado, cliente, fpago, total = r
        total_sum += float(total or 0)
        rfill = fill("f8faff") if ri % 2 == 0 else fill("ffffff")
        vals = [vid, creado[:16].replace('T',' '), cliente, fpago, float(total or 0)]
        for ci, v in enumerate(vals, 1):
            cell = ws.cell(ri, ci, v)
            cell.fill = rfill; cell.border = bord()
            cell.alignment = center if ci in (1,4,5) else left_
            if ci == 5: cell.number_format = '#,##0.00'
        ws.row_dimensions[ri].height = 16

    tr = len(rows) + 3
    ws.cell(tr, 4, "TOTAL").font = font(bold=True, color="FFFFFF"); ws.cell(tr, 4).fill = fill("#4f46e5"); ws.cell(tr, 4).alignment = center
    ws.cell(tr, 5, total_sum).number_format = '#,##0.00'; ws.cell(tr, 5).font = font(bold=True, color="15803d", sz=11)
    ws.cell(tr, 5).fill = fill("d1fae5"); ws.cell(tr, 5).alignment = center
    ws.row_dimensions[tr].height = 20

    for i, w in enumerate([9, 18, 28, 15, 14], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A3"

    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    fname = f"ventas_{datetime.datetime.now().strftime('%Y%m%d')}.xlsx"
    resp = make_response(buf.read())
    resp.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    resp.headers['Content-Disposition'] = f'attachment; filename={fname}'
    return resp


# ─────────────────────────────────────────────────────────────────────────────
# API — Importar productos desde Excel o CSV
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/import/productos', methods=['POST'])
@login_required
@permiso_required('productos')
def api_import_productos():
    """
    Acepta .xlsx o .csv.
    Columnas requeridas: nombre  (o 'Nombre')
    Columnas opcionales: codigo, sku, talle, color,
                         precio1, precio2, precio3, precio4, stock
    Si el código ya existe → actualiza. Si no → inserta con auto-código.
    Retorna: { ok, creados, actualizados, errores: [{fila, msg}] }
    """
    if 'file' not in request.files:
        return jsonify({'error': 'Sin archivo'}), 400

    f = request.files['file']
    fname = f.filename.lower()

    # ── Leer filas según formato ──────────────────────────────────────────
    if fname.endswith('.csv'):
        content = f.read().decode('utf-8-sig', errors='replace')
        import csv as csv_mod
        reader = csv_mod.DictReader(io.StringIO(content))
        filas  = list(reader)

    elif fname.endswith(('.xlsx', '.xls')):
        openpyxl = _require_openpyxl()
        wb = openpyxl.load_workbook(io.BytesIO(f.read()), data_only=True)
        ws = wb.active
        headers = [str(c.value).strip() if c.value else '' for c in next(ws.iter_rows(min_row=1, max_row=1))]
        filas = []
        for row in ws.iter_rows(min_row=2, values_only=True):
            if all(v is None for v in row): continue
            filas.append({headers[i]: (str(row[i]).strip() if row[i] is not None else '')
                          for i in range(len(headers))})
    else:
        return jsonify({'error': 'Formato no soportado. Usá .xlsx o .csv'}), 400

    # ── Normalizar nombres de columnas (case-insensitive) ─────────────────
    def col(fila, *names):
        for n in names:
            for k, v in fila.items():
                if k.strip().lower() == n.lower():
                    return v
        return ''

    def to_float(val, default=0.0):
        try: return float(str(val).replace(',','.').strip() or default)
        except: return default

    def to_int(val, default=0):
        try: return int(float(str(val).replace(',','.').strip() or default))
        except: return default

    auto   = get_ajuste("auto_sku", "1") == "1"
    prefijo= get_ajuste("sku_prefijo", "IND")
    c = cx(); cur = c.cursor()
    creados = actualizados = 0
    errores = []

    for idx, fila in enumerate(filas, 2):   # fila 2 = primera de datos
        nombre = col(fila, 'nombre', 'name', 'producto', 'descripcion')
        if not nombre:
            errores.append({'fila': idx, 'msg': 'Falta columna "nombre"'})
            continue

        codigo = col(fila, 'codigo', 'code', 'cod')
        sku    = col(fila, 'sku')
        talle  = col(fila, 'talle', 'size', 'tallle')
        color  = col(fila, 'color')
        p1     = to_float(col(fila, 'precio1', 'precio', 'price', 'p1', 'precio 1'))
        p2     = to_float(col(fila, 'precio2', 'p2', 'precio 2'))
        p3     = to_float(col(fila, 'precio3', 'p3', 'precio 3'))
        p4     = to_float(col(fila, 'precio4', 'p4', 'precio 4'))
        stock  = to_int  (col(fila, 'stock', 'cantidad', 'qty', 'existencia'))

        # auto-código si está vacío
        if not codigo and auto:
            codigo = generar_codigo_unico(nombre, prefijo, "productos", "codigo")
        if not sku and auto:
            sku = generar_codigo_unico(nombre, prefijo, "productos", "sku")

        try:
            cur.execute("""
                INSERT INTO productos
                    (codigo, sku, nombre, talle, color,
                     precio1, precio2, precio3, precio4, stock)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (codigo, sku or None, nombre, talle, color, p1, p2, p3, p4, stock))
            creados += 1
        except Exception:
            # código ya existe → actualizar
            try:
                cur.execute("""
                    UPDATE productos
                    SET sku=?, nombre=?, talle=?, color=?,
                        precio1=?, precio2=?, precio3=?, precio4=?, stock=?
                    WHERE codigo=?
                """, (sku or None, nombre, talle, color, p1, p2, p3, p4, stock, codigo))
                actualizados += 1
            except Exception as e:
                errores.append({'fila': idx, 'msg': str(e)})

    c.commit(); c.close()
    return jsonify({
        'ok':         True,
        'creados':    creados,
        'actualizados': actualizados,
        'errores':    errores,
        'total_filas': len(filas)
    })


# ─────────────────────────────────────────────────────────────────────────────
# API — Descargar plantilla Excel de importación
# ─────────────────────────────────────────────────────────────────────────────
@app.route('/api/export/plantilla/xlsx')
@login_required
def api_plantilla_xlsx():
    """Genera un .xlsx vacío con las columnas correctas y filas de ejemplo."""
    openpyxl = _require_openpyxl()
    from openpyxl.styles import PatternFill, Font, Alignment
    from openpyxl.utils  import get_column_letter

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Productos"

    headers = ['codigo','sku','nombre','talle','color',
               'precio1','precio2','precio3','precio4','stock']
    desc    = ['Código (auto si vacío)','SKU (auto si vacío)','Nombre *OBLIGATORIO*',
               'Talle/Talla','Color',
               'Precio lista 1','Precio lista 2','Precio lista 3','Precio lista 4',
               'Cantidad en stock']
    examples = [
        ['','','Remera Básica Blanca','S','Blanco','3500','4000','5000','6000','10'],
        ['','','Jean Skinny','42','Azul','8000','9500','11000','13000','5'],
        ['','','Campera de Abrigo','M','Negro','12000','14000','16000','19000','3'],
    ]

    hfill = PatternFill("solid", fgColor="4f46e5")
    dfill = PatternFill("solid", fgColor="ede9fe")

    for ci, (h, d) in enumerate(zip(headers, desc), 1):
        c1 = ws.cell(1, ci, h)
        c1.font = Font(bold=True, color="FFFFFF", size=10)
        c1.fill = hfill
        c1.alignment = Alignment(horizontal="center", vertical="center")

        c2 = ws.cell(2, ci, d)
        c2.font = Font(color="374151", size=9, italic=True)
        c2.fill = dfill
        c2.alignment = Alignment(horizontal="left", vertical="center")

    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 16

    for ri, row in enumerate(examples, 3):
        for ci, v in enumerate(row, 1):
            ws.cell(ri, ci, v)
        ws.row_dimensions[ri].height = 15

    widths = [15,15,32,8,10,13,13,13,13,9]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A3"

    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    resp = make_response(buf.read())
    resp.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    resp.headers['Content-Disposition'] = 'attachment; filename=plantilla_importacion.xlsx'
    return resp


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    asegurar_db()
    print(f"\n{'='*60}")
    print(f"  {APP_NAME} v{VERSION}")
    print(f"{'='*60}")
    print(f"  🌐 Servidor web iniciando...")
    print(f"  📍 URL: http://localhost:5000")
    print(f"  👤 Login: admin / admin")
    print(f"{'='*60}\n")
    app.run(host='0.0.0.0', port=5000, debug=True)