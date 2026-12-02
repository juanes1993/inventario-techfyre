"""
=============================================================================
SISTEMA DE CONTROL DE INVENTARIO - J & D TECHFYRE S.A.C.
Python (POO) + Streamlit + MySQL en la nube (SQLite como respaldo)
=============================================================================
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

import pandas as pd
import streamlit as st

ADMIN = "Administrador"
TECNICO = "Técnico"
ROLES = (ADMIN, TECNICO)
UNIDADES = ["und", "m", "rollo", "caja"]

ZONA_PERU = timezone(timedelta(hours=-5))

def ahora() -> datetime:
    return datetime.now(ZONA_PERU).replace(tzinfo=None, microsecond=0)

def hash_password(password: str, sal: str = None) -> str:
    sal = sal or secrets.token_hex(16)
    derivado = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(sal), 200_000)
    return f"{sal}${derivado.hex()}"

def verificar_password(password: str, guardado: str) -> bool:
    try:
        sal, _ = guardado.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, sal), guardado)

# =============================================================================
# 1. CAPA DE DOMINIO (POO)
# =============================================================================
class InventarioError(Exception): pass
class DatosInvalidosError(InventarioError): pass
class StockInsuficienteError(InventarioError): pass
class PermisoDenegadoError(InventarioError): pass
class ConflictoError(InventarioError): pass

class Categoria:
    def __init__(self, nombre: str, id: int = None):
        nombre = (nombre or "").strip()
        if not nombre: raise DatosInvalidosError("El nombre de la categoría es obligatorio.")
        self.id = id
        self.nombre = nombre

class Proveedor:
    def __init__(self, nombre: str, telefono: str = "", id: int = None):
        nombre = (nombre or "").strip()
        if not nombre: raise DatosInvalidosError("El nombre del proveedor es obligatorio.")
        self.id = id
        self.nombre = nombre
        self.telefono = (telefono or "").strip()

class Producto:
    def __init__(self, nombre: str, precio: float, stock: int = 0, stock_minimo: int = 5,
                 unidad: str = "und", categoria_id: int = None, proveedor_id: int = None,
                 id: int = None):
        nombre = (nombre or "").strip()
        if not nombre: raise DatosInvalidosError("El nombre del equipo o material es obligatorio.")
        if precio < 0: raise DatosInvalidosError("El precio no puede ser negativo.")
        if stock < 0 or stock_minimo < 0: raise DatosInvalidosError("El stock no puede ser negativo.")
        self.id = id
        self.nombre = nombre
        self.precio = float(precio)
        self.__stock = int(stock)
        self.stock_minimo = int(stock_minimo)
        self.unidad = (unidad or "und").strip()
        self.categoria_id = categoria_id
        self.proveedor_id = proveedor_id

    @property
    def stock(self) -> int: return self.__stock

    def aumentar_stock(self, cantidad: int):
        if cantidad <= 0: raise DatosInvalidosError("La cantidad debe ser mayor que cero.")
        self.__stock += cantidad

    def reducir_stock(self, cantidad: int):
        if cantidad <= 0: raise DatosInvalidosError("La cantidad debe ser mayor que cero.")
        if cantidad > self.__stock:
            raise StockInsuficienteError(f"Stock insuficiente de '{self.nombre}': hay {self.__stock} {self.unidad} y se piden {cantidad}.")
        self.__stock -= cantidad

    def necesita_reposicion(self) -> bool: return self.__stock <= self.stock_minimo

    @property
    def valor_total(self) -> float: return self.precio * self.__stock

class Movimiento(ABC):
    tipo = "MOVIMIENTO"
    motivo_por_defecto = ""

    def __init__(self, producto: Producto, cantidad: int, motivo: str = "", referencia: str = "", usuario_id: int = None, fecha: datetime = None):
        if cantidad <= 0: raise DatosInvalidosError("La cantidad debe ser mayor que cero.")
        self.id = None
        self.producto = producto
        self.cantidad = cantidad
        self.motivo = (motivo or "").strip() or self.motivo_por_defecto
        self.referencia = (referencia or "").strip()
        self.usuario_id = usuario_id
        self.fecha = fecha or ahora()

    @abstractmethod
    def aplicar(self): pass

class Entrada(Movimiento):
    tipo = "ENTRADA"
    motivo_por_defecto = "Compra a proveedor"
    def aplicar(self): self.producto.aumentar_stock(self.cantidad)

class Salida(Movimiento):
    tipo = "SALIDA"
    motivo_por_defecto = "Instalación a cliente"
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.referencia: raise DatosInvalidosError("Indica el cliente u orden de servicio de la salida.")
    def aplicar(self): self.producto.reducir_stock(self.cantidad)


# =============================================================================
# 2. CAPA DE PERSISTENCIA (SQL)
# =============================================================================
class Repositorio:
    def __init__(self, url: str = None, ruta_sqlite: str = "inventario_local.db"):
        self._url = url
        self.nube = False
        self.ph = "?"
        self._tx = False
        self.con = None
        self.error_conexion = "" if url else "Variable DATABASE_URL no configurada."
        
        if url:
            try:
                self.con = self._conectar_mysql(url)
                self.ph, self.nube = "%s", True
            except Exception as e:
                self.error_conexion = str(e)
        if self.con is None:
            self.con = sqlite3.connect(ruta_sqlite, check_same_thread=False)
        self._crear_tablas()

    @staticmethod
    def _conectar_mysql(url: str):
        import pymysql
        u = urlparse(url)
        consulta = {k.lower(): v[0].lower() for k, v in parse_qs(u.query).items()}
        opciones = dict(
            host=u.hostname, port=u.port or 3306,
            user=unquote(u.username or ""), password=unquote(u.password or ""),
            database=u.path.lstrip("/"), charset="utf8mb4", connect_timeout=15,
        )
        # Usar certificado CA de Aiven para SSL seguro
        if consulta.get("ssl") in ("true", "1") or "ssl-mode" in consulta:
            opciones["ssl"] = {"ca": "ca.pem"}
        return pymysql.connect(**opciones)

    def _forzar_conexion(self):
        try:
            if self.con: self.con.close()
        except Exception: pass
        try:
            self.con = self._conectar_mysql(self._url)
            self.ph, self.nube = "%s", True
            self.error_conexion = ""
        except Exception as e:
            self.con = sqlite3.connect("inventario_local.db", check_same_thread=False)
            self.ph, self.nube = "?", False
            self.error_conexion = str(e)

    def ejecutar(self, sql: str, params: tuple = (), modo: str = "ninguno", intentos: int = 3):
        if self.nube:
            try:
                self.con.ping(reconnect=True)
            except Exception:
                self._forzar_conexion()

        cur = self.con.cursor()
        try:
            cur.execute(sql.replace("?", self.ph), params)
            if modo == "insertar": res = cur.lastrowid
            elif modo == "uno": res = cur.fetchone()
            elif modo == "todos": res = cur.fetchall()
            elif modo == "filas": res = cur.rowcount
            else: res = None
            if not self._tx: self.con.commit()
            return res
        except Exception as e:
            if self.nube and intentos > 0:
                time.sleep(2)
                self._forzar_conexion()
                return self.ejecutar(sql, params, modo, intentos - 1)
            
            if not self._tx:
                try: self.con.rollback()
                except Exception: pass
            raise
        finally:
            try: cur.close()
            except Exception: pass

    @contextmanager
    def transaccion(self):
        if self.nube:
            try: self.con.ping(reconnect=True)
            except Exception: self._forzar_conexion()
        self._tx = True
        try:
            yield
            self.con.commit()
        except Exception:
            try: self.con.rollback()
            except Exception: pass
            raise
        finally:
            self._tx = False

    def _crear_tablas(self):
        pk = "INT AUTO_INCREMENT PRIMARY KEY" if self.nube else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS categoria (id {pk}, nombre VARCHAR(80) NOT NULL UNIQUE)")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS proveedor (id {pk}, nombre VARCHAR(120) NOT NULL, telefono VARCHAR(20))")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS usuario (id {pk}, username VARCHAR(50) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL, rol VARCHAR(20) NOT NULL)")
        self.ejecutar(f"""CREATE TABLE IF NOT EXISTS producto (
            id {pk}, nombre VARCHAR(120) NOT NULL, precio DECIMAL(10,2) NOT NULL,
            stock INT NOT NULL DEFAULT 0, stock_minimo INT NOT NULL DEFAULT 5,
            unidad VARCHAR(10) NOT NULL DEFAULT 'und', categoria_id INT, proveedor_id INT,
            FOREIGN KEY (categoria_id) REFERENCES categoria(id),
            FOREIGN KEY (proveedor_id) REFERENCES proveedor(id))""")
        self.ejecutar(f"""CREATE TABLE IF NOT EXISTS movimiento (
            id {pk}, producto_id INT NOT NULL, usuario_id INT, tipo VARCHAR(10) NOT NULL,
            cantidad INT NOT NULL, motivo VARCHAR(120), referencia VARCHAR(120),
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (producto_id) REFERENCES producto(id),
            FOREIGN KEY (usuario_id) REFERENCES usuario(id))""")

    # --- Usuarios ---
    def obtener_usuario(self, username: str):
        return self.ejecutar("SELECT id, username, password_hash, rol FROM usuario WHERE username = ?", (username,), "uno")
    def listar_usuarios(self):
        return self.ejecutar("SELECT id, username, rol FROM usuario ORDER BY username", modo="todos")
    def guardar_usuario(self, username: str, password_hash: str, rol: str) -> int:
        return self.ejecutar("INSERT INTO usuario (username, password_hash, rol) VALUES (?, ?, ?)", (username, password_hash, rol), "insertar")
    def actualizar_password(self, id_usuario: int, password_hash: str):
        self.ejecutar("UPDATE usuario SET password_hash = ? WHERE id = ?", (password_hash, id_usuario))

    # --- Categorías ---
    def guardar_categoria(self, c: Categoria) -> Categoria:
        c.id = self.ejecutar("INSERT INTO categoria (nombre) VALUES (?)", (c.nombre,), "insertar")
        return c
    def listar_categorias(self):
        return self.ejecutar("SELECT id, nombre FROM categoria ORDER BY nombre", modo="todos")
    def actualizar_categoria(self, c: Categoria):
        self.ejecutar("UPDATE categoria SET nombre = ? WHERE id = ?", (c.nombre, c.id), "commit")
    def eliminar_categoria(self, id_cat: int):
        usado = self.ejecutar("SELECT id FROM producto WHERE categoria_id = ?", (id_cat,), "uno")
        if usado: raise ConflictoError("No puedes eliminar esta categoría porque hay productos asignados a ella.")
        self.ejecutar("DELETE FROM categoria WHERE id = ?", (id_cat,), "commit")

    # --- Proveedores ---
    def guardar_proveedor(self, p: Proveedor) -> Proveedor:
        p.id = self.ejecutar("INSERT INTO proveedor (nombre, telefono) VALUES (?, ?)", (p.nombre, p.telefono), "insertar")
        return p
    def listar_proveedores(self):
        return self.ejecutar("SELECT id, nombre, telefono FROM proveedor ORDER BY nombre", modo="todos")
    def actualizar_proveedor(self, p: Proveedor):
        self.ejecutar("UPDATE proveedor SET nombre = ?, telefono = ? WHERE id = ?", (p.nombre, p.telefono, p.id), "commit")
    def eliminar_proveedor(self, id_prov: int):
        usado = self.ejecutar("SELECT id FROM producto WHERE proveedor_id = ?", (id_prov,), "uno")
        if usado: raise ConflictoError("No puedes eliminar este proveedor porque hay productos asignados a él.")
        self.ejecutar("DELETE FROM proveedor WHERE id = ?", (id_prov,), "commit")

    # --- Productos ---
    _COLS_PRODUCTO = "id, nombre, precio, stock, stock_minimo, unidad, categoria_id, proveedor_id"
    @staticmethod
    def _a_producto(f) -> Producto:
        return Producto(f[1], float(f[2]), f[3], f[4], f[5], f[6], f[7], id=f[0])
    def guardar_producto(self, p: Producto) -> Producto:
        p.id = self.ejecutar(
            "INSERT INTO producto (nombre, precio, stock, stock_minimo, unidad, categoria_id, proveedor_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (p.nombre, p.precio, p.stock, p.stock_minimo, p.unidad, p.categoria_id, p.proveedor_id), "insertar")
        return p
    def obtener_producto(self, id_producto: int):
        f = self.ejecutar(f"SELECT {self._COLS_PRODUCTO} FROM producto WHERE id = ?", (id_producto,), "uno")
        return self._a_producto(f) if f else None
    def listar_productos(self) -> list:
        filas = self.ejecutar(f"SELECT {self._COLS_PRODUCTO} FROM producto ORDER BY nombre", modo="todos")
        return [self._a_producto(f) for f in filas]
    def actualizar_stock(self, id_producto: int, nuevo: int, anterior: int) -> int:
        return self.ejecutar("UPDATE producto SET stock = ? WHERE id = ? AND stock = ?", (nuevo, id_producto, anterior), "filas")
    def actualizar_producto(self, p: Producto):
        self.ejecutar(
            "UPDATE producto SET nombre = ?, precio = ?, stock_minimo = ?, unidad = ?, categoria_id = ?, proveedor_id = ? WHERE id = ?",
            (p.nombre, p.precio, p.stock_minimo, p.unidad, p.categoria_id, p.proveedor_id, p.id), "commit")
    def eliminar_producto(self, id_producto: int):
        movimientos = self.ejecutar("SELECT id FROM movimiento WHERE producto_id = ?", (id_producto,), "uno")
        if movimientos: raise ConflictoError("No se puede eliminar: el producto ya tiene movimientos en el historial.")
        self.ejecutar("DELETE FROM producto WHERE id = ?", (id_producto,), "commit")

    # --- Movimientos ---
    def guardar_movimiento(self, m: Movimiento) -> Movimiento:
        m.id = self.ejecutar(
            "INSERT INTO movimiento (producto_id, usuario_id, tipo, cantidad, motivo, referencia, fecha) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (m.producto.id, m.usuario_id, m.tipo, m.cantidad, m.motivo, m.referencia, m.fecha.strftime("%Y-%m-%d %H:%M:%S")), "insertar")
        return m
    def historial(self, limite: int = 200):
        return self.ejecutar(
            "SELECT m.fecha, p.nombre, m.tipo, m.cantidad, m.motivo, m.referencia, u.username FROM movimiento m JOIN producto p ON m.producto_id = p.id LEFT JOIN usuario u ON m.usuario_id = u.id ORDER BY m.id DESC LIMIT ?",
            (limite,), "todos")


# =============================================================================
# 3. CAPA DE SERVICIOS
# =============================================================================
class InventarioService:
    TIPOS = {"ENTRADA": Entrada, "SALIDA": Salida}
    CLAVE_ADMIN_DEFECTO = "Admin1234"
    CLAVE_TECNICO_DEFECTO = "Tecnico1234"

    def __init__(self, repo: Repositorio):
        self.repo = repo

    @staticmethod
    def _exigir_admin(usuario: dict, accion: str):
        if not usuario or usuario.get("rol") != ADMIN:
            raise PermisoDenegadoError(f"Solo un Administrador puede {accion}.")

    def asegurar_usuarios_base(self, clave_admin: str = None, clave_tecnico: str = None):
        admin_user = self.repo.obtener_usuario("admin")
        if not admin_user:
            self.repo.guardar_usuario("admin", hash_password(clave_admin or self.CLAVE_ADMIN_DEFECTO), ADMIN)
        elif "$" not in admin_user[2]:
            self.repo.actualizar_password(admin_user[0], hash_password(clave_admin or self.CLAVE_ADMIN_DEFECTO))
            
        tecnico_user = self.repo.obtener_usuario("tecnico")
        if not tecnico_user:
            self.repo.guardar_usuario("tecnico", hash_password(clave_tecnico or self.CLAVE_TECNICO_DEFECTO), TECNICO)
        elif "$" not in tecnico_user[2]:
            self.repo.actualizar_password(tecnico_user[0], hash_password(clave_tecnico or self.CLAVE_TECNICO_DEFECTO))

    def admin_usa_clave_por_defecto(self) -> bool:
        f = self.repo.obtener_usuario("admin")
        return bool(f) and verificar_password(self.CLAVE_ADMIN_DEFECTO, f[2])

    def login(self, username: str, password: str):
        f = self.repo.obtener_usuario((username or "").strip().lower())
        if f and verificar_password(password or "", f[2]):
            return {"id": f[0], "username": f[1], "rol": f[3]}
        return None

    def cambiar_password(self, usuario: dict, actual: str, nueva: str):
        f = self.repo.obtener_usuario(usuario["username"])
        if not f or not verificar_password(actual, f[2]): raise DatosInvalidosError("La contraseña actual no es correcta.")
        if len(nueva) < 8: raise DatosInvalidosError("La nueva contraseña debe tener al menos 8 caracteres.")
        self.repo.actualizar_password(usuario["id"], hash_password(nueva))

    def crear_usuario(self, admin: dict, username: str, password: str, rol: str):
        self._exigir_admin(admin, "crear usuarios")
        username = (username or "").strip().lower()
        if len(username) < 3: raise DatosInvalidosError("El usuario debe tener al menos 3 caracteres.")
        if len(password) < 8: raise DatosInvalidosError("La contraseña debe tener al menos 8 caracteres.")
        if rol not in ROLES: raise DatosInvalidosError("Rol no válido.")
        if self.repo.obtener_usuario(username): raise DatosInvalidosError(f"El usuario '{username}' ya existe.")
        self.repo.guardar_usuario(username, hash_password(password), rol)

    def listar_usuarios(self): return self.repo.listar_usuarios()
    def listar_productos(self) -> list: return self.repo.listar_productos()
    def listar_categorias(self): return self.repo.listar_categorias()
    def listar_proveedores(self): return self.repo.listar_proveedores()

    def crear_categoria(self, admin: dict, nombre: str) -> Categoria:
        self._exigir_admin(admin, "crear categorías")
        return self.repo.guardar_categoria(Categoria(nombre))
    def editar_categoria(self, admin: dict, id_cat, nombre):
        self._exigir_admin(admin, "editar categorías")
        self.repo.actualizar_categoria(Categoria(nombre, id=id_cat))
    def eliminar_categoria(self, admin: dict, id_cat):
        self._exigir_admin(admin, "eliminar categorías")
        self.repo.eliminar_categoria(id_cat)

    def crear_proveedor(self, admin: dict, nombre: str, telefono: str = "") -> Proveedor:
        self._exigir_admin(admin, "crear proveedores")
        return self.repo.guardar_proveedor(Proveedor(nombre, telefono))
    def editar_proveedor(self, admin: dict, id_prov, nombre, telefono):
        self._exigir_admin(admin, "editar proveedores")
        self.repo.actualizar_proveedor(Proveedor(nombre, telefono, id=id_prov))
    def eliminar_proveedor(self, admin: dict, id_prov):
        self._exigir_admin(admin, "eliminar proveedores")
        self.repo.eliminar_proveedor(id_prov)

    def crear_producto(self, admin: dict, nombre, precio, stock, minimo, unidad="und", categoria_id=None, proveedor_id=None) -> Producto:
        self._exigir_admin(admin, "registrar productos")
        p = Producto(nombre, precio, int(stock), int(minimo), unidad, categoria_id, proveedor_id)
        return self.repo.guardar_producto(p)
        
    def editar_producto(self, admin: dict, id_producto, nombre, precio, minimo, unidad, categoria_id=None, proveedor_id=None):
        self._exigir_admin(admin, "editar productos")
        p = self.repo.obtener_producto(int(id_producto))
        if not p: raise DatosInvalidosError("El producto no existe.")
        p.nombre = nombre.strip()
        p.precio = float(precio)
        p.stock_minimo = int(minimo)
        p.unidad = unidad
        p.categoria_id = categoria_id
        p.proveedor_id = proveedor_id
        self.repo.actualizar_producto(p)
        
    def eliminar_producto(self, admin: dict, id_producto):
        self._exigir_admin(admin, "eliminar productos")
        self.repo.eliminar_producto(int(id_producto))

    def registrar_movimiento(self, usuario: dict, id_producto: int, tipo: str, cantidad: int, motivo: str = "", referencia: str = ""):
        clase = self.TIPOS.get(tipo)
        if clase is None: raise DatosInvalidosError("Tipo de movimiento no válido.")
        if tipo == "ENTRADA": self._exigir_admin(usuario, "registrar entradas de mercadería")
        producto = self.repo.obtener_producto(id_producto)
        if producto is None: raise DatosInvalidosError("El equipo o material no existe.")
        mov = clase(producto, int(cantidad), motivo, referencia, usuario["id"])
        stock_anterior = producto.stock
        mov.aplicar()
        with self.repo.transaccion():
            if self.repo.actualizar_stock(producto.id, producto.stock, stock_anterior) == 0:
                raise ConflictoError("Otro usuario modificó este producto. Vuelve a intentarlo.")
            self.repo.guardar_movimiento(mov)
        return mov, producto.necesita_reposicion()

    def historial(self, limite: int = 200): return self.repo.historial(limite)

    def cargar_datos_demo(self, admin: dict):
        self._exigir_admin(admin, "cargar datos de ejemplo")
        if self.repo.listar_productos(): raise DatosInvalidosError("El inventario ya tiene productos.")
        cat = {n: self.crear_categoria(admin, n).id for n in ("Routers y ONU", "Antenas", "Cableado", "Accesorios")}
        prov = self.crear_proveedor(admin, "Proveedor Demo Telecom", "").id
        demo = [
            ("Router TP-Link Archer C6", 189.90, 12, 5, "und", "Routers y ONU"),
            ("ONU GPON Huawei", 95.00, 3, 5, "und", "Routers y ONU"),
            ("Antena Ubiquiti LiteBeam 5AC", 260.00, 8, 3, "und", "Antenas"),
            ("Cable UTP Cat6 (caja 305 m)", 350.00, 15, 4, "caja", "Cableado"),
            ("Fibra drop 1 hilo", 0.60, 1500, 300, "m", "Cableado"),
            ("Conector RJ45 Cat6", 0.80, 200, 50, "und", "Accesorios"),
        ]
        for nombre, precio, stock, minimo, unidad, c in demo:
            self.crear_producto(admin, nombre, precio, stock, minimo, unidad, cat[c], prov)


# =============================================================================
# 4. INTERFAZ WEB (Streamlit)
# =============================================================================
st.set_page_config(page_title="TechFyre | Inventario", page_icon="📦", layout="wide", initial_sidebar_state="expanded")

def _version_streamlit() -> tuple:
    try: return tuple(int(x) for x in st.__version__.split(".")[:2])
    except Exception: return (0, 0)

FULL = {"width": "stretch"} if _version_streamlit() >= (1, 50) else {"use_container_width": True}

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap');
html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
#MainMenu, footer { visibility: hidden; }
div[data-testid="stMetric"] { background: rgba(128,128,128,0.08); border: 1px solid rgba(128,128,128,0.25); padding: 16px 20px; border-radius: 12px; }
.stButton>button[kind="primary"], .stFormSubmitButton>button[kind="primaryFormSubmit"] { background: linear-gradient(135deg, #89B4FA 0%, #B4BEFE 100%); color: #11111B; font-weight: 600; border: none; border-radius: 8px; }
</style>
""", unsafe_allow_html=True)

@st.cache_resource(ttl=600)
def iniciar_sistema():
    repo = Repositorio(os.environ.get("DATABASE_URL"))
    servicio = InventarioService(repo)
    servicio.asegurar_usuarios_base(os.environ.get("ADMIN_PASSWORD"), os.environ.get("TECNICO_PASSWORD"))
    return servicio, repo

service, repo = iniciar_sistema()

for clave, valor in {"auth": False, "user": None, "menu": "📊 Dashboard", "intentos": 0, "bloqueado_hasta": None}.items():
    st.session_state.setdefault(clave, valor)

def ejecutar_seguro(accion, *args, **kwargs):
    try: return True, accion(*args, **kwargs)
    except InventarioError as e: st.error(f"❌ {e}")
    except Exception as e: st.error(f"❌ Error inesperado: {e}")
    return False, None

def estilo_estado(valor):
    return "color: #F38BA8; font-weight: bold" if "Reponer" in str(valor) else "color: #A6E3A1"

def pantalla_login():
    _, centro, _ = st.columns([1, 1.4, 1])
    with centro:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("<h1 style='text-align:center; color:#89B4FA;'>📦 J&D TECHFYRE</h1>", unsafe_allow_html=True)
        st.markdown("<p style='text-align:center; opacity:.7;'>Portal de Control de Inventario</p>", unsafe_allow_html=True)
        bloqueo = st.session_state.bloqueado_hasta
        if bloqueo and datetime.now() < bloqueo:
            minutos = int((bloqueo - datetime.now()).total_seconds() // 60) + 1
            st.error(f"Demasiados intentos fallidos. Intenta de nuevo en {minutos} minuto(s).")
            return
        with st.form("login"):
            usuario = st.text_input("Usuario")
            clave = st.text_input("Contraseña", type="password")
            if st.form_submit_button("Ingresar al sistema", type="primary", **FULL):
                datos = service.login(usuario, clave)
                if datos:
                    st.session_state.update(auth=True, user=datos, intentos=0, bloqueado_hasta=None)
                    st.rerun()
                st.session_state.intentos += 1
                if st.session_state.intentos >= 5:
                    st.session_state.bloqueado_hasta = datetime.now() + timedelta(minutes=5)
                    st.session_state.intentos = 0
                    st.rerun()
                st.error("Credenciales incorrectas.")

def vista_dashboard(usuario: dict):
    st.title("Panel de control")
    st.caption("Estado del almacén en tiempo real.")
    productos = service.listar_productos()
    if not productos:
        st.info("El inventario está vacío.")
        if usuario["rol"] == ADMIN:
            if st.button("🧪 Cargar datos de ejemplo", type="primary"):
                exito, _ = ejecutar_seguro(service.cargar_datos_demo, usuario)
                if exito: st.rerun()
        return
    alertas = [p for p in productos if p.necesita_reposicion()]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Equipos y materiales", len(productos))
    c2.metric("Unidades en almacén", f"{sum(p.stock for p in productos):,}")
    c3.metric("Valor del inventario", f"S/ {sum(p.valor_total for p in productos):,.2f}")
    c4.metric("Alertas de stock", len(alertas), delta="Reponer" if alertas else "Todo OK", delta_color="inverse")
    izq, der = st.columns([2, 1])
    with izq:
        st.subheader("Stock por producto (top 10)")
        top = sorted(productos, key=lambda p: p.stock, reverse=True)[:10]
        st.bar_chart(pd.DataFrame({"Producto": [p.nombre for p in top], "Stock": [p.stock for p in top]}).set_index("Producto"), color="#89B4FA")
    with der:
        st.subheader("⚠️ Reposición requerida")
        if alertas:
            for p in alertas: st.error(f"**{p.nombre}**: quedan {p.stock} {p.unidad} (mínimo {p.stock_minimo})")
        else: st.success("Todos los niveles de stock son óptimos.")
    st.subheader("Últimos movimientos")
    ultimos = service.historial(5)
    if ultimos:
        st.dataframe(pd.DataFrame(ultimos, columns=["Fecha", "Producto", "Tipo", "Cantidad", "Motivo", "Cliente / Orden", "Registró"]), hide_index=True, **FULL)
    else: st.caption("Aún no hay movimientos registrados.")

def vista_catalogo(usuario: dict):
    st.title("Catálogo de equipos y materiales")
    es_admin = usuario["rol"] == ADMIN
    
    tabs_list = ["📋 Inventario"]
    if es_admin:
        tabs_list.extend(["➕ Registrar producto", "🏷️ Proveedores y Categorías"])
    
    tabs = st.tabs(tabs_list)
    
    with tabs[0]:
        productos = service.listar_productos()
        if not productos: 
            st.info("No hay productos registrados aún.")
        else:
            cats = {c[0]: c[1] for c in service.listar_categorias()}
            provs = {p[0]: p[1] for p in service.listar_proveedores()}
            df = pd.DataFrame([{
                "ID": p.id, "Equipo / Material": p.nombre, "Categoría": cats.get(p.categoria_id, "—"),
                "Proveedor": provs.get(p.proveedor_id, "—"), "Precio (S/)": p.precio,
                "Stock": p.stock, "Unidad": p.unidad, "Mínimo": p.stock_minimo,
                "Estado": "⚠️ Reponer" if p.necesita_reposicion() else "✅ OK"} for p in productos])
            
            f1, f2 = st.columns([3, 1])
            texto = f1.text_input("🔎 Buscar equipo o material", placeholder="Ej: cable, router…")
            solo_alertas = f2.checkbox("Solo stock bajo")
            if texto: df = df[df["Equipo / Material"].str.contains(texto, case=False, na=False)]
            if solo_alertas: df
