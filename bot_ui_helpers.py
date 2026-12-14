import re
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEBUG_BOT_DIR = DATA_DIR / "debug_bot"
LOG_PROGRAMADOR_FILE = DATA_DIR / "log_programador.txt"

MESES_ES_CORTO = {
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sept", 10: "oct", 11: "nov", 12: "dic",
}

MESES_EN_CORTO = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}

_ULTIMO_ERROR_BOT: str = ""
_ULTIMA_CAPTURA_BOT: str = ""


def resetear_estado_error_bot():
    global _ULTIMO_ERROR_BOT, _ULTIMA_CAPTURA_BOT
    _ULTIMO_ERROR_BOT = ""
    _ULTIMA_CAPTURA_BOT = ""


def obtener_ultimo_error_bot() -> tuple[str, str]:
    """Devuelve (ultimo_motivo_error, ruta_ultima_captura_debug)."""
    return _ULTIMO_ERROR_BOT, _ULTIMA_CAPTURA_BOT


def registrar_error_bot(motivo: str, captura: str = ""):
    global _ULTIMO_ERROR_BOT, _ULTIMA_CAPTURA_BOT
    if motivo:
        _ULTIMO_ERROR_BOT = motivo
    if captura:
        _ULTIMA_CAPTURA_BOT = captura


def registrar_log_programador(mensaje: str):
    """Imprime y registra en ./data/log_programador.txt con timestamp."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linea = f"[{ts}] {mensaje}"
    print(linea)
    try:
        with open(LOG_PROGRAMADOR_FILE, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
    except Exception:
        pass


def guardar_captura_debug(page, prefijo: str, motivo: str = "") -> Path | None:
    """Guarda captura PNG en ./data/debug_bot/ y registra el motivo en log_programador.txt."""
    DEBUG_BOT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    nombre_limpio = re.sub(r"[^\w\-]", "_", prefijo)[:45] or "debug"
    ruta_png = DEBUG_BOT_DIR / f"{ts}_{nombre_limpio}.png"
    try:
        page.screenshot(path=str(ruta_png), full_page=False)
        registrar_log_programador(f"[DEBUG CAPTURA] {ruta_png.name} | {motivo or prefijo}")
        if motivo and not prefijo.startswith("dryrun_"):
            registrar_error_bot(motivo, str(ruta_png.resolve()))
        return ruta_png
    except Exception as e:
        registrar_log_programador(f"[DEBUG CAPTURA ERROR] No se pudo capturar ({prefijo}): {e} | {motivo}")
        if motivo and not prefijo.startswith("dryrun_"):
            registrar_error_bot(motivo)
        return None


def cerrar_popups_intrusivos(page):
    """Cierra modales/tooltips comunes en Meta Business Suite y YouTube Studio sin bloquear."""
    selectores = [
        'button:has-text("Ahora no")',
        'button:has-text("Not now")',
        'button:has-text("Not Now")',
        'button:has-text("Entendido")',
        'button:has-text("Got it")',
        'button:has-text("Omitir")',
        'button:has-text("Skip")',
        'div[role="dialog"] [aria-label="Cerrar"]',
        'div[role="dialog"] [aria-label="Close"]',
        'ytcp-button:has-text("Cerrar")',
        'ytcp-button:has-text("Close")',
        'ytcp-button:has-text("Entendido")',
        'ytcp-button:has-text("Got it")',
    ]
    for sel in selectores:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=250):
                loc.click(timeout=800, force=True)
                time.sleep(0.3)
        except Exception:
            continue


def validar_fecha_hora_programacion(
    dt_prog: datetime,
    min_adelanto_min: int = 25,
    redondear_15: bool = False,
) -> datetime:
    """
    Meta Business Suite exige >= 20-25 min en el futuro y YouTube Studio trabaja en bloques de 15 min.
    Si dt_prog está en el pasado o muy cerca, lo mueve automáticamente a +30 min y lo registra en log.
    """
    ahora = datetime.now()
    limite = ahora + timedelta(minutes=min_adelanto_min)
    dt_final = dt_prog
    if dt_final < limite:
        dt_nuevo = ahora + timedelta(minutes=30)
        registrar_log_programador(
            f"[Ajuste Horario] Fecha solicitada ({dt_prog.strftime('%Y-%m-%d %H:%M')}) estaba en el pasado o a <{min_adelanto_min} min; "
            f"reprogramada automáticamente a {dt_nuevo.strftime('%Y-%m-%d %H:%M')}."
        )
        dt_final = dt_nuevo

    if redondear_15:
        resto = dt_final.minute % 15
        if resto != 0:
            dt_final = dt_final + timedelta(minutes=(15 - resto))
    return dt_final.replace(second=0, microsecond=0)


def _normalizar_para_verificacion(texto: str) -> str:
    return re.sub(r"\s+", " ", (texto or "")).strip().lower()


def _leer_texto_elemento(el) -> str:
    try:
        tag = el.evaluate("e => (e.tagName || '').toLowerCase()")
        if tag in ("input", "textarea"):
            return (el.input_value(timeout=1500) or "").strip()
    except Exception:
        pass
    try:
        txt = el.inner_text(timeout=1500)
        if txt and txt.strip():
            return txt.strip()
    except Exception:
        pass
    try:
        txt = el.text_content(timeout=1500)
        if txt and txt.strip():
            return txt.strip()
    except Exception:
        pass
    return ""


def _texto_verificado_ok(esperado: str, actual: str, min_chars: int = 4) -> bool:
    esp = _normalizar_para_verificacion(esperado)
    act = _normalizar_para_verificacion(actual)
    if not esp:
        return True
    if not act:
        return False
    # Verificar que al menos el inicio significativo (primeras palabras) y longitud mínima existan en el DOM
    palabras_esp = [p for p in esp.split() if len(p) >= 2]
    if not palabras_esp:
        return len(act) >= min(len(esp), min_chars)
    muestra_ini = " ".join(palabras_esp[:3])[:24]
    if muestra_ini in act and len(act) >= min(len(esp) * 0.45, max(min_chars, 12)):
        return True
    coincidencias = sum(1 for p in palabras_esp[:8] if p in act)
    return coincidencias >= min(3, len(palabras_esp)) and len(act) >= min(len(esp) * 0.4, max(min_chars, 8))


def _localizar_campo_texto(page, locator_o_candidatos, esperar_ms: int = 12000):
    """
    Devuelve el primer Locator válido de una lista de selectores o un Locator directo.
    Localiza el editor incluso si está fuera del viewport (oculto bajo el footer fijo Cancel/Next),
    excluye buscadores/sidebar y lo centra dentro de su panel scrollable con scrollIntoView({block:'center'}).
    """
    if not isinstance(locator_o_candidatos, (list, tuple)):
        loc = locator_o_candidatos
        try:
            loc.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
            time.sleep(0.2)
        except Exception:
            pass
        loc.wait_for(state="visible", timeout=esperar_ms)
        return loc

    deadline = time.time() + (esperar_ms / 1000.0)
    while time.time() < deadline:
        for sel in locator_o_candidatos:
            try:
                cajas = page.locator(sel)
                total = min(cajas.count(), 12)
                for i in range(total):
                    cand = cajas.nth(i)
                    aria = (cand.get_attribute("aria-label") or "").lower()
                    role = (cand.get_attribute("role") or "").lower()
                    ph = (cand.get_attribute("aria-placeholder") or "").lower()
                    if role == "searchbox" or "search" in aria or "buscar" in aria or "search" in ph:
                        continue
                    # Verificar en DOM si el nodo está renderizado (aunque fuera del viewport actual)
                    renderizado = cand.evaluate(
                        """el => {
                            const st = window.getComputedStyle(el);
                            if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
                            const r = el.getBoundingClientRect();
                            return (r.width >= 100 && r.height >= 18) || el.offsetWidth >= 100;
                        }"""
                    )
                    if not renderizado:
                        continue
                    # Centrar dentro de su contenedor scrollable interno para sacarlo de debajo del footer fijo
                    cand.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                    time.sleep(0.25)
                    if not cand.is_visible():
                        continue
                    box = cand.bounding_box()
                    if box and box["width"] >= 120 and box["height"] >= 20 and box["x"] >= 80:
                        return cand
            except Exception:
                continue
        time.sleep(0.35)
    return None


def _tiene_foco_real(el) -> bool:
    """Confirma en el DOM que document.activeElement es el elemento objetivo o un descendiente suyo."""
    try:
        return bool(
            el.evaluate(
                "node => document.activeElement === node || (node.contains && node.contains(document.activeElement))"
            )
        )
    except Exception:
        return False


def _enfocar_elemento_seguro(page, el, reintentos: int = 3) -> bool:
    """Centra el elemento en su contenedor scrollable, hace clic en el centro y verifica foco real."""
    for _ in range(reintentos):
        try:
            el.evaluate("node => node.scrollIntoView({behavior: 'instant', block: 'center'})")
            time.sleep(0.2)
            box = el.bounding_box()
            if box:
                page.mouse.click(box["x"] + (box["width"] / 2), box["y"] + min(28, box["height"] / 2))
            else:
                el.click(force=True)
            time.sleep(0.25)
            if _tiene_foco_real(el):
                return True
            el.evaluate("node => { if (node.focus) node.focus(); }")
            time.sleep(0.2)
            if _tiene_foco_real(el):
                return True
        except Exception:
            time.sleep(0.2)
    return _tiene_foco_real(el)


def escribir_texto_robusto(
    page,
    locator_o_candidatos,
    texto: str,
    nombre_campo: str = "descripcion",
    esperar_ms: int = 12000,
    verificar_min_chars: int = 4,
) -> bool:
    """
    Escribe texto en campos contenteditable (Lexical/Draft.js/Polymer) o inputs estándar con:
    1. Localización + scrollIntoView({block:'center'}) sobre el contenedor scrollable interno.
    2. Clic en el centro y verificación estricta de foco (document.activeElement).
    3. Limpieza con Ctrl+A + Backspace SOLO si el editor no está ya vacío.
    4. Inserción preservando saltos de línea con Shift+Enter y verificación obligatoria en DOM.
    5. Fallbacks (execCommand('insertText') y escritura por bloques) si el primero falla.
    """
    texto_limpio = (texto or "").strip()
    if not texto_limpio:
        registrar_log_programador(f"[Escritura Abortada] Texto vacío recibido para '{nombre_campo}'.")
        return False

    cerrar_popups_intrusivos(page)
    el = _localizar_campo_texto(page, locator_o_candidatos, esperar_ms=esperar_ms)
    if el is None:
        guardar_captura_debug(page, f"campo_no_encontrado_{nombre_campo}", f"No se encontró campo visible '{nombre_campo}'")
        return False

    def _focar_y_limpiar_si_tiene_texto() -> bool:
        if not _enfocar_elemento_seguro(page, el, reintentos=3):
            registrar_log_programador(
                f"[Foco Fallido] '{nombre_campo}' no obtuvo document.activeElement; evitando escribir a ciegas."
            )
            return False
        contenido_previo = _leer_texto_elemento(el)
        if contenido_previo:
            page.keyboard.press("Control+A")
            time.sleep(0.1)
            page.keyboard.press("Backspace")
            time.sleep(0.2)
        return True

    # Método 1: insert_text línea por línea + Shift+Enter (solo si el campo tiene foco real)
    try:
        if _focar_y_limpiar_si_tiene_texto():
            lineas = texto_limpio.split("\n")
            for idx_l, linea in enumerate(lineas):
                if idx_l > 0:
                    page.keyboard.press("Shift+Enter")
                    time.sleep(0.1)
                if linea:
                    page.keyboard.insert_text(linea)
                    time.sleep(0.08)
            page.keyboard.type(" ", delay=25)
            time.sleep(0.6)

            leido_1 = _leer_texto_elemento(el)
            if _texto_verificado_ok(texto_limpio, leido_1, min_chars=verificar_min_chars):
                registrar_log_programador(f"[OK Escritura] '{nombre_campo}' verificado en DOM ({len(leido_1)} chars).")
                return True
            registrar_log_programador(
                f"[Reintento Escritura 1->2] '{nombre_campo}' quedó incompleto ({len(leido_1)} chars). Probando execCommand..."
            )
    except Exception as e1:
        registrar_log_programador(f"[Aviso Escritura M1 '{nombre_campo}'] {e1}")

    # Método 2: execCommand('insertText') + evento InputEvent (muy efectivo en Lexical/Draft.js)
    try:
        if _enfocar_elemento_seguro(page, el, reintentos=3):
            el.evaluate(
                """(node, txt) => {
                    node.focus();
                    try {
                        if ((node.innerText || '').trim().length > 0) {
                            document.execCommand('selectAll', false, null);
                            document.execCommand('delete', false, null);
                        }
                        document.execCommand('insertText', false, txt);
                    } catch (e) {}
                    node.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: txt }));
                }""",
                texto_limpio,
            )
            time.sleep(0.5)
            if _tiene_foco_real(el):
                page.keyboard.type(" ", delay=25)
            time.sleep(0.5)

            leido_2 = _leer_texto_elemento(el)
            if _texto_verificado_ok(texto_limpio, leido_2, min_chars=verificar_min_chars):
                registrar_log_programador(f"[OK Escritura M2] '{nombre_campo}' verificado en DOM ({len(leido_2)} chars).")
                return True
            registrar_log_programador(
                f"[Reintento Escritura 2->3] '{nombre_campo}' sigue incompleto ({len(leido_2)} chars). Probando escritura por bloques..."
            )
    except Exception as e2:
        registrar_log_programador(f"[Aviso Escritura M2 '{nombre_campo}'] {e2}")

    # Método 3: escritura por bloques con keyboard.type (solo con foco verificado)
    try:
        if _focar_y_limpiar_si_tiene_texto():
            lineas = texto_limpio.split("\n")
            for idx_l, linea in enumerate(lineas):
                if idx_l > 0:
                    page.keyboard.press("Shift+Enter")
                    time.sleep(0.1)
                for pos in range(0, len(linea), 40):
                    bloque = linea[pos:pos + 40]
                    page.keyboard.type(bloque, delay=12)
            time.sleep(0.6)

            leido_3 = _leer_texto_elemento(el)
            if _texto_verificado_ok(texto_limpio, leido_3, min_chars=verificar_min_chars):
                registrar_log_programador(f"[OK Escritura M3] '{nombre_campo}' verificado en DOM ({len(leido_3)} chars).")
                return True
    except Exception as e3:
        registrar_log_programador(f"[Aviso Escritura M3 '{nombre_campo}'] {e3}")

    guardar_captura_debug(
        page,
        f"escritura_vacia_{nombre_campo}",
        f"Campo '{nombre_campo}' quedó vacío/incompleto tras 3 métodos. Abortando publicación.",
    )
    return False


def _inspeccionar_progreso_meta(page_meta) -> dict:
    """Lee porcentajes reales de subida/procesamiento en Meta Business Suite y detecta errores."""
    try:
        return page_meta.evaluate(
            """() => {
                const pctsTexto = [];
                let haySubiendo = false;
                let errorMsg = "";
                const errRegex = /(upload failed|error al subir|couldn't be uploaded|no se pudo subir|failed to upload|try again later)/i;
                const subRegex = /(uploading|subiendo|processing|procesando)/i;
                const nodes = document.querySelectorAll('span, div, [role="alert"]');
                for (const n of nodes) {
                    const rect = n.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const t = (n.innerText || '').trim();
                    if (!t) continue;
                    if (t.length <= 24) {
                        const m = t.match(/(\\d{1,3})\\s*%/);
                        if (m) {
                            const num = Number(m[1]);
                            if (num >= 0 && num <= 100) pctsTexto.push(num);
                        }
                    }
                    if (!haySubiendo && t.length <= 80 && subRegex.test(t)) {
                        haySubiendo = true;
                    }
                    if (!errorMsg && t.length <= 160 && errRegex.test(t)) {
                        errorMsg = t;
                    }
                }
                return { pcts: pctsTexto, haySubiendo, errorMsg };
            }"""
        )
    except Exception:
        return {"pcts": [], "haySubiendo": False, "errorMsg": ""}


def _boton_next_meta_habilitado(page_meta) -> bool:
    try:
        btn = (
            page_meta.get_by_role("button", name="Next", exact=True)
            .or_(page_meta.get_by_role("button", name="Siguiente", exact=True))
        ).last
        if btn.count() == 0 or not btn.is_visible():
            return False
        if not btn.is_enabled():
            return False
        aria_dis = (btn.get_attribute("aria-disabled") or "").strip().lower()
        return aria_dis != "true"
    except Exception:
        return False


def esperar_carga_completa_meta(page_meta, es_video: bool = True, timeout_seg: int = 240) -> tuple[bool, str]:
    """
    Espera la carga REAL al 100% en Meta Business Suite (soportando sus dos pasadas 95% -> 5% -> 95% -> 100%):
    - PROHIBIDO confirmar carga completa si el progreso detectado es 0%.
    - Exige:
      a) Haber pasado por progreso > 0% y alcanzar 100% (o desaparecer la subida activa) con Next habilitado >= 3s, O
      b) Tras el arranque inicial (>= 6s), Next habilitado sin ningún texto de Uploading/Processing ni 0%–99% en Media.
    - Mientras esté <100% y dentro de timeout_seg, jamás cierra ni avanza.
    """
    time.sleep(6 if es_video else 4)
    inicio = time.time()
    ultimo_pct: int | None = None
    vio_progreso_positivo = False
    estable_desde: float | None = None

    while time.time() - inicio < timeout_seg:
        cerrar_popups_intrusivos(page_meta)
        info = _inspeccionar_progreso_meta(page_meta)
        pcts = info.get("pcts") or []
        hay_subiendo = bool(info.get("haySubiendo"))
        error_msg = (info.get("errorMsg") or "").strip()

        if error_msg:
            motivo = f"Meta: error de carga detectado ({error_msg})"
            guardar_captura_debug(page_meta, "meta_error_carga", motivo)
            return False, motivo

        pcts_activos = [p for p in pcts if 0 <= p < 100]
        tiene_100 = 100 in pcts
        if any(p > 0 for p in pcts):
            vio_progreso_positivo = True

        # Mostrar progreso real (sin degradar a 0% si ya está en 100%)
        if pcts_activos:
            pct_actual = max(pcts_activos)
        elif tiene_100:
            pct_actual = 100
        else:
            pct_actual = None

        if pct_actual is not None and pct_actual != ultimo_pct:
            ultimo_pct = pct_actual
            registrar_log_programador(f"[Meta Carga] Progreso: {ultimo_pct}%")

        if es_video:
            next_ok = _boton_next_meta_habilitado(page_meta)
            # Prohibido dar por válido si sigue habiendo 0%..99% o Uploading/Processing activo
            if pcts_activos or hay_subiendo:
                carga_lista = False
            elif tiene_100 and next_ok:
                carga_lista = True
            elif next_ok and (vio_progreso_positivo or (time.time() - inicio) >= 8.0):
                carga_lista = True
            else:
                carga_lista = False
        else:
            caja = page_meta.locator(
                'div[data-lexical-editor="true"][role="textbox"], div[role="textbox"][contenteditable="true"]'
            ).first
            carga_lista = (caja.count() > 0) and (not pcts_activos) and (not hay_subiendo)

        if carga_lista:
            if estable_desde is None:
                estable_desde = time.time()
            elif time.time() - estable_desde >= 3.0:
                pct_log = 100 if (tiene_100 or not pcts_activos) else (ultimo_pct or 100)
                registrar_log_programador(f"[Meta Carga OK] Carga confirmada y estable ({pct_log}%).")
                return True, "ok"
        else:
            estable_desde = None

        time.sleep(2.0)

    estado_txt = f"{ultimo_pct}%" if ultimo_pct is not None else "sin porcentaje"
    motivo = f"Meta: la subida no terminó en {timeout_seg}s (último estado: {estado_txt})"
    guardar_captura_debug(page_meta, "meta_timeout_carga", motivo)
    return False, motivo


def esperar_carga_media_meta(page_meta, es_video: bool = False, timeout_seg: int = 240) -> bool:
    """Wrapper compatible hacia atrás sobre esperar_carga_completa_meta."""
    ok, _ = esperar_carga_completa_meta(page_meta, es_video=es_video, timeout_seg=timeout_seg)
    return ok


def _formatear_fecha_segun_muestra(dt_prog: datetime, muestra: str) -> str:
    """Infiere el formato regional de fecha a partir del valor o placeholder precargado en el input."""
    m = (muestra or "").strip()
    m_low = m.lower()

    # Formato ISO: 2026-12-14
    if re.search(r"\d{4}-\d{2}-\d{2}", m) or "yyyy-mm-dd" in m_low:
        return dt_prog.strftime("%Y-%m-%d")

    # Formato inglés con mes texto: "Dec 14, 2026"
    if re.search(r"[a-z]{3}\s+\d{1,2},?\s+\d{4}", m_low) and any(mes.lower() in m_low for mes in MESES_EN_CORTO.values()):
        return f"{MESES_EN_CORTO[dt_prog.month]} {dt_prog.day}, {dt_prog.year}"

    # Formato español con mes texto: "14 dic 2026"
    if re.search(r"\d{1,2}\s+[a-záéíóú]{3,5}\.?\s+\d{4}", m_low):
        return f"{dt_prog.day} {MESES_ES_CORTO[dt_prog.month]} {dt_prog.year}"

    # Formato numérico con barras o guiones: inferir MM/DD/YYYY vs DD/MM/YYYY
    if "dd/mm" in m_low or "dd-mm" in m_low:
        sep = "-" if "-" in m else "/"
        return dt_prog.strftime(f"%d{sep}%m{sep}%Y")
    if "mm/dd" in m_low or "mm-dd" in m_low:
        sep = "-" if "-" in m else "/"
        return dt_prog.strftime(f"%m{sep}%d{sep}%Y")

    match_num = re.search(r"(\d{1,2})([/\-])(\d{1,2})\2(\d{4})", m)
    if match_num:
        p1, sep, p2, _ = int(match_num.group(1)), match_num.group(2), int(match_num.group(3)), match_num.group(4)
        hoy = datetime.now()
        if p1 > 12:
            return dt_prog.strftime(f"%d{sep}%m{sep}%Y")
        if p2 > 12:
            return dt_prog.strftime(f"%m{sep}%d{sep}%Y")
        # Desambiguar comparando con la fecha de hoy
        if p1 == hoy.day and p2 == hoy.month and hoy.day != hoy.month:
            return dt_prog.strftime(f"%d{sep}%m{sep}%Y")
        if p1 == hoy.month and p2 == hoy.day and hoy.day != hoy.month:
            return dt_prog.strftime(f"%m{sep}%d{sep}%Y")
        return dt_prog.strftime(f"%m{sep}%d{sep}%Y")

    # Respaldo por defecto
    return dt_prog.strftime("%m/%d/%Y")


def _cerrar_datepicker_youtube(page_yt, timeout_seg: float = 3.5):
    """Garantiza que el popup de ytcp-date-picker quede 100% cerrado antes de tocar el input de hora."""
    picker = page_yt.locator('ytcp-date-picker').first
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        try:
            if picker.count() == 0 or not picker.is_visible():
                return
        except Exception:
            return

        try:
            page_yt.keyboard.press("Escape")
            time.sleep(0.35)
            if picker.count() == 0 or not picker.is_visible():
                return
        except Exception:
            pass

        # Clic en un encabezado neutro dentro del diálogo de Visibilidad
        for sel_neutro in (
            ':text("Zona horaria")',
            ':text("Time zone")',
            ':text("Visibilidad")',
            ':text("Visibility")',
            '#visibility-title',
        ):
            try:
                loc_n = page_yt.locator(sel_neutro).first
                if loc_n.count() > 0 and loc_n.is_visible():
                    loc_n.click(force=True)
                    time.sleep(0.35)
                    if picker.count() == 0 or not picker.is_visible():
                        return
            except Exception:
                continue


def _localizar_input_hora_youtube(page_yt):
    """
    Localiza el campo real de hora dentro de YouTube Studio en orden estricto:
    1) #time-of-day-input input
    2) ytcp-form-input-container#time-of-day-container input
    3) Cualquier input visible dentro de ytcp-video-visibility-select / ytcp-datetime-picker
       cuyo input_value() coincida con ^\\d{1,2}:\\d{2} (ej. 0:00).
    """
    selectores_directos = [
        '#time-of-day-input input',
        'ytcp-form-input-container#time-of-day-container input',
        'ytcp-datetime-picker #time-of-day-input input',
        'ytcp-time-of-day-picker input',
    ]
    for sel in selectores_directos:
        try:
            loc = page_yt.locator(sel)
            for i in range(min(loc.count(), 4)):
                cand = loc.nth(i)
                if cand.is_visible():
                    return cand
        except Exception:
            continue

    # Respaldo: cualquier input visible dentro del selector de visibilidad cuyo valor sea H:MM o HH:MM
    for cont in ('ytcp-video-visibility-select input', 'ytcp-datetime-picker input', 'ytcp-visibility-scheduler input'):
        try:
            loc = page_yt.locator(cont)
            for i in range(min(loc.count(), 10)):
                cand = loc.nth(i)
                if not cand.is_visible():
                    continue
                val = (cand.input_value(timeout=800) or "").strip()
                if re.match(r"^\d{1,2}:\d{2}", val):
                    return cand
        except Exception:
            continue
    return None


def _hora_yt_coincide(valor_input: str, dt_val: datetime, usa_12h: bool) -> bool:
    v = (valor_input or "").strip().lower()
    if not v or str(dt_val.year) in v or ":" not in v:
        return False
    if usa_12h:
        h12 = dt_val.strftime("%I").lstrip("0") or "12"
        ampm = dt_val.strftime("%p").lower()
        return (f"{h12}:{dt_val.strftime('%M')}" in v or f"{dt_val.strftime('%I:%M')}" in v) and (ampm in v)
    return (f"{dt_val.hour}:{dt_val.strftime('%M')}" in v) or (dt_val.strftime("%H:%M") in v)


def configurar_fecha_hora_youtube(page_yt, dt_prog: datetime) -> tuple[bool, datetime]:
    """
    Configura fecha y hora en YouTube Studio de forma independiente al idioma (ES/EN, 24h/12h),
    cerrando obligatoriamente el calendario antes de tocar el input de hora y con candado estricto.
    """
    dt_val = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=True)
    cerrar_popups_intrusivos(page_yt)

    # 1. Abrir sección "Programar" / "Schedule"
    if not page_yt.locator('#datepicker-trigger').first.is_visible():
        for sel in ('#second-container-expand-button', '#second-container', 'ytcp-visibility-scheduler'):
            try:
                loc = page_yt.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    loc.scroll_into_view_if_needed()
                    loc.click(force=True)
                    time.sleep(1.2)
                    if page_yt.locator('#datepicker-trigger').first.is_visible():
                        break
            except Exception:
                continue

    trigger_fecha = page_yt.locator('#datepicker-trigger').first
    if not trigger_fecha.is_visible():
        guardar_captura_debug(page_yt, "yt_sin_datepicker", "YouTube: no apareció #datepicker-trigger")
        return False, dt_val

    # 2. Leer formato actual del trigger, escribir estrictamente en ytcp-date-picker input y cerrar popup
    try:
        muestra_fecha = re.sub(r"\s+", " ", trigger_fecha.inner_text(timeout=3000)).strip()
        es_ingles = any(mes.lower() in muestra_fecha.lower() for mes in MESES_EN_CORTO.values())
        fecha_objetivo = (
            f"{MESES_EN_CORTO[dt_val.month]} {dt_val.day}, {dt_val.year}"
            if es_ingles
            else _formatear_fecha_segun_muestra(dt_val, muestra_fecha)
        )
        if not es_ingles and not re.search(r"\d{1,2}[/\-]\d{1,2}[/\-]\d{4}", muestra_fecha):
            fecha_objetivo = f"{dt_val.day} {MESES_ES_CORTO[dt_val.month]} {dt_val.year}"

        registrar_log_programador(f"[YT Fecha] Muestra DOM='{muestra_fecha}' -> escribiendo '{fecha_objetivo}'")
        trigger_fecha.click(timeout=5000)
        time.sleep(0.8)

        inp_cal = page_yt.locator('ytcp-date-picker input').first
        if inp_cal.count() > 0 and inp_cal.is_visible():
            _enfocar_elemento_seguro(page_yt, inp_cal, reintentos=2)
            inp_cal.evaluate("el => { el.focus(); if (el.select) el.select(); }")
            page_yt.keyboard.press("Control+A")
            page_yt.keyboard.press("Backspace")
            page_yt.keyboard.insert_text(fecha_objetivo)
            time.sleep(0.2)
            page_yt.keyboard.press("Enter")
            time.sleep(0.7)
        else:
            guardar_captura_debug(page_yt, "yt_sin_input_datepicker", "YouTube: no se encontró ytcp-date-picker input")
            return False, dt_val

        # Cierre obligatorio del calendario antes de tocar la hora
        _cerrar_datepicker_youtube(page_yt, timeout_seg=3.5)
    except Exception as e_f:
        guardar_captura_debug(page_yt, "yt_error_fecha", f"YouTube: error fijando fecha ({e_f})")
        return False, dt_val

    # 3. Localización robusta del campo de hora + escritura directa + respaldo por desplegable + candado
    try:
        inp_hora = _localizar_input_hora_youtube(page_yt)
        if inp_hora is None:
            guardar_captura_debug(page_yt, "yt_sin_input_hora", "YouTube: no se pudo seleccionar la hora (input no encontrado)")
            return False, dt_val

        muestra_hora = ""
        try:
            muestra_hora = (inp_hora.input_value(timeout=1500) or "").strip()
        except Exception:
            muestra_hora = ""

        usa_12h = ("am" in muestra_hora.lower()) or ("pm" in muestra_hora.lower())
        sin_cero_ini = bool(re.match(r"^\d:\d{2}", muestra_hora))
        if usa_12h:
            h12 = dt_val.strftime("%I").lstrip("0") or "12"
            ampm = dt_val.strftime("%p")
            objetivos_hora = {
                f"{h12}:{dt_val.strftime('%M')} {ampm}",
                f"{dt_val.strftime('%I:%M')} {ampm}",
                f"{h12}:{dt_val.strftime('%M')} {ampm.lower()}",
            }
            hora_teclado = f"{h12}:{dt_val.strftime('%M')} {ampm}"
        else:
            objetivos_hora = {
                f"{dt_val.hour}:{dt_val.strftime('%M')}",
                dt_val.strftime("%H:%M"),
            }
            hora_teclado = f"{dt_val.hour}:{dt_val.strftime('%M')}" if sin_cero_ini else dt_val.strftime("%H:%M")

        # Intento 1: Escritura directa en el input de hora + Enter
        _enfocar_elemento_seguro(page_yt, inp_hora, reintentos=2)
        page_yt.keyboard.press("Control+A")
        page_yt.keyboard.press("Backspace")
        page_yt.keyboard.insert_text(hora_teclado)
        time.sleep(0.25)
        page_yt.keyboard.press("Enter")
        time.sleep(0.6)

        val_hora_final = (inp_hora.input_value(timeout=1500) or "").strip()
        registrar_log_programador(f"[YT Hora Intento 1] Muestra='{muestra_hora}' -> '{val_hora_final}'")

        # Intento 2 (respaldo desplegable): si sigue en 0:00 o no coincide, abrir menú y clicar tp-yt-paper-item
        if not _hora_yt_coincide(val_hora_final, dt_val, usa_12h):
            _enfocar_elemento_seguro(page_yt, inp_hora, reintentos=2)
            time.sleep(0.7)
            seleccionado_js = page_yt.evaluate(
                """(targets) => {
                    const lowerTargets = targets.map(t => t.toLowerCase());
                    function buscarItems(root) {
                        let encontrados = [];
                        root.querySelectorAll('tp-yt-paper-item, [role="option"]').forEach(n => encontrados.push(n));
                        root.querySelectorAll('*').forEach(el => {
                            if (el.shadowRoot) encontrados = encontrados.concat(buscarItems(el.shadowRoot));
                        });
                        return encontrados;
                    }
                    for (const el of buscarItems(document)) {
                        const t = (el.innerText || el.textContent || '').trim();
                        if (lowerTargets.includes(t.toLowerCase())) {
                            el.scrollIntoView({block: 'center'});
                            el.click();
                            return t;
                        }
                    }
                    return null;
                }""",
                list(objetivos_hora),
            )
            if seleccionado_js:
                registrar_log_programador(f"[YT Hora Intento 2] Seleccionada en desplegable: '{seleccionado_js}'")
            time.sleep(0.6)
            val_hora_final = (inp_hora.input_value(timeout=1500) or "").strip()

        registrar_log_programador(f"[YT Hora Verificada] Valor final en input: '{val_hora_final}'")
        if not _hora_yt_coincide(val_hora_final, dt_val, usa_12h):
            guardar_captura_debug(
                page_yt,
                "yt_hora_fallida",
                f"YouTube: no se pudo seleccionar la hora (quedó '{val_hora_final}', esperado '{hora_teclado}')",
            )
            return False, dt_val
    except Exception as e_h:
        guardar_captura_debug(page_yt, "yt_error_hora", f"YouTube: no se pudo seleccionar la hora ({e_h})")
        return False, dt_val

    # 4. Verificar que no haya mensaje de error de fecha/hora en el scheduler
    try:
        err_sched = page_yt.locator('ytcp-visibility-scheduler .error-message, ytcp-date-picker .error').first
        if err_sched.count() > 0 and err_sched.is_visible():
            msg_e = (err_sched.inner_text() or "").strip()
            if msg_e:
                guardar_captura_debug(page_yt, "yt_fecha_invalida", f"YouTube: error de fecha/hora ({msg_e})")
                return False, dt_val
    except Exception:
        pass

    return True, dt_val


def _valor_fecha_coincide(val_texto: str, dt_val: datetime) -> bool:
    """Verifica si el valor visible de un input de fecha corresponde al día y mes objetivo."""
    v = (val_texto or "").strip().lower()
    if not v:
        return False
    dia_s = str(dt_val.day)
    dia_2 = f"{dt_val.day:02d}"
    mes_s = str(dt_val.month)
    mes_2 = f"{dt_val.month:02d}"
    mes_en = MESES_EN_CORTO[dt_val.month].lower()
    mes_es = MESES_ES_CORTO[dt_val.month][:3].lower()

    tiene_dia = bool(re.search(rf"(?<!\d)0?{dt_val.day}(?!\d)", v))
    tiene_mes = (
        mes_en in v
        or mes_es in v
        or f"{mes_2}/{dia_2}" in v
        or f"{mes_s}/{dia_s}" in v
        or f"{dia_2}/{mes_2}" in v
        or f"{dia_s}/{mes_s}" in v
        or f"-{mes_2}-{dia_2}" in v
    )
    return tiene_dia and tiene_mes


def _seleccionar_dia_en_calendario_meta(page_meta, inp, dt_val: datetime) -> bool:
    """Fallback visual: abre el calendario de Meta, avanza de mes si hace falta y hace clic en el día exacto."""
    try:
        _enfocar_elemento_seguro(page_meta, inp, reintentos=2)
        time.sleep(0.6)
        mes_objetivo_en = MESES_EN_CORTO[dt_val.month].lower()
        mes_objetivo_es = MESES_ES_CORTO[dt_val.month][:3].lower()

        # Si el mes visible en el calendario no coincide, intentar avanzar con el botón siguiente (máx 2 meses)
        for _ in range(2):
            encabezado = page_meta.locator('div[role="dialog"], div[role="grid"]').last
            txt_cal = ""
            try:
                if encabezado.count() > 0 and encabezado.is_visible():
                    txt_cal = (encabezado.inner_text(timeout=1000) or "").lower()
            except Exception:
                pass
            if mes_objetivo_en in txt_cal or mes_objetivo_es in txt_cal:
                break
            btn_next_m = page_meta.locator(
                '[aria-label*="Next month" i], [aria-label*="Mes siguiente" i], button:has-text("›")'
            ).last
            if btn_next_m.count() > 0 and btn_next_m.is_visible():
                btn_next_m.click(force=True)
                time.sleep(0.4)
            else:
                break

        dia_str = str(dt_val.day)
        celdas = page_meta.locator(f'div[role="gridcell"], td button, div[role="dialog"] button')
        for idx_c in range(min(celdas.count(), 80)):
            celda = celdas.nth(idx_c)
            try:
                if not celda.is_visible():
                    continue
                if celda.get_attribute("aria-disabled") == "true":
                    continue
                if (celda.inner_text(timeout=500) or "").strip() == dia_str:
                    celda.click(force=True)
                    time.sleep(0.5)
                    page_meta.keyboard.press("Tab")
                    time.sleep(0.4)
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _hay_error_fecha_meta(page_meta) -> str:
    """Detecta si Meta Business Suite muestra algún mensaje rojo de error de programación."""
    try:
        err_meta = page_meta.locator(
            ':text("between 20 minutes"), :text("entre 20 minutos"), '
            ':text("Scheduled posts need to be shared"), :text("must be at least"), '
            ':text("debe ser al menos"), :text("invalid date"), :text("fecha no válida")'
        ).first
        if err_meta.count() > 0 and err_meta.is_visible():
            return (err_meta.inner_text() or "").strip()
    except Exception:
        pass
    return ""


def configurar_fecha_hora_meta(page_meta, dt_prog: datetime) -> tuple[bool, datetime]:
    """
    Configura fecha y hora en Meta Business Suite para cada fila visible (Facebook e Instagram):
    - Lee el valor real enfocado del input de fecha para usar MM/DD/YYYY o DD/MM/YYYY exacto,
      verifica que el día quedó aplicado y usa clic en calendario como respaldo.
    - Apunta explícitamente a hours / minutes / meridiem por fila y verifica los 3 valores antes de seguir.
    - Verifica que no haya mensajes de error rojo antes de devolver True.
    """
    dt_val = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=False)
    cerrar_popups_intrusivos(page_meta)

    # 1. Rellenar y verificar cada input de fecha visible (fila 0 = Facebook, fila 1 = Instagram)
    try:
        cajas_fecha = page_meta.locator(
            'input[placeholder*="mm" i], input[placeholder*="dd" i], input[placeholder*="yyyy" i], '
            'input[placeholder*="aaaa" i], input[value*="202"]'
        )
        if cajas_fecha.count() == 0:
            cajas_fecha = page_meta.locator('div:has(> svg) + div input, input[type="text"]')

        inputs_fecha = []
        for i in range(cajas_fecha.count()):
            inp = cajas_fecha.nth(i)
            if not inp.is_visible():
                continue
            box = inp.bounding_box()
            if not box or box["y"] < 140 or box["width"] < 60:
                continue
            val_pre = ""
            ph_pre = ""
            try:
                val_pre = (inp.input_value(timeout=1000) or "").strip()
            except Exception:
                pass
            try:
                ph_pre = (inp.get_attribute("placeholder") or "").strip()
            except Exception:
                pass
            muestra_pre = val_pre or ph_pre
            if muestra_pre and not (
                re.search(r"\d{4}", muestra_pre)
                or any(k in muestra_pre.lower() for k in ("mm", "dd", "yyyy", "aaaa", "/", "-"))
                or any(m.lower() in muestra_pre.lower() for m in MESES_EN_CORTO.values())
                or any(m.lower() in muestra_pre.lower() for m in MESES_ES_CORTO.values())
            ):
                continue
            inputs_fecha.append((inp, val_pre, ph_pre))

        if not inputs_fecha:
            guardar_captura_debug(page_meta, "meta_sin_input_fecha", "No se encontró ningún input de fecha visible en Meta")
            return False, dt_val

        for idx_f, (inp, val_pre, ph_pre) in enumerate(inputs_fecha):
            tenia_mes_ingles = any(m.lower() in (val_pre or "").lower() for m in MESES_EN_CORTO.values())
            _enfocar_elemento_seguro(page_meta, inp, reintentos=2)
            time.sleep(0.35)

            # Leer el valor REAL una vez enfocado (en Meta EN cambia de "Dec 13, 2026" a "12/13/2026")
            val_enfocado = ""
            try:
                val_enfocado = (inp.input_value(timeout=1000) or "").strip()
            except Exception:
                val_enfocado = val_pre

            if tenia_mes_ingles and re.search(r"\d{1,2}/\d{1,2}/\d{4}", val_enfocado):
                fecha_str = dt_val.strftime("%m/%d/%Y")
            elif tenia_mes_ingles and not val_enfocado:
                fecha_str = dt_val.strftime("%m/%d/%Y")
            else:
                fecha_str = _formatear_fecha_segun_muestra(dt_val, val_enfocado or ph_pre or val_pre)

            registrar_log_programador(
                f"[Meta Fecha Fila #{idx_f+1}] Pre='{val_pre}' | Enfocado='{val_enfocado}' -> escribiendo '{fecha_str}'"
            )

            inp.evaluate("el => { el.focus(); if (el.select) el.select(); }")
            time.sleep(0.15)
            page_meta.keyboard.press("Control+A")
            page_meta.keyboard.press("Backspace")
            page_meta.keyboard.insert_text(fecha_str)
            time.sleep(0.2)
            page_meta.keyboard.press("Enter")
            page_meta.keyboard.press("Tab")
            time.sleep(0.6)

            val_post = ""
            try:
                val_post = (inp.input_value(timeout=1000) or "").strip()
            except Exception:
                pass

            if not _valor_fecha_coincide(val_post, dt_val):
                registrar_log_programador(
                    f"[Meta Fecha Fila #{idx_f+1}] Valor post='{val_post}' no coincide con día {dt_val.day}/{dt_val.month}; intentando clic en calendario..."
                )
                _seleccionar_dia_en_calendario_meta(page_meta, inp, dt_val)
                try:
                    val_post = (inp.input_value(timeout=1000) or "").strip()
                except Exception:
                    pass

            registrar_log_programador(f"[Meta Fecha Fila #{idx_f+1} Verificada] Valor final: '{val_post}'")
            if not _valor_fecha_coincide(val_post, dt_val):
                guardar_captura_debug(
                    page_meta,
                    f"meta_fecha_revertida_fila{idx_f+1}",
                    f"Meta revirtió fecha en fila {idx_f+1} a '{val_post}' (esperado día {dt_val.day}/{dt_val.month})",
                )
                return False, dt_val

        # Cerrar cualquier popup de calendario abierto antes de pasar a la hora
        page_meta.keyboard.press("Escape")
        time.sleep(0.35)
    except Exception as e_f:
        guardar_captura_debug(page_meta, "meta_error_fecha", f"Error fijando fecha en Meta: {e_f}")
        return False, dt_val

    # 2. Localizar campos de hora, minutos y AM/PM por fila (leyendo value / aria-valuetext / aria-valuenow / innerText)
    try:
        def _leer_val_tiempo(el_t) -> str:
            try:
                val = el_t.evaluate(
                    """node => {
                        if (typeof node.value === 'string' && node.value.trim()) return node.value.trim();
                        const vt = node.getAttribute && node.getAttribute('aria-valuetext');
                        if (vt && vt.trim()) return vt.trim();
                        const it = (node.innerText || node.textContent || '').trim();
                        if (it) return it;
                        const vn = node.getAttribute && node.getAttribute('aria-valuenow');
                        if (vn !== null && vn !== '') return String(vn).trim();
                        return '';
                    }"""
                )
                return (val or "").strip()
            except Exception:
                return _leer_texto_elemento(el_t)

        def _visibles_de(sel: str) -> list:
            loc = page_meta.locator(sel)
            out = []
            for i in range(loc.count()):
                el_i = loc.nth(i)
                try:
                    if el_i.is_visible():
                        out.append(el_i)
                except Exception:
                    continue
            return out

        horas_els = _visibles_de(
            'input[aria-label*="hour" i], input[aria-label*="hora" i], '
            '[role="spinbutton"][aria-label*="hour" i], [role="spinbutton"][aria-label*="hora" i]'
        )
        mins_els = _visibles_de(
            'input[aria-label*="minute" i], input[aria-label*="minuto" i], '
            '[role="spinbutton"][aria-label*="minute" i], [role="spinbutton"][aria-label*="minuto" i]'
        )
        mer_els = _visibles_de(
            'input[aria-label*="meridiem" i], input[aria-label*="meridiano" i], '
            'input[aria-label*="am/pm" i], [role="spinbutton"][aria-label*="meridiem" i], '
            '[role="spinbutton"][aria-label*="meridiano" i], [role="spinbutton"][aria-label*="am/pm" i]'
        )

        filas_tiempo = []
        if horas_els and len(horas_els) == len(mins_els):
            for idx_r in range(len(horas_els)):
                mer_r = mer_els[idx_r] if idx_r < len(mer_els) else None
                filas_tiempo.append((horas_els[idx_r], mins_els[idx_r], mer_r))
        else:
            spins_vis = _visibles_de('[role="spinbutton"], input[maxlength="2"]')
            if not spins_vis:
                guardar_captura_debug(page_meta, "meta_sin_spinbuttons", "No se encontraron campos de hora visibles en Meta")
                return False, dt_val
            # Agrupar elementos por fila vertical (coordenada Y cercana <= 28px) y ordenar de izquierda a derecha
            con_pos = []
            for el_s in spins_vis:
                b = el_s.bounding_box()
                if b and b["y"] >= 140:
                    con_pos.append((b["y"], b["x"], el_s))
            con_pos.sort(key=lambda t: (round(t[0] / 30), t[1]))
            grupos_y: list[list] = []
            for y_v, x_v, el_s in con_pos:
                if not grupos_y or abs(y_v - grupos_y[-1][0][0]) > 30:
                    grupos_y.append([(y_v, x_v, el_s)])
                else:
                    grupos_y[-1].append((y_v, x_v, el_s))
            for g in grupos_y:
                g.sort(key=lambda t: t[1])
                els_g = [t[2] for t in g]
                if len(els_g) >= 2:
                    filas_tiempo.append((els_g[0], els_g[1], els_g[2] if len(els_g) >= 3 else None))

        registrar_log_programador(
            f"[Meta Hora] Detectadas {len(filas_tiempo)} fila(s) de tiempo "
            f"(horas={len(horas_els)}, mins={len(mins_els)}, meridiem={len(mer_els)})."
        )

        def _fijar_campo_num(el_num, valor_2d: str) -> str:
            for _ in range(2):
                _enfocar_elemento_seguro(page_meta, el_num, reintentos=2)
                page_meta.keyboard.press("Control+A")
                page_meta.keyboard.press("Backspace")
                page_meta.keyboard.type(valor_2d, delay=55)
                time.sleep(0.3)
                leido = re.sub(r"\D", "", _leer_val_tiempo(el_num))
                if leido and leido.zfill(2) == valor_2d:
                    return leido.zfill(2)
            leido = re.sub(r"\D", "", _leer_val_tiempo(el_num))
            return leido.zfill(2) if leido else ""

        def _normalizar_ampm(txt: str) -> str:
            t = re.sub(r"[^a-zA-Z]", "", (txt or "")).upper()
            if "PM" in t:
                return "PM"
            if "AM" in t:
                return "AM"
            return t

        def _fijar_meridiem(el_mer, deseado_ampm: str) -> str:
            for intento_m in range(3):
                _enfocar_elemento_seguro(page_meta, el_mer, reintentos=2)
                act = _normalizar_ampm(_leer_val_tiempo(el_mer))
                if act == deseado_ampm:
                    return deseado_ampm
                if intento_m == 0:
                    page_meta.keyboard.type("P" if deseado_ampm == "PM" else "A", delay=50)
                elif intento_m == 1:
                    page_meta.keyboard.press("ArrowDown")
                else:
                    page_meta.keyboard.press("ArrowUp")
                time.sleep(0.3)
                act = _normalizar_ampm(_leer_val_tiempo(el_mer))
                if act == deseado_ampm:
                    return deseado_ampm
            return _normalizar_ampm(_leer_val_tiempo(el_mer))

        for idx_fila, (el_h, el_m, el_mer) in enumerate(filas_tiempo):
            usa_12h = el_mer is not None
            hora_h = dt_val.strftime("%I") if usa_12h else dt_val.strftime("%H")
            hora_m = dt_val.strftime("%M")
            deseado_ampm = dt_val.strftime("%p").upper()

            antes_h = _leer_val_tiempo(el_h)
            antes_m = _leer_val_tiempo(el_m)
            antes_mer = _leer_val_tiempo(el_mer) if el_mer is not None else ""
            registrar_log_programador(
                f"[Meta Hora Fila #{idx_fila+1}] Antes='{antes_h}:{antes_m} {antes_mer}'. "
                f"Escribiendo {hora_h}:{hora_m}{' ' + deseado_ampm if usa_12h else ''}..."
            )

            val_h = _fijar_campo_num(el_h, hora_h)
            val_m = _fijar_campo_num(el_m, hora_m)
            val_mer = _fijar_meridiem(el_mer, deseado_ampm) if el_mer is not None else ""
            page_meta.keyboard.press("Tab")
            time.sleep(0.45)

            registrar_log_programador(
                f"[Meta Hora Fila #{idx_fila+1}] Objetivo={hora_h}:{hora_m}{' ' + deseado_ampm if usa_12h else ''} "
                f"| Leído={val_h}:{val_m}{' ' + val_mer if usa_12h else ''}"
            )
            if val_h != hora_h or val_m != hora_m or (usa_12h and val_mer != deseado_ampm):
                guardar_captura_debug(
                    page_meta,
                    f"meta_hora_incorrecta_fila{idx_fila+1}",
                    f"Fila {idx_fila+1} quedó en {val_h}:{val_m} {val_mer} (esperado {hora_h}:{hora_m} {deseado_ampm})",
                )
                return False, dt_val

        time.sleep(0.6)
    except Exception as e_h:
        guardar_captura_debug(page_meta, "meta_error_hora", f"Error fijando hora en Meta: {e_h}")
        return False, dt_val

    # 3. Candado final: verificar que NO aparezca ningún mensaje rojo de error de fecha/hora
    txt_err = _hay_error_fecha_meta(page_meta)
    if txt_err:
        guardar_captura_debug(page_meta, "meta_error_validacion_fecha", f"Meta rechazó fecha/hora: {txt_err}")
        return False, dt_val

    return True, dt_val
