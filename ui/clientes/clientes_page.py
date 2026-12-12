"""Página de Clientes (CRM): lista con métricas, segmentos y etiquetas; ficha 360
de cada cliente; envío de cupones al grupo filtrado.

La lista se carga en un hilo aparte (Worker) para no congelar la ventana.
Los cambios no ocultan datos: se conservan las filas anteriores mientras
carga o si hay un error, y una etiqueta indica cuántos clientes se muestran.

Paginación: cada consulta trae como máximo TAMANO_PAGINA clientes. Al abrir
la página, buscar o cambiar de segmento se carga el primer lote; si hay más
resultados aparece "Cargar más" para traer el siguiente lote.
"""

from PySide6.QtCore import QTimer, QThreadPool, QDate, Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QHeaderView, QDialog, QFormLayout, QMessageBox, QComboBox, QCheckBox,
    QDateEdit, QPlainTextEdit,
)

from services.cliente_service import ClienteService, ClienteError
from services.configuracion_service import ConfiguracionService
from services.crm_service import CrmService, SEGMENTOS
from ui.crm.comunes import hace_dias, ver_ticket_venta, ESTILO_BOTON_COMPACTO, ALTO_FILA_BOTONES
from ui.widgets.page_header import PageHeader
from utils.validators import formatear_moneda
from utils.worker import Worker
from utils.logger import logger

TAMANO_PAGINA = 200

# El estilo de las tablas sale del tema (ui/estilos_erp.py).
ESTILO_TABLA = ""


class ClienteFormDialog(QDialog):

    def __init__(self, cliente=None, parent=None):
        super().__init__(parent)
        self.cliente_service = ClienteService()
        self.cliente = cliente
        self.cliente_id = cliente.id if cliente else None
        self.setWindowTitle("Editar cliente" if cliente else "Nuevo cliente")
        self.resize(420, 420)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.input_nombre = QLineEdit()
        self.input_telefono = QLineEdit()
        self.input_direccion = QLineEdit()
        self.input_email = QLineEdit()
        self.input_email.setPlaceholderText("Para enviarle boletas y cupones (opcional)")
        self.input_documento = QLineEdit()
        self.input_documento.setPlaceholderText("DNI o RUC (opcional)")

        fila_cumple = QHBoxLayout()
        self.check_cumple = QCheckBox("Registrar")
        self.input_cumple = QDateEdit(QDate(1990, 1, 1))
        self.input_cumple.setCalendarPopup(True)
        self.input_cumple.setDisplayFormat("dd/MM/yyyy")
        self.input_cumple.setEnabled(False)
        self.check_cumple.toggled.connect(self.input_cumple.setEnabled)
        fila_cumple.addWidget(self.check_cumple)
        fila_cumple.addWidget(self.input_cumple, 1)

        self.input_notas = QPlainTextEdit()
        self.input_notas.setPlaceholderText("Preferencias, talla, horario para llamar... (opcional)")
        self.input_notas.setFixedHeight(80)

        form.addRow("Nombre:", self.input_nombre)
        form.addRow("Documento (DNI/RUC):", self.input_documento)
        form.addRow("Teléfono:", self.input_telefono)
        form.addRow("Correo:", self.input_email)
        form.addRow("Dirección:", self.input_direccion)
        form.addRow("Cumpleaños:", fila_cumple)
        form.addRow("Notas:", self.input_notas)
        layout.addLayout(form)

        if cliente:
            self.input_nombre.setText(cliente.nombre)
            self.input_telefono.setText(cliente.telefono or "")
            self.input_direccion.setText(cliente.direccion or "")
            self.input_documento.setText(cliente.documento or "")
            self.input_email.setText(cliente.email or "")
            self.input_notas.setPlainText(getattr(cliente, "notas", None) or "")
            nacimiento = QDate.fromString(getattr(cliente, "fecha_nacimiento", None) or "", "yyyy-MM-dd")
            if nacimiento.isValid():
                self.check_cumple.setChecked(True)
                self.input_cumple.setDate(nacimiento)

        botones = QHBoxLayout()
        btn_cancelar = QPushButton("Cancelar")
        btn_cancelar.setProperty("class", "secondary")
        btn_cancelar.clicked.connect(self.reject)
        btn_guardar = QPushButton("Guardar")
        btn_guardar.clicked.connect(self._guardar)
        botones.addWidget(btn_cancelar)
        botones.addWidget(btn_guardar)
        layout.addLayout(botones)

    def _guardar(self) -> None:
        nacimiento = self.input_cumple.date().toString("yyyy-MM-dd") if self.check_cumple.isChecked() else ""
        notas = self.input_notas.toPlainText()
        try:
            if self.cliente:
                self.cliente_service.actualizar(
                    self.cliente.id, self.input_nombre.text(),
                    self.input_telefono.text(), self.input_direccion.text(),
                    self.input_documento.text(), email=self.input_email.text(),
                    fecha_nacimiento=nacimiento, notas=notas,
                )
            else:
                self.cliente_id = self.cliente_service.crear(
                    self.input_nombre.text(),
                    self.input_telefono.text(), self.input_direccion.text(),
                    self.input_documento.text(), email=self.input_email.text(),
                    fecha_nacimiento=nacimiento, notas=notas,
                )
        except ClienteError as e:
            QMessageBox.warning(self, "Error", str(e))
            return
        self.accept()


class ClientesPage(QWidget):

    ANCHO_COLUMNA_ACCIONES = 190
    COLUMNAS = ["Nombre", "Teléfono", "Etiquetas", "Compras", "Total comprado", "Última compra",
                "Seguimientos", "Acciones"]

    def __init__(self, usuario, parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.cliente_service = ClienteService()
        self.crm_service = CrmService()
        self.config_service = ConfiguracionService()
        self.moneda = "S/"

        # Cada consulta lleva un número. Solo se aplica la respuesta de la
        # consulta con el número más alto (la más reciente).
        self._numero_consulta = 0
        self._items: list = []
        self._hay_mas = False

        # Debounce: espera 300ms sin escribir antes de consultar.
        self._timer_busqueda = QTimer(self)
        self._timer_busqueda.setSingleShot(True)
        self._timer_busqueda.setInterval(300)
        self._timer_busqueda.timeout.connect(self._recargar_lista)

        self._construir_ui()
        self.actualizar()

    def _construir_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        self.header = PageHeader("Clientes", "Conoce a tus clientes, segméntalos y haz seguimiento")
        btn_etiquetas = QPushButton("Etiquetas")
        btn_etiquetas.setProperty("class", "secondary")
        btn_etiquetas.clicked.connect(self._gestionar_etiquetas)
        self.header.agregar_accion(btn_etiquetas)
        btn_cupon = QPushButton("Enviar cupón al grupo")
        btn_cupon.setProperty("class", "secondary")
        btn_cupon.setToolTip("Envía un cupón por correo a los clientes que se ven con el filtro actual")
        btn_cupon.clicked.connect(self._enviar_cupon_grupo)
        self.header.agregar_accion(btn_cupon)
        btn_nuevo = QPushButton("+ Nuevo cliente")
        btn_nuevo.clicked.connect(self._nuevo_cliente)
        self.header.agregar_accion(btn_nuevo)
        layout.addWidget(self.header)

        filtros = QHBoxLayout()
        self.input_busqueda = QLineEdit()
        self.input_busqueda.setPlaceholderText("Buscar por nombre, teléfono, documento o correo...")
        self.input_busqueda.setMinimumWidth(240)
        self.input_busqueda.textChanged.connect(lambda: self._timer_busqueda.start())
        filtros.addWidget(self.input_busqueda, 2)

        self.combo_segmento = QComboBox()
        for clave, nombre in SEGMENTOS:
            self.combo_segmento.addItem(nombre, clave)
        self.combo_segmento.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_segmento.setMinimumContentsLength(18)
        self.combo_segmento.currentIndexChanged.connect(self._recargar_lista)
        filtros.addWidget(self.combo_segmento, 1)

        self.combo_etiqueta = QComboBox()
        self.combo_etiqueta.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_etiqueta.setMinimumContentsLength(14)
        self.combo_etiqueta.currentIndexChanged.connect(self._recargar_lista)
        filtros.addWidget(self.combo_etiqueta, 1)
        layout.addLayout(filtros)

        self.tabla = QTableWidget(0, len(self.COLUMNAS))
        self.tabla.setHorizontalHeaderLabels(self.COLUMNAS)
        header = self.tabla.horizontalHeader()
        for i in range(len(self.COLUMNAS)):
            header.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(len(self.COLUMNAS) - 1, QHeaderView.Fixed)
        self.tabla.setColumnWidth(len(self.COLUMNAS) - 1, self.ANCHO_COLUMNA_ACCIONES)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tabla.setSelectionBehavior(QTableWidget.SelectRows)
        self.tabla.setAlternatingRowColors(True)
        self.tabla.setStyleSheet(ESTILO_TABLA)
        self.tabla.cellDoubleClicked.connect(self._doble_clic)
        layout.addWidget(self.tabla)

        self.btn_cargar_mas = QPushButton("Cargar más")
        self.btn_cargar_mas.setProperty("class", "secondary")
        self.btn_cargar_mas.clicked.connect(lambda: self._cargar(modo="append"))
        self.btn_cargar_mas.setVisible(False)
        layout.addWidget(self.btn_cargar_mas)

        self.label_estado = QLabel("")
        self.label_estado.setStyleSheet("color: #6b7280; font-size: 12px;")
        layout.addWidget(self.label_estado)

    # ------------------------------------------------------ Carga ----

    def _llenar_combo_etiquetas(self) -> None:
        actual = self.combo_etiqueta.currentData()
        self.combo_etiqueta.blockSignals(True)
        self.combo_etiqueta.clear()
        self.combo_etiqueta.addItem("Todas las etiquetas", None)
        try:
            etiquetas = self.crm_service.listar_etiquetas()
        except Exception:
            logger.exception("No se pudieron cargar las etiquetas")
            etiquetas = []
        for e in etiquetas:
            self.combo_etiqueta.addItem(f"{e['nombre']} ({e['clientes']})", e["id"])
        indice = self.combo_etiqueta.findData(actual)
        self.combo_etiqueta.setCurrentIndex(indice if indice >= 0 else 0)
        self.combo_etiqueta.blockSignals(False)

    def actualizar(self) -> None:
        """Al entrar a la pantalla: refresca etiquetas y recarga la lista."""
        self.moneda = self.config_service.obtener().get("moneda", "S/")
        self._llenar_combo_etiquetas()
        self._recargar_lista()

    def _recargar_lista(self) -> None:
        self._items = []
        self._hay_mas = False
        self.btn_cargar_mas.setVisible(False)
        self._cargar(modo="reset")

    def _filtros(self) -> tuple:
        return (self.input_busqueda.text(), self.combo_segmento.currentData() or "todos",
                self.combo_etiqueta.currentData())

    def _cargar(self, modo: str) -> None:
        self._numero_consulta += 1
        numero = self._numero_consulta
        texto, segmento, etiqueta_id = self._filtros()
        offset = 0 if modo == "reset" else len(self._items)

        self.btn_cargar_mas.setEnabled(False)
        if modo == "reset":
            self.label_estado.setStyleSheet("color: #6b7280; font-size: 12px;")
            self.label_estado.setText("Cargando...")
        else:
            self.label_estado.setText(f"Cargando más... (mostrando {len(self._items)})")

        # Se pide un cliente extra solo para saber si hay más resultados.
        worker = Worker(self.crm_service.listar_clientes, texto, segmento, etiqueta_id,
                        TAMANO_PAGINA + 1, offset)
        worker.signals.finished.connect(
            lambda clientes, n=numero, t=texto, m=modo: self._on_clientes_listos(n, t, clientes, m))
        worker.signals.error.connect(lambda mensaje, n=numero: self._on_error_carga(n, mensaje))
        QThreadPool.globalInstance().start(worker)

    def _on_error_carga(self, numero: int, mensaje: str) -> None:
        if numero != self._numero_consulta:
            return
        logger.error("Error cargando clientes: %s", mensaje)
        self.btn_cargar_mas.setEnabled(True)
        self.label_estado.setStyleSheet("color: #ef4444; font-size: 12px; font-weight: 600;")
        self.label_estado.setText(
            "No se pudo cargar la lista de clientes. Los datos mostrados pueden estar desactualizados.")

    def _on_clientes_listos(self, numero: int, texto: str, clientes, modo: str) -> None:
        if numero != self._numero_consulta:
            return
        self._hay_mas = len(clientes) > TAMANO_PAGINA
        nuevos = clientes[:TAMANO_PAGINA]
        if modo == "reset":
            self._items = nuevos
            fila_inicial = 0
        else:
            fila_inicial = len(self._items)
            self._items.extend(nuevos)

        self.tabla.setUpdatesEnabled(False)
        try:
            self.tabla.setRowCount(len(self._items))
            for i, c in enumerate(nuevos):
                self._llenar_fila(fila_inicial + i, c)
        finally:
            self.tabla.setUpdatesEnabled(True)

        self.btn_cargar_mas.setVisible(self._hay_mas)
        self.btn_cargar_mas.setEnabled(True)
        if self._items:
            texto_estado = f"Mostrando {len(self._items)} cliente(s)"
            if self._hay_mas:
                texto_estado += " — hay más resultados, usa \"Cargar más\""
            texto_estado += ". Doble clic en un cliente para abrir su ficha."
            self.label_estado.setText(texto_estado)
        elif texto.strip():
            self.label_estado.setText(f"Sin resultados para '{texto}'")
        else:
            self.label_estado.setText("No hay clientes en este grupo")

    def _llenar_fila(self, fila: int, c: dict) -> None:
        def celda(texto, alinear_derecha=False):
            item = QTableWidgetItem(texto)
            if alinear_derecha:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            return item

        self.tabla.setItem(fila, 0, celda(c["nombre"]))
        self.tabla.setItem(fila, 1, celda(c.get("telefono") or "-"))
        self.tabla.setItem(fila, 2, celda(c.get("etiquetas") or ""))
        self.tabla.setItem(fila, 3, celda(str(c["n_compras"]), True))
        self.tabla.setItem(fila, 4, celda(formatear_moneda(c["total_gastado"], self.moneda), True))
        self.tabla.setItem(fila, 5, celda(hace_dias(c.get("ultima_compra")) if c["n_compras"] else "Sin compras"))
        pendientes = c.get("tareas_pendientes") or 0
        self.tabla.setItem(fila, 6, celda(f"{pendientes} pendiente(s)" if pendientes else "-"))

        widget_acciones = QWidget()
        layout_acciones = QHBoxLayout(widget_acciones)
        layout_acciones.setContentsMargins(2, 0, 2, 0)
        layout_acciones.setSpacing(8)
        btn_ficha = QPushButton("Ficha")
        btn_ficha.setStyleSheet(ESTILO_BOTON_COMPACTO)
        btn_ficha.clicked.connect(lambda _, cid=c["id"]: self.abrir_ficha(cid))
        btn_editar = QPushButton("Editar")
        btn_editar.setProperty("class", "secondary")
        btn_editar.setStyleSheet(ESTILO_BOTON_COMPACTO)
        btn_editar.clicked.connect(lambda _, cid=c["id"]: self._editar_cliente(cid))
        layout_acciones.addWidget(btn_ficha)
        layout_acciones.addWidget(btn_editar)
        self.tabla.setRowHeight(fila, ALTO_FILA_BOTONES)
        self.tabla.setCellWidget(fila, len(self.COLUMNAS) - 1, widget_acciones)

    # ---------------------------------------------------- Acciones ----

    def _doble_clic(self, fila: int, _columna: int) -> None:
        if 0 <= fila < len(self._items):
            self.abrir_ficha(self._items[fila]["id"])

    def abrir_ficha(self, cliente_id: int, pestana: str = "") -> None:
        from ui.crm.ficha_cliente import FichaClienteDialog
        dialogo = FichaClienteDialog(cliente_id, self.usuario, self, pestana=pestana)
        dialogo.exec()
        if dialogo.hubo_cambios:
            self.actualizar()

    def _nuevo_cliente(self) -> None:
        dialogo = ClienteFormDialog(parent=self)
        if dialogo.exec():
            self.actualizar()
            if dialogo.cliente_id and QMessageBox.question(
                    self, "Cliente creado", "¿Abrir la ficha del cliente para agregar etiquetas o un seguimiento?"
            ) == QMessageBox.Yes:
                self.abrir_ficha(dialogo.cliente_id)

    def _editar_cliente(self, cliente_id: int) -> None:
        cliente = self.cliente_service.obtener_por_id(cliente_id)
        if cliente and ClienteFormDialog(cliente=cliente, parent=self).exec():
            self.actualizar()

    def _gestionar_etiquetas(self) -> None:
        from ui.crm.etiquetas import GestionEtiquetasDialog
        GestionEtiquetasDialog(self).exec()
        self.actualizar()

    def _enviar_cupon_grupo(self) -> None:
        from ui.crm.envio_cupones import EnviarCuponDialog
        texto, segmento, etiqueta_id = self._filtros()
        try:
            clientes = self.crm_service.listar_clientes(texto, segmento, etiqueta_id)
        except Exception:
            logger.exception("No se pudo armar la lista de destinatarios")
            QMessageBox.warning(self, "Cupón", "No se pudo armar la lista de destinatarios.")
            return
        grupo = self.combo_segmento.currentText()
        if etiqueta_id:
            grupo += f" · {self.combo_etiqueta.currentText()}"
        dialogo = EnviarCuponDialog(clientes, self.usuario, self, titulo_grupo=f"Grupo: {grupo}")
        dialogo.exec()

    # Compatibilidad: otras pantallas pueden seguir abriendo un ticket desde aquí.
    def _ver_ticket(self, venta_id: int, es_copia: bool = False) -> None:
        ver_ticket_venta(self, venta_id, es_copia)
