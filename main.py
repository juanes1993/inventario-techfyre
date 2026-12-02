"""
=============================================================================
SISTEMA DE INVENTARIO ENTERPRISE V4 - J & D TECHFYRE S.A.C.
Módulo: Interfaz Gráfica Segura (Streamlit) + Arquitectura de Software Avanzada
=============================================================================
"""

import os
import sqlite3
import hashlib
from urllib.parse import urlparse, unquote
from abc import ABC, abstractmethod
from datetime import datetime
import streamlit as st
import pandas as pd

# =============================================================================
# CONFIGURACIÓN DE ESTILOS PREMIUM (UI/UX)
# =============================================================================
st.set_page_config(page_title="TechFyre | Enterprise", page_icon="🛡️", layout="wide")

st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;800&display=swap');
    
    html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
    
    /* Ocultar menús de Streamlit */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}
    
    /* Forzar Barra Lateral */
    [data-testid="stSidebar"] {
        transform: translateX(0px) !important;
        min-width: 250px !important;
        display: block !important;
    }
    
    /* Tarjetas de Métricas */
    div[data-testid="metric-container"] {
        background: linear-gradient(145deg, #1E1E2E, #181825);
        border: 1px solid #313244;
        padding: 20px;
        border-radius: 12px;
        box-shadow: 0 8px 16px rgba(0,0,0,0.3);
    }
    
    /* Botones Principales */
    .stButton>button {
        background: linear-gradient(135deg, #89B4FA 0%, #B4BEFE 100%);
        color: #11111B;
        font-weight: 600;
        border-radius: 8px;
        border: none;
        transition: all 0.3s ease;
    }
    .stButton>button:hover {
        transform: scale(1.02);
    }
    
    /* Contenedor de Login */
    .login-container {
        background: rgba(30, 30, 46, 0.95);
        padding: 40px;
        border-radius: 20px;
        border: 1px solid #313244;
        text-align: center;
    }
    </style>
""", unsafe_allow_html=True)

# =============================================================================
# 1. CAPA DE DOMINIO
# =============================================================================
class InventarioError(Exception): pass
class DatosInvalidosError(InventarioError): pass
class StockInsuficienteError(InventarioError): pass

class Producto:
    def __init__(self, nombre: str, precio: float, stock: int = 0, stock_minimo: int = 5, id: int = None):
        if not nombre.strip(): raise DatosInvalidosError("El nombre es obligatorio.")
        if precio < 0: raise DatosInvalidosError("El precio no puede ser negativo.")
        self.id = id
        self.nombre = nombre.strip()
        self.precio = precio
        self.__stock = stock
        self.stock_minimo = stock_minimo

    @property
    def stock(self): return self.__stock
    def aumentar_stock(self, c): self.__stock += c
    def reducir_stock(self, c):
        if c > self.__stock: raise StockInsuficienteError(f"Stock insuficiente ({self.__stock} disp).")
        self.__stock -= c
    def necesita_reposicion(self): return self.__stock <= self.stock_minimo

class Movimiento(ABC):
    def __init__(self, producto: Producto, cantidad: int, motivo: str):
        if cantidad <= 0: raise DatosInvalidosError("Cantidad debe ser > 0.")
        self.producto, self.cantidad, self.motivo = producto, cantidad, motivo
        self.fecha = datetime.now()
    @abstractmethod
    def aplicar(self): pass

class Entrada(Movimiento):
    def aplicar(self): self.producto.aumentar_stock(self.cantidad)

class Salida(Movimiento):
    def aplicar(self): self.producto.reducir_stock(self.cantidad)

# =============================================================================
# 2. CAPA DE PERSISTENCIA
# =============================================================================
class Repositorio:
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
                    database=u.path.lstrip("/"), charset="utf8mb4", ssl_disabled=False
                )
                self.ph, self.nube = "%s", True
            except Exception as e:
                self.error_conexion = str(e)
                self.con = self._conectar_sqlite()
        else:
            self.con = self._conectar_sqlite()
        self._crear_tablas()
        self._crear_admin_por_defecto()

    def _conectar_sqlite(self):
        self.ph = "?"
        return sqlite3.connect("inventario_local.db", check_same_thread=False)

    def ejecutar(self, sql: str, params: tuple = (), tipo: str = "select"):
        cur = self.con.cursor()
        cur.execute(sql.replace("?", self.ph), params)
        if tipo == "insert": res = cur.lastrowid
        elif tipo == "uno": res = cur.fetchone()
        elif tipo == "todos": res = cur.fetchall()
        else: res = None
        self.con.commit()
        return res

    def _crear_tablas(self):
        pk = "INT AUTO_INCREMENT PRIMARY KEY" if self.nube else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS usuario (id {pk}, username VARCHAR(50) UNIQUE, password_hash VARCHAR(255), rol VARCHAR(20))", tipo="commit")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS producto (id {pk}, nombre VARCHAR(120), precio DECIMAL(10,2), stock INT, stock_minimo INT)", tipo="commit")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS movimiento (id {pk}, producto_id INT, tipo VARCHAR(10), cantidad INT, motivo VARCHAR(120), fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP)", tipo="commit")

    def _crear_admin_por_defecto(self):
        if not self.ejecutar("SELECT id FROM usuario WHERE username = 'admin'", tipo="uno"):
            hash_pwd = hashlib.sha256("Admin1234".encode()).hexdigest()
            self.ejecutar("INSERT INTO usuario (username, password_hash, rol) VALUES (?, ?, ?)", 
                          ("admin", hash_pwd, "Administrador"), "commit")

# =============================================================================
# 3. CAPA DE SERVICIOS
# =============================================================================
class InventarioService:
    def __init__(self, repo: Repositorio): self.repo = repo

    def login(self, username, password):
        hash_pwd = hashlib.sha256(password.encode()).hexdigest()
        user = self.repo.ejecutar("SELECT id, username, rol FROM usuario WHERE username = ? AND password_hash = ?", (username, hash_pwd), "uno")
        return {"id": user[0], "username": user[1], "rol": user[2]} if user else None

    def listar_productos(self) -> list:
        filas = self.repo.ejecutar("SELECT id, nombre, precio, stock, stock_minimo FROM producto ORDER BY nombre", tipo="todos")
        return [Producto(f[1], float(f[2]), f[3], f[4], id=f[0]) for f in filas]

    def crear_producto(self, nombre, precio, stock, minimo):
        p = Producto(nombre, precio, stock, minimo)
        self.repo.ejecutar("INSERT INTO producto (nombre, precio, stock, stock_minimo) VALUES (?, ?, ?, ?)", 
                           (p.nombre, p.precio, p.stock, p.stock_minimo), "commit")
        return p

    def registrar_movimiento(self, prod_id, tipo, cantidad, motivo):
        prod = next((p for p in self.listar_productos() if p.id == prod_id), None)
        if not prod: raise DatosInvalidosError("Producto no encontrado.")
        mov = Entrada(prod, cantidad, motivo) if tipo == "ENTRADA" else Salida(prod, cantidad, motivo)
        mov.aplicar()
        self.repo.ejecutar("UPDATE producto SET stock = ? WHERE id = ?", (prod.stock, prod.id), "commit")
        self.repo.ejecutar("INSERT INTO movimiento (producto_id, tipo, cantidad, motivo) VALUES (?, ?, ?, ?)", 
                           (prod.id, tipo, cantidad, motivo), "commit")
        return prod, prod.necesita_reposicion()

    def obtener_historial(self):
        return self.repo.ejecutar("SELECT m.fecha, p.nombre, m.tipo, m.cantidad, m.motivo FROM movimiento m JOIN producto p ON m.producto_id = p.id ORDER BY m.id DESC LIMIT 50", tipo="todos")

# =============================================================================
# 4. ORQUESTACIÓN E INTERFAZ GRÁFICA
# =============================================================================
@st.cache_resource
def init_system():
    repo = Repositorio()
    return InventarioService(repo), repo

service, repo = init_system()

# --- INICIALIZACIÓN SEGURA DEL ESTADO ---
if "auth" not in st.session_state: st.session_state.auth = False
if "user" not in st.session_state: st.session_state.user = None
if "menu" not in st.session_state: st.session_state.menu = "📊 Dashboard"

# --- PANTALLA DE LOGIN ---
if not st.session_state.auth:
    col1, col2, col3 = st.columns([1, 1.5, 1])
    with col2:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("<div class='login-container'>", unsafe_allow_html=True)
        st.markdown("<h1 style='color: #89B4FA;'>🛡️ J&D TECHFYRE</h1>", unsafe_allow_html=True)
        st.markdown("<p style='color: #A6ADC8;'>Portal Corporativo de Inventario</p>", unsafe_allow_html=True)
        with st.form("login"):
            user = st.text_input("Usuario")
            pwd = st.text_input("Contraseña", type="password")
            if st.form_submit_button("Ingresar al Sistema", use_container_width=True):
                user_data = service.login(user, pwd)
                if user_data:
                    st.session_state.auth = True
                    st.session_state.user = user_data
                    st.rerun()
                else:
                    st.error("Credenciales incorrectas.")
        st.markdown("</div>", unsafe_allow_html=True)
    st.stop()

# --- APP PRINCIPAL ---
with st.sidebar:
    st.image("https://cdn-icons-png.flaticon.com/512/2933/2933942.png", width=80)
    st.markdown(f"### 👤 {st.session_state.user['username'].title()}")
    st.caption(f"Rol: {st.session_state.user['rol']}")
    st.markdown("---")
    
    opciones_menu = ["📊 Dashboard", "📦 Catálogo", "🔄 Movimientos", "📜 Historial"]
    if st.session_state.menu not in opciones_menu: st.session_state.menu = "📊 Dashboard"
        
    menu_seleccionado = st.radio("Navegación", opciones_menu, index=opciones_menu.index(st.session_state.menu))
    st.session_state.menu = menu_seleccionado
    
    st.markdown("---")
    if repo.nube: st.success("☁️ Conectado a MySQL Cloud")
    else: st.warning("⚠️ Base de Datos Local")
    
    if st.button("Cerrar Sesión", use_container_width=True):
        st.session_state.auth = False
        st.session_state.user = None
        st.rerun()

# --- VISTA: DASHBOARD ---
if st.session_state.menu == "📊 Dashboard":
    st.title("Panel Ejecutivo")
    
    col_t1, col_t2 = st.columns([3, 1])
    with col_t1:
        st.markdown("Métricas en tiempo real del estado de la empresa.")
    with col_t2:
        if st.button("➕ Agregar Producto", use_container_width=True, type="primary"):
            st.session_state.menu = "📦 Catálogo"
            st.rerun()
            
    st.markdown("---")
    
    productos = service.listar_productos()
    if not productos:
        st.info("El inventario está vacío. Haz clic en el botón de arriba para agregar tu primer producto.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Equipos", len(productos))
        c2.metric("Unidades en Almacén", sum(p.stock for p in productos))
        c3.metric("Valor del Inventario", f"S/ {sum(p.precio * p.stock for p in productos):,.2f}")
        
        alertas = [p for p in productos if p.necesita_reposicion()]
        c4.metric("Alertas de Stock", len(alertas), delta="Revisar" if alertas else "OK", delta_color="inverse")
        
        st.markdown("---")
        col_graph, col_alert = st.columns([2, 1])
        
        with col_graph:
            st.subheader("Top Productos por Stock")
            df_chart = pd.DataFrame([{"Producto": p.nombre, "Stock": p.stock} for p in productos]).set_index("Producto")
            st.bar_chart(df_chart, color="#89B4FA")
            
        with col_alert:
            st.subheader("⚠️ Reposición Requerida")
            if alertas:
                for p in alertas:
                    st.error(f"**{p.nombre}**: Quedan {p.stock}")
            else:
                st.success("Todos los niveles de stock son óptimos.")

# --- VISTA: CATÁLOGO ---
elif st.session_state.menu == "📦 Catálogo":
    st.title("Catálogo de Equipos")
    
    tab1, tab2 = st.tabs(["Ver Inventario", "➕ Registrar Producto"])
    
    with tab1:
        productos = service.listar_productos()
        if productos:
            df = pd.DataFrame([{"ID": p.id, "Equipo": p.nombre, "Precio (S/)": p.precio, "Stock": p.stock, "Mínimo": p.stock_minimo, "Estado": "⚠️ Reponer" if p.necesita_reposicion() else "✅ OK"} for p in productos])
            
            csv = df.to_csv(index=False).encode('utf-8')
            st.download_button("📥 Descargar Reporte (Excel/CSV)", data=csv, file_name=f"inventario_{datetime.now().strftime('%Y%m%d')}.csv", mime="text/csv")
            
            # SOLUCIÓN AL ERROR DE PANDAS: applymap -> map
            try:
                styled_df = df.style.map(lambda x: 'color: #F38BA8; font-weight: bold' if x == '⚠️ Reponer' else 'color: #A6E3A1', subset=['Estado'])
            except AttributeError:
                # Fallback para versiones antiguas de pandas
                styled_df = df.style.applymap(lambda x: 'color: #F38BA8; font-weight: bold' if x == '⚠️ Reponer' else 'color: #A6E3A1', subset=['Estado'])
                
            st.dataframe(styled_df, use_container_width=True, hide_index=True)
        else:
            st.info("No hay productos registrados aún.")
    
    with tab2:
        if st.session_state.user['rol'] != "Administrador":
            st.warning("Solo Administradores pueden registrar productos.")
        else:
            with st.form("form_prod"):
                col1, col2 = st.columns(2)
                nom = col1.text_input("Nombre del Equipo")
                pre = col2.number_input("Precio (S/)", min_value=0.0)
                stk = col1.number_input("Stock Inicial", min_value=0)
                mini = col2.number_input("Stock Mínimo", min_value=1, value=5)
                
                if st.form_submit_button("Guardar en Base de Datos", use_container_width=True, type="primary"):
                    try:
                        service.crear_producto(nom, pre, stk, mini)
                        st.toast("Producto registrado", icon="📦")
                        st.success("Producto añadido correctamente. Ya puedes verlo en 'Ver Inventario'.")
                        st.session_state.menu = "📦 Catálogo"
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")

# --- VISTA: MOVIMIENTOS ---
elif st.session_state.menu == "🔄 Movimientos":
    st.title("Gestión de Almacén")
    productos = service.listar_productos()
    
    if not productos:
        st.warning("No hay equipos registrados.")
    else:
        opciones = {f"{p.nombre} (Stock: {p.stock})": p.id for p in productos}
        
        tab_in, tab_out = st.tabs(["📥 Entradas (Compras)", "📤 Salidas (Ventas/Instalación)"])
        
        def form_movimiento(tipo, icon):
            with st.form(f"form_{tipo}"):
                prod = st.selectbox("Seleccione el Equipo", list(opciones.keys()))
                cant = st.number_input("Cantidad", min_value=1, step=1)
                motivo = st.text_input("Motivo / Cliente", placeholder="Ej: Instalación Cliente Pérez")
                
                if st.form_submit_button(f"{icon} Procesar {tipo}", use_container_width=True):
                    try:
                        p, alerta = service.registrar_movimiento(opciones[prod], tipo, cant, motivo)
                        st.toast(f"{tipo} registrada", icon="✅")
                        st.success(f"Operación exitosa. Nuevo stock: {p.stock}")
                        if alerta: st.warning("⚠️ Alerta: Stock bajo mínimo.")
                    except Exception as e:
                        st.error(f"❌ Error: {e}")

        with tab_in: form_movimiento("ENTRADA", "📥")
        with tab_out: form_movimiento("SALIDA", "📤")

# --- VISTA: HISTORIAL ---
elif st.session_state.menu == "📜 Historial":
    st.title("Auditoría de Movimientos")
    historial = service.obtener_historial()
    if historial:
        df_hist = pd.DataFrame(historial, columns=["Fecha", "Producto", "Tipo", "Cantidad", "Motivo"])
        st.dataframe(df_hist, use_container_width=True, hide_index=True)
    else:
        st.info("Aún no hay movimientos.")
