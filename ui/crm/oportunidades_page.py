"""Embudo de oportunidades (kanban): Prospecto → Contactado → Cotizado → Ganado / Perdido.

Las tarjetas se mueven arrastrándolas a otra columna o con los botones < >.
Una oportunidad puede enlazar una proforma del cliente; cuando esa proforma se
convierte en venta, la oportunidad pasa sola a «Ganado». Al marcar como ganada
una oportunidad con proforma pendiente, se ofrece cargarla en Ventas.
"""

from PySide6.QtCore import Qt, QMimeData, QPoint
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QScrollArea, QDialog,
    QFormLayout, QLineEdit, QDoubleSpinBox, QComboBox, QPlainTextEdit, QMessageBox, QInputDialog,
    QMenu, QApplication, QSizePolicy,
)

from services.configuracion_service import ConfiguracionService
from services.crm_service import CrmService, CrmError, ETAPAS, NOMBRE_ETAPA, ETAPAS_ABIERTAS
from services.proforma_service import ProformaService
from ui.crm.comunes import elegir_cliente, fecha_corta, TareaDialog, ESTILO_BOTON_COMPACTO
from ui.widgets.page_header import PageHeader
from utils.logger import logger
from utils.validators import formatear_moneda

_MIME = "application/x-crm-oportunidad"
_ORDEN = [clave for clave, _ in ETAPAS]


# ------------------------------------------------------------------ Diálogo ----

class OportunidadDialog(QDialog):
    """Crea o edita una oportunidad."""

    def __init__(self, usuario, oportunidad_id: int | None = None, cliente_id: int | None = None,
                 cliente_nombre: str = "", parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.service = CrmService()
        self.oportunidad = self.service.obtener_oportunidad(oportunidad_id) if oportunidad_id else None
        self.cliente_id = self.oportunidad["cliente_id"] if self.oportunidad else cliente_id
        moneda = ConfiguracionService().obtener().get("moneda", "S/")

        self.setWindowTitle("Editar oportunidad" if self.oportunidad else "Nueva oportunidad")
        self.resize(460, 380)
        layout = QVBoxLayout(self)
        form = QFormLayout()

        fila_cliente = QHBoxLayout()
        self.label_cliente = QLabel(
            (self.oportunidad or {}).get("cliente_nombre") or cliente_nombre or "(sin elegir)")
        fila_cliente.addWidget(self.label_cliente, 1)
        btn_cliente = QPushButton("Elegir...")
        btn_cliente.setProperty("class", "secondary")
        btn_cliente.clicked.connect(self._elegir_cliente)
        fila_cliente.addWidget(btn_cliente)
        form.addRow("Cliente:", fila_cliente)

        self.input_titulo = QLineEdit()
        self.input_titulo.setPlaceholderText("Ej. Pedido de 50 polos para su empresa")
        form.addRow("Oportunidad:", self.input_titulo)

        self.input_monto = QDoubleSpinBox()
        self.input_monto.setRange(0, 99_999_999)
        self.input_monto.setDecimals(2)
        self.input_monto.setPrefix(f"{moneda} ")
        self.input_monto.setGroupSeparatorShown(True)
        form.addRow("Monto estimado:", self.input_monto)

        self.combo_etapa = QComboBox()
        for clave, nombre in ETAPAS:
            self.combo_etapa.addItem(nombre, clave)
        if self.oportunidad:
            self.combo_etapa.setEnabled(False)
            self.combo_etapa.setToolTip("La etapa se cambia moviendo la tarjeta en el embudo.")
        form.addRow("Etapa:", self.combo_etapa)

        self.combo_proforma = QComboBox()
        form.addRow("Proforma:", self.combo_proforma)

        self.input_notas = QPlainTextEdit()
        self.input_notas.setFixedHeight(80)
        form.addRow("Notas:", self.input_notas)
        layout.addLayout(form)

        if self.oportunidad:
            o = self.oportunidad
            self.input_titulo.setText(o["titulo"])
            self.input_monto.setValue(o["monto_estimado"] or 0)
            self.combo_etapa.setCurrentIndex(max(_ORDEN.index(o["etapa"]), 0))
            self.input_notas.setPlainText(o.get("notas") or "")
            if o.get("motivo_perdida"):
                form.addRow("Motivo de pérdida:", QLabel(o["motivo_perdida"]))
        self._llenar_proformas((self.oportunidad or {}).get("proforma_id"))
        self.combo_proforma.currentIndexChanged.connect(self._proforma_elegida)

        botones = QHBoxLayout()
        if self.oportunidad:
            eliminar = QPushButton("Eliminar")
            eliminar.setProperty("class", "danger")
            eliminar.clicked.connect(self._eliminar)
            botones.addWidget(eliminar)
        botones.addStretch()
        cancelar = QPushButton("Cancelar")
        cancelar.setProperty("class", "secondary")
        cancelar.clicked.connect(self.reject)
        guardar = QPushButton("Guardar")
        guardar.clicked.connect(self._guardar)
        botones.addWidget(cancelar)
        botones.addWidget(guardar)
        layout.addLayout(botones)

    def _llenar_proformas(self, seleccionada: int | None = None) -> None:
        self.combo_proforma.blockSignals(True)
        self.combo_proforma.clear()
        self.combo_proforma.addItem("Sin proforma", None)
        if self.cliente_id:
            for p in self.service.proformas_del_cliente(self.cliente_id, seleccionada):
                texto = f"#{p['id']} · {fecha_corta(p['fecha'])} · {formatear_moneda(p['total'])}"
                if p["estado"] != "pendiente":
                    texto += f" ({p['estado']})"
                self.combo_proforma.addItem(texto, p)
        for i in range(self.combo_proforma.count()):
            dato = self.combo_proforma.itemData(i)
            if dato and dato["id"] == seleccionada:
                self.combo_proforma.setCurrentIndex(i)
        self.combo_proforma.blockSignals(False)

    def _proforma_elegida(self) -> None:
        p = self.combo_proforma.currentData()
        if p and not self.input_monto.value():
            self.input_monto.setValue(p["total"] or 0)

    def _elegir_cliente(self) -> None:
        cliente = elegir_cliente(self)
        if cliente:
            self.cliente_id = cliente.id
            self.label_cliente.setText(cliente.nombre)
            self._llenar_proformas()

    def _guardar(self) -> None:
        proforma = self.combo_proforma.currentData()
        proforma_id = proforma["id"] if proforma else None
        try:
            if self.oportunidad:
                self.service.actualizar_oportunidad(
                    self.oportunidad["id"], self.cliente_id, self.input_titulo.text(),
                    self.input_monto.value(), self.input_notas.toPlainText(), proforma_id)
            else:
                etapa = self.combo_etapa.currentData()
                if proforma_id and etapa in ("prospecto", "contactado"):
                    etapa = "cotizado"
                self.service.crear_oportunidad(
                    self.cliente_id, self.input_titulo.text(), self.input_monto.value(), etapa,
                    self.input_notas.toPlainText(), proforma_id, self.usuario)
        except CrmError as e:
            QMessageBox.warning(self, "Oportunidad", str(e))
            return
        self.accept()

    def _eliminar(self) -> None:
        if QMessageBox.question(self, "Eliminar oportunidad",
                                f"¿Eliminar «{self.oportunidad['titulo']}»?") == QMessageBox.Yes:
            self.service.eliminar_oportunidad(self.oportunidad["id"])
            self.accept()


# ------------------------------------------------------------------ Kanban ----

def _texto(texto: str, object_name: str = "") -> QLabel:
    """Etiqueta de una línea que no ensancha la tarjeta: si no cabe, se recorta
    (el texto completo queda en el tooltip)."""
    label = QLabel(texto)
    label.setToolTip(texto)
    label.setMinimumWidth(1)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    if object_name:
        label.setObjectName(object_name)
    return label


class _Tarjeta(QFrame):
    """Tarjeta de una oportunidad; se puede arrastrar a otra columna."""

    def __init__(self, pagina: "OportunidadesPage", o: dict):
        super().__init__()
        self.pagina = pagina
        self.o = o
        self._inicio_arrastre: QPoint | None = None
        self.setObjectName("erpCard")
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Arrastra la tarjeta a otra columna · doble clic para editar")
        # Nunca más baja que su contenido: si no caben, aparece la barra de desplazamiento.
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

        capa = QVBoxLayout(self)
        capa.setContentsMargins(12, 10, 12, 8)
        capa.setSpacing(3)

        titulo = _texto(o["titulo"])
        titulo.setStyleSheet("font-weight: 700;")
        capa.addWidget(titulo)
        cliente = _texto(o["cliente_nombre"], "pageSubtitle")
        capa.addWidget(cliente)
        monto = _texto(formatear_moneda(o["monto_estimado"], pagina.moneda))
        monto.setProperty("class", "cardValue")
        monto.setStyleSheet("font-size: 16px;")
        capa.addWidget(monto)

        detalle = []
        if o["etapa"] in ETAPAS_ABIERTAS:
            dias = o.get("dias_en_etapa") or 0
            detalle.append("Hoy en esta etapa" if dias <= 0 else f"{dias} día(s) en esta etapa")
        else:
            detalle.append(f"Cerrada el {fecha_corta(o.get('cerrado_en'))}")
        if o.get("proforma_id"):
            detalle.append(f"Proforma #{o['proforma_id']}")
        if o["etapa"] == "perdido" and o.get("motivo_perdida"):
            detalle.append(f"Motivo: {o['motivo_perdida']}")
        for linea in detalle:
            capa.addWidget(_texto(linea, "pageSubtitle"))

        botones = QHBoxLayout()
        botones.setSpacing(4)
        indice = _ORDEN.index(o["etapa"])
        if indice > 0:
            atras = QPushButton("<")
            atras.setProperty("class", "secondary")
            atras.setFixedSize(34, 28)
            atras.setStyleSheet(ESTILO_BOTON_COMPACTO)
            atras.setToolTip(f"Mover a {NOMBRE_ETAPA[_ORDEN[indice - 1]]}")
            atras.clicked.connect(lambda: pagina.mover(o, _ORDEN[indice - 1]))
            botones.addWidget(atras)
        mas = QPushButton("Más")
        mas.setProperty("class", "secondary")
        mas.setFixedHeight(28)
        mas.setStyleSheet(ESTILO_BOTON_COMPACTO)
        mas.clicked.connect(lambda: self._menu(mas))
        botones.addWidget(mas)
        botones.addStretch()
        if indice < len(_ORDEN) - 2:  # «Perdido» no es el siguiente paso de «Ganado»
            adelante = QPushButton(">")
            adelante.setFixedSize(34, 28)
            adelante.setStyleSheet(ESTILO_BOTON_COMPACTO)
            adelante.setToolTip(f"Mover a {NOMBRE_ETAPA[_ORDEN[indice + 1]]}")
            adelante.clicked.connect(lambda: pagina.mover(o, _ORDEN[indice + 1]))
            botones.addWidget(adelante)
        capa.addLayout(botones)

    def _menu(self, boton: QPushButton) -> None:
        menu = QMenu(self)
        menu.addAction("Editar", lambda: self.pagina.editar(self.o["id"]))
        menu.addAction("Abrir ficha del cliente", lambda: self.pagina.abrir_ficha(self.o["cliente_id"]))
        menu.addAction("Agendar seguimiento", lambda: self.pagina.agendar(self.o))
        menu.addSeparator()
        if self.o["etapa"] != "ganado":
            menu.addAction("Marcar como ganada", lambda: self.pagina.mover(self.o, "ganado"))
        if self.o["etapa"] != "perdido":
            menu.addAction("Marcar como perdida", lambda: self.pagina.mover(self.o, "perdido"))
        if self.o["etapa"] in ("ganado", "perdido"):
            menu.addAction("Reabrir", lambda: self.pagina.mover(self.o, "contactado"))
        menu.exec(boton.mapToGlobal(QPoint(0, boton.height())))

    def mouseDoubleClickEvent(self, event) -> None:
        self.pagina.editar(self.o["id"])

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._inicio_arrastre = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (self._inicio_arrastre is None or not (event.buttons() & Qt.LeftButton)
                or (event.position().toPoint() - self._inicio_arrastre).manhattanLength()
                < QApplication.startDragDistance()):
            return
        drag = QDrag(self)
        datos = QMimeData()
        datos.setData(_MIME, str(self.o["id"]).encode())
        drag.setMimeData(datos)
        drag.setPixmap(self.grab().scaledToWidth(min(self.width(), 220), Qt.SmoothTransformation))
        drag.setHotSpot(QPoint(20, 20))
        self._inicio_arrastre = None
        drag.exec(Qt.MoveAction)


class _Columna(QFrame):
    """Columna de una etapa; acepta tarjetas soltadas."""

    def __init__(self, pagina: "OportunidadesPage", etapa: str, nombre: str):
        super().__init__()
        self.pagina = pagina
        self.etapa = etapa
        self.setAcceptDrops(True)
        self.setObjectName("homeCard")
        self.setMinimumWidth(200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        capa = QVBoxLayout(self)
        capa.setContentsMargins(10, 12, 10, 10)
        capa.setSpacing(8)
        cabecera = QHBoxLayout()
        self.label_titulo = QLabel(nombre)
        self.label_titulo.setObjectName("cardHeading")
        self.label_total = QLabel("")
        self.label_total.setObjectName("pageSubtitle")
        cabecera.addWidget(self.label_titulo)
        cabecera.addStretch()
        cabecera.addWidget(self.label_total)
        capa.addLayout(cabecera)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        contenido = QWidget()
        self.lista = QVBoxLayout(contenido)
        self.lista.setContentsMargins(0, 0, 0, 0)
        self.lista.setSpacing(8)
        self.lista.addStretch()
        scroll.setWidget(contenido)
        capa.addWidget(scroll, 1)

    def poner(self, oportunidades: list[dict]) -> None:
        while self.lista.count() > 1:
            item = self.lista.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for o in oportunidades:
            self.lista.insertWidget(self.lista.count() - 1, _Tarjeta(self.pagina, o))
        total = sum(o["monto_estimado"] or 0 for o in oportunidades)
        self.label_total.setText(f"{len(oportunidades)} · {formatear_moneda(total, self.pagina.moneda)}")

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(_MIME):
            return
        oportunidad_id = int(bytes(event.mimeData().data(_MIME)).decode())
        event.acceptProposedAction()
        o = self.pagina.por_id.get(oportunidad_id)
        if o:
            self.pagina.mover(o, self.etapa)


class OportunidadesPage(QWidget):

    def __init__(self, usuario, parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.service = CrmService()
        self.config_service = ConfiguracionService()
        self.moneda = "S/"
        self.por_id: dict[int, dict] = {}
        # La ventana principal asigna aquí convertir(proforma) para cargarla en Ventas.
        self.convertir = None
        self._construir_ui()
        self.actualizar()

    def _construir_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        self.header = PageHeader("Oportunidades", "Embudo de ventas: arrastra cada tarjeta según avanza")
        btn_nueva = QPushButton("+ Nueva oportunidad")
        btn_nueva.clicked.connect(self.nueva)
        self.header.agregar_accion(btn_nueva)
        layout.addWidget(self.header)

        self.label_resumen = QLabel("")
        self.label_resumen.setObjectName("pageSubtitle")
        layout.addWidget(self.label_resumen)

        tablero = QWidget()
        fila = QHBoxLayout(tablero)
        fila.setContentsMargins(0, 0, 0, 0)
        fila.setSpacing(12)
        self.columnas: dict[str, _Columna] = {}
        for clave, nombre in ETAPAS:
            columna = _Columna(self, clave, nombre)
            self.columnas[clave] = columna
            fila.addWidget(columna, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(tablero)
        layout.addWidget(scroll, 1)

        ayuda = QLabel("En «Ganado» y «Perdido» se muestran las cerradas en los últimos 30 días.")
        ayuda.setObjectName("pageSubtitle")
        layout.addWidget(ayuda)

    def actualizar(self) -> None:
        self.moneda = self.config_service.obtener().get("moneda", "S/")
        try:
            self.service.sincronizar_con_proformas()
            oportunidades = self.service.listar_oportunidades()
            resumen = self.service.resumen_oportunidades()
        except Exception:
            logger.exception("No se pudieron cargar las oportunidades")
            self.label_resumen.setText("No se pudieron cargar las oportunidades.")
            return
        self.por_id = {o["id"]: o for o in oportunidades}
        for clave, columna in self.columnas.items():
            columna.poner([o for o in oportunidades if o["etapa"] == clave])

        partes = [
            f"En curso: {resumen['abiertas']} ({formatear_moneda(resumen['valor_abierto'], self.moneda)})",
            f"Ganadas este mes: {resumen['ganadas_mes']} ({formatear_moneda(resumen['valor_ganado_mes'], self.moneda)})",
            f"Perdidas este mes: {resumen['perdidas_mes']}",
        ]
        if resumen["tasa_cierre"] is not None:
            partes.append(f"Tasa de cierre del mes: {resumen['tasa_cierre']:.0f}%")
        self.label_resumen.setText("   ·   ".join(partes))

    # ------------------------------------------------------- Acciones ----

    def nueva(self) -> None:
        if OportunidadDialog(self.usuario, parent=self).exec():
            self.actualizar()

    def editar(self, oportunidad_id: int) -> None:
        if OportunidadDialog(self.usuario, oportunidad_id=oportunidad_id, parent=self).exec():
            self.actualizar()

    def abrir_ficha(self, cliente_id: int) -> None:
        from ui.crm.ficha_cliente import FichaClienteDialog
        dialogo = FichaClienteDialog(cliente_id, self.usuario, self, pestana="oportunidades")
        dialogo.exec()
        if dialogo.hubo_cambios:
            self.actualizar()

    def agendar(self, o: dict) -> None:
        dialogo = TareaDialog(self.usuario, o["cliente_id"], o["cliente_nombre"], oportunidad_id=o["id"],
                              titulo_sugerido=f"Seguimiento: {o['titulo']}", parent=self)
        if dialogo.exec():
            QMessageBox.information(self, "Seguimiento", "Seguimiento agendado.")

    def mover(self, o: dict, etapa: str) -> None:
        if etapa == o["etapa"]:
            return
        motivo = ""
        if etapa == "perdido":
            motivo, ok = QInputDialog.getText(
                self, "Oportunidad perdida", "¿Por qué se perdió? (precio, competencia, sin respuesta...)")
            if not ok:
                return
        try:
            self.service.mover_oportunidad(o["id"], etapa, motivo, self.usuario)
        except CrmError as e:
            QMessageBox.warning(self, "Oportunidad", str(e))
            return
        self.actualizar()
        if etapa == "ganado":
            self._ofrecer_cobro(o)

    def _ofrecer_cobro(self, o: dict) -> None:
        """Si la oportunidad tiene una proforma pendiente, ofrece cargarla en Ventas."""
        if not o.get("proforma_id") or o.get("proforma_estado") != "pendiente" or not self.convertir:
            return
        if QMessageBox.question(
                self, "Oportunidad ganada",
                f"La proforma #{o['proforma_id']} sigue pendiente. ¿Cargarla en Ventas para cobrarla?"
        ) != QMessageBox.Yes:
            return
        proforma = ProformaService().obtener(o["proforma_id"])
        if proforma:
            self.convertir(proforma)
