"""Piezas compartidas por las pantallas del CRM: selector de cliente, chips de
etiquetas, diálogo de seguimiento, ver ticket de una venta y enlace a WhatsApp."""

import re
from datetime import date, datetime

from PySide6.QtCore import Qt, QDate, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QFormLayout, QDateEdit, QMessageBox, QWidget,
)

from services.cliente_service import ClienteService
from services.crm_service import CrmService, CrmError
from utils.logger import logger


# ------------------------------------------------------------------ Formatos ----

# Botones dentro de tablas y tarjetas: más bajos que los del tema (que tienen padding grande).
# Ojo: el tema también aplica el padding de QTableWidget::item (8 px) a los widgets de celda,
# así que las filas con botones necesitan ALTO_FILA_BOTONES.
ESTILO_BOTON_COMPACTO = "padding: 2px 10px;"
ALTO_FILA_BOTONES = 50


def fecha_corta(texto: str | None) -> str:
    """'2026-12-12 10:30:00' -> '12/12/2026'."""
    if not texto:
        return "-"
    try:
        return datetime.fromisoformat(texto[:19]).strftime("%d/%m/%Y")
    except ValueError:
        return texto[:10]


def fecha_hora(texto: str | None) -> str:
    if not texto:
        return "-"
    try:
        return datetime.fromisoformat(texto[:19]).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return texto


def hace_dias(texto: str | None) -> str:
    """Texto relativo: 'hoy', 'ayer', 'hace 5 días'."""
    if not texto:
        return "Nunca"
    try:
        dias = (date.today() - date.fromisoformat(texto[:10])).days
    except ValueError:
        return texto
    if dias <= 0:
        return "Hoy"
    if dias == 1:
        return "Ayer"
    return f"Hace {dias} días"


def texto_vence(fecha_vence: str) -> str:
    try:
        dias = (date.fromisoformat(fecha_vence) - date.today()).days
    except ValueError:
        return fecha_vence
    if dias == 0:
        return "Hoy"
    if dias == 1:
        return "Mañana"
    if dias == -1:
        return "Ayer (vencido)"
    if dias < 0:
        return f"Vencido hace {-dias} días"
    return f"En {dias} días ({fecha_corta(fecha_vence)})"


def id_usuario(usuario):
    if isinstance(usuario, dict):
        return usuario.get("id")
    return getattr(usuario, "id", None)


# ------------------------------------------------------------------ WhatsApp ----

def numero_whatsapp(telefono: str | None) -> str:
    """Deja solo dígitos; un celular peruano de 9 dígitos recibe el prefijo 51."""
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 9 and digitos.startswith("9"):
        digitos = "51" + digitos
    return digitos


def abrir_whatsapp(parent, telefono: str | None) -> bool:
    numero = numero_whatsapp(telefono)
    if len(numero) < 8:
        QMessageBox.information(parent, "WhatsApp", "Este cliente no tiene un teléfono válido.")
        return False
    QDesktopServices.openUrl(QUrl(f"https://wa.me/{numero}"))
    return True


# ------------------------------------------------------------------ Etiquetas ----

def chip_etiqueta(nombre: str, color: str) -> QLabel:
    chip = QLabel(nombre)
    chip.setStyleSheet(
        f"background-color: {color}; color: #ffffff; border-radius: 9px;"
        "padding: 2px 9px; font-size: 11px; font-weight: 600;")
    return chip


def fila_chips(etiquetas: list[dict]) -> QWidget:
    contenedor = QWidget()
    fila = QHBoxLayout(contenedor)
    fila.setContentsMargins(0, 0, 0, 0)
    fila.setSpacing(6)
    for e in etiquetas:
        fila.addWidget(chip_etiqueta(e["nombre"], e["color"]))
    fila.addStretch()
    return contenedor


# ------------------------------------------------------------ Elegir cliente ----

class SelectorClienteDialog(QDialog):
    """Busca y elige un cliente. Tras exec(), `cliente` tiene el elegido (o None)."""

    def __init__(self, parent=None, titulo: str = "Elegir cliente"):
        super().__init__(parent)
        self.setWindowTitle(titulo)
        self.resize(420, 460)
        self.cliente = None
        self._service = ClienteService()

        layout = QVBoxLayout(self)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Buscar por nombre, teléfono o documento...")
        self.input.textChanged.connect(self._buscar)
        layout.addWidget(self.input)

        self.lista = QListWidget()
        self.lista.itemDoubleClicked.connect(lambda _: self._aceptar())
        layout.addWidget(self.lista, 1)

        botones = QHBoxLayout()
        botones.addStretch()
        cancelar = QPushButton("Cancelar")
        cancelar.setProperty("class", "secondary")
        cancelar.clicked.connect(self.reject)
        elegir = QPushButton("Elegir")
        elegir.clicked.connect(self._aceptar)
        botones.addWidget(cancelar)
        botones.addWidget(elegir)
        layout.addLayout(botones)
        self._buscar()

    def _buscar(self) -> None:
        self.lista.clear()
        try:
            clientes = self._service.listar(self.input.text(), limite=60)
        except Exception:
            logger.exception("No se pudo buscar clientes")
            return
        for c in clientes:
            detalle = " · ".join(x for x in (c.telefono, c.documento) if x)
            item = QListWidgetItem(c.nombre + (f"   ({detalle})" if detalle else ""))
            item.setData(Qt.UserRole, c)
            self.lista.addItem(item)
        if self.lista.count():
            self.lista.setCurrentRow(0)

    def _aceptar(self) -> None:
        item = self.lista.currentItem()
        if not item:
            return
        self.cliente = item.data(Qt.UserRole)
        self.accept()


def elegir_cliente(parent) -> object | None:
    dialogo = SelectorClienteDialog(parent)
    return dialogo.cliente if dialogo.exec() else None


# ---------------------------------------------------------- Nuevo seguimiento ----

class TareaDialog(QDialog):
    """Crea un seguimiento. Si no se pasa cliente, permite elegirlo."""

    def __init__(self, usuario, cliente_id: int | None = None, cliente_nombre: str = "",
                 oportunidad_id: int | None = None, titulo_sugerido: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nuevo seguimiento")
        self.resize(420, 220)
        self.usuario = usuario
        self.cliente_id = cliente_id
        self.oportunidad_id = oportunidad_id
        self.service = CrmService()

        layout = QVBoxLayout(self)
        form = QFormLayout()

        fila_cliente = QHBoxLayout()
        self.label_cliente = QLabel(cliente_nombre or "(sin elegir)")
        fila_cliente.addWidget(self.label_cliente, 1)
        if cliente_id is None:
            btn = QPushButton("Elegir...")
            btn.setProperty("class", "secondary")
            btn.clicked.connect(self._elegir_cliente)
            fila_cliente.addWidget(btn)
        form.addRow("Cliente:", fila_cliente)

        self.input_titulo = QLineEdit(titulo_sugerido)
        self.input_titulo.setPlaceholderText("Ej. Llamar para ofrecer la nueva colección")
        form.addRow("Qué hacer:", self.input_titulo)

        self.input_fecha = QDateEdit(QDate.currentDate().addDays(1))
        self.input_fecha.setCalendarPopup(True)
        self.input_fecha.setDisplayFormat("dd/MM/yyyy")
        form.addRow("Para el:", self.input_fecha)

        atajos = QHBoxLayout()
        for texto, dias in (("Hoy", 0), ("Mañana", 1), ("En 1 semana", 7), ("En 1 mes", 30)):
            b = QPushButton(texto)
            b.setProperty("class", "secondary")
            b.clicked.connect(lambda _=False, d=dias: self.input_fecha.setDate(QDate.currentDate().addDays(d)))
            atajos.addWidget(b)
        form.addRow("", atajos)
        layout.addLayout(form)

        botones = QHBoxLayout()
        botones.addStretch()
        cancelar = QPushButton("Cancelar")
        cancelar.setProperty("class", "secondary")
        cancelar.clicked.connect(self.reject)
        guardar = QPushButton("Guardar")
        guardar.clicked.connect(self._guardar)
        botones.addWidget(cancelar)
        botones.addWidget(guardar)
        layout.addLayout(botones)

    def _elegir_cliente(self) -> None:
        cliente = elegir_cliente(self)
        if cliente:
            self.cliente_id = cliente.id
            self.label_cliente.setText(cliente.nombre)

    def _guardar(self) -> None:
        try:
            self.service.crear_tarea(
                self.cliente_id, self.input_titulo.text(),
                self.input_fecha.date().toString("yyyy-MM-dd"), self.usuario,
                oportunidad_id=self.oportunidad_id)
        except CrmError as e:
            QMessageBox.warning(self, "Seguimiento", str(e))
            return
        self.accept()


# ---------------------------------------------------------------- Ver ticket ----

def ver_ticket_venta(parent, venta_id: int, es_copia: bool = False) -> None:
    """Abre la vista previa del ticket de una venta pasada (igual que en Ventas)."""
    from printing.ticket_template import ancho_caracteres_por_papel
    from services.configuracion_service import ConfiguracionService
    from services.venta_service import VentaService
    from ui.widgets.ticket_preview_dialog import TicketPreviewDialog

    config_service = ConfiguracionService()
    try:
        venta = VentaService().obtener_venta_con_lineas(venta_id)
        config_negocio = config_service.obtener()
        config_impresion = config_service.obtener_config_impresion()
    except Exception:
        logger.exception("No se pudo cargar el ticket de la venta %s", venta_id)
        QMessageBox.warning(parent, "Ticket", f"No se pudo cargar el ticket de la venta #{venta_id}.")
        return
    if not venta:
        QMessageBox.warning(parent, "Ticket", f"No se encontró la venta #{venta_id}.")
        return

    ancho = ancho_caracteres_por_papel(config_impresion.get("ancho_papel_mm"))
    nombre_impresora = config_impresion.get("nombre_impresora") if config_impresion.get("activo") else None
    imprimir_dos_copias = bool(config_impresion.get("imprimir_dos_copias", True))
    if es_copia:
        # Reimpresión para reclamos: una sola hoja, marcada como COPIA (sin cambiar lo guardado).
        config_negocio = dict(config_negocio)
        config_negocio["etiqueta_reimpresion"] = (
            "*** COPIA - REIMPRESION ***\n"
            f"Impresa el {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        imprimir_dos_copias = False

    dialogo = TicketPreviewDialog(venta, config_negocio, nombre_impresora, ancho_caracteres=ancho,
                                  imprimir_dos_copias=imprimir_dos_copias, parent=parent)
    dialogo.setWindowTitle(f"Venta #{venta_id} — " + ("COPIA para reclamos" if es_copia else "Ticket"))
    dialogo.exec()
