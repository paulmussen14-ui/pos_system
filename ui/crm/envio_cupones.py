"""Envía un cupón de descuento por correo a uno o varios clientes (un segmento).

El correo se arma igual que en Cupones (PDF adjunto) pero saluda a cada cliente
por su nombre. Los envíos corren en un hilo aparte; al terminar, cada envío
exitoso queda en el historial del cliente como interacción de tipo «correo».
"""

from datetime import date

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QListWidget, QListWidgetItem,
    QPushButton, QMessageBox,
)

from printing.cupon_pdf import generar_cupon_pdf, texto_descuento
from services import correo_service
from services.configuracion_service import ConfiguracionService
from services.crm_service import CrmService
from services.cupon_service import CuponService
from utils.logger import logger
from utils.validators import es_email_valido
from utils.worker import Worker


def cupones_vigentes() -> list[dict]:
    hoy = date.today().isoformat()
    vigentes = []
    for c in CuponService().listar():
        if not c.get("activo"):
            continue
        if c.get("fecha_fin") and c["fecha_fin"][:10] < hoy:
            continue
        if c.get("usos_maximos") and c.get("usos", 0) >= c["usos_maximos"]:
            continue
        vigentes.append(c)
    return vigentes


def _enviar_lote(envios: list[tuple], ruta_pdf, datos, nombre_negocio) -> list[tuple]:
    """Corre en el Worker: envía uno por uno y devuelve [(cliente_id, error|None)]."""
    resultados = []
    for cliente_id, email, asunto, cuerpo in envios:
        error = correo_service.enviar_correo_seguro(
            email, asunto, cuerpo, adjuntos=[ruta_pdf], datos=datos, nombre_negocio=nombre_negocio)
        resultados.append((cliente_id, error))
    return resultados


class EnviarCuponDialog(QDialog):

    def __init__(self, clientes: list[dict], usuario, parent=None, titulo_grupo: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Enviar cupón por correo")
        self.resize(480, 520)
        self.usuario = usuario
        self.crm = CrmService()
        self.enviados = 0

        layout = QVBoxLayout(self)
        if titulo_grupo:
            grupo = QLabel(titulo_grupo)
            grupo.setObjectName("cardHeading")
            layout.addWidget(grupo)

        self.combo = QComboBox()
        self._cupones = cupones_vigentes()
        moneda = ConfiguracionService().obtener().get("moneda", "S/")
        for c in self._cupones:
            descripcion = c.get("descripcion") or ""
            self.combo.addItem(f"{c['codigo']} — {texto_descuento(c, moneda)} {descripcion}".strip(), c)
        layout.addWidget(QLabel("Cupón a enviar:"))
        layout.addWidget(self.combo)

        con_correo = [c for c in clientes if es_email_valido(c.get("email") or "")]
        sin_correo = len(clientes) - len(con_correo)
        texto = f"Destinatarios con correo: {len(con_correo)}"
        if sin_correo:
            texto += f"  ·  {sin_correo} sin correo válido (no se les enviará)"
        layout.addWidget(QLabel(texto))

        self.lista = QListWidget()
        for c in con_correo:
            item = QListWidgetItem(f"{c['nombre']}  <{c['email']}>")
            item.setData(Qt.UserRole, c)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.lista.addItem(item)
        layout.addWidget(self.lista, 1)

        self.label_estado = QLabel("")
        self.label_estado.setObjectName("pageSubtitle")
        self.label_estado.setWordWrap(True)
        layout.addWidget(self.label_estado)

        botones = QHBoxLayout()
        botones.addStretch()
        self.btn_cerrar = QPushButton("Cerrar")
        self.btn_cerrar.setProperty("class", "secondary")
        self.btn_cerrar.clicked.connect(self.accept)
        self.btn_enviar = QPushButton("Enviar")
        self.btn_enviar.clicked.connect(self._enviar)
        botones.addWidget(self.btn_cerrar)
        botones.addWidget(self.btn_enviar)
        layout.addLayout(botones)

        if not self._cupones:
            self.label_estado.setText("No hay cupones vigentes. Crea uno en la pantalla Cupones.")
            self.btn_enviar.setEnabled(False)
        elif not con_correo:
            self.label_estado.setText("Ningún cliente de la lista tiene correo registrado.")
            self.btn_enviar.setEnabled(False)

    def _marcados(self) -> list[dict]:
        return [self.lista.item(i).data(Qt.UserRole) for i in range(self.lista.count())
                if self.lista.item(i).checkState() == Qt.Checked]

    def _enviar(self) -> None:
        if not correo_service.correo_configurado():
            QMessageBox.information(
                self, "Falta configurar el correo",
                "Para enviar cupones por correo, primero completa los datos en Configuración → Correo.")
            return
        cupon = self.combo.currentData()
        destinatarios = self._marcados()
        if not cupon or not destinatarios:
            return
        if QMessageBox.question(
                self, "Enviar cupón",
                f"¿Enviar el cupón {cupon['codigo']} a {len(destinatarios)} cliente(s)?") != QMessageBox.Yes:
            return

        config_negocio = ConfiguracionService().obtener()
        try:
            ruta_pdf = generar_cupon_pdf(cupon, config_negocio)
        except Exception:
            logger.exception("No se pudo generar el PDF del cupón %s", cupon["codigo"])
            QMessageBox.warning(self, "Cupón", "No se pudo generar el PDF del cupón.")
            return

        datos, nombre_negocio = correo_service.cargar_datos_correo()
        envios = []
        for c in destinatarios:
            asunto, cuerpo = correo_service.armar_correo_cupon(cupon, config_negocio, c["nombre"])
            envios.append((c["id"], c["email"], asunto, cuerpo))

        self._cupon_enviado = cupon
        self.btn_enviar.setEnabled(False)
        self.btn_cerrar.setEnabled(False)
        self.label_estado.setText(f"Enviando {len(envios)} correo(s)... puede tardar unos segundos.")
        worker = Worker(_enviar_lote, envios, ruta_pdf, datos, nombre_negocio)
        worker.signals.finished.connect(self._terminado)
        worker.signals.error.connect(self._fallo)
        QThreadPool.globalInstance().start(worker)

    def _terminado(self, resultados: list[tuple]) -> None:
        ok = [cid for cid, error in resultados if not error]
        errores = [error for _, error in resultados if error]
        for cliente_id in ok:
            try:
                self.crm.registrar_interaccion(
                    cliente_id, "correo", f"Se envió el cupón {self._cupon_enviado['codigo']} por correo.",
                    self.usuario)
            except Exception:
                logger.exception("No se pudo registrar la interacción del cupón")
        self.enviados += len(ok)
        texto = f"Enviados: {len(ok)} de {len(resultados)}."
        if errores:
            texto += f"\nPrimer error: {errores[0]}"
        self.label_estado.setText(texto)
        self.btn_cerrar.setEnabled(True)
        self.btn_enviar.setEnabled(True)

    def _fallo(self, mensaje: str) -> None:
        logger.error("Error enviando cupones: %s", mensaje)
        self.label_estado.setText("Ocurrió un error inesperado al enviar. Revisa el registro (logs).")
        self.btn_cerrar.setEnabled(True)
        self.btn_enviar.setEnabled(True)
