"""
=============================================================================
SISTEMA DE INVENTARIO CORPORATIVO - J & D TECHFYRE S.A.C.
Módulo: Interfaz Gráfica Segura (Streamlit)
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
# CONFIGURACIÓN DE SEGURIDAD Y ESTILOS (UI/UX)
# =============================================================================
st.set_page_config(page_title="J&D TechFyre | Enterprise", page_icon="🛡️", layout="wide")

# Inyección de CSS para diseño Premium
st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600;700&display=swap');
    
    html, body, [class*="css"] { font-family: 'Outfit', sans-serif; }
    
    /* Ocultar elementos por defecto de Streamlit */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    header {visibility: hidden;}
    
    /* Estilo del Login */
    .login-box {
        background-color: #1E1E2E;
        padding: 40px;
        border-radius: 15px;
        box-shadow: 0px 10px 30px rgba(0,0,0,0.5);
        text-align: center;
    }
    
    /* Tarjetas de Métricas */
    div[data-testid="metric-container"] {
        background: linear-gradient(135deg, #1E1E2E 0%, #181825 100%);
        border: 1px solid #313244;
        padding: 20px;
        border-radius: 12px;
        box-shadow: 0px 4px 15px rgba(0,0,0,0.2);
    }
    
    /* Botones */
    .stButton>button {
        background: linear-gradient(90deg, #89B4FA 0%, #B4BEFE 100%);
        color: #11111B;
        font-weight: 600;
        border-radius: 8px;
        border: none;
        transition: all 0.3s ease;
    }
    .stButton>button:hover {
        transform: translateY(-2px);
        box-shadow: 0px 5px 15px rgba(137, 180, 250, 0.4);
    }
    </style>
""", unsafe_allow_html=True)

# =============================================================================
# 1. CAPA DE DOMINIO (Lógica POO)
# =============================================================================
class DatosInvalidosError(Exception): pass
class StockInsuficienteError(Exception): pass

class Producto:
    def __init__(self, nombre: str, precio: float, stock: int = 0, stock_minimo: int = 5, id: int = None):
        if not nombre.strip(): raise DatosInvalidosError("Nombre vacío.")
        self.id = id
        self.nombre = nombre.strip()
        self.precio = precio
        self.__stock = stock
        self.stock_minimo = stock_minimo

    @property
    def stock(self): return self.__stock
    def aumentar_stock(self, c): self.__stock += c
    def reducir_stock(self, c):
        if c > self.__stock: raise StockInsuficienteError(f"Stock insuficiente ({self.__stock} disponibles).")
        self.__stock -= c
    def necesita_reposicion(self): return self.__stock <= self.stock_minimo

class Movimiento(ABC):
    def __init__(self, producto: Producto, cantidad: int, motivo: str):
        if cantidad <= 0: raise DatosInvalidosError("Cantidad debe ser > 0.")
        self.producto, self.cantidad, self.motivo = producto, cantidad, motivo
    @abstractmethod
    def aplicar(self): pass

class Entrada(Movimiento):
    def aplicar(self): self.producto.aumentar_stock(self.cantidad)

class Salida(Movimiento):
    def aplicar(self): self.producto.reducir_stock(self.cantidad)

# =============================================================================
# 2. CAPA DE PERSISTENCIA (Base de Datos)
# =============================================================================
class Repositorio:
    def __init__(self):
        url = os.environ.get("DATABASE_URL")
        self.error_conexion = "No URL"
        self.nube = False
        if url:
            try:
                import pymysql
                u = urlparse(url)
                self.con = pymysql.connect(
                    host=u.hostname, port=u.port or 3306,
                    user=unquote(u.username or ""), password=unquote(u.password or ""),
                    database=u.path.lstrip("/"), charset="utf8mb4",
                    ssl_disabled=False 
                )
                self.ph, self.nube = "%s", True
            except Exception as e:
                self.error_conexion = str(e)
                self.con = self._sqlite()
        else:
            self.con = self._sqlite()
        self._crear_tablas()

    def _sqlite(self):
        self.ph = "?"
        return sqlite3.connect("inventario_local.db", check_same_thread=False)

    def ejecutar(self, sql: str, params: tuple = (), tipo: str = "select"):
        cur = self.con.cursor()
        cur.execute(sql.replace("?", self.ph), params)
        res = cur.lastrowid if tipo == "insert" else cur.fetchone() if tipo == "uno" else cur.fetchall() if tipo == "todos" else None
        self.con.commit()
        return res

    def _crear_tablas(self):
        pk = "INT AUTO_INCREMENT PRIMARY KEY" if self.nube else "INTEGER PRIMARY KEY AUTOINCREMENT"
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS producto (id {pk}, nombre VARCHAR(120), precio DECIMAL(10,2), stock INT, stock_minimo INT)", tipo="commit")
        self.ejecutar(f"CREATE TABLE IF NOT EXISTS movimiento (id {pk}, producto_id INT, tipo VARCHAR(10), cantidad INT, motivo VARCHAR(120), fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP)", tipo="commit")

# =============================================================================
# 3. LÓGICA DE NEGOCIO Y AUTENTICACIÓN
# =============================================================================
class InventarioService:
    def __init__(self, repo: Repositorio): self.repo = repo
    def listar(self):
        filas = self.repo.ejecutar("SELECT id, nombre, precio, stock, stock_minimo FROM producto ORDER BY nombre", tipo="todos")
        return [Producto(f[1], float(f[2]), f[3], f[4], id=f[0]) for f in filas]
    def crear(self, nombre, precio, stock, minimo):
        p = Producto(nombre, precio, stock, minimo)
        p.id = self.repo.ejecutar("INSERT INTO producto (nombre, precio, stock, stock_minimo) VALUES (?,?,?,?)", (p.nombre, p.precio, p.stock, p.stock_minimo), "insert")
        return p
    def mover(self, prod_id, tipo, cant, motivo):
        prod = next((p for p in self.listar() if p.id == prod_id), None)
        if not prod: raise DatosInvalidosError("Producto no encontrado.")
        mov = Entrada(prod, cant, motivo) if tipo == "ENTRADA" else Salida(prod, cant, motivo)
        mov.aplicar()
        self.repo.ejecutar("UPDATE producto SET stock=? WHERE id=?", (prod.stock, prod.id), "commit")
        self.repo.ejecutar("INSERT INTO movimiento (producto_id, tipo, cantidad, motivo) VALUES (?,?,?,?)", (prod.id, tipo, cant, motivo), "commit")
        return prod, prod.necesita_reposicion()

# Seguridad: Hashing de contraseña (Simulación)
def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

# Usuarios del sistema (En producción esto va en la Base de Datos)
USUARIOS = {
    "admin": {"password": hash_password("Admin1234"), "rol": "Administrador", "nombre": "Juan (Gerente)"},
    "tecnico": {"password": hash_password("Tecnico2026"), "rol": "Técnico", "nombre": "Carlos (Instalador)"}
}

@st.cache_resource
def init_system():
    repo = Repositorio()
    return InventarioService(repo), repo

service, repo = init_system()

# =============================================================================
# 4. INTERFAZ GRÁFICA (UI)
# =============================================================================

# --- LOGIN SCREEN ---
if "autenticado" not in st.session_state:
    st.session_state.autenticado = False

if not st.session_state.autenticado:
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("<h1 style='text-align: center; color: #89B4FA;'>🛡️ J & D TECHFYRE</h1>", unsafe_allow_html=True)
        st.markdown("<p style='text-align: center;'>Portal Seguro de Inventario</p>", unsafe_allow_html=True)
        
        with st.form("login_form"):
            user = st.text_input("👤 Usuario (admin / tecnico)")
            pwd = st.text_input("🔑 Contraseña", type="password")
            btn = st.form_submit_button("Iniciar Sesión", use_container_width=True)
            
            if btn:
                if user in USUARIOS and USUARIOS[user]["password"] == hash_password(pwd):
                    st.session_state.autenticado = True
                    st.session_state.user_info = USUARIOS[user]
                    st.session_state.username = user
                    st.rerun()
                else:
                    st.error("Credenciales inválidas. Intente de nuevo.")
    st.stop() # Detiene la ejecución si no está logueado

# --- APP PRINCIPAL (Solo si está logueado) ---
with st.sidebar:
    st.markdown(f"### Bienvenido, {st.session_state.user_info['nombre']}")
    st.caption(f"Rol: {st.session_state.user_info['rol']}")
    
    # Logo de la empresa simulado con un ícono de telecomunicaciones
    st.image("https://cdn-icons-png.flaticon.com/512/2933/2933942.png", width=100)
    
    st.markdown("---")
    menu = st.radio("Módulos del Sistema", ["📊 Dashboard", "📦 Gestión de Inventario", "🔄 Transacciones"])
    
    st.markdown("---")
    if repo.nube: st.success("☁️ Nube: Conectado")
    else: st.warning("⚠️ Modo Local (SQLite)")
    
    if st.button("Cerrar Sesión", use_container_width=True):
        st.session_state.autenticado = False
        st.rerun()

# --- VISTA: DASHBOARD ---
if menu == "📊 Dashboard":
    st.title("📊 Panel Ejecutivo")
    st.markdown("Métricas en tiempo real del estado de la empresa.")
    
    productos = service.listar()
    if not productos:
        st.info("No hay datos. Vaya a 'Gestión de Inventario' para empezar.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Equipos Totales", len(productos))
        c2.metric("Valor Inventario", f"S/ {sum(p.precio * p.stock for p in productos):,.2f}")
        
        alertas = [p for p in productos if p.necesita_reposicion()]
        c3.metric("Alertas de Stock", len(alertas), delta="Revisar", delta_color="inverse")
        c4.metric("Stock Total", sum(p.stock for p in productos))
        
        st.markdown("---")
        if alertas:
            st.error("🚨 **Atención Gerencial:** Los siguientes productos requieren compra inmediata.")
            df_alertas = pd.DataFrame([{"Producto": p.nombre, "Stock": p.stock, "Mínimo": p.stock_minimo} for p in alertas])
            st.dataframe(df_alertas, use_container_width=True, hide_index=True)
        else:
            st.success("✅ Todos los niveles de stock son óptimos.")

# --- VISTA: GESTIÓN DE INVENTARIO ---
elif menu == "📦 Gestión de Inventario":
    st.title("📦 Catálogo Central")
    
    tab1, tab2 = st.tabs(["Ver Productos", "➕ Registrar Nuevo Equipo"])
    
    with tab1:
        productos = service.listar()
        if productos:
            df = pd.DataFrame([{"ID": p.id, "Equipo": p.nombre, "Precio (S/)": p.precio, "Stock": p.stock, "Estado": "⚠️ Reponer" if p.necesita_reposicion() else "✅ OK"} for p in productos])
            st.dataframe(df.style.applymap(lambda x: 'color: #F38BA8; font-weight: bold' if x == '⚠️ Reponer' else 'color: #A6E3A1', subset=['Estado']), use_container_width=True, hide_index=True)
    
    with tab2:
        # Solo el admin puede registrar
        if st.session_state.user_info['rol'] != "Administrador":
            st.warning("Solo el Administrador puede registrar nuevos productos.")
        else:
            with st.form("form_prod"):
                col1, col2 = st.columns(2)
                nom = col1.text_input("Nombre del Equipo")
                pre = col2.number_input("Precio (S/)", min_value=0.0)
                stk = col1.number_input("Stock Inicial", min_value=0)
                mini = col2.number_input("Stock Mínimo", min_value=1, value=5)
                
                if st.form_submit_button("Registrar en Base de Datos"):
                    try:
                        service.crear(nom, pre, stk, mini)
                        st.toast("Guardado exitosamente", icon="✅")
                        st.success("Producto añadido al catálogo.")
                    except Exception as e:
                        st.error(f"Error: {e}")

# --- VISTA: TRANSACCIONES ---
elif menu == "🔄 Transacciones":
    st.title("🔄 Movimientos de Almacén")
    productos = service.listar()
    
    if not productos:
        st.warning("No hay equipos registrados.")
    else:
        opciones = {f"{p.nombre} (Stock actual: {p.stock})": p.id for p in productos}
        
        tab_in, tab_out = st.tabs(["📥 Entrada (Compras)", "📤 Salida (Ventas/Instalación)"])
        
        def form_movimiento(tipo):
            with st.form(f"form_{tipo}"):
                prod = st.selectbox("Seleccione el Equipo", list(opciones.keys()))
                cant = st.number_input("Cantidad", min_value=1, step=1)
                motivo = st.text_input("Motivo / Cliente", placeholder="Ej: Instalación cliente Pérez")
                
                if st.form_submit_button(f"Procesar {tipo}"):
                    try:
                        p, alerta = service.mover(opciones[prod], tipo, cant, motivo)
                        st.toast(f"{tipo} registrada", icon="🚀")
                        st.success(f"Operación exitosa. Nuevo stock: {p.stock}")
                        if alerta: st.warning("⚠️ El stock ha caído por debajo del mínimo.")
                    except Exception as e:
                        st.error(f"❌ Transacción denegada: {e}")

        with tab_in: form_movimiento("ENTRADA")
        with tab_out: form_movimiento("SALIDA")
