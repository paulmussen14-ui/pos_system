"""Panel de "Ajuste manual" de Inventario.

A la izquierda se ve la lista completa de productos con su stock actual (con
buscador, como en Compras). A la derecha se elige qué hacer con el producto
seleccionado: agregar stock, descontar stock o actualizar (fijar) el stock, y se
ve en vivo cuál será el nuevo stock antes de aplicar el ajuste.
"""

from PySide6.QtCore import QLocale, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from services.inventario_service import InventarioError, InventarioService
from ui.tokens import ESPACIO_SM
from ui.widgets.card import Card
from ui.widgets.tabla_erp import colorear_stock, configurar_tabla_erp, item_derecha
from utils.tablas import carga_rapida

_LOCALE_PUNTO = QLocale(QLocale.English, QLocale.UnitedStates)

AGREGAR, DESCONTAR, ACTUALIZAR = "agregar", "descontar", "actualizar"


class AjusteManualPanel(QWidget):
    """Lista de productos + formulario de ajuste. La escritura se hace en el hilo principal."""

    ajuste_aplicado = Signal()

    def __init__(self, usuario, tema: str = "claro", parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.inventario_service = InventarioService()
        self._tema = tema
        self._productos: list = []
        self._producto = None          # producto seleccionado (objeto del modelo)
        self._modo = AGREGAR
        self._reiniciar_pendiente = False

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._llenar_tabla)

        self._construir_ui()
        self._actualizar_formulario()

    # ------------------------------------------------------------ UI ----
    def _construir_ui(self) -> None:
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, ESPACIO_SM, 0, 0)

        divisor = QSplitter(Qt.Horizontal)
        divisor.setChildrenCollapsible(False)
        divisor.addWidget(self._panel_productos())
        divisor.addWidget(self._panel_ajuste())
        divisor.setStretchFactor(0, 6)
        divisor.setStretchFactor(1, 4)
        divisor.setSizes([700, 460])
        raiz.addWidget(divisor, 1)

    def _panel_productos(self) -> QWidget:
        tarjeta = Card("Productos")
        self.input_busqueda = QLineEdit()
        self.input_busqueda.setPlaceholderText("Buscar producto o categoría...")
        self.input_busqueda.setClearButtonEnabled(True)
        self.input_busqueda.textChanged.connect(lambda _: self._debounce.start())
        tarjeta.cuerpo.addWidget(self.input_busqueda)

        self.tabla = QTableWidget(0, 3)
        self.tabla.setHorizontalHeaderLabels(["Categoría", "Producto", "Stock actual"])
        cab = self.tabla.horizontalHeader()
        cab.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tabla.setColumnWidth(0, 150)
        cab.setSectionResizeMode(1, QHeaderView.Stretch)
        cab.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        configurar_tabla_erp(self.tabla, derecha=(2,), altura_fila=40)
        self.tabla.itemSelectionChanged.connect(self._on_seleccion)
        tarjeta.cuerpo.addWidget(self.tabla, 1)

        self.lbl_conteo = QLabel("")
        self.lbl_conteo.setProperty("class", "ayuda")
        tarjeta.cuerpo.addWidget(self.lbl_conteo)
        return tarjeta

    def _panel_ajuste(self) -> QWidget:
        tarjeta = Card("Ajuste de stock")

        self.lbl_producto = QLabel()
        self.lbl_producto.setWordWrap(True)
        self.lbl_producto.setObjectName("ajusteProducto")
        tarjeta.cuerpo.addWidget(self.lbl_producto)

        self.lbl_stock_actual = QLabel()
        self.lbl_stock_actual.setObjectName("ajusteStockActual")
        tarjeta.cuerpo.addWidget(self.lbl_stock_actual)

        # --- Qué quiero hacer ---
        fila_modos = QHBoxLayout()
        fila_modos.setSpacing(ESPACIO_SM)
        self.grupo_modos = QButtonGroup(self)
        self.grupo_modos.setExclusive(True)
        self._botones_modo = {}
        for modo, texto in ((AGREGAR, "Agregar stock"), (DESCONTAR, "Descontar stock"),
                            (ACTUALIZAR, "Actualizar stock")):
            boton = QPushButton(texto)
            boton.setObjectName("chipCategoria")   # mismo estilo de botones tipo "chip" que Compras/Ventas
            boton.setCheckable(True)
            boton.setCursor(Qt.PointingHandCursor)
            boton.setChecked(modo == self._modo)
            boton.clicked.connect(lambda _=False, m=modo: self._cambiar_modo(m))
            self.grupo_modos.addButton(boton)
            self._botones_modo[modo] = boton
            fila_modos.addWidget(boton)
        tarjeta.cuerpo.addLayout(fila_modos)

        # --- Cantidad ---
        self.lbl_cantidad = QLabel()
        self.lbl_cantidad.setObjectName("ajusteEtiqueta")
        tarjeta.cuerpo.addWidget(self.lbl_cantidad)
        self.input_cantidad = QDoubleSpinBox()
        self.input_cantidad.setLocale(_LOCALE_PUNTO)   # siempre punto decimal
        self.input_cantidad.setDecimals(2)
        self.input_cantidad.setMaximum(999999)
        self.input_cantidad.valueChanged.connect(self._actualizar_nuevo_stock)
        tarjeta.cuerpo.addWidget(self.input_cantidad)

        # --- Resultado ---
        self.lbl_nuevo_stock = QLabel()
        self.lbl_nuevo_stock.setObjectName("ajusteNuevoStock")
        tarjeta.cuerpo.addWidget(self.lbl_nuevo_stock)

        self.input_motivo = QLineEdit()
        self.input_motivo.setPlaceholderText("Motivo del ajuste (ej. conteo físico)")
        tarjeta.cuerpo.addWidget(self.input_motivo)

        self.btn_aplicar = QPushButton("Aplicar ajuste")
        self.btn_aplicar.setProperty("class", "success")
        self.btn_aplicar.clicked.connect(self._aplicar)
        tarjeta.cuerpo.addWidget(self.btn_aplicar)

        tarjeta.cuerpo.addStretch()
        return tarjeta

    # ----------------------------------------------------- Productos ----
    def cargar_productos(self, productos: list) -> None:
        """Recibe la lista completa de productos (ya leída fuera del hilo principal)."""
        self._productos = list(productos)
        self._llenar_tabla()

    def _llenar_tabla(self) -> None:
        texto = self.input_busqueda.text().strip().lower()
        seleccionado_id = self._producto.id if self._producto else None
        visibles = [
            p for p in self._productos
            if not texto or texto in p.nombre.lower()
            or texto in (getattr(p, "categoria_nombre", None) or "").lower()
        ]

        self.tabla.blockSignals(True)
        fila_a_elegir = -1
        with carga_rapida(self.tabla):
            self.tabla.setRowCount(len(visibles))
            for fila, p in enumerate(visibles):
                categoria = QTableWidgetItem((getattr(p, "categoria_nombre", None) or "").strip() or "Sin categoría")
                categoria.setData(Qt.UserRole, p.id)
                self.tabla.setItem(fila, 0, categoria)
                nombre = QTableWidgetItem(p.nombre)
                nombre.setToolTip(p.nombre)
                self.tabla.setItem(fila, 1, nombre)
                stock = item_derecha(f"{p.stock_actual:g} {p.unidad_medida}".strip())
                colorear_stock(stock, p.agotado, p.stock_bajo, self._tema)
                self.tabla.setItem(fila, 2, stock)
                if p.id == seleccionado_id:
                    fila_a_elegir = fila
        if fila_a_elegir >= 0:
            self.tabla.selectRow(fila_a_elegir)
        self.tabla.blockSignals(False)

        # Si el producto elegido se refrescó (o ya no aparece en el filtro), se sincroniza el formulario.
        if seleccionado_id is not None:
            actual = next((p for p in self._productos if p.id == seleccionado_id), None)
            self._producto = actual
            if self._reiniciar_pendiente:   # recién se aplicó un ajuste: stock y cantidad nuevos
                self._reiniciar_pendiente = False
                self._reiniciar_cantidad()
            self._actualizar_formulario()
        self.lbl_conteo.setText(f"{len(visibles)} producto(s)" if visibles else "Sin resultados")

    def _on_seleccion(self) -> None:
        filas = self.tabla.selectionModel().selectedRows()
        if not filas:
            return
        producto_id = self.tabla.item(filas[0].row(), 0).data(Qt.UserRole)
        self._producto = next((p for p in self._productos if p.id == producto_id), None)
        self._reiniciar_cantidad()
        self._actualizar_formulario()
        self.input_cantidad.setFocus()
        self.input_cantidad.selectAll()

    # ------------------------------------------------------ Formulario ----
    def _cambiar_modo(self, modo: str) -> None:
        self._modo = modo
        self._reiniciar_cantidad()
        self._actualizar_formulario()

    def _reiniciar_cantidad(self) -> None:
        """En 'Actualizar' arranca con el stock actual; en los otros, en cero."""
        self.input_cantidad.blockSignals(True)
        if self._modo == ACTUALIZAR and self._producto is not None:
            self.input_cantidad.setValue(float(self._producto.stock_actual))
        else:
            self.input_cantidad.setValue(0)
        self.input_cantidad.blockSignals(False)

    def _nuevo_stock(self) -> float | None:
        if self._producto is None:
            return None
        actual = float(self._producto.stock_actual)
        cantidad = self.input_cantidad.value()
        if self._modo == AGREGAR:
            return actual + cantidad
        if self._modo == DESCONTAR:
            return actual - cantidad
        return cantidad

    def _actualizar_formulario(self) -> None:
        elegido = self._producto is not None
        for w in (self.input_cantidad, self.input_motivo, self.btn_aplicar, *self._botones_modo.values()):
            w.setEnabled(elegido)

        if elegido:
            unidad = (self._producto.unidad_medida or "").strip()
            self.lbl_producto.setText(self._producto.nombre)
            self.lbl_stock_actual.setText(f"Stock actual: {self._producto.stock_actual:g} {unidad}".strip())
        else:
            self.lbl_producto.setText("Elige un producto de la lista")
            self.lbl_stock_actual.setText("")

        self.lbl_cantidad.setText({
            AGREGAR: "Cantidad a agregar:",
            DESCONTAR: "Cantidad a descontar:",
            ACTUALIZAR: "Stock correcto (conteo real):",
        }[self._modo])
        self._actualizar_nuevo_stock()

    def _actualizar_nuevo_stock(self) -> None:
        nuevo = self._nuevo_stock()
        if nuevo is None:
            self.lbl_nuevo_stock.setText("Nuevo stock: —")
            self._marcar_negativo(False)
            return
        unidad = (self._producto.unidad_medida or "").strip()
        self.lbl_nuevo_stock.setText(f"Nuevo stock: {nuevo:g} {unidad}".strip())
        self._marcar_negativo(nuevo < 0)

    def _marcar_negativo(self, negativo: bool) -> None:
        """Pone el nuevo stock en rojo (propiedad leída por la capa de estilos)."""
        self.lbl_nuevo_stock.setProperty("negativo", negativo)
        self.lbl_nuevo_stock.style().unpolish(self.lbl_nuevo_stock)
        self.lbl_nuevo_stock.style().polish(self.lbl_nuevo_stock)

    # --------------------------------------------------------- Aplicar ----
    def _aplicar(self) -> None:
        if self._producto is None:
            QMessageBox.warning(self, "Producto", "Elige un producto de la lista.")
            return
        nuevo = self._nuevo_stock()
        if nuevo is None or nuevo < 0:
            QMessageBox.warning(self, "Stock", "No puedes descontar más de lo que hay en stock.")
            return
        if self._modo != ACTUALIZAR and self.input_cantidad.value() <= 0:
            QMessageBox.warning(self, "Cantidad", "Ingresa una cantidad mayor a cero.")
            return
        try:
            self.inventario_service.ajustar_stock(
                self._producto.id, nuevo, self.input_motivo.text(), self.usuario.id
            )
        except InventarioError as e:
            QMessageBox.warning(self, "Error", str(e))
            return

        QMessageBox.information(self, "Ajuste aplicado", "El stock fue actualizado correctamente.")
        self.input_motivo.clear()
        self._reiniciar_pendiente = True
        self.ajuste_aplicado.emit()   # la página recarga los productos y movimientos
