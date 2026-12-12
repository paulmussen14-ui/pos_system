"""Seguimientos: tareas con fecha por cliente (llamar, visitar, enviar cotización...)."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QMessageBox, QInputDialog,
)

from services.configuracion_service import ConfiguracionService
from services.crm_service import CrmService, FILTROS_TAREAS
from ui.crm.comunes import TareaDialog, texto_vence, fecha_corta, abrir_whatsapp, ESTILO_BOTON_COMPACTO, ALTO_FILA_BOTONES
from ui.tokens import paleta
from ui.widgets.page_header import PageHeader
from utils.logger import logger


class SeguimientosPage(QWidget):

    COLUMNAS = ["Para", "Cliente", "Qué hacer", "Estado", "Acciones"]

    def __init__(self, usuario, parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.service = CrmService()
        self._tareas: list[dict] = []
        self._construir_ui()
        self.actualizar()

    def _construir_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        self.header = PageHeader("Seguimientos", "Lo que hay que hacer con cada cliente, por fecha")
        self.combo_filtro = QComboBox()
        for clave, nombre in FILTROS_TAREAS:
            self.combo_filtro.addItem(nombre, clave)
        self.combo_filtro.currentIndexChanged.connect(self.actualizar)
        self.header.agregar_accion(self.combo_filtro)
        btn_nuevo = QPushButton("+ Nuevo seguimiento")
        btn_nuevo.clicked.connect(self._nuevo)
        self.header.agregar_accion(btn_nuevo)
        layout.addWidget(self.header)

        self.tabla = QTableWidget(0, len(self.COLUMNAS))
        self.tabla.setHorizontalHeaderLabels(self.COLUMNAS)
        h = self.tabla.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.Fixed)
        self.tabla.setColumnWidth(4, 360)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tabla.setSelectionBehavior(QTableWidget.SelectRows)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.cellDoubleClicked.connect(
            lambda fila, _c: self._abrir_ficha(self._tareas[fila]["cliente_id"]) if fila < len(self._tareas) else None)
        layout.addWidget(self.tabla, 1)

        self.label_estado = QLabel("")
        self.label_estado.setObjectName("pageSubtitle")
        layout.addWidget(self.label_estado)

    def actualizar(self) -> None:
        filtro = self.combo_filtro.currentData() or "hoy"
        try:
            self._tareas = self.service.listar_tareas(filtro)
            resumen = self.service.resumen_tareas()
        except Exception:
            logger.exception("No se pudieron cargar los seguimientos")
            self.label_estado.setText("No se pudieron cargar los seguimientos.")
            return

        tema = "oscuro" if ConfiguracionService().obtener().get("tema") == "oscuro" else "claro"
        color_vencido = QColor(paleta(tema)["peligro"])

        self.tabla.setRowCount(len(self._tareas))
        for i, t in enumerate(self._tareas):
            self.tabla.setItem(i, 0, QTableWidgetItem(fecha_corta(t["fecha_vence"])))
            self.tabla.setItem(i, 1, QTableWidgetItem(t["cliente_nombre"]))
            titulo = t["titulo"]
            if t.get("oportunidad_titulo"):
                titulo += f"   (oportunidad: {t['oportunidad_titulo']})"
            self.tabla.setItem(i, 2, QTableWidgetItem(titulo))
            estado = QTableWidgetItem(
                f"Hecho el {fecha_corta(t['hecha_en'])}" if t["hecha"] else texto_vence(t["fecha_vence"]))
            if t.get("vencida"):
                estado.setForeground(color_vencido)
            self.tabla.setItem(i, 3, estado)
            self.tabla.setCellWidget(i, 4, self._acciones(t))
            self.tabla.setRowHeight(i, ALTO_FILA_BOTONES)

        texto = f"Hoy: {resumen['hoy']}  ·  Vencidos: {resumen['vencidas']}"
        if not self._tareas:
            texto += "  —  No hay seguimientos en esta vista."
        else:
            texto += "  —  Doble clic para abrir la ficha del cliente."
        self.label_estado.setText(texto)

    def _acciones(self, t: dict) -> QWidget:
        contenedor = QWidget()
        fila = QHBoxLayout(contenedor)
        fila.setContentsMargins(2, 0, 2, 0)
        fila.setSpacing(6)

        def boton(texto, accion, clase=""):
            b = QPushButton(texto)
            if clase:
                b.setProperty("class", clase)
            b.setStyleSheet(ESTILO_BOTON_COMPACTO)
            b.clicked.connect(accion)
            fila.addWidget(b)

        if t["hecha"]:
            boton("Reabrir", lambda _=False: self._reabrir(t), "secondary")
        else:
            boton("Hecho", lambda _=False: self._completar(t))
            boton("Posponer", lambda _=False: self._posponer(t), "secondary")
        if t.get("cliente_telefono"):
            boton("WhatsApp", lambda _=False: abrir_whatsapp(self, t["cliente_telefono"]), "secondary")
        boton("Ficha", lambda _=False: self._abrir_ficha(t["cliente_id"]), "secondary")
        return contenedor

    def _nuevo(self) -> None:
        if TareaDialog(self.usuario, parent=self).exec():
            self.actualizar()

    def _completar(self, t: dict) -> None:
        resultado, ok = QInputDialog.getText(
            self, "Seguimiento hecho", f"«{t['titulo']}»\n\n¿Cómo te fue? (opcional, queda en el historial)")
        if not ok:
            return
        self.service.completar_tarea(t["id"], self.usuario, resultado)
        if QMessageBox.question(self, "Seguimiento", "¿Agendar un próximo seguimiento con este cliente?"
                                ) == QMessageBox.Yes:
            TareaDialog(self.usuario, t["cliente_id"], t["cliente_nombre"], oportunidad_id=t.get("oportunidad_id"),
                        titulo_sugerido=t["titulo"], parent=self).exec()
        self.actualizar()

    def _posponer(self, t: dict) -> None:
        dialogo = TareaDialog(self.usuario, t["cliente_id"], t["cliente_nombre"],
                              oportunidad_id=t.get("oportunidad_id"), titulo_sugerido=t["titulo"], parent=self)
        dialogo.setWindowTitle("Posponer seguimiento")
        if dialogo.exec():
            self.service.eliminar_tarea(t["id"])
            self.actualizar()

    def _reabrir(self, t: dict) -> None:
        self.service.reabrir_tarea(t["id"])
        self.actualizar()

    def _abrir_ficha(self, cliente_id: int) -> None:
        from ui.crm.ficha_cliente import FichaClienteDialog
        dialogo = FichaClienteDialog(cliente_id, self.usuario, self, pestana="seguimientos")
        dialogo.exec()
        if dialogo.hubo_cambios:
            self.actualizar()
