import os
import sqlite3
from urllib.parse import urlparse, unquote
from abc import ABC, abstractmethod
from datetime import datetime
import streamlit as st
import pandas as pd

# ==========================================
# 1. EXCEPCIONES Y MODELO (Lógica POO)
# ==========================================
class DatosInvalidosError(Exception):
    pass

class StockInsuficienteError(Exception):
    pass

class Categoria:
    def __init__(self, nombre, id=None):
        if not nombre.strip():
            raise DatosInvalidosError("El nombre de la categoría no puede estar vacío.")
        self.id = id
        self.nombre = nombre.strip()

class Proveedor:
    def __init__(self, nombre, telefono="", id=None):
        if not nombre.strip():
            raise DatosInvalidosError("El nombre del proveedor no puede estar vacío.")
        self.id = id
        self.nombre = nombre.strip()
        self.telefono = telefono.strip()

class Producto:
    def __init__(self, nombre, precio, stock=0, stock_minimo=5, categoria_id=None, proveedor_id=None, unidad="und", id=None):
        if not nombre.strip():
            raise DatosInvalidosError("El nombre del equipo o material no puede estar vacío.")
        if precio < 0:
            raise DatosInvalidosError("El precio no puede ser negativo.")
        if stock < 0 or stock_minimo < 0:
            raise DatosInvalidosError("El stock no puede ser negativo.")
        self.id = id
        self.nombre = nombre.strip()
        self.precio = precio
        self.__stock = stock
        self.stock_minimo = stock_minimo
        self.categoria_id = categoria_id
        self.proveedor_id = proveedor_id
        self.unidad = unidad.strip() or "und"

    @property
    def stock(self):
        return self.__stock

    def aumentar_stock(self, cantidad):
        self.__stock += cantidad

    def reducir_stock(self, cantidad):
        if cantidad > self.__stock:
            raise StockInsuficienteError(f"Stock insuficiente de '{self.nombre}': hay {self.__stock} y se piden {cantidad}.")
        self.__stock -= cantidad

    def necesita_reposicion(self):
        return self.__stock <= self.stock_minimo

class Movimiento(ABC):
    tipo = "MOVIMIENTO"
    def __init__(self, producto, cantidad, fecha=None, id=None, referencia=""):
        if cantidad <= 0:
            raise DatosInvalidosError("La cantidad debe ser mayor que cero.")
        self.id = id
        self.producto = producto
        self.cantidad = cantidad
        self.fecha = fecha or datetime.now()
        self.motivo = ""
        self.referencia = referencia

    @abstractmethod
    def aplicar(self):
        pass

class Entrada(Movimiento):
    tipo = "ENTRADA"
    def __init__(self, producto, cantidad, motivo="Compra a proveedor", referencia="", **kw):
        super().__init__(producto, cantidad, referencia=referencia, **kw)
        self.motivo = motivo
    def aplicar(self):
        self.producto.aumentar_stock(self.cantidad)

class Salida(Movimiento):
    tipo = "SALIDA"
    def __init__(self, producto, cantidad, motivo="Instalación a cliente", referencia="", **kw):
        super().__init__(producto, cantidad, referencia=referencia, **kw)
        self.motivo = motivo
    def aplicar(self):
        self.producto.reducir_stock(self.cantidad)

# ==========================================
# 2. PERSISTENCIA Y LÓGICA
# ==========================================
class Repositorio:
    def __init__(self):
        url = os.environ.get("DATABASE_URL")
        self.error_conexion = "No DATABASE_URL configured"
        if url:
            try:
                import pymysql
                self.con = self._conectar_mysql(url)
                self.ph = "%s"
                self.nube = True
            except Exception as e:
                self.error_conexion = str(e)
                self.con = sqlite3.connect("inventario_local.db", check_same_thread=False)
                self.ph = "?"
                self.nube = False
        else:
            self.con = sqlite3.connect("inventario_local.db", check_same_thread=False)
            self.ph = "?"
            self.nube = False
        self._crear_tablas()

    @staticmethod
    def _conectar_mysql(url):
        import pymysql
        u = urlparse(url)
        opciones = dict(
            host=u.hostname, port=u.port or 3306,
            user=unquote(u.username or ""), password=unquote(u.password or ""),
            database=u.path.lstrip("/"), charset="utf8mb4",
            ssl={"ssl": True} # OBLIGATORIO PARA AIVEN
        )
        return pymysql.connect(**opciones)

    def _ejecutar(self, sql, params=(), uno=False, todos=False, commit=True, insertar=False):
        cur = self.con.cursor()
        cur.execute(sql.replace("?", self.ph), params)
        if insertar: resultado = cur.lastrowid
        elif uno: resultado = cur.fetchone()
        elif todos: resultado = cur.fetchall()
        else: resultado = None
        if commit: self.con.commit()
        return resultado

    def _crear_tablas(self):
        pk = "INT AUTO_INCREMENT PRIMARY KEY" if self.nube else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self._ejecutar(f"CREATE TABLE IF NOT EXISTS categoria (id {pk}, nombre VARCHAR(80) NOT NULL UNIQUE)")
        self._ejecutar(f"CREATE TABLE IF NOT EXISTS proveedor (id {pk}, nombre VARCHAR(120) NOT NULL, telefono VARCHAR(20))")
        self._ejecutar(f"""CREATE TABLE IF NOT EXISTS producto (
            id {pk}, nombre VARCHAR(120) NOT NULL, precio DECIMAL(10,2) NOT NULL,
            stock INT NOT NULL DEFAULT 0, stock_minimo INT NOT NULL DEFAULT 5,
            unidad VARCHAR(10) NOT NULL DEFAULT 'und', categoria_id INT, proveedor_id INT)""")
        self._ejecutar(f"""CREATE TABLE IF NOT EXISTS movimiento (
            id {pk}, producto_id INT NOT NULL, tipo VARCHAR(10) NOT NULL,
            cantidad INT NOT NULL, motivo VARCHAR(120), referencia VARCHAR(120),
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    def guardar_categoria(self, c):
        c.id = self._ejecutar("INSERT INTO categoria (nombre) VALUES (?)", (c.nombre,), insertar=True)
        return c

    def listar_categorias(self):
        return self._ejecutar("SELECT id, nombre FROM categoria ORDER BY nombre", todos=True)

    def guardar_proveedor(self, p):
        p.id = self._ejecutar("INSERT INTO proveedor (nombre, telefono) VALUES (?, ?)", (p.nombre, p.telefono), insertar=True)
        return p

    def listar_proveedores(self):
        return self._ejecutar("SELECT id, nombre, telefono FROM proveedor ORDER BY nombre", todos=True)

    def guardar_producto(self, p):
        p.id = self._ejecutar(
            "INSERT INTO producto (nombre, precio, stock, stock_minimo, unidad, categoria_id, proveedor_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (p.nombre, p.precio, p.stock, p.stock_minimo, p.unidad, p.categoria_id, p.proveedor_id), insertar=True)
        return p

    def obtener_producto(self, id_producto):
        f = self._ejecutar("SELECT id, nombre, precio, stock, stock_minimo, categoria_id, proveedor_id, unidad FROM producto WHERE id = ?", (id_producto,), uno=True)
        if f is None: return None
        return Producto(f[1], float(f[2]), f[3], f[4], f[5], f[6], unidad=f[7], id=f[0])

    def listar_productos(self):
        filas = self._ejecutar("SELECT id, nombre, precio, stock, stock_minimo, categoria_id, proveedor_id, unidad FROM producto ORDER BY nombre", todos=True)
        return [Producto(f[1], float(f[2]), f[3], f[4], f[5], f[6], unidad=f[7], id=f[0]) for f in filas]

    def guardar_movimiento(self, m):
        try:
            self._ejecutar("UPDATE producto SET stock = ? WHERE id = ?", (m.producto.stock, m.producto.id), commit=False)
            m.id = self._ejecutar(
                "INSERT INTO movimiento (producto_id, tipo, cantidad, motivo, referencia, fecha) VALUES (?, ?, ?, ?, ?, ?)",
                (m.producto.id, m.tipo, m.cantidad, m.motivo, m.referencia, m.fecha), insertar=True, commit=False)
            self.con.commit()
        except Exception:
            self.con.rollback()
            raise

class Inventario:
    def __init__(self, repositorio):
        self.repo = repositorio

    def registrar_categoria(self, nombre):
        return self.repo.guardar_categoria(Categoria(nombre))

    def registrar_proveedor(self, nombre, telefono=""):
        return self.repo.guardar_proveedor(Proveedor(nombre, telefono))

    def registrar_producto(self, nombre, precio, stock=0, stock_minimo=5, categoria_id=None, proveedor_id=None, unidad="und"):
        p = Producto(nombre, precio, stock, stock_minimo, categoria_id, proveedor_id, unidad)
        return self.repo.guardar_producto(p)

    def registrar_movimiento(self, id_producto, tipo, cantidad, motivo="", referencia=""):
        producto = self.repo.obtener_producto(id_producto)
        if producto is None: raise DatosInvalidosError("El equipo o material no existe.")
        if tipo == "ENTRADA": mov = Entrada(producto, cantidad, motivo or "Compra a proveedor", referencia)
        elif tipo == "SALIDA": mov = Salida(producto, cantidad, motivo or "Instalación a cliente", referencia)
        else: raise DatosInvalidosError("Tipo de movimiento no válido.")
        mov.aplicar()
        self.repo.guardar_movimiento(mov)
        return mov, producto.necesita_reposicion()

    def listar(self): return self.repo.listar_productos()
    def alertas(self): return [p for p in self.repo.listar_productos() if p.necesita_reposicion()]

# ==========================================
# 3. INTERFAZ GRÁFICA WEB (Streamlit)
# ==========================================
st.set_page_config(page_title="J & D TECHFYRE", page_icon="📦", layout="wide")

@st.cache_resource
def conectar_bd():
    repo = Repositorio()
    inv = Inventario(repo)
    return repo, inv

try:
    repo, inv = conectar_bd()
except Exception as e:
    st.error(f"Error al inicializar la base de datos: {e}")
    st.stop()

st.sidebar.title("J & D TECHFYRE")
st.sidebar.markdown("Sistema de Inventario")

# --- INDICADOR DE CONEXIÓN SEGURO ---
if getattr(repo, 'nube', False):
    st.sidebar.success("✅ Conectado a MySQL en la Nube (Aiven)")
else:
    error_msg = getattr(repo, 'error_conexion', 'Error desconocido')
    st.sidebar.warning(f"⚠️ Usando SQLite Local. Detalle: {error_msg}")

menu = st.sidebar.radio("Navegación", ["📊 Ver Inventario", "📥 Registrar Movimiento", "➕ Nuevo Producto"])

if menu == "📊 Ver Inventario":
    st.title("📊 Inventario Actual")
    productos = inv.listar()
    if not productos:
        st.info("No hay productos registrados aún.")
    else:
        datos = []
        for p in productos:
            estado = "⚠️ REPONER" if p.necesita_reposicion() else "✅ OK"
            datos.append({"ID": p.id, "Equipo/Material": p.nombre, "Precio": f"S/ {p.precio:.2f}", "Stock": p.stock, "Unidad": p.unidad, "Mínimo": p.stock_minimo, "Estado": estado})
        
        df = pd.DataFrame(datos)
        def color_estado(val):
            color = 'red' if val == '⚠️ REPONER' else 'green'
            return f'color: {color}; font-weight: bold'
        
        st.dataframe(df.style.map(color_estado, subset=['Estado']), use_container_width=True)
        
        alertas = inv.alertas()
        if alertas:
            st.warning(f"⚠️ **Atención:** Hay {len(alertas)} producto(s) con stock bajo.")

elif menu == "📥 Registrar Movimiento":
    st.title("📥 Registrar Entrada o Salida")
    productos = inv.listar()
    if not productos:
        st.warning("Primero debes registrar un producto en la pestaña 'Nuevo Producto'.")
    else:
        with st.form("form_movimiento"):
            col1, col2 = st.columns(2)
            with col1:
                opciones_prod = {f"{p.nombre} (ID: {p.id} | Stock: {p.stock})": p.id for p in productos}
                prod_seleccionado = st.selectbox("Selecciona el equipo/material", list(opciones_prod.keys()))
                tipo_mov = st.selectbox("Tipo de movimiento", ["ENTRADA (Compra)", "SALIDA (Instalación/Venta)"])
            with col2:
                cantidad = st.number_input("Cantidad", min_value=1, step=1)
                motivo = st.text_input("Motivo", placeholder="Ej: Compra a proveedor")
                referencia = st.text_input("Cliente u Orden (Opcional)")
            
            if st.form_submit_button("Registrar Movimiento", type="primary"):
                id_prod = opciones_prod[prod_seleccionado]
                tipo = "ENTRADA" if tipo_mov.startswith("ENTRADA") else "SALIDA"
                try:
                    mov, alerta = inv.registrar_movimiento(id_prod, tipo, cantidad, motivo, referencia)
                    st.success(f"✅ {tipo.capitalize()} registrada. Nuevo stock de '{mov.producto.nombre}': **{mov.producto.stock} {mov.producto.unidad}**")
                    if alerta:
                        st.error("⚠️ ¡ALERTA! Stock bajo. Se recomienda reponer.")
                except (DatosInvalidosError, StockInsuficienteError) as e:
                    st.error(f"❌ Error: {e}")

elif menu == "➕ Nuevo Producto":
    st.title("➕ Registrar Nuevo Producto")
    categorias = repo.listar_categorias()
    proveedores = repo.listar_proveedores()
    
    with st.form("form_producto"):
        col1, col2 = st.columns(2)
        with col1:
            nombre = st.text_input("Nombre del equipo/material", placeholder="Ej: Router TP-Link")
            precio = st.number_input("Precio (S/)", min_value=0.0, step=0.1, format="%.2f")
            unidad = st.selectbox("Unidad de medida", ["und", "m", "rollo", "caja"])
        with col2:
            stock = st.number_input("Stock Inicial", min_value=0, step=1)
            minimo = st.number_input("Stock Mínimo", min_value=1, value=5, step=1)
            
            cat_opciones = {"Sin categoría": None}
            cat_opciones.update({f"{c[1]} (ID: {c[0]})": c[0] for c in categorias})
            cat_sel = st.selectbox("Categoría", list(cat_opciones.keys()))
            
            prov_opciones = {"Sin proveedor": None}
            prov_opciones.update({f"{p[1]} (ID: {p[0]})": p[0] for p in proveedores})
            prov_sel = st.selectbox("Proveedor", list(prov_opciones.keys()))
            
        if st.form_submit_button("Guardar Producto", type="primary"):
            try:
                cat_id = cat_opciones[cat_sel]
                prov_id = prov_opciones[prov_sel]
                p = inv.registrar_producto(nombre, precio, stock, minimo, cat_id, prov_id, unidad)
                st.success(f"✅ Producto registrado correctamente. ID: {p.id}")
            except DatosInvalidosError as e:
                st.error(f"❌ Error: {e}")
