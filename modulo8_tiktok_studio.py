import os
import re
import sys
import time
import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

from bot_ui_helpers import (
    cerrar_popups_intrusivos,
    registrar_log_programador,
)

COLA_TIKTOK_FILE = Path("./data/cola_tiktok.json")
PROGRAMADOS_TIKTOK_FILE = Path("./data/tiktok_programados.json")
ESTADO_TIKTOK_FILE = Path("./data/estado_tiktok.json")
DEBUG_TIKTOK_DIR = Path("./data/debug_bot/tiktok")
PERFIL_TIKTOK_DIR = Path("./perfil_tiktok")

TIKTOK_STUDIO_HOME = "https://www.tiktok.com/tiktokstudio"
TIKTOK_STUDIO_UPLOAD = "https://www.tiktok.com/tiktokstudio/upload"

MESES_ES_LARGO = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril", 5: "mayo", 6: "junio",
    7: "julio", 8: "agosto", 9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
}
MESES_EN_LARGO = {
    1: "january", 2: "february", 3: "march", 4: "april", 5: "may", 6: "june",
    7: "july", 8: "august", 9: "september", 10: "october", 11: "november", 12: "december",
}


def _pausa_humana(min_seg: float = 0.7, max_seg: float = 1.5):
    time.sleep(random.uniform(min_seg, max_seg))


def _aceptar_dialogo_seguro(dialog):
    try:
        dialog.accept()
    except Exception:
        pass


def _vincular_dialogo(page):
    try:
        page.on("dialog", _aceptar_dialogo_seguro)
    except Exception:
        pass


def _cargar_json(ruta: Path, defecto):
    if not ruta.exists():
        return defecto
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def _guardar_json(ruta: Path, datos):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def actualizar_estado_tiktok(estado: dict):
    estado["actualizado"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    estado["pid"] = os.getpid()
    _guardar_json(ESTADO_TIKTOK_FILE, estado)


def guardar_captura_tiktok(page, prefijo: str, motivo: str = "") -> Path | None:
    DEBUG_TIKTOK_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    nombre = re.sub(r"[^\w\-]", "_", prefijo)[:45] or "tiktok"
    ruta_png = DEBUG_TIKTOK_DIR / f"{ts}_{nombre}.png"
    try:
        page.screenshot(path=str(ruta_png), full_page=False)
        registrar_log_programador(f"[TikTok Captura] {ruta_png.name} | {motivo or prefijo}")
        return ruta_png
    except Exception as e:
        registrar_log_programador(f"[TikTok Captura Error] {e} | {motivo}")
        return None


def _lanzar_contexto_tiktok(playwright):
    """Lanza navegador persistente en PERFIL_TIKTOK_DIR probando Chrome/Edge instalados y luego Chromium."""
    PERFIL_TIKTOK_DIR.mkdir(parents=True, exist_ok=True)
    args = ["--disable-blink-features=AutomationControlled", "--start-maximized"]
    for canal in ("chrome", "msedge", None):
        try:
            kwargs = {
                "user_data_dir": str(PERFIL_TIKTOK_DIR.resolve()),
                "headless": False,
                "args": args,
                "no_viewport": True,
            }
            if canal:
                kwargs["channel"] = canal
            ctx = playwright.chromium.launch_persistent_context(**kwargs)
            registrar_log_programador(f"[TikTok Browser] Contexto abierto con canal: {canal or 'chromium'}")
            return ctx
        except Exception:
            continue
    raise RuntimeError("No se pudo abrir ningún navegador Chromium/Chrome/Edge para TikTok Studio.")


def validar_ventana_tiktok(dt_prog: datetime) -> datetime:
    """
    Valida la ventana permitida por TikTok Studio:
    - Mínimo +20 min desde ahora (si está antes, ajusta a +25 min).
    - Máximo +10 días desde ahora (si se pasa, recorta a +9d 23h).
    - Redondea los minutos hacia arriba al múltiplo de 5 más cercano.
    """
    ahora = datetime.now()
    min_dt = ahora + timedelta(minutes=20)
    max_dt = ahora + timedelta(days=10) - timedelta(minutes=10)
    dt_final = dt_prog

    if dt_final < min_dt:
        dt_nuevo = ahora + timedelta(minutes=25)
        registrar_log_programador(
            f"[TikTok Ventana] Fecha {dt_prog.strftime('%Y-%m-%d %H:%M')} estaba a <20 min; ajustada a {dt_nuevo.strftime('%Y-%m-%d %H:%M')}."
        )
        dt_final = dt_nuevo
    elif dt_final > max_dt:
        dt_nuevo = ahora + timedelta(days=9, hours=23)
        registrar_log_programador(
            f"[TikTok Ventana] Fecha {dt_prog.strftime('%Y-%m-%d %H:%M')} superaba 10 días; ajustada a {dt_nuevo.strftime('%Y-%m-%d %H:%M')}."
        )
        dt_final = dt_nuevo

    resto_5 = dt_final.minute % 5
    if resto_5 != 0:
        dt_red = dt_final + timedelta(minutes=(5 - resto_5))
        registrar_log_programador(
            f"[TikTok Ventana] Minutos redondeados a múltiplo de 5: {dt_final.strftime('%H:%M')} -> {dt_red.strftime('%H:%M')}."
        )
        dt_final = dt_red

    return dt_final.replace(second=0, microsecond=0)


def _descartar_borrador_tiktok(page):
    """Si al abrir /upload aparece 'Un video que estabas editando no se guardó', pulsa Descartar/Discard."""
    for scope in [page] + list(page.frames):
        try:
            aviso = scope.locator(
                ':text("no se guardó"), :text("no se guardo"), :text("estabas editando"), '
                ':text("wasn\'t saved"), :text("were editing")'
            ).first
            if aviso.count() > 0 and aviso.is_visible(timeout=800):
                btn_desc = (
                    scope.get_by_role("button", name="Descartar", exact=True)
                    .or_(scope.get_by_role("button", name="Discard", exact=True))
                    .or_(scope.locator('button:has-text("Descartar"), button:has-text("Discard")'))
                ).first
                if btn_desc.count() > 0 and btn_desc.is_visible(timeout=1000):
                    btn_desc.click(force=True)
                    registrar_log_programador("[TikTok Inicio] Borrador residual descartado ('Descartar').")
                    time.sleep(1.2)
                    return
        except Exception:
            continue


def _comprobacion_en_curso_tiktok(page) -> bool:
    """Devuelve True si en la página/frames sigue visible 'Verificación en curso' / 'Checking' / 'Comprobando'."""
    for scope in [page] + list(page.frames):
        try:
            activo = scope.evaluate(
                """() => {
                    const txt = (document.body ? document.body.innerText : '') || '';
                    return /(Verificaci[oó]n en curso|Checking\\b|Comprobando\\b)/i.test(txt);
                }"""
            )
            if activo:
                return True
        except Exception:
            continue
    return False


def _esperar_comprobaciones_tiktok(page, timeout_seg: int = 60) -> bool:
    """
    [TikTok 5/6] Hace scroll a 'Comprobaciones'/'Checks' y espera hasta 60s (polling 2s)
    a que desaparezca 'Verificación en curso' / 'Checking' / 'Comprobando'.
    """
    for scope in [page] + list(page.frames):
        for lbl in ("Comprobaciones", "Checks"):
            try:
                loc = scope.get_by_text(lbl, exact=False).first
                if loc.count() > 0:
                    loc.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                    time.sleep(0.35)
                    break
            except Exception:
                continue

    if not _comprobacion_en_curso_tiktok(page):
        registrar_log_programador("[TikTok 5/6] Comprobaciones finalizadas.")
        return True

    registrar_log_programador("[TikTok 5/6] Esperando a que terminen las 'Comprobaciones' (máx 60s)...")
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        time.sleep(2.0)
        if not _comprobacion_en_curso_tiktok(page):
            registrar_log_programador(
                f"[TikTok 5/6] Comprobaciones finalizadas tras {int(time.time() - inicio)}s."
            )
            return True

    registrar_log_programador("[TikTok 5/6] Timeout 60s esperando comprobaciones; continuando con manejo de modal.")
    return False


def _radio_programacion_activo_tiktok(page) -> bool:
    for scope in [page] + list(page.frames):
        try:
            ok = scope.evaluate(
                """() => {
                    const r = document.querySelector('input[type="radio"][value="schedule"]');
                    if (r && r.checked) return true;
                    const radios = Array.from(document.querySelectorAll('input[type="radio"]'));
                    for (const inp of radios) {
                        if (!inp.checked) continue;
                        const lbl = (inp.closest('label') || inp.parentElement);
                        const t = (lbl ? lbl.innerText : '').toLowerCase();
                        if (t.includes('programaci') || t.includes('schedule') || t.includes('programar')) return true;
                    }
                    return false;
                }"""
            )
            if ok:
                return True
        except Exception:
            continue
    return False


def _manejar_modal_seguir_publicacion_tiktok(page, max_seg: float = 6.0) -> bool:
    """
    Durante max_seg (6s) tras pulsar Programar, revisa si aparece el modal de comprobación en curso
    ('¿Seguir con la publicación?', 'Verificación en curso', 'Continue to post', 'still checking').
    Si aparece y el radio Programación sigue activo, pulsa su botón primario de confirmación (ignorando Cancelar).
    """
    inicio = time.time()
    while time.time() - inicio < max_seg:
        for scope in [page] + list(page.frames):
            try:
                modal = scope.locator(
                    'div[role="dialog"]:has-text("Seguir con la publicación"), '
                    'div[role="dialog"]:has-text("Verificación en curso"), '
                    'div[role="dialog"]:has-text("Continue to post"), '
                    'div[role="dialog"]:has-text("still checking"), '
                    'div[class*="modal" i]:has-text("Seguir con la publicación"), '
                    'div[class*="modal" i]:has-text("Continue to post")'
                ).first
                if modal.count() == 0 or not modal.is_visible(timeout=250):
                    continue

                if not _radio_programacion_activo_tiktok(page):
                    registrar_log_programador("[TikTok 5/6] Aviso: modal detectado pero radio Programación no confirmado; no se pulsa.")
                    return False

                btn_ok = modal.locator(
                    'button:has-text("Publicar ahora"), '
                    'button:has-text("Post now"), '
                    'button:has-text("Continuar"), '
                    'button:has-text("Confirmar"), '
                    'button:has-text("Schedule anyway"), '
                    'button:has-text("Seguir")'
                ).last
                if btn_ok.count() > 0 and btn_ok.is_visible(timeout=500):
                    txt_b = (btn_ok.inner_text(timeout=500) or "").strip().lower()
                    if "cancel" not in txt_b:
                        btn_ok.click(force=True)
                        registrar_log_programador(f"[TikTok 5/6] Modal de comprobación aceptado ('{txt_b}').")
                        time.sleep(1.0)
                        return True
            except Exception:
                continue
        time.sleep(0.4)
    return False


def _cerrar_popups_tiktok(page):
    """Cierra el modal 'Obtén una vista previa de tu video en tu teléfono' ('Entendido') y tooltips de TikTok."""
    cerrar_popups_intrusivos(page)
    selectores = [
        'button:has-text("Entendido")',
        'button:has-text("Got it")',
        'button:has-text("Cerrar")',
        'button:has-text("Close")',
        'div[role="dialog"] button:has-text("Entendido")',
        'div[role="dialog"] button:has-text("OK")',
    ]
    for scope in [page] + list(page.frames):
        for sel in selectores:
            try:
                loc = scope.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=250):
                    loc.click(timeout=1000, force=True)
                    time.sleep(0.3)
            except Exception:
                continue


def _esperar_si_hay_captcha(page, max_seg: int = 120) -> bool:
    """Si aparece captcha o verificación de seguridad en TikTok, pausa hasta 120s para resolución manual."""
    sel_captcha = (
        'div[id*="captcha" i], div[class*="captcha" i], iframe[src*="captcha" i], '
        ':text("Verify to continue"), :text("Verifica para continuar"), '
        ':text("Drag the slider"), :text("Arrastra el control")'
    )
    try:
        loc = page.locator(sel_captcha).first
        if loc.count() == 0 or not loc.is_visible():
            return True
    except Exception:
        return True

    registrar_log_programador(
        f"[TikTok Seguridad] Captcha/verificación detectada. Pausando hasta {max_seg}s para resolución manual..."
    )
    actualizar_estado_tiktok({
        "activo": True,
        "estado": "⚠️ Captcha detectado en TikTok Studio — resuélvelo manualmente en el navegador (máx 120s)...",
    })
    inicio = time.time()
    while time.time() - inicio < max_seg:
        time.sleep(3)
        try:
            loc = page.locator(sel_captcha).first
            if loc.count() == 0 or not loc.is_visible():
                registrar_log_programador("[TikTok Seguridad] Verificación completada por el usuario. Continuando...")
                time.sleep(2)
                return True
        except Exception:
            return True

    guardar_captura_tiktok(page, "tiktok_captcha_timeout", "Captcha no resuelto en 120s")
    return False


def _esperar_subida_tiktok(page, timeout_seg: int = 240) -> tuple[bool, str]:
    """
    [TikTok 1/6] Detecta carga real en español e inglés:
    Termina cuando desaparece Subiendo/Uploading/Quedan y es visible Cargado/Uploaded o Reemplazar/Replace.
    """
    time.sleep(3.5)
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        if not _esperar_si_hay_captcha(page, max_seg=120):
            return False, "TikTok: captcha no resuelto en 120s"
        _cerrar_popups_tiktok(page)

        for scope in [page] + list(page.frames):
            try:
                info = scope.evaluate(
                    """() => {
                        const txt = (document.body ? document.body.innerText : '') || '';
                        const subiendo = /(\\bSubiendo\\b|\\bUploading\\b|\\bQuedan\\s+\\d)/i.test(txt);
                        const cargado = /(\\bCargado\\b|\\bUploaded\\b)/i.test(txt);
                        let hayReemplazar = false;
                        document.querySelectorAll('button, [role="button"]').forEach(b => {
                            const t = (b.innerText || '').trim().toLowerCase();
                            const r = b.getBoundingClientRect();
                            if (r.width > 0 && r.height > 0 && (t === 'reemplazar' || t === 'replace')) {
                                hayReemplazar = true;
                            }
                        });
                        return { subiendo, cargado, hayReemplazar };
                    }"""
                )
                if not info.get("subiendo") and (info.get("cargado") or info.get("hayReemplazar")):
                    time.sleep(1.5)
                    _cerrar_popups_tiktok(page)
                    registrar_log_programador(
                        f"[TikTok 1/6] Carga confirmada (Cargado={info.get('cargado')}, Reemplazar={info.get('hayReemplazar')})."
                    )
                    return True, "ok"
            except Exception:
                continue
        time.sleep(2.0)

    motivo = f"TikTok: la carga del video no terminó en {timeout_seg}s"
    guardar_captura_tiktok(page, "tiktok_timeout_upload", motivo)
    return False, motivo


def _localizar_editor_caption_tiktok(page):
    """
    Busca el editor Draft.js de Descripción en `page` y `page.frames` en orden estricto:
    1) div.public-DraftEditor-content[contenteditable="true"]
    2) div[contenteditable="true"][role="combobox"]
    3) [class*="caption"] div[contenteditable="true"]
    4) Cualquier div[contenteditable="true"] visible debajo de 'Descripción'/'Description'.
    """
    selectores = [
        'div.public-DraftEditor-content[contenteditable="true"]',
        'div[contenteditable="true"][role="combobox"]',
        '[class*="caption"] div[contenteditable="true"]',
    ]
    scopes = [page] + list(page.frames)

    for sel in selectores:
        for scope in scopes:
            try:
                locs = scope.locator(sel)
                for i in range(min(locs.count(), 6)):
                    cand = locs.nth(i)
                    renderizado = cand.evaluate(
                        """el => {
                            const st = window.getComputedStyle(el);
                            if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
                            const r = el.getBoundingClientRect();
                            return r.width >= 100 || el.offsetWidth >= 100;
                        }"""
                    )
                    if renderizado:
                        cand.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                        time.sleep(0.25)
                        if cand.is_visible():
                            return scope, cand
            except Exception:
                continue

    # 4) Fallback: cualquier div[contenteditable="true"] debajo del texto Descripción / Description
    for scope in scopes:
        try:
            y_desc = 0
            for lbl in ("Descripción", "Description"):
                l_el = scope.get_by_text(lbl, exact=False).first
                if l_el.count() > 0 and l_el.is_visible():
                    b_l = l_el.bounding_box()
                    if b_l:
                        y_desc = b_l["y"]
                        break
            locs = scope.locator('div[contenteditable="true"]')
            for i in range(min(locs.count(), 8)):
                cand = locs.nth(i)
                cand.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                time.sleep(0.2)
                if not cand.is_visible():
                    continue
                b = cand.bounding_box()
                if b and b["width"] >= 120 and b["y"] >= max(60, y_desc - 30):
                    return scope, cand
        except Exception:
            continue

    return None, None


def _escribir_descripcion_tiktok(page, descripcion: str, nombre_archivo_stem: str) -> tuple[bool, str]:
    """
    [TikTok 2/6] Reescribe y verifica la descripción en Draft.js (borrando el nombre precargado clip_...).
    """
    texto_obj = re.sub(r"\s+", " ", (descripcion or "").replace("\r", "")).strip()
    if not texto_obj:
        return False, "TikTok: descripción vacía"

    scope, editor = _localizar_editor_caption_tiktok(page)
    if editor is None:
        motivo = "TikTok: no se encontró el editor Draft.js de Descripción"
        guardar_captura_tiktok(page, "tiktok_sin_editor_desc", motivo)
        return False, motivo

    stem_low = (nombre_archivo_stem or "").strip().lower()
    palabras_ref = [p.lower() for p in texto_obj.split() if len(p) >= 3][:4]

    def _desc_verificada(actual: str) -> bool:
        act_norm = re.sub(r"\s+", " ", (actual or "")).strip().lower()
        if not act_norm:
            return False
        if stem_low and act_norm == stem_low:
            return False
        if stem_low and act_norm.startswith("clip_") and stem_low in act_norm and len(act_norm) <= len(stem_low) + 6:
            return False
        coinc = sum(1 for p in palabras_ref if p in act_norm)
        return coinc >= min(2, len(palabras_ref)) and len(act_norm) >= min(15, len(texto_obj) // 2)

    for intento in range(3):
        try:
            _cerrar_popups_tiktok(page)
            editor.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
            time.sleep(0.25)

            box = editor.bounding_box()
            if box:
                page.mouse.click(box["x"] + min(60, box["width"] / 2), box["y"] + min(24, box["height"] / 2))
            else:
                editor.click(force=True)
            time.sleep(0.3)

            # Confirmar document.activeElement dentro del editor
            enfocado = editor.evaluate(
                "el => document.activeElement === el || (el.contains && el.contains(document.activeElement))"
            )
            if not enfocado:
                editor.evaluate("el => el.focus()")
                time.sleep(0.25)

            # Borrar el nombre precargado (clip_04_score88) con Ctrl+A + Backspace y respaldo Ctrl+A + Delete
            page.keyboard.press("Control+A")
            time.sleep(0.15)
            page.keyboard.press("Backspace")
            time.sleep(0.25)

            restante = (editor.inner_text(timeout=1500) or "").strip()
            if restante:
                page.keyboard.press("Control+A")
                time.sleep(0.12)
                page.keyboard.press("Delete")
                time.sleep(0.25)

            # Escribir texto normalizado (en intento 1 insert_text directo; en intento 2 por palabras cerrando menú # con Escape)
            if intento == 0:
                page.keyboard.insert_text(texto_obj)
                time.sleep(0.4)
                page.keyboard.press("Escape")
            elif intento == 1:
                for tok in texto_obj.split():
                    page.keyboard.insert_text(tok + " ")
                    time.sleep(0.06)
                    if tok.startswith("#"):
                        page.keyboard.press("Escape")
                        time.sleep(0.06)
            else:
                editor.evaluate(
                    """(node, txt) => {
                        node.focus();
                        try {
                            document.execCommand('selectAll', false, null);
                            document.execCommand('delete', false, null);
                            document.execCommand('insertText', false, txt);
                        } catch (e) {}
                        node.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: txt }));
                    }""",
                    texto_obj,
                )
                time.sleep(0.4)
                page.keyboard.press("Escape")

            time.sleep(0.6)
            leido = (editor.inner_text(timeout=1500) or "").strip()
            registrar_log_programador(f"[TikTok 2/6 Intento {intento+1}] Descripción en DOM ({len(leido)} chars): '{leido[:70]}'")
            if _desc_verificada(leido):
                registrar_log_programador("[TikTok 2/6] Descripción verificada correctamente (nombre de archivo reemplazado).")
                return True, "ok"
        except Exception as e_d:
            registrar_log_programador(f"[TikTok 2/6 Aviso Intento {intento+1}] {e_d}")

    motivo = f"TikTok: no se pudo reemplazar la descripción (quedó igual a '{nombre_archivo_stem}' o vacía)"
    guardar_captura_tiktok(page, f"tiktok_desc_fallida_{nombre_archivo_stem}", motivo)
    return False, motivo


def _obtener_boton_programar_final(page):
    """Devuelve el botón final SOLO si dice Programar / Schedule (jamás Publicar / Post)."""
    scopes = [page] + list(page.frames)
    for scope in scopes:
        for sel in (
            'button:has-text("Programar")',
            'button:has-text("Schedule")',
            'button[data-e2e="post_video_button"]',
        ):
            try:
                locs = scope.locator(sel)
                for i in range(locs.count()):
                    btn = locs.nth(i)
                    if not btn.is_visible():
                        continue
                    txt = (btn.inner_text(timeout=800) or "").strip().lower()
                    if ("programar" in txt or "schedule" in txt) and ("publicar" not in txt and "post" not in txt):
                        return btn
            except Exception:
                continue
    return None


def _activar_modo_programar_tiktok(page) -> tuple[bool, str]:
    """
    [TikTok 3/6] Scroll hasta 'Cuándo publicar' / 'When to post', clic en 'Programación' / 'Schedule'
    y candado anti-publicación directa comprobando que el botón rojo inferior cambió a 'Programar' / 'Schedule'.
    """
    scopes = [page] + list(page.frames)
    scope_activo = page

    # 1. Scroll explícito hasta "Cuándo publicar" / "When to post"
    for scope in scopes:
        for encabezado in ("Cuándo publicar", "When to post"):
            try:
                loc_enc = scope.get_by_text(encabezado, exact=False).first
                if loc_enc.count() > 0:
                    loc_enc.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                    time.sleep(0.5)
                    scope_activo = scope
                    break
            except Exception:
                continue

    # 2. Localizar y clicar radio/opción "Programación" / "Programar" / "Schedule"
    selectores_radio = [
        'label:has-text("Programación")',
        'label:has-text("Schedule")',
        'label:has-text("Programar")',
        'input[type="radio"][value="schedule"]',
        '[data-e2e="schedule-radio"]',
        'span:text-is("Programación")',
        'span:text-is("Schedule")',
    ]
    clicado = False
    for sel in selectores_radio:
        try:
            loc = scope_activo.locator(sel).first
            if loc.count() > 0:
                loc.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
                time.sleep(0.35)
                if loc.is_visible():
                    loc.click(force=True)
                    _pausa_humana(0.8, 1.4)
                    clicado = True
                    break
        except Exception:
            continue

    if not clicado:
        motivo = "TikTok: no se encontró el radio 'Programación'/'Schedule' bajo 'Cuándo publicar'"
        guardar_captura_tiktok(page, "tiktok_sin_radio_programacion", motivo)
        return False, motivo

    # 3. Candado anti-publicación directa: el botón rojo inferior DEBE decir Programar/Schedule
    btn_sched = _obtener_boton_programar_final(page)
    if btn_sched is None:
        motivo = "TikTok: el botón inferior sigue diciendo 'Publicar'/'Post' tras clicar Programación (abortado por seguridad)"
        guardar_captura_tiktok(page, "tiktok_candado_no_publicar", motivo)
        return False, motivo

    registrar_log_programador("[TikTok 3/6] 'Programación' activada y botón inferior confirmado como 'Programar/Schedule'.")
    return True, "ok"


MESES_ES_CORTO_TK = {
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic",
}
MESES_EN_CORTO_TK = {
    1: "jan", 2: "feb", 3: "mar", 4: "apr", 5: "may", 6: "jun",
    7: "jul", 8: "aug", 9: "sep", 10: "oct", 11: "nov", 12: "dec",
}


MESES_MAPA_TK = {
    "enero": 1, "ene": 1, "january": 1, "jan": 1,
    "febrero": 2, "feb": 2, "february": 2,
    "marzo": 3, "mar": 3, "march": 3,
    "abril": 4, "abr": 4, "april": 4, "apr": 4,
    "mayo": 5, "may": 5,
    "junio": 6, "jun": 6, "june": 6,
    "julio": 7, "jul": 7, "july": 7,
    "agosto": 8, "ago": 8, "august": 8, "aug": 8,
    "septiembre": 9, "sept": 9, "sep": 9, "september": 9,
    "octubre": 10, "oct": 10, "october": 10,
    "noviembre": 11, "nov": 11, "november": 11,
    "diciembre": 12, "dic": 12, "december": 12, "dec": 12,
}


def _parsear_anio_mes_texto(texto: str):
    """Extrae (anio, mes) de textos como 'Diciembre 2026', '14 dic 2026', 'Dec 14, 2026' o '2026-12-14'."""
    t = re.sub(r"\s+", " ", (texto or "")).strip().lower()
    if not t:
        return None
    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})(?:-\d{1,2})?\b", t)
    if m_iso:
        anio, mes = int(m_iso.group(1)), int(m_iso.group(2))
        if 1 <= mes <= 12:
            return (anio, mes)
    m_anio = re.search(r"\b(20\d{2})\b", t)
    if not m_anio:
        return None
    anio = int(m_anio.group(1))
    # Buscar nombres largos primero para evitar colisiones de prefijos
    for nombre in sorted(MESES_MAPA_TK.keys(), key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(nombre)}\.?(?![a-z])", t):
            return (anio, MESES_MAPA_TK[nombre])
    return None


def _inspeccionar_popup_calendario_tiktok(scope_sched, btn_rect: dict, dia_objetivo: int) -> dict:
    """
    Localiza el popup flotante del calendario encima del botón de fecha (conteniendo Dom/Lun/Mar o Sun/Mon/Tue),
    extrae el texto unido de la cabecera (mes + año), los botones < / > y las celdas del día objetivo.
    """
    js_cal = """({ btnRect, diaObj }) => {
        const isVis = (el) => {
            if (!el || el.nodeType !== 1) return false;
            const st = window.getComputedStyle(el);
            if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        };

        const collectAll = (root, out = []) => {
            if (!root) return out;
            const nodes = root.querySelectorAll ? root.querySelectorAll('*') : [];
            for (const el of nodes) {
                out.push(el);
                if (el.shadowRoot) collectAll(el.shadowRoot, out);
            }
            return out;
        };

        const all = collectAll(document.body);
        const reWeek = /\\b(dom|lun|mar|mi[eé]|jue|vie|s[aá]b|sun|mon|tue|wed|thu|fri|sat)\\b/i;

        // 1. Encontrar el contenedor más ajustado del calendario ubicado encima/cerca del botón de fecha
        let popup = null;
        let popupArea = Infinity;
        for (const el of all) {
            if (!isVis(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.width < 180 || r.width > 520 || r.height < 160 || r.height > 520) continue;
            if (r.bottom > btnRect.y + 45 || r.top < btnRect.y - 560) continue;
            if (r.right < btnRect.x - 160 || r.left > btnRect.x + btnRect.width + 260) continue;
            const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
            if (!txt || txt.length > 600) continue;
            const matches = txt.match(/\\b(dom|lun|mar|mi[eé]|jue|vie|s[aá]b|sun|mon|tue|wed|thu|fri|sat)\\b/gi) || [];
            if (matches.length < 3) continue;
            const area = r.width * r.height;
            if (area < popupArea) {
                popupArea = area;
                popup = el;
            }
        }

        if (!popup) return { ok: false };

        const pr = popup.getBoundingClientRect();
        const subNodes = collectAll(popup);

        // 2. Localizar la banda de los días de la semana (Dom..Sáb / Sun..Sat)
        let weekTop = pr.top + 48;
        let weekBottom = pr.top + 78;
        const weekYs = [];
        for (const el of subNodes) {
            if (!isVis(el)) continue;
            if (el.children && el.children.length > 0) continue;
            const t = (el.textContent || '').trim();
            if (t.length >= 2 && t.length <= 4 && reWeek.test(t)) {
                const r = el.getBoundingClientRect();
                weekYs.push({ top: r.top, bottom: r.bottom });
            }
        }
        if (weekYs.length >= 3) {
            weekTop = Math.min(...weekYs.map(w => w.top));
            weekBottom = Math.max(...weekYs.map(w => w.bottom));
        }

        // 3. Extraer cabecera completa (todo texto encima de la fila de días de la semana, uniendo subnodos)
        const headerParts = [];
        const seenHeader = new Set();
        for (const el of subNodes) {
            if (!isVis(el)) continue;
            if (el.children && el.children.length > 0) continue;
            const r = el.getBoundingClientRect();
            if (r.bottom <= weekTop + 2 && r.top >= pr.top - 2) {
                const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                if (t && !seenHeader.has(t + '@' + Math.round(r.left))) {
                    seenHeader.add(t + '@' + Math.round(r.left));
                    headerParts.push({ x: r.left, t });
                }
            }
        }
        headerParts.sort((a, b) => a.x - b.x);
        const cabecera = headerParts.map(p => p.t).join(' ').replace(/\\s+/g, ' ').trim();

        // 4. Localizar botones < y > en la cabecera del calendario
        let prevBtn = null;
        let nextBtn = null;
        const headerClickables = [];
        for (const el of subNodes) {
            if (!isVis(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.bottom > weekTop + 4 || r.top < pr.top - 2) continue;
            if (r.width < 12 || r.width > 56 || r.height < 12 || r.height > 56) continue;
            const tag = (el.tagName || '').toLowerCase();
            const cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
            const aria = (el.getAttribute('aria-label') || '').toLowerCase();
            const role = (el.getAttribute('role') || '').toLowerCase();
            const st = window.getComputedStyle(el);
            const esClick = tag === 'button' || role === 'button' || tag === 'svg' || st.cursor === 'pointer' || cls.includes('arrow') || cls.includes('prev') || cls.includes('next');
            if (!esClick) continue;
            const item = { cx: r.left + r.width / 2, cy: r.top + r.height / 2, left: r.left, aria, cls };
            if (cls.includes('arrow-left') || cls.includes('prev') || aria.includes('prev') || aria.includes('anterior')) {
                prevBtn = item;
            } else if (cls.includes('arrow-right') || cls.includes('next') || aria.includes('next') || aria.includes('siguiente')) {
                nextBtn = item;
            }
            headerClickables.push(item);
        }
        if ((!prevBtn || !nextBtn) && headerClickables.length >= 2) {
            headerClickables.sort((a, b) => a.left - b.left);
            if (!prevBtn) prevBtn = headerClickables[0];
            if (!nextBtn) nextBtn = headerClickables[headerClickables.length - 1];
        }

        // 5. Localizar celdas del día objetivo debajo de la fila de días de la semana
        const esColorGrisDeshabilitado = (colorStr) => {
            if (!colorStr) return false;
            const mRgba = colorStr.match(/rgba\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*([\\d.]+)\\s*\\)/i);
            if (mRgba) {
                const a = parseFloat(mRgba[4]);
                if (a < 0.55) return true;
                const r = parseInt(mRgba[1], 10), g = parseInt(mRgba[2], 10), b = parseInt(mRgba[3], 10);
                if (r > 155 && g > 155 && b > 155 && Math.abs(r - g) < 20 && Math.abs(g - b) < 20) return true;
            }
            const mRgb = colorStr.match(/rgb\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)\\s*\\)/i);
            if (mRgb) {
                const r = parseInt(mRgb[1], 10), g = parseInt(mRgb[2], 10), b = parseInt(mRgb[3], 10);
                if (r > 155 && g > 155 && b > 155 && Math.abs(r - g) < 20 && Math.abs(g - b) < 20) return true;
            }
            return false;
        };

        const diaTxt = String(diaObj);
        const dias = [];
        for (const el of subNodes) {
            if (!isVis(el)) continue;
            if (el.children && el.children.length > 0) continue;
            const t = (el.textContent || '').trim();
            if (t !== diaTxt) continue;
            const r = el.getBoundingClientRect();
            if (r.top < weekBottom - 2 || r.bottom > pr.bottom + 2) continue;

            let disabled = false;
            let cur = el;
            for (let depth = 0; depth < 4 && cur && cur !== popup; depth++) {
                const cls = (typeof cur.className === 'string' ? cur.className : '').toLowerCase();
                const st = window.getComputedStyle(cur);
                if (
                    cls.includes('disabled') || cls.includes('invalid') || cls.includes('outside') ||
                    cls.includes('other-month') || cls.includes('prev-month') || cls.includes('next-month') ||
                    cur.getAttribute('aria-disabled') === 'true' ||
                    cur.hasAttribute('disabled') ||
                    (st && st.pointerEvents === 'none') ||
                    (st && parseFloat(st.opacity || '1') < 0.55)
                ) {
                    disabled = true;
                    break;
                }
                cur = cur.parentElement;
            }
            if (!disabled) {
                const stEl = window.getComputedStyle(el);
                if (stEl && esColorGrisDeshabilitado(stEl.color)) {
                    disabled = true;
                }
            }
            dias.push({
                cx: r.left + r.width / 2,
                cy: r.top + r.height / 2,
                top: r.top,
                disabled
            });
        }

        return {
            ok: true,
            cabecera,
            prevBtn,
            nextBtn,
            dias
        };
    }"""
    try:
        res = scope_sched.evaluate(js_cal, {"btnRect": btn_rect, "diaObj": int(dia_objetivo)})
        return res if isinstance(res, dict) else {"ok": False}
    except Exception:
        return {"ok": False}


def _leer_texto_control_tk(loc) -> str:
    try:
        val = loc.evaluate(
            """el => {
                if (typeof el.value === 'string' && el.value.trim()) return el.value.trim();
                const inp = el.querySelector && el.querySelector('input');
                if (inp && typeof inp.value === 'string' && inp.value.trim()) return inp.value.trim();
                return (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
            }"""
        )
        return (val or "").strip()
    except Exception:
        return ""


def _fecha_tiktok_coincide(texto_ctrl: str, dt_val: datetime) -> bool:
    t = re.sub(r"\s+", " ", (texto_ctrl or "")).strip().lower()
    if not t:
        return False
    anio_s = str(dt_val.year)
    if anio_s not in t:
        return False
    tiene_dia = bool(re.search(rf"(?<!\d)0?{dt_val.day}(?!\d)", t))
    m_es_c = MESES_ES_CORTO_TK[dt_val.month]
    m_es_l = MESES_ES_LARGO[dt_val.month]
    m_en_c = MESES_EN_CORTO_TK[dt_val.month]
    m_en_l = MESES_EN_LARGO[dt_val.month]
    m_2 = f"{dt_val.month:02d}"
    d_2 = f"{dt_val.day:02d}"
    tiene_mes = (
        m_es_c in t
        or m_es_l in t
        or m_en_c in t
        or m_en_l in t
        or f"-{m_2}-{d_2}" in t
        or f"{m_2}/{d_2}/" in t
        or f"{d_2}/{m_2}/" in t
    )
    return tiene_dia and tiene_mes


def _hora_tiktok_coincide(texto_ctrl: str, dt_val: datetime) -> bool:
    t = re.sub(r"\s+", " ", (texto_ctrl or "")).strip().lower()
    if not t:
        return False
    hh_2d = dt_val.strftime("%H")
    mm_2d = dt_val.strftime("%M")
    return (f"{hh_2d}:{mm_2d}" in t) or (f"{dt_val.hour}:{mm_2d}" in t)


def _localizar_controles_fecha_hora_tiktok(page):
    """
    Localiza los dos controles reales (botones/combobox TUX o inputs) bajo 'Cuándo publicar' / 'Programación'
    cuyo texto/valor coincida con fecha ('14 dic 2026', 'Dec 14, 2026', '2026-12-14') y hora ('17:15').
    Etiqueta ambos con data-tk-ctrl='fecha' y data-tk-ctrl='hora'.
    """
    scopes = [page] + list(page.frames)
    js_buscar = """() => {
        document.querySelectorAll('[data-tk-ctrl]').forEach(e => e.removeAttribute('data-tk-ctrl'));

        const reFechaEs = /\\b\\d{1,2}\\s+(ene|feb|mar|abr|may|jun|jul|ago|sep|sept|oct|nov|dic)\\.?\\s+\\d{4}\\b/i;
        const reFechaEn = /\\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+\\d{1,2},?\\s+\\d{4}\\b/i;
        const reFechaNum = /\\b(\\d{4}-\\d{2}-\\d{2}|\\d{1,2}\\/\\d{1,2}\\/\\d{4})\\b/;
        const reHora = /^\\s*\\d{1,2}:\\d{2}(\\s*[AP]M)?\\s*$/i;

        function textoDe(el) {
            if (typeof el.value === 'string' && el.value.trim()) return el.value.trim();
            return (el.innerText || '').replace(/\\s+/g, ' ').trim();
        }

        function subirAControl(el) {
            let cur = el;
            for (let k = 0; k < 5 && cur && cur.parentElement; k++) {
                const tag = cur.tagName.toLowerCase();
                const role = (cur.getAttribute('role') || '').toLowerCase();
                const r = cur.getBoundingClientRect();
                if (tag === 'button' || tag === 'input' || role === 'button' || role === 'combobox') {
                    if (r.width >= 70 && r.width <= 360 && r.height >= 24 && r.height <= 70) return cur;
                }
                const p = cur.parentElement;
                const pr = p.getBoundingClientRect();
                if (pr.width >= 90 && pr.width <= 320 && pr.height >= 28 && pr.height <= 64 && textoDe(p).length <= 28) {
                    cur = p;
                } else {
                    break;
                }
            }
            return cur;
        }

        let mejorFecha = null;
        let mejorHora = null;

        const candidatos = document.querySelectorAll('button, [role="button"], [role="combobox"], input, div, span');
        for (const el of candidatos) {
            const r = el.getBoundingClientRect();
            if (r.width < 30 || r.height < 14 || r.width > 360 || r.height > 75) continue;
            // Mantenernos en el panel izquierdo de Ajustes (evitar la vista previa del teléfono a la derecha)
            if (r.left > window.innerWidth * 0.72) continue;

            const t = textoDe(el);
            if (!t || t.length > 30) continue;

            if (!mejorFecha && (reFechaEs.test(t) || reFechaEn.test(t) || reFechaNum.test(t))) {
                const ctrl = subirAControl(el);
                const cr = ctrl.getBoundingClientRect();
                if (cr.width >= 70 && cr.width <= 360) mejorFecha = ctrl;
            }
            if (!mejorHora && reHora.test(t)) {
                const ctrl = subirAControl(el);
                const cr = ctrl.getBoundingClientRect();
                if (cr.width >= 60 && cr.width <= 320) mejorHora = ctrl;
            }
        }

        const out = { fecha: null, hora: null };
        if (mejorFecha) {
            mejorFecha.setAttribute('data-tk-ctrl', 'fecha');
            out.fecha = { tag: mejorFecha.tagName, cls: String(mejorFecha.className || '').slice(0, 60), txt: textoDe(mejorFecha) };
        }
        if (mejorHora) {
            mejorHora.setAttribute('data-tk-ctrl', 'hora');
            out.hora = { tag: mejorHora.tagName, cls: String(mejorHora.className || '').slice(0, 60), txt: textoDe(mejorHora) };
        }
        return out;
    }"""

    for scope in scopes:
        try:
            res = scope.evaluate(js_buscar)
            if res and (res.get("fecha") or res.get("hora")):
                return scope, res
        except Exception:
            continue
    return None, {"fecha": None, "hora": None}


def _cerrar_desplegable_tiktok(scope, page):
    """Cierra cualquier calendario o desplegable de hora haciendo clic en un texto neutro."""
    for texto_n in ("Cuándo publicar", "When to post", "Hora local", "Local time"):
        try:
            loc = scope.get_by_text(texto_n, exact=False).first
            if loc.count() > 0 and loc.is_visible():
                loc.click(force=True)
                time.sleep(0.35)
                return
        except Exception:
            continue
    try:
        page.keyboard.press("Escape")
        time.sleep(0.35)
    except Exception:
        pass


def _configurar_fecha_hora_tiktok(page, dt_val: datetime) -> tuple[bool, str]:
    """
    [TikTok 4/6] Localiza los botones/desplegables reales de fecha ('14 dic 2026') y hora ('17:15')
    bajo 'Programación', selecciona la fecha/hora objetivo y verifica ambos valores visibles.
    """
    fecha_iso = dt_val.strftime("%Y-%m-%d")
    dia_str = str(dt_val.day)
    hora_2d = dt_val.strftime("%H")
    min_2d = dt_val.strftime("%M")
    mes_es = MESES_ES_LARGO[dt_val.month]
    mes_en = MESES_EN_LARGO[dt_val.month]

    scope_sched, meta = _localizar_controles_fecha_hora_tiktok(page)
    info_f = meta.get("fecha")
    info_h = meta.get("hora")

    registrar_log_programador(
        f"[TikTok 4/6] Controles detectados -> "
        f"Fecha: {repr(info_f['txt']) if info_f else 'NO'} ({info_f['tag'] + ' .' + info_f['cls'] if info_f else '-'}) | "
        f"Hora: {repr(info_h['txt']) if info_h else 'NO'} ({info_h['tag'] + ' .' + info_h['cls'] if info_h else '-'})"
    )

    if scope_sched is None or not info_f:
        motivo = "TikTok: no se encontró el control de fecha bajo 'Programación'"
        guardar_captura_tiktok(page, "tiktok_sin_input_fecha", motivo)
        return False, motivo

    ctrl_fecha = scope_sched.locator('[data-tk-ctrl="fecha"]').first
    ctrl_hora = scope_sched.locator('[data-tk-ctrl="hora"]').first if info_h else None

    # 1. FECHA: evitar abrir calendario si ya coincide con el día/mes/año objetivo
    try:
        txt_fecha_act = _leer_texto_control_tk(ctrl_fecha)
        if _fecha_tiktok_coincide(txt_fecha_act, dt_val):
            registrar_log_programador(
                f"[TikTok 4/6 Fecha] Ya coincide con la fecha objetivo ('{txt_fecha_act}'); sin abrir calendario."
            )
        else:
            registrar_log_programador(f"[TikTok 4/6 Fecha] Cambiando '{txt_fecha_act}' -> '{fecha_iso}'...")
            ctrl_fecha.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
            time.sleep(0.25)
            btn_f_rect = ctrl_fecha.bounding_box()
            ctrl_fecha.click(force=True)
            time.sleep(0.4)

            anio_mes_obj = (dt_val.year, dt_val.month)
            anio_mes_btn_fallback = _parsear_anio_mes_texto(txt_fecha_act)
            saltos_mes = 0
            cabecera_final = ""
            cal_info = {"ok": False}

            if btn_f_rect:
                cal_info = _inspeccionar_popup_calendario_tiktok(scope_sched, btn_f_rect, dt_val.day)
                cabecera_final = (cal_info.get("cabecera") or "").strip()

                # Navegación estricta de mes: NUNCA avanzar si ya coincide el (año, mes)
                for _ in range(2):
                    if not cal_info.get("ok"):
                        break
                    cab_act = (cal_info.get("cabecera") or "").strip()
                    cabecera_final = cab_act or cabecera_final
                    anio_mes_cal = _parsear_anio_mes_texto(cab_act) or anio_mes_btn_fallback
                    if anio_mes_cal is None or anio_mes_cal == anio_mes_obj:
                        break
                    if anio_mes_cal < anio_mes_obj:
                        btn_nav = cal_info.get("nextBtn")
                        if not btn_nav:
                            break
                        page.mouse.click(btn_nav["cx"], btn_nav["cy"])
                        saltos_mes += 1
                    else:
                        btn_nav = cal_info.get("prevBtn")
                        if not btn_nav:
                            break
                        page.mouse.click(btn_nav["cx"], btn_nav["cy"])
                        saltos_mes -= 1
                    time.sleep(0.35)
                    cal_info = _inspeccionar_popup_calendario_tiktok(scope_sched, btn_f_rect, dt_val.day)
                    cabecera_final = (cal_info.get("cabecera") or "").strip() or cabecera_final

            # Clic en el día habilitado dentro de la cuadrícula del popup
            clic_dia = False
            if cal_info.get("ok"):
                dias_hab = [d for d in cal_info.get("dias", []) if not d.get("disabled")]
                if dias_hab:
                    if len(dias_hab) > 1:
                        dias_hab.sort(key=lambda d: d["top"])
                        elegido = dias_hab[0] if dt_val.day <= 7 else (dias_hab[-1] if dt_val.day >= 24 else dias_hab[0])
                    else:
                        elegido = dias_hab[0]
                    page.mouse.click(elegido["cx"], elegido["cy"])
                    time.sleep(0.35)
                    clic_dia = True

            if not clic_dia and info_f["tag"].lower() == "input":
                page.keyboard.press("Control+A")
                page.keyboard.insert_text(fecha_iso)
                page.keyboard.press("Enter")
                time.sleep(0.35)

            _cerrar_desplegable_tiktok(scope_sched, page)
            txt_fecha_post = _leer_texto_control_tk(ctrl_fecha)
            registrar_log_programador(
                f"[TikTok Fecha] Cabecera='{cabecera_final or txt_fecha_act}' | "
                f"Objetivo='{fecha_iso}' | SaltosMes={saltos_mes} | "
                f"Clic día {dt_val.day} -> Botón='{txt_fecha_post}'"
            )
            if not _fecha_tiktok_coincide(txt_fecha_post, dt_val):
                motivo = f"TikTok: la fecha no cambió a {fecha_iso} (quedó '{txt_fecha_post}')"
                guardar_captura_tiktok(page, "tiktok_fecha_no_cambio", motivo)
                return False, motivo
    except Exception as e_f:
        motivo = f"TikTok: error configurando fecha ({e_f})"
        guardar_captura_tiktok(page, "tiktok_error_fecha", motivo)
        return False, motivo

    # 2. HORA (HH:MM): soportar 2 columnas scrollables, lista única HH:MM o input directo
    if ctrl_hora is None:
        motivo = "TikTok: no se encontró el control de hora bajo 'Programación'"
        guardar_captura_tiktok(page, "tiktok_sin_input_hora", motivo)
        return False, motivo

    try:
        txt_hora_act = _leer_texto_control_tk(ctrl_hora)
        if _hora_tiktok_coincide(txt_hora_act, dt_val):
            registrar_log_programador(
                f"[TikTok 4/6 Hora] Ya coincide con la hora objetivo ('{txt_hora_act}'); sin cambios."
            )
            return True, "ok"

        registrar_log_programador(f"[TikTok 4/6 Hora] Cambiando '{txt_hora_act}' -> '{hora_2d}:{min_2d}'...")
        ctrl_hora.evaluate("el => el.scrollIntoView({behavior: 'instant', block: 'center'})")
        time.sleep(0.25)
        btn_box = ctrl_hora.bounding_box() or {"x": 300, "y": 400, "width": 160, "height": 40}
        ctrl_hora.click(force=True)
        time.sleep(0.55)

        def _escanear_popup_hora(btn_rect: dict) -> dict:
            """
            Escanea ÚNICAMENTE ítems numéricos de 2 dígitos estrictamente visibles dentro del recuadro
            recortado del popup (popupRect.top + 4 <= rect.top y rect.bottom <= popupRect.bottom - 4).
            """
            js_geo = """(btnRect) => {
                const items = [];
                let colonX = null;

                function recorrer(root) {
                    if (!root) return;
                    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                    let node = walker.nextNode();
                    while (node) {
                        if (node.shadowRoot) recorrer(node.shadowRoot);
                        if (node.children.length === 0) {
                            const txt = (node.textContent || '').trim();
                            if (txt === ':' || /^\\d{2}$/.test(txt)) {
                                if (!node.closest || !node.closest('[data-tk-ctrl="hora"], [data-tk-ctrl="fecha"]')) {
                                    const st = window.getComputedStyle(node);
                                    if (st && st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0') {
                                        const r = node.getBoundingClientRect();
                                        if (r.width > 0 && r.height > 0) {
                                            // Encontrar el ancestro recortador (overflow != visible) para conocer popupRect real
                                            let clipRect = null;
                                            let p = node.parentElement;
                                            for (let k = 0; k < 8 && p; k++) {
                                                const pst = window.getComputedStyle(p);
                                                const oy = pst ? pst.overflowY : 'visible';
                                                if (oy === 'hidden' || oy === 'auto' || oy === 'scroll' || oy === 'clip') {
                                                    const pr = p.getBoundingClientRect();
                                                    if (pr.height >= 80 && pr.height <= 420 && pr.width >= 30 && pr.width <= 420) {
                                                        clipRect = pr;
                                                        break;
                                                    }
                                                }
                                                p = p.parentElement;
                                            }

                                            // Regla estricta anti-cierre: el ítem DEBE estar dentro del área visible recortada
                                            const dentroDeClip = clipRect
                                                ? (r.top >= clipRect.top + 4 && r.bottom <= clipRect.bottom - 4)
                                                : true;

                                            const enZona = (
                                                r.left >= (btnRect.x - 140) &&
                                                r.right <= (btnRect.x + btnRect.width + 200) &&
                                                r.bottom <= (btnRect.y + 30) &&
                                                r.top >= (btnRect.y - 420)
                                            );

                                            if (dentroDeClip && enZona) {
                                                const cx = r.left + r.width / 2;
                                                const cy = r.top + r.height / 2;
                                                if (txt === ':') {
                                                    colonX = cx;
                                                } else {
                                                    items.push({
                                                        txt,
                                                        val: parseInt(txt, 10),
                                                        cx,
                                                        cy,
                                                        top: r.top,
                                                        bottom: r.bottom,
                                                        clipTop: clipRect ? clipRect.top : null,
                                                        clipBottom: clipRect ? clipRect.bottom : null,
                                                    });
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        node = walker.nextNode();
                    }
                }

                recorrer(document.body);
                if (items.length < 2) {
                    return { colIzq: [], colDer: [], midX: null, colonX, total: items.length };
                }

                const xs = items.map(i => i.cx);
                const minX = Math.min(...xs);
                const maxX = Math.max(...xs);
                const midX = (colonX !== null) ? colonX : ((minX + maxX) / 2);

                const colIzq = items.filter(i => i.cx < midX).sort((a, b) => a.cy - b.cy);
                const colDer = items.filter(i => i.cx > midX).sort((a, b) => a.cy - b.cy);
                return { colIzq, colDer, midX, colonX, total: items.length };
            }"""

            for sc in [page] + [f for f in page.frames if f != page.main_frame]:
                try:
                    r = sc.evaluate(js_geo, btn_rect)
                    if r and r.get("total", 0) >= 2:
                        return r
                except Exception:
                    continue
            return {"colIzq": [], "colDer": [], "midX": None, "colonX": None, "total": 0}

        def _volcar_dom_timepicker(btn_rect: dict) -> Path | None:
            DEBUG_TIKTOK_DIR.mkdir(parents=True, exist_ok=True)
            ruta_html = DEBUG_TIKTOK_DIR / "timepicker_dom.html"
            js_dump = """(btnRect) => {
                const bloques = [];
                function buscarFlotantes(root) {
                    if (!root) return;
                    const els = root.querySelectorAll('*');
                    for (const el of els) {
                        if (el.shadowRoot) buscarFlotantes(el.shadowRoot);
                        const st = window.getComputedStyle(el);
                        if (!st || st.display === 'none' || st.visibility === 'hidden') continue;
                        if (st.position === 'fixed' || st.position === 'absolute') {
                            const r = el.getBoundingClientRect();
                            if (r.width >= 60 && r.height >= 60 && r.left >= btnRect.x - 180 && r.left <= btnRect.x + btnRect.width + 220 && r.top >= btnRect.y - 520 && r.top <= btnRect.y + 120) {
                                bloques.push(`<!-- pos=${st.position} rect=${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.width)}x${Math.round(r.height)} -->\n` + el.outerHTML);
                            }
                        }
                    }
                }
                buscarFlotantes(document.body);
                return bloques.slice(0, 12).join('\\n\\n<hr/>\\n\\n');
            }"""
            try:
                html_out = page.evaluate(js_dump, btn_rect)
                with open(ruta_html, "w", encoding="utf-8") as f:
                    f.write(html_out or "<!-- sin contenedores fixed/absolute detectados cerca de btnRect -->")
                registrar_log_programador(f"[TikTok Debug DOM] Volcado guardado en: {ruta_html.resolve()}")
                return ruta_html
            except Exception as e_dump:
                registrar_log_programador(f"[TikTok Debug DOM Error] {e_dump}")
                return None

        def seleccionar_en_columna_por_pasos(objetivo_int: int, lado: str) -> tuple[bool, str]:
            """
            Navega una columna ('izq' = Horas, 'der' = Minutos) haciendo clics nativos únicamente
            sobre ítems estrictamente visibles dentro de popupRect (clic puente en el primero o último visible
            hasta revelar el objetivo, máx 16 iteraciones con salida anticipada si el rango no cambia).
            """
            clave = "colIzq" if lado == "izq" else "colDer"
            etiqueta = "Hora" if lado == "izq" else "Min"
            objetivo_2d = f"{objetivo_int:02d}"
            ultimo_vis_vals = None
            sin_cambios = 0

            for _ in range(16):
                scan = _escanear_popup_hora(btn_box)
                col = scan.get(clave) or []

                # Si el popup se cerró antes de terminar, reabrirlo y re-escanear
                if not col:
                    registrar_log_programador(f"[TikTok Hora {etiqueta}] Popup cerrado; reabriendo selector de hora...")
                    ctrl_hora.click(force=True)
                    time.sleep(0.5)
                    scan = _escanear_popup_hora(btn_box)
                    col = scan.get(clave) or []
                    if not col:
                        return False, _leer_texto_control_tk(ctrl_hora)

                # Ordenar estrictamente de arriba hacia abajo / numéricamente
                col_ord = sorted(col, key=lambda x: x["val"])
                vis_vals = [x["val"] for x in col_ord]

                match = next((x for x in col_ord if x["val"] == objetivo_int), None)
                if match:
                    antes_c = _leer_texto_control_tk(ctrl_hora)
                    page.mouse.click(match["cx"], match["cy"])
                    time.sleep(0.35)
                    desp_c = _leer_texto_control_tk(ctrl_hora)
                    registrar_log_programador(
                        f"[TikTok Hora {etiqueta}] Visibles={vis_vals} -> clic objetivo en {objetivo_2d} "
                        f"({round(match['cx'],1)}, {round(match['cy'],1)}) | Botón: '{antes_c}' -> '{desp_c}'"
                    )
                    return True, desp_c

                if vis_vals == ultimo_vis_vals:
                    sin_cambios += 1
                    if sin_cambios >= 2:
                        registrar_log_programador(
                            f"[TikTok Hora {etiqueta}] Rango visible sin cambios tras 2 clics puente ({vis_vals}); deteniendo."
                        )
                        break
                else:
                    sin_cambios = 0
                    ultimo_vis_vals = vis_vals

                if objetivo_int < col_ord[0]["val"]:
                    puente = col_ord[0]
                else:
                    puente = col_ord[-1]

                registrar_log_programador(
                    f"[TikTok Hora {etiqueta}] Visibles={vis_vals} -> clic puente en {puente['txt']} "
                    f"({round(puente['cx'],1)}, {round(puente['cy'],1)})"
                )
                page.mouse.click(puente["cx"], puente["cy"])
                time.sleep(0.35)

            return False, _leer_texto_control_tk(ctrl_hora)

        ok_h, txt_tras_h = seleccionar_en_columna_por_pasos(int(hora_2d), "izq")
        time.sleep(0.25)
        ok_m, txt_tras_m = seleccionar_en_columna_por_pasos(int(min_2d), "der")

        if not (ok_h and ok_m) or not _hora_tiktok_coincide(txt_tras_m, dt_val):
            _volcar_dom_timepicker(btn_box)
            guardar_captura_tiktok(
                page,
                "tiktok_hora_selector_abierto",
                f"Selector hora abierto | okH={ok_h} okM={ok_m} | trasH='{txt_tras_h}' trasM='{txt_tras_m}'",
            )

        _cerrar_desplegable_tiktok(scope_sched, page)
        time.sleep(0.4)
        txt_hora_post = _leer_texto_control_tk(ctrl_hora)
        registrar_log_programador(
            f"[TikTok 4/6 Hora Verificada] Valor visible: '{txt_hora_post}' (okH={ok_h}, okM={ok_m})"
        )
        if not _hora_tiktok_coincide(txt_hora_post, dt_val):
            motivo = f"TikTok: la hora no coincidió (quedó '{txt_hora_post}', esperado '{hora_2d}:{min_2d}')"
            guardar_captura_tiktok(page, "tiktok_hora_no_cambio", motivo)
            return False, motivo
    except Exception as e_h:
        motivo = f"TikTok: error configurando hora ({e_h})"
        guardar_captura_tiktok(page, "tiktok_error_hora", motivo)
        return False, motivo

    return True, "ok"


def _registrar_tiktok_programado(item: dict, dt_aplicada: datetime):
    ruta_key = str(Path(item["ruta_mp4"]).resolve())
    programados = _cargar_json(PROGRAMADOS_TIKTOK_FILE, {})
    programados[ruta_key] = {
        "uid": item.get("uid", ruta_key),
        "nombre": item.get("nombre", Path(ruta_key).name),
        "ruta_mp4": ruta_key,
        "descripcion": item.get("descripcion", ""),
        "hora_programada": dt_aplicada.strftime("%Y-%m-%d %H:%M:%S"),
        "fecha_registro": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _guardar_json(PROGRAMADOS_TIKTOK_FILE, programados)

    datos_cola = _cargar_json(COLA_TIKTOK_FILE, {"clips": []})
    datos_cola["clips"] = [
        c for c in datos_cola.get("clips", [])
        if str(Path(c["ruta_mp4"]).resolve()) != ruta_key
    ]
    _guardar_json(COLA_TIKTOK_FILE, datos_cola)


def _marcar_error_item_tiktok(ruta_mp4: str, motivo: str, captura: str = ""):
    ruta_key = str(Path(ruta_mp4).resolve())
    datos_cola = _cargar_json(COLA_TIKTOK_FILE, {"clips": []})
    for c in datos_cola.get("clips", []):
        if str(Path(c["ruta_mp4"]).resolve()) == ruta_key:
            c["estado"] = "fallo"
            c["ultimo_error"] = motivo
            c["ultimo_intento"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if captura:
                c["debug_captura"] = captura
            break
    _guardar_json(COLA_TIKTOK_FILE, datos_cola)


def configurar_login_tiktok():
    """Abre TikTok Studio con perfil persistente ./perfil_tiktok para iniciar sesión manualmente."""
    registrar_log_programador("=== LOGIN TIKTOK STUDIO (PERFIL ./perfil_tiktok) ===")
    actualizar_estado_tiktok({"activo": True, "estado": "🔑 Navegador abierto en TikTok Studio para iniciar sesión..."})
    with sync_playwright() as p:
        context = _lanzar_contexto_tiktok(p)
        page = context.pages[0] if context.pages else context.new_page()
        _vincular_dialogo(page)
        page.goto(TIKTOK_STUDIO_HOME, wait_until="domcontentloaded", timeout=45000)
        print("Inicia sesión en TikTok Studio y CIERRA la ventana del navegador al terminar...")
        try:
            while len(context.pages) > 0:
                time.sleep(1)
        except Exception:
            pass
    actualizar_estado_tiktok({"activo": False, "estado": "✅ Sesión de TikTok Studio guardada."})


def programar_un_video_tiktok(page, item: dict, dry_run: bool = False) -> bool:
    ruta_mp4 = str(Path(item["ruta_mp4"]).resolve())
    nombre_vid = Path(ruta_mp4).name
    stem_vid = Path(ruta_mp4).stem
    descripcion = (item.get("descripcion") or "").strip()

    if not Path(ruta_mp4).exists():
        registrar_log_programador(f"[TikTok] Archivo no encontrado: {ruta_mp4}")
        return False

    if not descripcion:
        motivo = "TikTok: descripción vacía (nunca se programa sin texto)"
        registrar_log_programador(f"[TikTok Abortado] {motivo} ({nombre_vid})")
        if not dry_run:
            _marcar_error_item_tiktok(ruta_mp4, motivo)
        return False

    try:
        dt_orig = datetime.strptime(item.get("hora_programada", ""), "%Y-%m-%d %H:%M:%S")
    except Exception:
        dt_orig = datetime.now() + timedelta(minutes=30)
    dt_val = validar_ventana_tiktok(dt_orig)

    registrar_log_programador(
        f"-> [TikTok Studio] Programando '{nombre_vid}' para {dt_val.strftime('%Y-%m-%d %H:%M')}"
        + (" [DRY-RUN]" if dry_run else "")
    )

    try:
        page.goto(TIKTOK_STUDIO_UPLOAD, wait_until="domcontentloaded", timeout=45000)
        _pausa_humana(2.5, 4.0)
        _descartar_borrador_tiktok(page)
        _cerrar_popups_tiktok(page)
        if not _esperar_si_hay_captcha(page, max_seg=120):
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, "TikTok: captcha no resuelto")
            return False

        if "login" in page.url.lower():
            motivo = "TikTok: sesión no iniciada (usa el botón 'Conectar TikTok Studio')"
            cap = guardar_captura_tiktok(page, "tiktok_sin_login", motivo)
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
            return False

        # [TikTok 1/6] Subir archivo .mp4 y esperar carga real (Cargado/Uploaded o Reemplazar/Replace)
        input_file = page.locator('input[type="file"]').first
        input_file.set_input_files(ruta_mp4, timeout=15000)

        ok_up, err_up = _esperar_subida_tiktok(page, timeout_seg=240)
        if not ok_up:
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, err_up)
            return False

        # [TikTok 2/6] Reescribir y verificar Descripción en Draft.js (borrando clip_...)
        ok_txt, err_txt = _escribir_descripcion_tiktok(page, descripcion, stem_vid)
        if not ok_txt:
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, err_txt)
            return False
        _pausa_humana(0.6, 1.2)

        # [TikTok 3/6] Scroll a Cuándo publicar -> activar Programación y verificar botón Programar
        ok_sched, err_sched = _activar_modo_programar_tiktok(page)
        if not ok_sched:
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, err_sched)
            return False

        # [TikTok 4/6] Seleccionar y verificar Fecha y Hora
        ok_fh, err_fh = _configurar_fecha_hora_tiktok(page, dt_val)
        if not ok_fh:
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, err_fh)
            return False

        # [TikTok 5/6] Candado anti-publicación directa (radio Programación + botón Programar), SIN esperar Comprobaciones
        if not _radio_programacion_activo_tiktok(page):
            motivo = "TikTok: el radio 'Programación'/'Schedule' no está activo antes de confirmar (abortado por seguridad)"
            cap = guardar_captura_tiktok(page, f"tiktok_radio_inactivo_{stem_vid}", motivo)
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
            return False

        btn_final = _obtener_boton_programar_final(page)
        if btn_final is None:
            motivo = "TikTok: botón final dejó de ser 'Programar/Schedule' (abortado por seguridad)"
            cap = guardar_captura_tiktok(page, f"tiktok_btn_inseguro_{stem_vid}", motivo)
            if not dry_run:
                _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
            return False

        habilitado = False
        try:
            habilitado = btn_final.is_enabled()
        except Exception:
            pass

        guardar_captura_tiktok(
            page,
            f"{'dryrun' if dry_run else 'evidencia'}_tiktok_{stem_vid}",
            f"[TikTok 5/6] Evidencia para {dt_val.strftime('%Y-%m-%d %H:%M')} | Botón Programar habilitado={habilitado}",
        )

        # [TikTok 6/6] Dry-run se detiene aquí; modo real pulsa Programar directo, acepta modal si sale y espera confirmación
        if dry_run:
            registrar_log_programador("[TikTok 6/6 DRY-RUN] Evidencia guardada sin pulsar Programar ni modificar cola.")
            return True

        btn_final.scroll_into_view_if_needed()
        _pausa_humana(0.4, 0.8)
        if not btn_final.is_enabled():
            motivo = "TikTok: botón 'Programar/Schedule' deshabilitado"
            cap = guardar_captura_tiktok(page, f"tiktok_btn_disabled_{stem_vid}", motivo)
            _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
            return False

        btn_final.click(force=True)
        registrar_log_programador("[TikTok 5/6] Clic directo en 'Programar/Schedule' realizado. Revisando modal (6s)...")
        _manejar_modal_seguir_publicacion_tiktok(page, max_seg=6.0)

        confirmado = False
        inicio_c = time.time()
        while time.time() - inicio_c < 20:
            try:
                url_low = page.url.lower()
                if "/tiktokstudio/content" in url_low or ("/tiktokstudio" in url_low and "/upload" not in url_low):
                    confirmado = True
                    break
                conf_loc = page.locator(
                    ':text("Tu video se ha programado"), :text("Tu video se programó"), '
                    ':text("Your video is scheduled"), :text("Administrar tus publicaciones"), '
                    ':text("Manage your posts"), :text("Programado"), :text("Scheduled")'
                ).first
                if conf_loc.count() > 0 and conf_loc.is_visible():
                    confirmado = True
                    break
            except Exception:
                pass
            time.sleep(1.2)

        if confirmado:
            _registrar_tiktok_programado(item, dt_val)
            registrar_log_programador(
                f"   [¡PROGRAMADO EN TIKTOK STUDIO!] '{nombre_vid}' -> {dt_val.strftime('%Y-%m-%d %H:%M')}"
            )
            return True

        motivo = "TikTok: no se detectó confirmación real tras 20s después de pulsar Programar"
        cap = guardar_captura_tiktok(page, f"tiktok_sin_confirmacion_{stem_vid}", motivo)
        _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
        return False

    except Exception as e:
        motivo = f"TikTok: excepción programando '{nombre_vid}': {e}"
        cap = guardar_captura_tiktok(page, f"tiktok_excepcion_{stem_vid}", motivo)
        if not dry_run:
            _marcar_error_item_tiktok(ruta_mp4, motivo, str(cap) if cap else "")
        return False


def programar_cola_tiktok(dry_run: bool = False):
    """Procesa cola_tiktok.json exclusivamente en modo Programar."""
    datos = _cargar_json(COLA_TIKTOK_FILE, {"clips": []})
    cola = list(datos.get("clips", []))
    if not cola:
        registrar_log_programador("[TikTok] No hay videos en cola_tiktok.json.")
        actualizar_estado_tiktok({"activo": False, "estado": "💤 Sin videos en la cola de TikTok."})
        return

    cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))
    registrar_log_programador(
        f"=== INICIANDO PROGRAMACIÓN EXCLUSIVA EN TIKTOK STUDIO ({len(cola)} videos)"
        + (" [DRY-RUN]" if dry_run else "")
        + " ==="
    )
    actualizar_estado_tiktok({
        "activo": True,
        "total": len(cola),
        "actual": 0,
        "estado": f"Iniciando {'Dry-Run' if dry_run else 'programación'} de {len(cola)} videos en TikTok Studio...",
    })

    ok_count = 0
    with sync_playwright() as p:
        context = _lanzar_contexto_tiktok(p)
        context.on("page", _vincular_dialogo)
        page = context.pages[0] if context.pages else context.new_page()
        _vincular_dialogo(page)

        try:
            for idx, item in enumerate(cola, start=1):
                actualizar_estado_tiktok({
                    "activo": True,
                    "total": len(cola),
                    "actual": idx,
                    "estado": f"Procesando {idx}/{len(cola)}: {item.get('nombre', '')[:45]}...",
                })
                if programar_un_video_tiktok(page, item, dry_run=dry_run):
                    ok_count += 1
                if idx < len(cola):
                    _pausa_humana(8.0, 14.0)
        finally:
            try:
                context.close()
            except Exception:
                pass

    actualizar_estado_tiktok({
        "activo": False,
        "total": len(cola),
        "actual": len(cola),
        "estado": (
            f"🧪 Dry-Run finalizado ({ok_count}/{len(cola)} OK). Revisa ./data/debug_bot/tiktok/"
            if dry_run
            else f"✅ Programación TikTok finalizada ({ok_count}/{len(cola)} programados)."
        ),
    })


if __name__ == "__main__":
    es_dry = "--dry-run" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    cmd = args[0].lower() if args else "programar"
    if cmd == "login":
        configurar_login_tiktok()
    else:
        programar_cola_tiktok(dry_run=es_dry)
