"""Lógica del CRM: ficha 360 del cliente, interacciones, seguimientos, etiquetas,
segmentos y embudo de oportunidades.

Las métricas de cada cliente (total gastado, compras, última compra) salen de la
tabla ventas (solo ventas 'completada'). Los cobros de reservas también generan
una venta, así que cuentan igual. Si está activa la retención de historial
(config.BORRAR_HISTORIAL_ANTIGUO), las métricas solo cubren la ventana conservada.

Ninguna función toca widgets de Qt: se pueden llamar desde un Worker.
"""

from datetime import date

from database.connection import get_db
from utils.busqueda import filtro_por_palabras
from utils.validators import es_email_valido


class CrmError(Exception):
    pass


ETAPAS = [
    ("prospecto", "Prospecto"),
    ("contactado", "Contactado"),
    ("cotizado", "Cotizado"),
    ("ganado", "Ganado"),
    ("perdido", "Perdido"),
]
ETAPAS_ABIERTAS = ("prospecto", "contactado", "cotizado")
NOMBRE_ETAPA = dict(ETAPAS)

TIPOS_INTERACCION = [
    ("llamada", "Llamada"),
    ("whatsapp", "WhatsApp"),
    ("visita", "Visita"),
    ("correo", "Correo"),
    ("nota", "Nota"),
    ("seguimiento", "Seguimiento"),
    ("oportunidad", "Oportunidad"),
]
NOMBRE_TIPO = dict(TIPOS_INTERACCION)

DIAS_INACTIVO = 60
DIAS_NUEVO = 30
TOP_MEJORES = 20
COMPRAS_FRECUENTE = 3      # compras en los últimos 90 días

SEGMENTOS = [
    ("todos", "Todos los clientes"),
    ("mejores", f"Mejores clientes (top {TOP_MEJORES})"),
    ("frecuentes", f"Frecuentes ({COMPRAS_FRECUENTE}+ compras en 90 días)"),
    ("inactivos", f"Inactivos (más de {DIAS_INACTIVO} días sin comprar)"),
    ("nuevos", f"Nuevos (registrados en {DIAS_NUEVO} días)"),
    ("sin_compras", "Sin compras"),
    ("cumpleanos", "Cumpleaños este mes"),
    ("con_seguimiento", "Con seguimiento pendiente"),
]

FILTROS_TAREAS = [
    ("hoy", "Hoy y vencidos"),
    ("semana", "Próximos 7 días"),
    ("pendientes", "Todos los pendientes"),
    ("hechas", "Completados (últimos 30 días)"),
]

COLORES_ETIQUETA = ["#059669", "#2563eb", "#7c3aed", "#db2777", "#d97706", "#dc2626", "#0891b2", "#4b5563"]

# Resumen de compras por cliente (subconsulta reutilizable).
_SQL_STATS = """
    SELECT cliente_id,
           COUNT(*) AS n_compras,
           SUM(total) AS total_gastado,
           MIN(fecha) AS primera_compra,
           MAX(fecha) AS ultima_compra,
           SUM(CASE WHEN fecha >= date('now', 'localtime', '-90 days') THEN 1 ELSE 0 END) AS compras_90
    FROM ventas
    WHERE estado = 'completada' AND cliente_id IS NOT NULL
    GROUP BY cliente_id
"""


def _id_usuario(usuario) -> int | None:
    if usuario is None:
        return None
    if isinstance(usuario, dict):
        return usuario.get("id")
    return getattr(usuario, "id", None)


class CrmService:

    def __init__(self):
        self.db = get_db()

    @property
    def _con(self):
        return self.db.get_connection()

    # ------------------------------------------------------------ Clientes ----

    def listar_clientes(self, texto: str = "", segmento: str = "todos", etiqueta_id: int | None = None,
                        limite: int | None = None, offset: int = 0) -> list[dict]:
        """Clientes con sus métricas, etiquetas y seguimientos pendientes, filtrados por
        búsqueda, segmento y etiqueta."""
        condiciones, params = [], []
        filtro, p = filtro_por_palabras(["c.nombre", "c.telefono", "c.documento", "c.email"], texto)
        if filtro:
            condiciones.append(filtro)
            params.extend(p)
        if etiqueta_id:
            condiciones.append(
                "c.id IN (SELECT cliente_id FROM crm_cliente_etiquetas WHERE etiqueta_id = ?)")
            params.append(etiqueta_id)

        orden = "c.nombre COLLATE NOCASE ASC, c.id ASC"
        if segmento == "mejores":
            condiciones.append(
                f"c.id IN (SELECT cliente_id FROM ({_SQL_STATS}) ORDER BY total_gastado DESC LIMIT {TOP_MEJORES})")
            orden = "total_gastado DESC, c.id ASC"
        elif segmento == "frecuentes":
            condiciones.append(f"COALESCE(s.compras_90, 0) >= {COMPRAS_FRECUENTE}")
            orden = "s.compras_90 DESC, c.id ASC"
        elif segmento == "inactivos":
            condiciones.append(
                f"s.ultima_compra IS NOT NULL AND s.ultima_compra < date('now', 'localtime', '-{DIAS_INACTIVO} days')")
            orden = "s.ultima_compra ASC, c.id ASC"
        elif segmento == "nuevos":
            condiciones.append(f"c.creado_en >= date('now', 'localtime', '-{DIAS_NUEVO - 1} days')")
            orden = "c.creado_en DESC, c.id DESC"
        elif segmento == "sin_compras":
            condiciones.append("s.cliente_id IS NULL")
        elif segmento == "cumpleanos":
            condiciones.append(
                "c.fecha_nacimiento IS NOT NULL AND substr(c.fecha_nacimiento, 6, 2) = strftime('%m', 'now', 'localtime')")
            orden = "substr(c.fecha_nacimiento, 9, 2) ASC, c.id ASC"
        elif segmento == "con_seguimiento":
            condiciones.append("c.id IN (SELECT cliente_id FROM crm_tareas WHERE hecha = 0)")

        sql = f"""
            SELECT c.*,
                   COALESCE(s.n_compras, 0) AS n_compras,
                   COALESCE(s.total_gastado, 0) AS total_gastado,
                   s.ultima_compra,
                   (SELECT group_concat(e.nombre, ', ') FROM crm_cliente_etiquetas ce
                      JOIN crm_etiquetas e ON e.id = ce.etiqueta_id
                     WHERE ce.cliente_id = c.id) AS etiquetas,
                   (SELECT COUNT(*) FROM crm_tareas t WHERE t.cliente_id = c.id AND t.hecha = 0) AS tareas_pendientes
            FROM clientes c
            LEFT JOIN ({_SQL_STATS}) s ON s.cliente_id = c.id
        """
        if condiciones:
            sql += " WHERE " + " AND ".join(f"({c})" for c in condiciones)
        sql += f" ORDER BY {orden}"
        if limite is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limite, offset])
        return [dict(r) for r in self._con.execute(sql, params).fetchall()]

    def destinatarios_correo(self, segmento: str, etiqueta_id: int | None = None, texto: str = "") -> list[dict]:
        """Clientes del filtro actual que tienen un correo válido."""
        return [c for c in self.listar_clientes(texto, segmento, etiqueta_id)
                if es_email_valido(c.get("email") or "")]

    def ficha(self, cliente_id: int) -> dict | None:
        """Todo lo que se sabe de un cliente: datos, métricas, favoritos, compras,
        proformas, etiquetas, interacciones, seguimientos y oportunidades."""
        con = self._con
        fila = con.execute("SELECT * FROM clientes WHERE id = ?", (cliente_id,)).fetchone()
        if not fila:
            return None
        stats = con.execute(
            f"SELECT * FROM ({_SQL_STATS}) WHERE cliente_id = ?", (cliente_id,)).fetchone()
        stats = dict(stats) if stats else {}
        n = stats.get("n_compras") or 0
        total = stats.get("total_gastado") or 0.0
        ultima = stats.get("ultima_compra")
        dias_sin_comprar = None
        if ultima:
            try:
                dias_sin_comprar = (date.today() - date.fromisoformat(ultima[:10])).days
            except ValueError:
                dias_sin_comprar = None

        favoritos = [dict(r) for r in con.execute(
            """SELECT p.nombre, SUM(d.cantidad) AS cantidad, SUM(d.subtotal) AS importe, COUNT(DISTINCT v.id) AS veces
               FROM venta_detalle d
               JOIN ventas v ON v.id = d.venta_id
               JOIN productos p ON p.id = d.producto_id
               WHERE v.cliente_id = ? AND v.estado = 'completada'
               GROUP BY d.producto_id
               ORDER BY veces DESC, cantidad DESC
               LIMIT 8""", (cliente_id,))]
        compras = [dict(r) for r in con.execute(
            """SELECT id, fecha, total FROM ventas
               WHERE cliente_id = ? AND estado = 'completada'
               ORDER BY fecha DESC LIMIT 100""", (cliente_id,))]
        proformas = [dict(r) for r in con.execute(
            "SELECT id, fecha, total, estado FROM proformas WHERE cliente_id = ? ORDER BY id DESC LIMIT 50",
            (cliente_id,))]

        return {
            "cliente": dict(fila),
            "n_compras": n,
            "total_gastado": total,
            "ticket_promedio": (total / n) if n else 0.0,
            "primera_compra": stats.get("primera_compra"),
            "ultima_compra": ultima,
            "dias_sin_comprar": dias_sin_comprar,
            "favoritos": favoritos,
            "compras": compras,
            "proformas": proformas,
            "etiquetas": self.etiquetas_de(cliente_id),
            "interacciones": self.listar_interacciones(cliente_id),
            "tareas": self.listar_tareas("todas", cliente_id=cliente_id),
            "oportunidades": self.listar_oportunidades(cliente_id=cliente_id, dias_cerradas=None),
        }

    # -------------------------------------------------------- Interacciones ----

    def registrar_interaccion(self, cliente_id: int, tipo: str, nota: str, usuario=None) -> int:
        nota = (nota or "").strip()
        if not nota:
            raise CrmError("Escribe qué pasó en la interacción.")
        if tipo not in NOMBRE_TIPO:
            tipo = "nota"
        with self.db.transaction() as cur:
            cur.execute(
                "INSERT INTO crm_interacciones (cliente_id, tipo, nota, usuario_id) VALUES (?, ?, ?, ?)",
                (cliente_id, tipo, nota, _id_usuario(usuario)))
            return cur.lastrowid

    def listar_interacciones(self, cliente_id: int, limite: int = 200) -> list[dict]:
        return [dict(r) for r in self._con.execute(
            """SELECT i.*, u.nombre AS usuario_nombre
               FROM crm_interacciones i LEFT JOIN usuarios u ON u.id = i.usuario_id
               WHERE i.cliente_id = ? ORDER BY i.fecha DESC, i.id DESC LIMIT ?""",
            (cliente_id, limite))]

    def eliminar_interaccion(self, interaccion_id: int) -> None:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM crm_interacciones WHERE id = ?", (interaccion_id,))

    # ---------------------------------------------------------- Seguimientos ----

    def crear_tarea(self, cliente_id: int, titulo: str, fecha_vence: str, usuario=None,
                    oportunidad_id: int | None = None) -> int:
        titulo = (titulo or "").strip()
        if not cliente_id:
            raise CrmError("Elige el cliente del seguimiento.")
        if not titulo:
            raise CrmError("Escribe qué hay que hacer.")
        try:
            date.fromisoformat(fecha_vence)
        except (TypeError, ValueError):
            raise CrmError("La fecha del seguimiento no es válida.")
        with self.db.transaction() as cur:
            cur.execute(
                """INSERT INTO crm_tareas (cliente_id, oportunidad_id, titulo, fecha_vence, usuario_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (cliente_id, oportunidad_id, titulo, fecha_vence, _id_usuario(usuario)))
            return cur.lastrowid

    def listar_tareas(self, filtro: str = "hoy", cliente_id: int | None = None) -> list[dict]:
        condiciones, params = [], []
        if filtro == "hoy":
            condiciones.append("t.hecha = 0 AND t.fecha_vence <= date('now', 'localtime')")
        elif filtro == "semana":
            condiciones.append("t.hecha = 0 AND t.fecha_vence <= date('now', 'localtime', '+7 days')")
        elif filtro == "pendientes":
            condiciones.append("t.hecha = 0")
        elif filtro == "hechas":
            condiciones.append("t.hecha = 1 AND t.hecha_en >= date('now', 'localtime', '-30 days')")
        if cliente_id:
            condiciones.append("t.cliente_id = ?")
            params.append(cliente_id)
        sql = """SELECT t.*, c.nombre AS cliente_nombre, c.telefono AS cliente_telefono,
                        o.titulo AS oportunidad_titulo,
                        CASE WHEN t.hecha = 0 AND t.fecha_vence < date('now', 'localtime') THEN 1 ELSE 0 END AS vencida
                 FROM crm_tareas t
                 JOIN clientes c ON c.id = t.cliente_id
                 LEFT JOIN crm_oportunidades o ON o.id = t.oportunidad_id"""
        if condiciones:
            sql += " WHERE " + " AND ".join(condiciones)
        if filtro == "hechas":
            sql += " ORDER BY t.hecha_en DESC"
        else:
            sql += " ORDER BY t.hecha ASC, t.fecha_vence ASC, t.id ASC"
        sql += " LIMIT 500"
        return [dict(r) for r in self._con.execute(sql, params)]

    def completar_tarea(self, tarea_id: int, usuario=None, resultado: str = "") -> None:
        """Marca el seguimiento como hecho y lo deja en el historial del cliente."""
        with self.db.transaction() as cur:
            tarea = cur.execute("SELECT * FROM crm_tareas WHERE id = ?", (tarea_id,)).fetchone()
            if not tarea or tarea["hecha"]:
                return
            cur.execute("UPDATE crm_tareas SET hecha = 1, hecha_en = datetime('now', 'localtime') WHERE id = ?",
                        (tarea_id,))
            nota = f"Seguimiento hecho: {tarea['titulo']}"
            if (resultado or "").strip():
                nota += f" — {resultado.strip()}"
            cur.execute(
                "INSERT INTO crm_interacciones (cliente_id, tipo, nota, usuario_id) VALUES (?, 'seguimiento', ?, ?)",
                (tarea["cliente_id"], nota, _id_usuario(usuario)))

    def reabrir_tarea(self, tarea_id: int) -> None:
        with self.db.transaction() as cur:
            cur.execute("UPDATE crm_tareas SET hecha = 0, hecha_en = NULL WHERE id = ?", (tarea_id,))

    def eliminar_tarea(self, tarea_id: int) -> None:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM crm_tareas WHERE id = ?", (tarea_id,))

    def resumen_tareas(self) -> dict:
        fila = self._con.execute(
            """SELECT
                 SUM(CASE WHEN fecha_vence = date('now', 'localtime') THEN 1 ELSE 0 END) AS hoy,
                 SUM(CASE WHEN fecha_vence < date('now', 'localtime') THEN 1 ELSE 0 END) AS vencidas
               FROM crm_tareas WHERE hecha = 0""").fetchone()
        return {"hoy": fila["hoy"] or 0, "vencidas": fila["vencidas"] or 0}

    # ------------------------------------------------------------- Etiquetas ----

    def listar_etiquetas(self) -> list[dict]:
        return [dict(r) for r in self._con.execute(
            """SELECT e.*, (SELECT COUNT(*) FROM crm_cliente_etiquetas ce WHERE ce.etiqueta_id = e.id) AS clientes
               FROM crm_etiquetas e ORDER BY e.nombre COLLATE NOCASE""")]

    def crear_etiqueta(self, nombre: str, color: str | None = None) -> int:
        nombre = " ".join((nombre or "").split())
        if not nombre:
            raise CrmError("Escribe el nombre de la etiqueta.")
        if len(nombre) > 30:
            raise CrmError("El nombre de la etiqueta es muy largo (máximo 30 caracteres).")
        with self.db.transaction() as cur:
            if cur.execute("SELECT 1 FROM crm_etiquetas WHERE nombre = ? COLLATE NOCASE", (nombre,)).fetchone():
                raise CrmError(f"Ya existe la etiqueta «{nombre}».")
            if not color:
                total = cur.execute("SELECT COUNT(*) FROM crm_etiquetas").fetchone()[0]
                color = COLORES_ETIQUETA[total % len(COLORES_ETIQUETA)]
            cur.execute("INSERT INTO crm_etiquetas (nombre, color) VALUES (?, ?)", (nombre, color))
            return cur.lastrowid

    def eliminar_etiqueta(self, etiqueta_id: int) -> None:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM crm_cliente_etiquetas WHERE etiqueta_id = ?", (etiqueta_id,))
            cur.execute("DELETE FROM crm_etiquetas WHERE id = ?", (etiqueta_id,))

    def etiquetas_de(self, cliente_id: int) -> list[dict]:
        return [dict(r) for r in self._con.execute(
            """SELECT e.* FROM crm_etiquetas e
               JOIN crm_cliente_etiquetas ce ON ce.etiqueta_id = e.id
               WHERE ce.cliente_id = ? ORDER BY e.nombre COLLATE NOCASE""", (cliente_id,))]

    def asignar_etiquetas(self, cliente_id: int, etiqueta_ids: list[int]) -> None:
        with self.db.transaction() as cur:
            cur.execute("DELETE FROM crm_cliente_etiquetas WHERE cliente_id = ?", (cliente_id,))
            for etiqueta_id in set(etiqueta_ids):
                cur.execute("INSERT INTO crm_cliente_etiquetas (cliente_id, etiqueta_id) VALUES (?, ?)",
                            (cliente_id, etiqueta_id))

    # --------------------------------------------------------- Oportunidades ----

    def sincronizar_con_proformas(self) -> int:
        """Una oportunidad abierta cuya proforma ya se convirtió en venta queda ganada.
        Devuelve cuántas se cerraron."""
        with self.db.transaction() as cur:
            cur.execute(
                f"""UPDATE crm_oportunidades
                    SET etapa = 'ganado', cerrado_en = datetime('now', 'localtime'),
                        etapa_desde = datetime('now', 'localtime'),
                        monto_estimado = COALESCE((SELECT p.total FROM proformas p WHERE p.id = proforma_id), monto_estimado)
                    WHERE etapa IN {ETAPAS_ABIERTAS}
                      AND proforma_id IN (SELECT id FROM proformas WHERE estado = 'convertida')""")
            return cur.rowcount

    def listar_oportunidades(self, cliente_id: int | None = None, dias_cerradas: int | None = 30) -> list[dict]:
        """Oportunidades abiertas y las cerradas en los últimos `dias_cerradas` días
        (None = todas las cerradas)."""
        condiciones, params = [], []
        if dias_cerradas is not None:
            condiciones.append(
                f"(o.etapa IN {ETAPAS_ABIERTAS} OR o.cerrado_en >= date('now', 'localtime', '-{int(dias_cerradas)} days'))")
        if cliente_id:
            condiciones.append("o.cliente_id = ?")
            params.append(cliente_id)
        sql = """SELECT o.*, c.nombre AS cliente_nombre, c.telefono AS cliente_telefono,
                        p.estado AS proforma_estado, p.total AS proforma_total, p.venta_id,
                        CAST(julianday('now', 'localtime') - julianday(o.etapa_desde) AS INTEGER) AS dias_en_etapa
                 FROM crm_oportunidades o
                 JOIN clientes c ON c.id = o.cliente_id
                 LEFT JOIN proformas p ON p.id = o.proforma_id"""
        if condiciones:
            sql += " WHERE " + " AND ".join(condiciones)
        sql += " ORDER BY o.etapa_desde DESC, o.id DESC"
        return [dict(r) for r in self._con.execute(sql, params)]

    def obtener_oportunidad(self, oportunidad_id: int) -> dict | None:
        fila = self._con.execute(
            """SELECT o.*, c.nombre AS cliente_nombre FROM crm_oportunidades o
               JOIN clientes c ON c.id = o.cliente_id WHERE o.id = ?""", (oportunidad_id,)).fetchone()
        return dict(fila) if fila else None

    def _validar_oportunidad(self, cliente_id, titulo, monto, etapa) -> tuple[str, float]:
        titulo = (titulo or "").strip()
        if not cliente_id:
            raise CrmError("Elige el cliente de la oportunidad.")
        if not titulo:
            raise CrmError("Escribe un título (ej. «Pedido de uniformes»).")
        try:
            monto = float(monto or 0)
        except (TypeError, ValueError):
            raise CrmError("El monto estimado no es válido.")
        if monto < 0:
            raise CrmError("El monto estimado no puede ser negativo.")
        if etapa not in NOMBRE_ETAPA:
            raise CrmError("Etapa no válida.")
        return titulo, monto

    def crear_oportunidad(self, cliente_id: int, titulo: str, monto_estimado: float = 0.0,
                          etapa: str = "prospecto", notas: str = "", proforma_id: int | None = None,
                          usuario=None) -> int:
        titulo, monto = self._validar_oportunidad(cliente_id, titulo, monto_estimado, etapa)
        with self.db.transaction() as cur:
            cur.execute(
                """INSERT INTO crm_oportunidades
                       (cliente_id, titulo, monto_estimado, etapa, notas, proforma_id, usuario_id, cerrado_en)
                   VALUES (?, ?, ?, ?, ?, ?, ?, CASE WHEN ? IN ('ganado', 'perdido')
                                                     THEN datetime('now', 'localtime') END)""",
                (cliente_id, titulo, monto, etapa, (notas or "").strip(), proforma_id,
                 _id_usuario(usuario), etapa))
            nuevo = cur.lastrowid
            cur.execute(
                "INSERT INTO crm_interacciones (cliente_id, tipo, nota, usuario_id) VALUES (?, 'oportunidad', ?, ?)",
                (cliente_id, f"Nueva oportunidad: {titulo}", _id_usuario(usuario)))
            return nuevo

    def actualizar_oportunidad(self, oportunidad_id: int, cliente_id: int, titulo: str,
                               monto_estimado: float, notas: str, proforma_id: int | None) -> None:
        actual = self.obtener_oportunidad(oportunidad_id)
        if not actual:
            raise CrmError("La oportunidad ya no existe.")
        titulo, monto = self._validar_oportunidad(cliente_id, titulo, monto_estimado, actual["etapa"])
        with self.db.transaction() as cur:
            cur.execute(
                """UPDATE crm_oportunidades SET cliente_id = ?, titulo = ?, monto_estimado = ?,
                       notas = ?, proforma_id = ? WHERE id = ?""",
                (cliente_id, titulo, monto, (notas or "").strip(), proforma_id, oportunidad_id))
        if proforma_id and actual["etapa"] in ("prospecto", "contactado"):
            self.mover_oportunidad(oportunidad_id, "cotizado")

    def mover_oportunidad(self, oportunidad_id: int, etapa: str, motivo: str = "", usuario=None) -> None:
        if etapa not in NOMBRE_ETAPA:
            raise CrmError("Etapa no válida.")
        actual = self.obtener_oportunidad(oportunidad_id)
        if not actual or actual["etapa"] == etapa:
            return
        cerrada = etapa in ("ganado", "perdido")
        with self.db.transaction() as cur:
            cur.execute(
                """UPDATE crm_oportunidades
                   SET etapa = ?, etapa_desde = datetime('now', 'localtime'),
                       cerrado_en = CASE WHEN ? THEN datetime('now', 'localtime') END,
                       motivo_perdida = CASE WHEN ? = 'perdido' THEN ? ELSE NULL END
                   WHERE id = ?""",
                (etapa, 1 if cerrada else 0, etapa, (motivo or "").strip() or None, oportunidad_id))
            nota = f"Oportunidad «{actual['titulo']}»: {NOMBRE_ETAPA[actual['etapa']]} → {NOMBRE_ETAPA[etapa]}"
            if etapa == "perdido" and (motivo or "").strip():
                nota += f" (motivo: {motivo.strip()})"
            cur.execute(
                "INSERT INTO crm_interacciones (cliente_id, tipo, nota, usuario_id) VALUES (?, 'oportunidad', ?, ?)",
                (actual["cliente_id"], nota, _id_usuario(usuario)))

    def eliminar_oportunidad(self, oportunidad_id: int) -> None:
        with self.db.transaction() as cur:
            cur.execute("UPDATE crm_tareas SET oportunidad_id = NULL WHERE oportunidad_id = ?", (oportunidad_id,))
            cur.execute("DELETE FROM crm_oportunidades WHERE id = ?", (oportunidad_id,))

    def resumen_oportunidades(self) -> dict:
        fila = self._con.execute(
            f"""SELECT
                  SUM(CASE WHEN etapa IN {ETAPAS_ABIERTAS} THEN 1 ELSE 0 END) AS abiertas,
                  SUM(CASE WHEN etapa IN {ETAPAS_ABIERTAS} THEN monto_estimado ELSE 0 END) AS valor_abierto,
                  SUM(CASE WHEN etapa = 'ganado' AND cerrado_en >= date('now', 'localtime', 'start of month')
                           THEN 1 ELSE 0 END) AS ganadas_mes,
                  SUM(CASE WHEN etapa = 'ganado' AND cerrado_en >= date('now', 'localtime', 'start of month')
                           THEN monto_estimado ELSE 0 END) AS valor_ganado_mes,
                  SUM(CASE WHEN etapa = 'perdido' AND cerrado_en >= date('now', 'localtime', 'start of month')
                           THEN 1 ELSE 0 END) AS perdidas_mes
                FROM crm_oportunidades""").fetchone()
        datos = {k: (fila[k] or 0) for k in fila.keys()}
        cerradas = datos["ganadas_mes"] + datos["perdidas_mes"]
        datos["tasa_cierre"] = (datos["ganadas_mes"] / cerradas * 100) if cerradas else None
        return datos

    def proformas_del_cliente(self, cliente_id: int, incluir_id: int | None = None) -> list[dict]:
        """Proformas pendientes del cliente (más la ya vinculada, aunque no esté pendiente)."""
        return [dict(r) for r in self._con.execute(
            """SELECT id, fecha, total, estado FROM proformas
               WHERE cliente_id = ? AND (estado = 'pendiente' OR id = ?)
               ORDER BY id DESC LIMIT 50""", (cliente_id, incluir_id or -1))]
