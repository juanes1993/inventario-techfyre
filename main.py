"""
=============================================================================
SISTEMA DE INVENTARIO ENTERPRISE - J & D TECHFYRE S.A.C.
Módulo: Interfaz Gráfica Segura (Streamlit) + Arquitectura de Software Avanzada
Descripción: Solución integral para la gestión de telecomunicaciones con 
             persistencia en MySQL Cloud, seguridad con hashing y reportes.
=============================================================================
"""

import os
import sqlite3
import hashlib
import io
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
    
    /* Ocultar menús por defecto de Streamlit */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}
    
    /* Estilo de Tarjetas de Métricas */
    div[data-testid="metric-container"] {
        background: linear-gradient(145deg, #1E1E2E, #181825);
        border: 1px solid #313244;
        padding: 20px;
        border-radius: 12px;
        box-shadow: 0 8px 16px rgba(0,0,0,0.3);
        transition: transform 0.3s ease;
    }
    div[data-testid="metric-container"]:hover {
        transform: translateY(-5px);
        border-color: #89B4FA;
    }
    
    /* Botones Principales */
    .stButton>button {
        background: linear-gradient(135deg, #89B4FA 0%, #B4BEFE 100%);
        color: #11111B;
        font-weight: 600;
        border-radius: 8px;
        border: none;
        padding: 0.5rem 1rem;
        transition: all 0.3s ease;
        box-shadow: 0 4px 10px rgba(137, 180, 250, 0.2);
    }
    .stButton>button:hover {
        transform: scale(1.02);
        box-shadow: 0 6px 15px rgba(137, 180, 250, 0.4);
    }
    
    /* Contenedor de Login */
    .login-container {
        background: rgba(30, 30, 46, 0.95);
        padding: 40px;
        border-radius: 20px;
        box-shadow: 0 15px 35px rgba(0,0,0,0.5);
        border: 1px solid #313244;
        text-align: center;
    }
    </style>
""", unsafe_allow_html=True)

# =============================================================================
# 1. CAPA DE DOMINIO (Reglas de Negocio)
# =============================================================================
class InventarioError(Exception):
    """Excepción base para el dominio."""
    pass

class DatosInvalidosError(InventarioError): pass
class StockInsuficienteError(InventarioError): pass

class Producto:
    def __init__(self, nombre: str, precio: float, stock: int = 0, stock_minimo: int = 5, id: int = None):
        if not nombre.strip(): raise DatosInvalidosError("El nombre del equipo es obligatorio.")
        if precio < 0: raise DatosInvalidosError("El precio no puede ser negativo.")
        if stock < 0: raise DatosInvalidosError("El stock no puede ser negativo.")
        
        self.id = id
        self.nombre = nombre.strip()
        self.precio = precio
        self.__stock = stock  # Encapsulamiento estricto
        self.stock_minimo = stock_minimo

    @property
    def stock(self) -> int:
        return self.__stock

    def aumentar_stock(self, cantidad: int) -> None:
        self.__stock += cantidad

    def reducir_stock(self, cantidad: int) -> None:
        if cantidad > self.__stock:
            raise StockInsuficienteError(f"Operación denegada: Solo hay {self.__stock} unidades de '{self.nombre}'.")
        self.__stock -= cantidad

    def necesita_reposicion(self) -> bool:
        return self.__stock <= self.stock_minimo

class Movimiento(ABC):
    def __init__(self, producto: Producto, cantidad: int, motivo: str):
        if cantidad <= 0: raise DatosInvalidosError("La cantidad debe ser mayor a cero.")
        self.producto = producto
        self.cantidad = cantidad
        self.motivo = motivo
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
# 2. CAPA DE PERSISTENCIA (Base de Datos Aiven / SQLite)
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
                    database=u.path.lstrip("/"), charset="utf8mb4",
                    ssl_disabled=False # Requerido para Aiven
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
        # Crea el admin si la tabla está vacía
        if not self.ejecutar("SELECT id FROM usuario WHERE username = 'admin'", tipo="uno"):
            hash_pwd = hashlib.sha256("Admin1234".encode()).hexdigest()
            self.ejecutar("INSERT INTO usuario (username, password_hash, rol) VALUES (?, ?, ?)", 
                          ("admin", hash_pwd, "Administrador"), "commit")

# =============================================================================
# 3. CAPA DE SERVICIOS (Lógica de Aplicación)
# =============================================================================
class InventarioService:
    def __init__(self, repo: Repositorio):
        self.repo = repo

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

# --- ESTADO DE SESIÓN ---
if "auth" not in st.session_state:
    st.session_state.auth = False
    st.session_state.user = None

# --- PANTALLA DE LOGIN ---
if not st.session_state.auth:
    col1, col2, col3 = st.columns([1, 1.5, 1])
    with col2:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("<div class='login-container'>", unsafe_allow_html=True)
        st.markdown("<h1 style='color: #89B4FA; font-size: 2.5rem;'>🛡️ J&D TECHFYRE</h1>", unsafe_allow_html=True)
        st.markdown("<p style='color: #A6ADC8;'>Portal Corporativo de Inventario</p>", unsafe_allow_html=True)
        
        with st.form("login"):
            user = st.text_input("Usuario")
            pwd = st.text_input("Contraseña", type="password")
            if st.form_submit_button("Ingresar al Sistema", use_container_width=True):
                user_data = service.login(user, pwd)
                if user_data:
                    st.session_state.auth = True
                    st.session_state.user = user_data
                    st.toast(f"Bienvenido, {user_data['username']}", icon="✅")
                    st.rerun()
                else:
                    st.error("Credenciales incorrectas.")
        st.markdown("</div>", unsafe_allow_html=True)
    st.stop()

# --- APP PRINCIPAL (Autenticado) ---
with st.sidebar:
    st.image("https://cdn-icons-png.flaticon.com/512/2933/2933942.png", width=80)
    st.markdown(f"### 👤 {st.session_state.user['username'].title()}")
    st.caption(f"Rol: {st.session_state.user['rol']}")
    st.markdown("---")
    
    menu = st.radio("Navegación", ["📊 Dashboard", "📦 Catálogo", "🔄 Movimientos", "📜 Historial"])
    
    st.markdown("---")
    if repo.nube: st.success("☁️ Conectado a MySQL Cloud")
    else: st.warning("⚠️ Base de Datos Local")
    
    if st.button("Cerrar Sesión", use_container_width=True):
        st.session_state.auth = False
        st.session_state.user = None
        st.rerun()

# --- VISTA: DASHBOARD (Business Intelligence) ---
if menu == "📊 Dashboard":
    st.title("Panel Ejecutivo")
    st.markdown("Métricas en tiempo real del estado de la empresa.")
    st.markdown("---")
    
    productos = service.listar_productos()
    if not productos:
        st.info("El inventario está vacío. Vaya a 'Catálogo' para agregar productos.")
    else:
        # Tarjetas KPI
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Equipos", len(productos))
        c2.metric("Unidades en Almacén", sum(p.stock for p in productos))
        c3.metric("Valor del Inventario", f"S/ {sum(p.precio * p.stock for p in productos):,.2f}")
        
        alertas = [p for p in productos if p.necesita_reposicion()]
        c4.metric("Alertas de Stock", len(alertas), delta="Revisar" if alertas else "OK", delta_color="inverse")
        
        st.markdown("---")
        
        # Gráfico y Alertas
        col_graph, col_alert = st.columns([2, 1])
        
        with col_graph:
            st.subheader("Top Productos por Stock")
            df_chart = pd.DataFrame([{"Producto": p.nombre, "Stock": p.stock} for p in productos]).set_index("Producto")
            st.bar_chart(df_chart, color="#89B4FA")
            
        with col_alert:
            st.subheader("⚠️ Reposición Requerida")
            if alertas:
                for p in alertas:
                    st.error(f"**{p.nombre}**: Quedan {p.stock} (Mínimo: {p.stock_minimo})")
            else:
                st.success("Todos los niveles de stock son óptimos.")

# --- VISTA: CATÁLOGO (Con Descarga Excel) ---
elif menu == "📦 Catálogo":
    st.title("Catálogo de Equipos")
    
    tab1, tab2 = st.tabs(["Ver Inventario", "➕ Registrar Producto"])
    
    with tab1:
        productos = service.listar_productos()
        if productos:
            df = pd.DataFrame([{"ID": p.id, "Equipo": p.nombre, "Precio (S/)": p.precio, "Stock": p.stock, "Mínimo": p.stock_minimo, "Estado": "⚠️ Reponer" if p.necesita_reposicion() else "✅ OK"} for p in productos])
            
            # Generar archivo Excel (CSV)
            csv = df.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="📥 Descargar Reporte (Excel/CSV)",
                data=csv,
                file_name=f"inventario_techfyre_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True
            )
            
            st.dataframe(df.style.applymap(lambda x: 'color: #F38BA8; font-weight: bold' if x == '⚠️ Reponer' else 'color: #A6E3A1', subset=['Estado']), use_container_width=True, hide_index=True)
    
    with tab2:
        if st.session_state.user['rol'] != "Administrador":
            st.warning("Permisos insuficientes. Solo Administradores pueden registrar.")
        else:
            with st.form("form_prod"):
                col1, col2 = st.columns(2)
                nom = col1.text_input("Nombre del Equipo")
                pre = col2.number_input("Precio (S/)", min_value=0.0)
                stk = col1.number_input("Stock Inicial", min_value=0)
                mini = col2.number_input("Stock Mínimo (Alerta)", min_value=1, value=5)
                
                if st.form_submit_button("Guardar en Base de Datos"):
                    try:
                        service.crear_producto(nom, pre, stk, mini)
                        st.toast("Producto registrado", icon="📦")
                        st.success("Producto añadido correctamente al catálogo.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")

# --- VISTA: MOVIMIENTOS ---
elif menu == "🔄 Movimientos":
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
                        if alerta: st.warning("⚠️ Alerta: Stock por debajo del mínimo.")
                    except Exception as e:
                        st.error(f"❌ Error: {e}")

        with tab_in: form_movimiento("ENTRADA", "📥")
        with tab_out: form_movimiento("SALIDA", "📤")

# --- VISTA: HISTORIAL ---
elif menu == "📜 Historial":
    st.title("Auditoría de Movimientos")
    st.markdown("Registro histórico de entradas y salidas.")
    
    historial = service.obtener_historial()
    if historial:
        df_hist = pd.DataFrame(historial, columns=["Fecha", "Producto", "Tipo", "Cantidad", "Motivo"])
        st.dataframe(df_hist, use_container_width=True, hide_index=True)
    else:
        st.info("Aún no hay movimientos registrados en el sistema.")
