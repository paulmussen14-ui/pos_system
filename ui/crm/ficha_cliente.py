"""Ficha 360 del cliente: métricas, actividad, seguimientos, oportunidades,
compras, productos favoritos y datos.

Tras exec(), `hubo_cambios` indica si la pantalla que la abrió debe recargar.
"""

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTabWidget, QWidget, QComboBox,
    QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QGridLayout, QFrame,
)

from services.configuracion_service import ConfiguracionService
from services.crm_service import CrmService, CrmError, TIPOS_INTERACCION, NOMBRE_TIPO, NOMBRE_ETAPA
from ui.crm.comunes import (
    fecha_corta, fecha_hora, hace_dias, texto_vence, fila_chips, abrir_whatsapp, TareaDialog,
    ver_ticket_venta, ESTILO_BOTON_COMPACTO, ALTO_FILA_BOTONES,
)
from utils.validators import formatear_moneda

# Tipos que se pueden registrar a mano (seguimiento/oportunidad los genera el sistema).
_TIPOS_MANUALES = [t for t in TIPOS_INTERACCION if t[0] not in ("seguimiento", "oportunidad")]


def _tabla(columnas: list[str], estirar: int = 0, ancho_botones: int = 0) -> QTableWidget:
    """Tabla de solo lectura. ancho_botones: ancho fijo de la última columna (la de botones)."""
    tabla = QTableWidget(0, len(columnas))
    tabla.setHorizontalHeaderLabels(columnas)
    header = tabla.horizontalHeader()
    for i in range(len(columnas)):
        header.setSectionResizeMode(i, QHeaderView.Stretch if i == estirar else QHeaderView.ResizeToContents)
    if ancho_botones:
        header.setSectionResizeMode(len(columnas) - 1, QHeaderView.Fixed)
        tabla.setColumnWidth(len(columnas) - 1, ancho_botones)
    tabla.verticalHeader().setVisible(False)
    tabla.setEditTriggers(QTableWidget.NoEditTriggers)
    tabla.setSelectionBehavior(QTableWidget.SelectRows)
    tabla.setAlternatingRowColors(True)
    return tabla


def _celda_botones(botones: list[tuple]) -> QWidget:
    contenedor = QWidget()
    fila = QHBoxLayout(contenedor)
    fila.setContentsMargins(2, 0, 2, 0)
    fila.setSpacing(6)
    for texto, accion, clase in botones:
        b = QPushButton(texto)
        b.setProperty("class", clase)
        b.setStyleSheet(ESTILO_BOTON_COMPACTO)
        b.clicked.connect(accion)
        fila.addWidget(b)
    return contenedor


def _kpi(titulo: str) -> tuple[QFrame, QLabel, QLabel]:
    tarjeta = QFrame()
    tarjeta.setObjectName("erpCard")
    capa = QVBoxLayout(tarjeta)
    capa.setContentsMargins(14, 10, 14, 10)
    capa.setSpacing(2)
    label_titulo = QLabel(titulo)
    label_titulo.setProperty("class", "cardTitle")
    valor = QLabel("-")
    valor.setProperty("class", "cardValue")
    sub = QLabel("")
    sub.setObjectName("pageSubtitle")
    capa.addWidget(label_titulo)
    capa.addWidget(valor)
    capa.addWidget(sub)
    return tarjeta, valor, sub


class FichaClienteDialog(QDialog):

    def __init__(self, cliente_id: int, usuario, parent=None, pestana: str = ""):
        super().__init__(parent)
        self.cliente_id = cliente_id
        self.usuario = usuario
        self.service = CrmService()
        self.moneda = ConfiguracionService().obtener().get("moneda", "S/")
        self.hubo_cambios = False
        self.datos = None

        self.setWindowTitle("Ficha del cliente")
        self.resize(980, 680)
        self._construir_ui()
        self._recargar()
        indices = {"actividad": 0, "seguimientos": 1, "oportunidades": 2, "compras": 3}
        self.tabs.setCurrentIndex(indices.get(pestana, 0))

    # ------------------------------------------------------------- UI ----

    def _construir_ui(self) -> None:
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(20, 18, 20, 16)
        raiz.setSpacing(12)

        cabecera = QHBoxLayout()
        textos = QVBoxLayout()
        textos.setSpacing(4)
        self.label_nombre = QLabel()
        self.label_nombre.setObjectName("pageTitle")
        self.label_contacto = QLabel()
        self.label_contacto.setObjectName("pageSubtitle")
        self.label_contacto.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.contenedor_chips = QHBoxLayout()
        self.contenedor_chips.setContentsMargins(0, 0, 0, 0)
        textos.addWidget(self.label_nombre)
        textos.addWidget(self.label_contacto)
        textos.addLayout(self.contenedor_chips)
        cabecera.addLayout(textos, 1)

        for texto, accion in (("WhatsApp", self._whatsapp), ("Etiquetas", self._etiquetas),
                              ("Enviar cupón", self._enviar_cupon), ("Editar", self._editar)):
            b = QPushButton(texto)
            b.setProperty("class", "secondary")
            b.clicked.connect(accion)
            cabecera.addWidget(b, 0, Qt.AlignTop)
        raiz.addLayout(cabecera)

        grilla = QGridLayout()
        grilla.setHorizontalSpacing(12)
        t1, self.kpi_total, self.kpi_total_sub = _kpi("Total comprado")
        t2, self.kpi_compras, self.kpi_compras_sub = _kpi("Compras")
        t3, self.kpi_ticket, self.kpi_ticket_sub = _kpi("Ticket promedio")
        t4, self.kpi_ultima, self.kpi_ultima_sub = _kpi("Última compra")
        for i, t in enumerate((t1, t2, t3, t4)):
            grilla.addWidget(t, 0, i)
        raiz.addLayout(grilla)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_actividad(), "Actividad")
        self.tabs.addTab(self._tab_seguimientos(), "Seguimientos")
        self.tabs.addTab(self._tab_oportunidades(), "Oportunidades")
        self.tabs.addTab(self._tab_compras(), "Compras")
        self.tabs.addTab(self._tab_favoritos(), "Favoritos")
        self.tabs.addTab(self._tab_datos(), "Datos")
        raiz.addWidget(self.tabs, 1)

        pie = QHBoxLayout()
        pie.addStretch()
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(self.accept)
        pie.addWidget(cerrar)
        raiz.addLayout(pie)

    def _tab_actividad(self) -> QWidget:
        w = QWidget()
        capa = QVBoxLayout(w)
        fila = QHBoxLayout()
        self.combo_tipo = QComboBox()
        for clave, nombre in _TIPOS_MANUALES:
            self.combo_tipo.addItem(nombre, clave)
        self.input_nota = QLineEdit()
        self.input_nota.setPlaceholderText("¿Qué conversaron? Ej. Pidió precio por mayor, volverá el lunes")
        self.input_nota.returnPressed.connect(self._registrar_interaccion)
        btn = QPushButton("Registrar")
        btn.clicked.connect(self._registrar_interaccion)
        fila.addWidget(self.combo_tipo)
        fila.addWidget(self.input_nota, 1)
        fila.addWidget(btn)
        capa.addLayout(fila)
        self.tabla_actividad = _tabla(["Fecha", "Tipo", "Detalle", "Por", ""], estirar=2, ancho_botones=110)
        capa.addWidget(self.tabla_actividad, 1)
        return w

    def _tab_seguimientos(self) -> QWidget:
        w = QWidget()
        capa = QVBoxLayout(w)
        fila = QHBoxLayout()
        fila.addStretch()
        btn = QPushButton("+ Nuevo seguimiento")
        btn.clicked.connect(self._nueva_tarea)
        fila.addWidget(btn)
        capa.addLayout(fila)
        self.tabla_tareas = _tabla(["Para", "Qué hacer", "Estado", ""], estirar=1, ancho_botones=200)
        capa.addWidget(self.tabla_tareas, 1)
        return w

    def _tab_oportunidades(self) -> QWidget:
        w = QWidget()
        capa = QVBoxLayout(w)
        fila = QHBoxLayout()
        fila.addStretch()
        btn = QPushButton("+ Nueva oportunidad")
        btn.clicked.connect(self._nueva_oportunidad)
        fila.addWidget(btn)
        capa.addLayout(fila)
        self.tabla_oportunidades = _tabla(["Oportunidad", "Etapa", "Monto", "Creada", ""], estirar=0, ancho_botones=110)
        capa.addWidget(self.tabla_oportunidades, 1)
        return w

    def _tab_compras(self) -> QWidget:
        w = QWidget()
        capa = QVBoxLayout(w)
        self.tabla_compras = _tabla(["Venta #", "Fecha", "Total", ""], estirar=1, ancho_botones=260)
        capa.addWidget(self.tabla_compras, 1)
        self.label_proformas = QLabel("")
        self.label_proformas.setObjectName("pageSubtitle")
        self.label_proformas.setWordWrap(True)
        capa.addWidget(self.label_proformas)
        return w

    def _tab_favoritos(self) -> QWidget:
        w = QWidget()
        capa = QVBoxLayout(w)
        ayuda = QLabel("Lo que más compra este cliente: úsalo para recomendarle productos o armarle una oferta.")
        ayuda.setObjectName("pageSubtitle")
        capa.addWidget(ayuda)
        self.tabla_favoritos = _tabla(["Producto", "Veces comprado", "Cantidad", "Importe"], estirar=0)
        capa.addWidget(self.tabla_favoritos, 1)
        return w

    def _tab_datos(self) -> QWidget:
        w = QWidget()
        self.capa_datos = QVBoxLayout(w)
        self.label_datos = QLabel()
        self.label_datos.setWordWrap(True)
        self.label_datos.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label_datos.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.capa_datos.addWidget(self.label_datos)
        self.capa_datos.addStretch()
        return w

    # --------------------------------------------------------- Datos ----

    def _recargar(self) -> None:
        self.datos = self.service.ficha(self.cliente_id)
        if not self.datos:
            QMessageBox.warning(self, "Cliente", "Este cliente ya no existe.")
            self.reject()
            return
        d = self.datos
        c = d["cliente"]
        self.setWindowTitle(f"Ficha de {c['nombre']}")
        self.label_nombre.setText(c["nombre"])
        contacto = [x for x in (c.get("telefono"), c.get("email"),
                                f"Doc. {c['documento']}" if c.get("documento") else "") if x]
        self.label_contacto.setText("  ·  ".join(contacto) or "Sin datos de contacto")

        while self.contenedor_chips.count():
            item = self.contenedor_chips.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.contenedor_chips.addWidget(fila_chips(d["etiquetas"]))

        self.kpi_total.setText(formatear_moneda(d["total_gastado"], self.moneda))
        self.kpi_total_sub.setText(f"Cliente desde {fecha_corta(c.get('creado_en'))}")
        self.kpi_compras.setText(str(d["n_compras"]))
        self.kpi_compras_sub.setText(
            f"Primera: {fecha_corta(d['primera_compra'])}" if d["primera_compra"] else "Aún no compra")
        self.kpi_ticket.setText(formatear_moneda(d["ticket_promedio"], self.moneda))
        self.kpi_ticket_sub.setText("por compra")
        self.kpi_ultima.setText(hace_dias(d["ultima_compra"]))
        self.kpi_ultima_sub.setText(fecha_corta(d["ultima_compra"]) if d["ultima_compra"] else "")

        self._pintar_actividad()
        self._pintar_tareas()
        self._pintar_oportunidades()
        self._pintar_compras()
        self._pintar_favoritos()
        self._pintar_datos()

    def _pintar_actividad(self) -> None:
        filas = self.datos["interacciones"]
        t = self.tabla_actividad
        t.setRowCount(len(filas))
        for i, it in enumerate(filas):
            t.setItem(i, 0, QTableWidgetItem(fecha_hora(it["fecha"])))
            t.setItem(i, 1, QTableWidgetItem(NOMBRE_TIPO.get(it["tipo"], it["tipo"])))
            t.setItem(i, 2, QTableWidgetItem(it["nota"]))
            t.setItem(i, 3, QTableWidgetItem(it.get("usuario_nombre") or "-"))
            t.setCellWidget(i, 4, _celda_botones(
                [("Quitar", lambda _=False, iid=it["id"]: self._quitar_interaccion(iid), "secondary")]))
            t.setRowHeight(i, ALTO_FILA_BOTONES)
        self.tabs.setTabText(0, f"Actividad ({len(filas)})")

    def _pintar_tareas(self) -> None:
        filas = self.datos["tareas"]
        t = self.tabla_tareas
        t.setRowCount(len(filas))
        pendientes = 0
        for i, ta in enumerate(filas):
            t.setItem(i, 0, QTableWidgetItem(fecha_corta(ta["fecha_vence"])))
            t.setItem(i, 1, QTableWidgetItem(ta["titulo"]))
            if ta["hecha"]:
                estado = f"Hecho el {fecha_corta(ta['hecha_en'])}"
                botones = [("Reabrir", lambda _=False, tid=ta["id"]: self._reabrir_tarea(tid), "secondary")]
            else:
                pendientes += 1
                estado = texto_vence(ta["fecha_vence"])
                botones = [("Hecho", lambda _=False, tid=ta["id"]: self._completar_tarea(tid), "")]
            botones.append(("Eliminar", lambda _=False, tid=ta["id"]: self._eliminar_tarea(tid), "secondary"))
            t.setItem(i, 2, QTableWidgetItem(estado))
            t.setCellWidget(i, 3, _celda_botones(botones))
            t.setRowHeight(i, ALTO_FILA_BOTONES)
        self.tabs.setTabText(1, f"Seguimientos ({pendientes})" if pendientes else "Seguimientos")

    def _pintar_oportunidades(self) -> None:
        filas = self.datos["oportunidades"]
        t = self.tabla_oportunidades
        t.setRowCount(len(filas))
        for i, o in enumerate(filas):
            t.setItem(i, 0, QTableWidgetItem(o["titulo"]))
            t.setItem(i, 1, QTableWidgetItem(NOMBRE_ETAPA.get(o["etapa"], o["etapa"])))
            t.setItem(i, 2, QTableWidgetItem(formatear_moneda(o["monto_estimado"], self.moneda)))
            t.setItem(i, 3, QTableWidgetItem(fecha_corta(o["creado_en"])))
            t.setCellWidget(i, 4, _celda_botones(
                [("Editar", lambda _=False, oid=o["id"]: self._editar_oportunidad(oid), "secondary")]))
            t.setRowHeight(i, ALTO_FILA_BOTONES)
        abiertas = sum(1 for o in filas if o["etapa"] not in ("ganado", "perdido"))
        self.tabs.setTabText(2, f"Oportunidades ({abiertas})" if abiertas else "Oportunidades")

    def _pintar_compras(self) -> None:
        filas = self.datos["compras"]
        t = self.tabla_compras
        t.setRowCount(len(filas))
        for i, v in enumerate(filas):
            t.setItem(i, 0, QTableWidgetItem(str(v["id"])))
            t.setItem(i, 1, QTableWidgetItem(fecha_hora(v["fecha"])))
            t.setItem(i, 2, QTableWidgetItem(formatear_moneda(v["total"], self.moneda)))
            t.setCellWidget(i, 3, _celda_botones([
                ("Ver ticket", lambda _=False, vid=v["id"]: ver_ticket_venta(self, vid), "secondary"),
                ("Imprimir copia", lambda _=False, vid=v["id"]: ver_ticket_venta(self, vid, True), "secondary"),
            ]))
            t.setRowHeight(i, ALTO_FILA_BOTONES)
        proformas = self.datos["proformas"]
        if proformas:
            pendientes = sum(1 for p in proformas if p["estado"] == "pendiente")
            self.label_proformas.setText(
                f"Proformas: {len(proformas)} en total, {pendientes} pendiente(s) de convertir en venta.")
        else:
            self.label_proformas.setText("Sin proformas registradas.")

    def _pintar_favoritos(self) -> None:
        filas = self.datos["favoritos"]
        t = self.tabla_favoritos
        t.setRowCount(len(filas))
        for i, f in enumerate(filas):
            t.setItem(i, 0, QTableWidgetItem(f["nombre"]))
            t.setItem(i, 1, QTableWidgetItem(str(f["veces"])))
            t.setItem(i, 2, QTableWidgetItem(f"{f['cantidad']:g}"))
            t.setItem(i, 3, QTableWidgetItem(formatear_moneda(f["importe"], self.moneda)))

    def _pintar_datos(self) -> None:
        c = self.datos["cliente"]
        cumple = "-"
        if c.get("fecha_nacimiento"):
            partes = c["fecha_nacimiento"].split("-")
            if len(partes) == 3:
                cumple = f"{partes[2]}/{partes[1]}"
        filas = [
            ("Documento", c.get("documento") or "-"),
            ("Teléfono", c.get("telefono") or "-"),
            ("Correo", c.get("email") or "-"),
            ("Dirección", c.get("direccion") or "-"),
            ("Cumpleaños", cumple),
            ("Cliente desde", fecha_corta(c.get("creado_en"))),
            ("Notas", c.get("notas") or "-"),
        ]
        self.label_datos.setText("<table cellpadding='5'>" + "".join(
            f"<tr><td><b>{k}</b></td><td>{escape(str(v)).replace(chr(10), '<br>')}</td></tr>"
            for k, v in filas) + "</table>")

    def _cambio(self) -> None:
        self.hubo_cambios = True
        self._recargar()

    # ------------------------------------------------------- Acciones ----

    def _registrar_interaccion(self) -> None:
        try:
            self.service.registrar_interaccion(
                self.cliente_id, self.combo_tipo.currentData(), self.input_nota.text(), self.usuario)
        except CrmError as e:
            QMessageBox.warning(self, "Actividad", str(e))
            return
        self.input_nota.clear()
        self._cambio()

    def _quitar_interaccion(self, interaccion_id: int) -> None:
        if QMessageBox.question(self, "Actividad", "¿Quitar este registro del historial?") == QMessageBox.Yes:
            self.service.eliminar_interaccion(interaccion_id)
            self._cambio()

    def _nueva_tarea(self) -> None:
        dialogo = TareaDialog(self.usuario, self.cliente_id, self.datos["cliente"]["nombre"], parent=self)
        if dialogo.exec():
            self._cambio()

    def _completar_tarea(self, tarea_id: int) -> None:
        self.service.completar_tarea(tarea_id, self.usuario)
        self._cambio()

    def _reabrir_tarea(self, tarea_id: int) -> None:
        self.service.reabrir_tarea(tarea_id)
        self._cambio()

    def _eliminar_tarea(self, tarea_id: int) -> None:
        if QMessageBox.question(self, "Seguimiento", "¿Eliminar este seguimiento?") == QMessageBox.Yes:
            self.service.eliminar_tarea(tarea_id)
            self._cambio()

    def _nueva_oportunidad(self) -> None:
        from ui.crm.oportunidades_page import OportunidadDialog
        dialogo = OportunidadDialog(self.usuario, cliente_id=self.cliente_id,
                                    cliente_nombre=self.datos["cliente"]["nombre"], parent=self)
        if dialogo.exec():
            self._cambio()

    def _editar_oportunidad(self, oportunidad_id: int) -> None:
        from ui.crm.oportunidades_page import OportunidadDialog
        dialogo = OportunidadDialog(self.usuario, oportunidad_id=oportunidad_id, parent=self)
        if dialogo.exec():
            self._cambio()

    def _whatsapp(self) -> None:
        if abrir_whatsapp(self, self.datos["cliente"].get("telefono")):
            self.service.registrar_interaccion(self.cliente_id, "whatsapp", "Se abrió un chat de WhatsApp.",
                                               self.usuario)
            self._cambio()

    def _etiquetas(self) -> None:
        from ui.crm.etiquetas import EtiquetasClienteDialog
        if EtiquetasClienteDialog(self.cliente_id, self.datos["cliente"]["nombre"], self).exec():
            self._cambio()

    def _enviar_cupon(self) -> None:
        from ui.crm.envio_cupones import EnviarCuponDialog
        dialogo = EnviarCuponDialog([self.datos["cliente"]], self.usuario, self)
        dialogo.exec()
        if dialogo.enviados:
            self._cambio()

    def _editar(self) -> None:
        from ui.clientes.clientes_page import ClienteFormDialog
        cliente = self.service_cliente_obj()
        if cliente and ClienteFormDialog(cliente=cliente, parent=self).exec():
            self._cambio()

    def service_cliente_obj(self):
        from services.cliente_service import ClienteService
        return ClienteService().obtener_por_id(self.cliente_id)
