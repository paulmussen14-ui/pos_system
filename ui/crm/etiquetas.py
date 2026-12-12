"""Diálogos de etiquetas: asignarlas a un cliente y administrar el catálogo."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap, QIcon
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QMessageBox,
)

from services.crm_service import CrmService, CrmError


def _icono_color(color: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


class _BaseEtiquetas(QDialog):

    def __init__(self, titulo: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(titulo)
        self.resize(380, 440)
        self.service = CrmService()

        self.layout_raiz = QVBoxLayout(self)
        self.lista = QListWidget()
        self.layout_raiz.addWidget(self.lista, 1)

        fila = QHBoxLayout()
        self.input_nueva = QLineEdit()
        self.input_nueva.setPlaceholderText("Nueva etiqueta (ej. VIP, Mayorista)")
        self.input_nueva.returnPressed.connect(self._crear)
        btn_crear = QPushButton("+ Crear")
        btn_crear.setProperty("class", "secondary")
        btn_crear.clicked.connect(self._crear)
        fila.addWidget(self.input_nueva, 1)
        fila.addWidget(btn_crear)
        self.layout_raiz.addLayout(fila)

    def _crear(self) -> None:
        try:
            nuevo_id = self.service.crear_etiqueta(self.input_nueva.text())
        except CrmError as e:
            QMessageBox.warning(self, "Etiqueta", str(e))
            return
        self.input_nueva.clear()
        self._cargar(marcar_id=nuevo_id)

    def _cargar(self, marcar_id: int | None = None) -> None:
        raise NotImplementedError


class EtiquetasClienteDialog(_BaseEtiquetas):
    """Marca qué etiquetas tiene un cliente."""

    def __init__(self, cliente_id: int, cliente_nombre: str, parent=None):
        super().__init__(f"Etiquetas de {cliente_nombre}", parent)
        self.cliente_id = cliente_id
        self._marcadas = {e["id"] for e in self.service.etiquetas_de(cliente_id)}
        self._cargar()

        botones = QHBoxLayout()
        botones.addStretch()
        cancelar = QPushButton("Cancelar")
        cancelar.setProperty("class", "secondary")
        cancelar.clicked.connect(self.reject)
        guardar = QPushButton("Guardar")
        guardar.clicked.connect(self._guardar)
        botones.addWidget(cancelar)
        botones.addWidget(guardar)
        self.layout_raiz.addLayout(botones)

    def _cargar(self, marcar_id: int | None = None) -> None:
        # Conserva lo que el usuario ya marcó antes de recargar.
        for i in range(self.lista.count()):
            item = self.lista.item(i)
            eid = item.data(Qt.UserRole)
            if item.checkState() == Qt.Checked:
                self._marcadas.add(eid)
            else:
                self._marcadas.discard(eid)
        if marcar_id:
            self._marcadas.add(marcar_id)
        self.lista.clear()
        for e in self.service.listar_etiquetas():
            item = QListWidgetItem(_icono_color(e["color"]), e["nombre"])
            item.setData(Qt.UserRole, e["id"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if e["id"] in self._marcadas else Qt.Unchecked)
            self.lista.addItem(item)
        if not self.lista.count():
            self.lista.addItem(QListWidgetItem("Aún no hay etiquetas: crea la primera abajo."))

    def _guardar(self) -> None:
        ids = [self.lista.item(i).data(Qt.UserRole) for i in range(self.lista.count())
               if self.lista.item(i).data(Qt.UserRole) and self.lista.item(i).checkState() == Qt.Checked]
        self.service.asignar_etiquetas(self.cliente_id, ids)
        self.accept()


class GestionEtiquetasDialog(_BaseEtiquetas):
    """Crea y elimina etiquetas del catálogo."""

    def __init__(self, parent=None):
        super().__init__("Etiquetas de clientes", parent)
        ayuda = QLabel("Las etiquetas sirven para agrupar clientes y filtrarlos en la lista.")
        ayuda.setWordWrap(True)
        ayuda.setObjectName("pageSubtitle")
        self.layout_raiz.insertWidget(0, ayuda)
        self._cargar()

        botones = QHBoxLayout()
        eliminar = QPushButton("Eliminar seleccionada")
        eliminar.setProperty("class", "danger")
        eliminar.clicked.connect(self._eliminar)
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(self.accept)
        botones.addWidget(eliminar)
        botones.addStretch()
        botones.addWidget(cerrar)
        self.layout_raiz.addLayout(botones)

    def _cargar(self, marcar_id: int | None = None) -> None:
        self.lista.clear()
        for e in self.service.listar_etiquetas():
            item = QListWidgetItem(_icono_color(e["color"]), f"{e['nombre']}   ({e['clientes']} cliente(s))")
            item.setData(Qt.UserRole, e)
            self.lista.addItem(item)

    def _eliminar(self) -> None:
        item = self.lista.currentItem()
        if not item or not item.data(Qt.UserRole):
            return
        e = item.data(Qt.UserRole)
        if QMessageBox.question(
                self, "Eliminar etiqueta",
                f"¿Eliminar la etiqueta «{e['nombre']}»? Se quitará de {e['clientes']} cliente(s); "
                "los clientes no se borran.") != QMessageBox.Yes:
            return
        self.service.eliminar_etiqueta(e["id"])
        self._cargar()
