"""
=============================================================================
SISTEMA DE INVENTARIO PROFESIONAL - J & D TECHFYRE S.A.C.
Módulo: Interfaz Web (Streamlit) + Lógica de Negocio (POO)
Descripción: Aplicación empresarial para la gestión de equipos de 
             telecomunicaciones con persistencia en MySQL (Aiven Cloud).
=============================================================================
"""

import os
import sqlite3
from urllib.parse import urlparse, unquote
from abc import ABC, abstractmethod
from datetime import datetime
import streamlit as st
import pandas as pd

# =============================================================================
# 1. CAPA DE DOMINIO (Modelos de Negocio y POO)
# =============================================================================
class InventarioError(Exception):
    """Excepción base para errores del dominio."""
    pass

class DatosInvalidosError(InventarioError):
    pass

class StockInsuficienteError(InventarioError):
    pass

class Producto:
    """Entidad que representa un equipo o material."""
    def __init__(self, nombre: str, precio: float, stock: int = 0, 
                 stock_minimo: int = 5, categoria_id: int = None, 
                 proveedor_id: int = None, unidad: str = "und", id: int = None):
        if not nombre.strip(): raise DatosInvalidosError("El nombre no puede estar vacío.")
        if precio < 0: raise DatosInvalidosError("El precio no puede ser negativo.")
        if stock < 0: raise DatosInvalidosError("El stock no puede ser negativo.")
        
        self.id = id
        self.nombre = nombre.strip()
        self.precio = precio
        self.__stock = stock  # Encapsulamiento
        self.stock_minimo = stock_minimo
        self.categoria_id = categoria_id
        self.proveedor_id = proveedor_id
        self.unidad = unidad.strip() or "und"

    @property
    def stock(self) -> int:
        return self.__stock

    def aumentar_stock(self, cantidad: int) -> None:
        self.__stock += cantidad

    def reducir_stock(self, cantidad: int) -> None:
        if cantidad > self.__stock:
            raise StockInsuficienteError(f"Stock insuficiente de '{self.nombre}'. Hay {self.__stock} y se piden {cantidad}.")
        self.__stock -= cantidad

    def necesita_reposicion(self) -> bool:
        return self.__stock <= self.stock_minimo

class Movimiento(ABC):
    """Clase abstracta para transacciones de inventario."""
    def __init__(self, producto: Producto, cantidad: int, motivo: str, referencia: str):
        if cantidad <= 0: raise DatosInvalidosError("La cantidad debe ser mayor a 0.")
        self.producto = producto
        self.cantidad = cantidad
        self.motivo = motivo
        self.referencia = referencia
        self.fecha = datetime.now()

    @abstractmethod
    def aplicar(self) -> None:
        pass

class Entrada(Movimiento):
    def aplicar(self) -> None:
        self.producto.aumentar_stock(self.cantidad)

class Salida(Movimiento):
    def aplicar(self) -> None:
        self.producto.reducir_stock(self.cantidad)


# =============================================================================
# 2. CAPA DE PERSISTENCIA (Patrón Repositorio y Conexión)
# =============================================================================
class Repositorio:
    """Gestiona la conexión y consultas a la base de datos (MySQL/SQLite)."""
    def __init__(self):
        url = os.environ.get("DATABASE_URL")
        self.error_conexion = "Variable DATABASE_URL no configurada."
        self.nube = False
        
        if url:
            try:
                import pymysql
                u = urlparse(url)
                self.con = pymysql.connect(
                    host=u.hostname, port=u.port or 3306,
                    user=unquote(u.username or ""), password=unquote(u.password or ""),
                    database=u.path.lstrip("/"), charset="utf8mb4",
                    ssl_disabled=False # Requerido por Aiven
                )
                self.ph = "%s"
                self.nube = True
            except Exception as e:
                self.error_conexion = str(e)
                self.con = self._conectar_sqlite()
        else:
            self.con = self._conectar_sqlite()
        
        self._crear_tablas()

    def _conectar_sqlite(self):
        self.ph = "?"
        return sqlite3.connect("inventario_local.db", check_same_thread=False)

    def ejecutar(self, sql: str, params: tuple = (), tipo: str = "select"):
        """Ejecuta una consulta SQL de forma segura."""
        cur = self.con.cursor()
        cur.execute(sql.replace("?", self.ph), params)
        
        if tipo == "insertar":
            res = cur.lastrowid
        elif tipo == "uno":
            res = cur.fetchone()
        elif tipo == "todos":
            res = cur.fetchall()
        else:
            res = None
            
        self.con.commit()
        return res

    def _crear_tablas(self):
        pk = "INT AUTO_INCREMENT PRIMARY KEY" if self.nube else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS categoria (id {pk}, nombre VARCHAR(80) NOT NULL UNIQUE)", tipo="commit")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS proveedor (id {pk}, nombre VARCHAR(120) NOT NULL, telefono VARCHAR(20))", tipo="commit")
        self.ejecutar(f"""CREATE TABLE IF NOT EXISTS producto (
            id {pk}, nombre VARCHAR(120) NOT NULL, precio DECIMAL(10,2) NOT NULL,
            stock INT NOT NULL DEFAULT 0, stock_minimo INT NOT NULL DEFAULT 5,
            unidad VARCHAR(10) NOT NULL DEFAULT 'und', categoria_id INT, proveedor_id INT)""", tipo="commit")
        self.ejecutar(f"""CREATE TABLE IF NOT EXISTS movimiento (
            id {pk}, producto_id INT NOT NULL, tipo VARCHAR(10) NOT NULL,
            cantidad INT NOT NULL, motivo VARCHAR(120), referencia VARCHAR(120),
            fecha TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""", tipo="commit")


# =============================================================================
# 3. CAPA DE APLICACIÓN (Servicios de Negocio)
# =============================================================================
class InventarioService:
    """Servicio que orquesta las operaciones entre la UI y la BD."""
    def __init__(self, repo: Repositorio):
        self.repo = repo

    def listar_productos(self) -> list:
        filas = self.repo.ejecutar("SELECT id, nombre, precio, stock, stock_minimo, categoria_id, proveedor_id, unidad FROM producto ORDER BY nombre", tipo="todos")
        return [Producto(f[1], float(f[2]), f[3], f[4], f[5], f[6], unidad=f[7], id=f[0]) for f in filas]

    def crear_producto(self, nombre, precio, stock, minimo, cat_id, prov_id, unidad):
        p = Producto(nombre, precio, stock, minimo, cat_id, prov_id, unidad)
        p.id = self.repo.ejecutar(
            "INSERT INTO producto (nombre, precio, stock, stock_minimo, unidad, categoria_id, proveedor_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (p.nombre, p.precio, p.stock, p.stock_minimo, p.unidad, p.categoria_id, p.proveedor_id), "insertar")
        return p

    def registrar_movimiento(self, prod_id, tipo, cantidad, motivo, ref):
        prod = next((p for p in self.listar_productos() if p.id == prod_id), None)
        if not prod: raise DatosInvalidosError("Producto no encontrado.")
        
        mov = Entrada(prod, cantidad, motivo, ref) if tipo == "ENTRADA" else Salida(prod, cantidad, motivo, ref)
        mov.aplicar()
        
        self.repo.ejecutar("UPDATE producto SET stock = ? WHERE id = ?", (prod.stock, prod.id), "commit")
        self.repo.ejecutar(
            "INSERT INTO movimiento (producto_id, tipo, cantidad, motivo, referencia) VALUES (?, ?, ?, ?, ?)",
            (prod.id, tipo, cantidad, motivo, ref), "commit"
        )
        return prod, prod.necesita_reposicion()

    def obtener_categorias(self): return self.repo.ejecutar("SELECT id, nombre FROM categoria ORDER BY nombre", tipo="todos")
    def obtener_proveedores(self): return self.repo.ejecutar("SELECT id, nombre FROM proveedor ORDER BY nombre", tipo="todos")
    def crear_categoria(self, nombre): self.repo.ejecutar("INSERT INTO categoria (nombre) VALUES (?)", (nombre,), "commit")
    def crear_proveedor(self, nombre): self.repo.ejecutar("INSERT INTO proveedor (nombre) VALUES (?)", (nombre,), "commit")


# =============================================================================
# 4. CAPA DE PRESENTACIÓN (Interfaz Web Streamlit)
# =============================================================================

# --- Estilos CSS Personalizados (Elegancia Visual) ---
st.set_page_config(page_title="J&D TechFyre | Inventario", page_icon="📦", layout="wide")
st.markdown("""
    <style>
    /* Ocultar menú de Streamlit */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    /* Estilo de las tarjetas de métricas */
    div[data-testid="metric-container"] {
        background-color: #1E1E2E;
        border: 1px solid #313244;
        padding: 15px;
        border-radius: 10px;
        box-shadow: 2px 2px 10px rgba(0,0,0,0.2);
    }
    /* Botones */
    .stButton>button {
        border-radius: 8px;
        font-weight: bold;
    }
    </style>
""", unsafe_allow_html=True)

@st.cache_resource
def inicializar_sistema():
    repo = Repositorio()
    return InventarioService(repo), repo

service, repo = inicializar_sistema()

# --- Barra Lateral ---
with st.sidebar:
    st.image("https://cdn-icons-png.flaticon.com/512/2897/2897785.png", width=80)
    st.title("J & D TECHFYRE")
    st.caption("Sistema de Gestión de Inventario")
    
    if repo.nube:
        st.success("☁️ Conectado a MySQL Cloud")
    else:
        st.warning(f"⚠️ Modo Local (SQLite)\n{repo.error_conexion}")
        
    st.markdown("---")
    menu = st.radio("Navegación Principal", ["📊 Dashboard", "📦 Inventario", "🔄 Movimientos", "⚙️ Configuración"])

# --- Página: Dashboard (Panel de Control) ---
if menu == "📊 Dashboard":
    st.title("📊 Panel de Control")
    st.markdown("Resumen ejecutivo del estado actual del inventario.")
    st.markdown("---")
    
    productos = service.listar_productos()
    if not productos:
        st.info("Aún no hay datos registrados en el sistema.")
    else:
        total_items = len(productos)
        total_stock = sum(p.stock for p in productos)
        valor_total = sum(p.precio * p.stock for p in productos)
        alertas = sum(1 for p in productos if p.necesita_reposicion())
        
        # Tarjetas de Métricas
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Equipos Registrados", total_items)
        col2.metric("Unidades en Almacén", total_stock)
        col3.metric("Valor del Inventario", f"S/ {valor_total:,.2f}")
        col4.metric("Alertas de Stock", alertas, delta="-Requiere atención" if alertas > 0 else "Todo OK", delta_color="inverse")
        
        st.markdown("---")
        st.subheader("⚠️ Equipos que requieren reposición inmediata")
        bajos = [p for p in productos if p.necesita_reposicion()]
        if bajos:
            df_alertas = pd.DataFrame([{"Producto": p.nombre, "Stock Actual": p.stock, "Mínimo": p.stock_minimo} for p in bajos])
            st.dataframe(df_alertas, use_container_width=True, hide_index=True)
        else:
            st.success("Todos los productos tienen stock suficiente.")

# --- Página: Inventario ---
elif menu == "📦 Inventario":
    st.title("📦 Catálogo de Inventario")
    
    productos = service.listar_productos()
    if productos:
        df = pd.DataFrame([{
            "ID": p.id, "Equipo/Material": p.nombre, "Precio": p.precio,
            "Stock": p.stock, "Unidad": p.unidad, "Estado": "⚠️ REPONER" if p.necesita_reposicion() else "✅ OK"
        } for p in productos])
        
        def color_estado(val):
            return 'color: #f38ba8; font-weight: bold' if val == '⚠️ REPONER' else 'color: #a6e3a1; font-weight: bold'
        
        st.dataframe(df.style.map(color_estado, subset=['Estado']).format({"Precio": "S/ {:.2f}"}), use_container_width=True, hide_index=True)
    else:
        st.info("El inventario está vacío.")

# --- Página: Movimientos ---
elif menu == "🔄 Movimientos":
    st.title("🔄 Registrar Transacción")
    
    tab_entrada, tab_salida = st.tabs(["📥 Entrada (Compra)", "📤 Salida (Instalación/Venta)"])
    productos = service.listar_productos()
    
    if not productos:
        st.warning("Debes registrar productos antes de hacer movimientos.")
    else:
        opciones = {f"{p.nombre} (Stock: {p.stock})": p.id for p in productos}
        
        def procesar_movimiento(tipo):
            prod_nombre = st.selectbox("Seleccione el equipo", list(opciones.keys()), key=f"sb_{tipo}")
            cantidad = st.number_input("Cantidad", min_value=1, step=1, key=f"num_{tipo}")
            motivo = st.text_input("Motivo", key=f"txt_{tipo}")
            ref = st.text_input("Cliente / Orden de Servicio (Opcional)", key=f"ref_{tipo}")
            
            if st.button("Registrar Movimiento", type="primary", key=f"btn_{tipo}"):
                try:
                    prod, alerta = service.registrar_movimiento(opciones[prod_nombre], tipo, cantidad, motivo or f"Movimiento {tipo}", ref)
                    st.toast(f"✅ {tipo} registrada con éxito", icon="✅")
                    st.success(f"Nuevo stock de {prod.nombre}: {prod.stock} {prod.unidad}")
                    if alerta: st.error("⚠️ Alerta: El producto ha caído por debajo del stock mínimo.")
                except Exception as e:
                    st.error(f"❌ Error: {e}")

        with tab_entrada: procesar_movimiento("ENTRADA")
        with tab_salida: procesar_movimiento("SALIDA")

# --- Página: Configuración (Productos, Categorías) ---
elif menu == "⚙️ Configuración":
    st.title("⚙️ Administración del Sistema")
    
    tab_prod, tab_cat = st.tabs(["➕ Nuevo Producto", "🏷️ Categorías y Proveedores"])
    
    with tab_prod:
        with st.form("form_nuevo_prod"):
            col1, col2 = st.columns(2)
            with col1:
                nombre = st.text_input("Nombre del Equipo/Material")
                precio = st.number_input("Precio Unitario (S/)", min_value=0.0, format="%.2f")
                unidad = st.selectbox("Unidad de medida", ["und", "m", "rollo", "caja"])
            with col2:
                stock = st.number_input("Stock Inicial", min_value=0)
                minimo = st.number_input("Stock Mínimo de Alerta", min_value=1, value=5)
                
            st.markdown("**Clasificación (Opcional)**")
            col_c, col_p = st.columns(2)
            
            cats = service.obtener_categorias()
            cat_opts = {"Sin categoría": None} | {c[1]: c[0] for c in cats}
            cat_sel = col_c.selectbox("Categoría", list(cat_opts.keys()))
            
            provs = service.obtener_proveedores()
            prov_opts = {"Sin proveedor": None} | {p[1]: p[0] for p in provs}
            prov_sel = col_p.selectbox("Proveedor", list(prov_opts.keys()))
            
            if st.form_submit_button("Guardar Producto", type="primary"):
                try:
                    service.crear_producto(nombre, precio, stock, minimo, cat_opts[cat_sel], prov_opts[prov_sel], unidad)
                    st.toast("Producto registrado", icon="🎉")
                    st.success("¡Producto agregado al inventario exitosamente!")
                except Exception as e:
                    st.error(f"Error: {e}")
                    
    with tab_cat:
        col_cat, col_prov = st.columns(2)
        with col_cat:
            st.subheader("Nueva Categoría")
            nueva_cat = st.text_input("Nombre de categoría")
            if st.button("Crear Categoría"):
                if nueva_cat.strip():
                    service.crear_categoria(nueva_cat)
                    st.success("Categoría creada.")
                    st.rerun()
        with col_prov:
            st.subheader("Nuevo Proveedor")
            nuevo_prov = st.text_input("Nombre del proveedor")
            if st.button("Crear Proveedor"):
                if nuevo_prov.strip():
                    service.crear_proveedor(nuevo_prov)
                    st.success("Proveedor creado.")
                    st.rerun()
