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
        return ruta_png
    except Exception as e:
        registrar_log_programador(f"[DEBUG CAPTURA ERROR] No se pudo capturar ({prefijo}): {e} | {motivo}")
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


def _localizar_campo_texto(page, locator_o_candidatos, esperar_ms: int = 8000):
    """Devuelve el primer Locator visible de una lista de selectores o un Locator directo."""
    if not isinstance(locator_o_candidatos, (list, tuple)):
        loc = locator_o_candidatos
        loc.wait_for(state="visible", timeout=esperar_ms)
        return loc

    deadline = time.time() + (esperar_ms / 1000.0)
    while time.time() < deadline:
        for sel in locator_o_candidatos:
            try:
                cajas = page.locator(sel)
                total = min(cajas.count(), 8)
                for i in range(total):
                    cand = cajas.nth(i)
                    if not cand.is_visible():
                        continue
                    box = cand.bounding_box()
                    if box and box["width"] >= 120 and box["height"] >= 20:
                        return cand
            except Exception:
                continue
        time.sleep(0.35)
    return None


def escribir_texto_robusto(
    page,
    locator_o_candidatos,
    texto: str,
    nombre_campo: str = "descripcion",
    esperar_ms: int = 10000,
    verificar_min_chars: int = 4,
) -> bool:
    """
    Escribe texto en campos contenteditable (Lexical/Draft.js/Polymer) o inputs estándar con:
    1. Espera de visibilidad, scroll y clic real.
    2. Limpieza Control+A + Backspace.
    3. Inserción preservando saltos de línea con Shift+Enter.
    4. Verificación obligatoria leyendo el texto real del DOM.
    5. Métodos alternativos (execCommand('insertText') y escritura por bloques) si el primero falla.
    6. Captura de error en ./data/debug_bot/ y return False si el campo sigue vacío.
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

    def _focar_y_limpiar():
        el.scroll_into_view_if_needed()
        time.sleep(0.2)
        el.click(force=True)
        time.sleep(0.25)
        page.keyboard.press("Control+A")
        time.sleep(0.1)
        page.keyboard.press("Backspace")
        time.sleep(0.2)

    # Método 1: insert_text línea por línea + Shift+Enter
    try:
        _focar_y_limpiar()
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
        _focar_y_limpiar()
        el.evaluate(
            """(node, txt) => {
                node.focus();
                try {
                    document.execCommand('selectAll', false, null);
                    document.execCommand('delete', false, null);
                    document.execCommand('insertText', false, txt);
                } catch (e) {}
                node.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: txt }));
            }""",
            texto_limpio,
        )
        time.sleep(0.5)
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

    # Método 3: escritura por bloques con keyboard.type
    try:
        _focar_y_limpiar()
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


def esperar_carga_media_meta(page_meta, es_video: bool = False, timeout_seg: int = 35):
    """
    Espera a que Meta Business Suite procese el archivo adjunto y estabilice el compositor
    antes de escribir la descripción (evita que Meta limpie el textbox al terminar de subir).
    """
    espera_base = 6 if es_video else 4
    time.sleep(espera_base)
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        cerrar_popups_intrusivos(page_meta)
        try:
            # Revisar si todavía aparece texto de subida en progreso
            cargando = page_meta.locator(
                ':text("Uploading"), :text("Subiendo"), :text("Processing"), :text("Procesando")'
            )
            hay_carga = False
            for i in range(min(cargando.count(), 4)):
                if cargando.nth(i).is_visible():
                    hay_carga = True
                    break

            caja = page_meta.locator(
                'div[role="textbox"][contenteditable="true"], div[contenteditable="true"][data-lexical-editor="true"]'
            ).first
            if caja.count() > 0 and caja.is_visible() and not hay_carga:
                time.sleep(1.5)
                return
        except Exception:
            pass
        time.sleep(1.5)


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


def configurar_fecha_hora_youtube(page_yt, dt_prog: datetime) -> tuple[bool, datetime]:
    """
    Configura fecha y hora en YouTube Studio de forma independiente al idioma (ES/EN, 24h/12h),
    ajustando horarios pasados y verificando ausencia de errores en pantalla.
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
        guardar_captura_debug(page_yt, "yt_sin_datepicker", "No apareció #datepicker-trigger en YouTube Studio")
        return False, dt_val

    # 2. Leer formato actual del trigger y rellenar fecha
    try:
        muestra_fecha = re.sub(r"\s+", " ", trigger_fecha.inner_text(timeout=3000)).strip()
        es_ingles = any(mes.lower() in muestra_fecha.lower() for mes in MESES_EN_CORTO.values())
        fecha_objetivo = (
            f"{MESES_EN_CORTO[dt_val.month]} {dt_val.day}, {dt_val.year}"
            if es_ingles
            else _formatear_fecha_segun_muestra(dt_val, muestra_fecha)
        )
        # Si la muestra era español con mes texto, asegurar formato ES
        if not es_ingles and not re.search(r"\d{1,2}[/\-]\d{1,2}[/\-]\d{4}", muestra_fecha):
            fecha_objetivo = f"{dt_val.day} {MESES_ES_CORTO[dt_val.month]} {dt_val.year}"

        registrar_log_programador(f"[YT Fecha] Muestra DOM='{muestra_fecha}' -> escribiendo '{fecha_objetivo}'")
        trigger_fecha.click(timeout=5000)
        time.sleep(0.8)

        inp_cal = page_yt.locator('ytcp-date-picker input, tp-yt-paper-dialog input').first
        if inp_cal.count() > 0 and inp_cal.is_visible():
            inp_cal.click()
            inp_cal.evaluate("el => { el.focus(); if (el.select) el.select(); }")
            page_yt.keyboard.press("Backspace")
            page_yt.keyboard.insert_text(fecha_objetivo)
            page_yt.keyboard.press("Enter")
        else:
            page_yt.keyboard.press("Control+A")
            page_yt.keyboard.insert_text(fecha_objetivo)
            page_yt.keyboard.press("Enter")
        time.sleep(0.8)
        if page_yt.locator('ytcp-date-picker').is_visible():
            page_yt.keyboard.press("Escape")
            time.sleep(0.4)
    except Exception as e_f:
        guardar_captura_debug(page_yt, "yt_error_fecha", f"Error fijando fecha YT: {e_f}")
        return False, dt_val

    # 3. Detectar formato de hora (12h AM/PM vs 24h) y seleccionar/escribir hora
    try:
        inp_hora = page_yt.locator('ytcp-time-of-day-picker input, ytcp-visibility-scheduler input').last
        muestra_hora = ""
        if inp_hora.count() > 0 and inp_hora.is_visible():
            try:
                muestra_hora = (inp_hora.input_value(timeout=1500) or "").strip()
            except Exception:
                muestra_hora = ""
            inp_hora.scroll_into_view_if_needed()
            inp_hora.click(force=True)
            time.sleep(0.8)

        usa_12h = ("am" in muestra_hora.lower()) or ("pm" in muestra_hora.lower())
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
            hora_teclado = f"{dt_val.hour}:{dt_val.strftime('%M')}"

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
            registrar_log_programador(f"[YT Hora] Seleccionada en menú: '{seleccionado_js}'")
        else:
            page_yt.keyboard.press("Control+A")
            page_yt.keyboard.press("Backspace")
            page_yt.keyboard.insert_text(hora_teclado)
            time.sleep(0.25)
            page_yt.keyboard.press("Enter")
            page_yt.keyboard.press("Tab")
            registrar_log_programador(f"[YT Hora] Ingresada por teclado: '{hora_teclado}'")
        time.sleep(0.7)
    except Exception as e_h:
        guardar_captura_debug(page_yt, "yt_error_hora", f"Error fijando hora YT: {e_h}")
        return False, dt_val

    # 4. Verificar que no haya mensaje de error de fecha/hora en el scheduler
    try:
        err_sched = page_yt.locator('ytcp-visibility-scheduler .error-message, ytcp-date-picker .error').first
        if err_sched.count() > 0 and err_sched.is_visible():
            msg_e = (err_sched.inner_text() or "").strip()
            if msg_e:
                guardar_captura_debug(page_yt, "yt_fecha_invalida", f"YouTube reportó error de fecha/hora: {msg_e}")
                return False, dt_val
    except Exception:
        pass

    return True, dt_val


def configurar_fecha_hora_meta(page_meta, dt_prog: datetime) -> tuple[bool, datetime]:
    """
    Configura fecha y hora en Meta Business Suite leyendo el formato precargado en el DOM
    y detectando automáticamente si los spinbuttons de hora usan formato 12h (AM/PM) o 24h.
    """
    dt_val = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=False)
    cerrar_popups_intrusivos(page_meta)

    # 1. Rellenar cada input de fecha visible inferido desde su propio valor/placeholder
    try:
        cajas_fecha = page_meta.locator(
            'input[placeholder*="mm" i], input[placeholder*="dd" i], input[placeholder*="yyyy" i], '
            'input[placeholder*="aaaa" i], input[value*="202"]'
        )
        if cajas_fecha.count() == 0:
            cajas_fecha = page_meta.locator('div:has(> svg) + div input, input[type="text"]')

        fechas_tocadas = 0
        for i in range(cajas_fecha.count()):
            inp = cajas_fecha.nth(i)
            if not inp.is_visible():
                continue
            box = inp.bounding_box()
            if not box or box["y"] < 140 or box["width"] < 60:
                continue

            val_actual = ""
            ph_actual = ""
            try:
                val_actual = (inp.input_value(timeout=1000) or "").strip()
            except Exception:
                pass
            try:
                ph_actual = (inp.get_attribute("placeholder") or "").strip()
            except Exception:
                pass

            muestra = val_actual or ph_actual
            # Saltar inputs de texto que claramente no son fecha
            if muestra and not (
                re.search(r"\d{4}", muestra)
                or any(k in muestra.lower() for k in ("mm", "dd", "yyyy", "aaaa", "/", "-"))
            ):
                continue

            fecha_str = _formatear_fecha_segun_muestra(dt_val, muestra)
            registrar_log_programador(f"[Meta Fecha #{fechas_tocadas+1}] Muestra='{muestra}' -> '{fecha_str}'")

            inp.scroll_into_view_if_needed()
            inp.click(force=True)
            time.sleep(0.35)
            inp.evaluate("el => { el.focus(); if (el.select) el.select(); }")
            time.sleep(0.15)
            page_meta.keyboard.press("Control+A")
            page_meta.keyboard.press("Backspace")
            page_meta.keyboard.insert_text(fecha_str)
            time.sleep(0.2)
            page_meta.keyboard.press("Enter")
            page_meta.keyboard.press("Tab")
            time.sleep(0.45)
            fechas_tocadas += 1

        if fechas_tocadas == 0:
            guardar_captura_debug(page_meta, "meta_sin_input_fecha", "No se encontró ningún input de fecha visible en Meta")
            return False, dt_val
    except Exception as e_f:
        guardar_captura_debug(page_meta, "meta_error_fecha", f"Error fijando fecha en Meta: {e_f}")
        return False, dt_val

    # 2. Detectar si Meta usa spinbuttons de 12h (con AM/PM) o 24h
    try:
        spins = page_meta.locator('[role="spinbutton"]')
        visibles = []
        for idx_sp in range(spins.count()):
            sp = spins.nth(idx_sp)
            if sp.is_visible():
                visibles.append(sp)

        if not visibles:
            guardar_captura_debug(page_meta, "meta_sin_spinbuttons", "No se encontraron spinbuttons de hora en Meta")
            return False, dt_val

        textos_sp = [(sp.inner_text() or "").strip().upper() for sp in visibles]
        usa_12h = any(t in ("AM", "PM", "A.M.", "P.M.") or "AM" in t or "PM" in t for t in textos_sp)
        grupo_size = 3 if usa_12h else 2

        hora_h = dt_val.strftime("%I") if usa_12h else dt_val.strftime("%H")
        hora_m = dt_val.strftime("%M")
        deseado_ampm = dt_val.strftime("%p").upper()

        registrar_log_programador(
            f"[Meta Hora] Detectado formato {'12h (AM/PM)' if usa_12h else '24h'} "
            f"({len(visibles)} spinbuttons) -> {hora_h}:{hora_m}{' ' + deseado_ampm if usa_12h else ''}"
        )

        for idx_v, sp in enumerate(visibles):
            sp.scroll_into_view_if_needed()
            sp.click(force=True)
            time.sleep(0.2)
            pos = idx_v % grupo_size
            if pos == 0:
                page_meta.keyboard.type(hora_h, delay=55)
            elif pos == 1:
                page_meta.keyboard.type(hora_m, delay=55)
            elif usa_12h and pos == 2:
                txt_act = (sp.inner_text() or "").strip().upper()
                if deseado_ampm not in txt_act:
                    page_meta.keyboard.press("KeyP" if deseado_ampm == "PM" else "KeyA")
                    time.sleep(0.2)
                    txt_nuevo = (sp.inner_text() or "").strip().upper()
                    if deseado_ampm not in txt_nuevo:
                        page_meta.keyboard.press("ArrowDown")
            time.sleep(0.2)

        page_meta.keyboard.press("Tab")
        time.sleep(0.8)
    except Exception as e_h:
        guardar_captura_debug(page_meta, "meta_error_hora", f"Error fijando hora en Meta: {e_h}")
        return False, dt_val

    # 3. Verificar que no haya mensaje de error de fecha/hora en pantalla
    try:
        err_meta = page_meta.locator(
            ':text("must be at least"), :text("debe ser al menos"), :text("invalid date"), '
            ':text("fecha no válida"), :text("between 20 minutes"), :text("entre 20 minutos")'
        ).first
        if err_meta.count() > 0 and err_meta.is_visible():
            txt_err = (err_meta.inner_text() or "").strip()
            guardar_captura_debug(page_meta, "meta_error_validacion_fecha", f"Meta rechazó fecha/hora: {txt_err}")
            return False, dt_val
    except Exception:
        pass

    return True, dt_val
