import os
import re
import sys
import time
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

from modulo4_publicador import (
    PERFIL_NAVEGADOR as PERFIL_BASE_CLIPS,
    COLA_JSON_FILE,
    formatear_titulo_youtube_seguro,
    reparar_hashtags_en_titulo_completo,
    cerrar_dialogo_cancelar_si_aparece,
    registrar_clip_publicado,
)
from modulo5_memes_noticias import (
    COLA_PROG_MEMES_FILE,
    registrar_meme_publicado,
)
from modulo6_memes_video import (
    COLA_PROG_VMEMES_FILE,
    registrar_vmeme_publicado,
)
from bot_ui_helpers import (
    _hay_error_fecha_meta,
    cerrar_popups_intrusivos,
    configurar_fecha_hora_meta,
    configurar_fecha_hora_youtube,
    escribir_texto_robusto,
    esperar_carga_completa_meta,
    guardar_captura_debug,
    obtener_ultimo_error_bot,
    registrar_error_bot,
    registrar_log_programador,
    resetear_estado_error_bot,
    validar_fecha_hora_programacion,
)

BASE_DIR = Path(__file__).resolve().parent
PERFIL_PROGRAMADOR = BASE_DIR / "perfil_programador_nativo"

MESES_ES = {
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sept", 10: "oct", 11: "nov", 12: "dic",
}

MESES_EN = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}

SELECTORES_TEXTBOX_META = [
    'div[data-lexical-editor="true"][role="textbox"]',
    'div[role="textbox"][contenteditable="true"][aria-placeholder*="reel" i]',
    'div[role="textbox"][contenteditable="true"][aria-label*="Describe" i]',
    'div[role="textbox"][contenteditable="true"]',
]


def _aceptar_dialogo_seguro(dialog):
    try:
        dialog.accept()
    except Exception:
        pass


def _vincular_auto_dialogo(page):
    """Acepta automáticamente diálogos nativos beforeunload sin lanzar errores al cerrar pestañas."""
    try:
        page.on("dialog", _aceptar_dialogo_seguro)
    except Exception:
        pass


def _actualizar_estado_item_en_cola(
    ruta_cola: Path,
    clave_lista: str,
    campo_ruta: str,
    ruta_objetivo: str,
    estado_redes: dict,
    errores_redes: dict,
    debug_captura: str = "",
):
    if not ruta_cola.exists():
        return
    try:
        with open(ruta_cola, "r", encoding="utf-8") as f:
            datos = json.load(f)
        norm_obj = str(Path(ruta_objetivo).resolve())
        for item in datos.get(clave_lista, []):
            r_it = item.get(campo_ruta, "")
            if r_it and str(Path(r_it).resolve()) == norm_obj:
                item["estado_redes"] = dict(estado_redes)
                item["errores_redes"] = dict(errores_redes)
                item["ultimo_intento"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if debug_captura:
                    item["debug_captura"] = debug_captura
                break
        with open(ruta_cola, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception as e:
        registrar_log_programador(f"[Aviso Persistencia Estado Cola] {e}")
def preparar_perfil_programador():
    if not PERFIL_PROGRAMADOR.exists():
        if PERFIL_BASE_CLIPS.exists():
            try:
                registrar_log_programador("-> [Programador Nativo] Preparando perfil './perfil_programador_nativo'...")
                shutil.copytree(
                    PERFIL_BASE_CLIPS,
                    PERFIL_PROGRAMADOR,
                    ignore=shutil.ignore_patterns("Singleton*", "lockfile", "*.lock")
                )
                return
            except Exception:
                pass
        PERFIL_PROGRAMADOR.mkdir(exist_ok=True)


def redondear_a_15_minutos(dt: datetime) -> datetime:
    minuto = dt.minute
    resto = minuto % 15
    if resto != 0:
        dt = dt + timedelta(minutes=(15 - resto))
    return dt.replace(second=0, microsecond=0)


def navegar_seguro(page, url: str) -> bool:
    for _ in range(3):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=35000)
            return True
        except Exception as e:
            if "ERR_ABORTED" in str(e) or "Navigation" in str(e):
                time.sleep(3)
            else:
                raise e
    return False


def seleccionar_hora_en_menu_youtube(page_yt, dt_prog: datetime) -> bool:
    """Wrapper compatible hacia atrás que delega en configurar_fecha_hora_youtube."""
    ok, _ = configurar_fecha_hora_youtube(page_yt, dt_prog)
    return ok


def escribir_descripcion_segura_meta(page_meta, texto: str) -> bool:
    """Wrapper verificado usando escribir_texto_robusto sobre el editor Lexical de Meta."""
    return escribir_texto_robusto(
        page=page_meta,
        locator_o_candidatos=SELECTORES_TEXTBOX_META,
        texto=texto,
        nombre_campo="descripcion_meta",
        esperar_ms=12000,
    )


def rellenar_fecha_y_hora_meta(page_meta, dt_prog: datetime) -> bool:
    """Wrapper compatible hacia atrás que delega en configurar_fecha_hora_meta."""
    ok, _ = configurar_fecha_hora_meta(page_meta, dt_prog)
    return ok


def _confirmar_programacion_youtube(page_yt, timeout_seg: int = 16) -> bool:
    """Detecta el modal 'Se ha programado la publicación del vídeo' y pulsa Cerrar de inmediato."""
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        try:
            confirm = page_yt.locator(
                'ytcp-video-share-dialog, '
                ':text("Se ha programado la publicación del vídeo"), '
                ':text("Se ha programado la publicación del video"), '
                ':text("Video programado"), :text("Video scheduled"), '
                ':text("Se programó el video")'
            ).first
            if confirm.count() > 0 and confirm.is_visible():
                btn_close = (
                    page_yt.locator('ytcp-video-share-dialog #close-button, #close-button')
                    .or_(page_yt.get_by_role("button", name="Cerrar", exact=True))
                    .or_(page_yt.get_by_role("button", name="Close", exact=True))
                ).first
                if btn_close.count() > 0 and btn_close.is_visible():
                    btn_close.click(force=True)
                    time.sleep(0.5)
                    registrar_log_programador("   -> Modal de confirmación de YouTube cerrado al instante.")
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return True


def programar_video_nativo_en_youtube(
    page_yt,
    video_abs: str,
    titulo_yt_fb: str,
    dt_prog: datetime,
    dry_run: bool = False,
) -> bool:
    titulo_yt_final = formatear_titulo_youtube_seguro(titulo_yt_fb)
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)
    dt_prog = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=True)
    nombre_vid = Path(video_abs).name

    registrar_log_programador(
        f"-> [YouTube Nativo] Subiendo '{nombre_vid}' -> {dt_prog.strftime('%Y-%m-%d %H:%M')}"
        + (" [DRY-RUN]" if dry_run else "")
    )
    navegar_seguro(page_yt, "https://studio.youtube.com")
    try:
        time.sleep(3)
        cerrar_popups_intrusivos(page_yt)

        btn_crear = page_yt.locator(
            '#create-icon, ytcp-button#create-icon, [aria-label="Crear"], [aria-label="Create"], [aria-label="Subir videos"]'
        ).first
        btn_crear.click(timeout=12000)
        page_yt.locator('tp-yt-paper-item#text-item-0, [test-id="upload-beta"]').first.click(timeout=6000)

        page_yt.locator('input[type="file"]').first.set_input_files(video_abs, timeout=12000)
        time.sleep(4)
        cerrar_popups_intrusivos(page_yt)

        cajas_texto = page_yt.locator('#textbox[contenteditable="true"]')
        cajas_texto.first.wait_for(state="visible", timeout=20000)

        # 1. Título verificado
        ok_tit = escribir_texto_robusto(
            page=page_yt,
            locator_o_candidatos=cajas_texto.first,
            texto=titulo_yt_final,
            nombre_campo="yt_titulo",
            esperar_ms=10000,
        )
        if not ok_tit:
            registrar_log_programador(f"[YT Abortado] Título vacío/no verificado para '{nombre_vid}'.")
            return False

        # 2. Descripción verificada (si existe la segunda caja)
        if cajas_texto.count() > 1:
            ok_desc = escribir_texto_robusto(
                page=page_yt,
                locator_o_candidatos=cajas_texto.nth(1),
                texto=titulo_meta_final,
                nombre_campo="yt_descripcion",
                esperar_ms=8000,
            )
            if not ok_desc:
                registrar_log_programador(f"[YT Abortado] Descripción vacía/no verificada para '{nombre_vid}'.")
                return False

        cerrar_dialogo_cancelar_si_aparece(page_yt)

        radio_no_kids = page_yt.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').first
        radio_no_kids.scroll_into_view_if_needed()
        time.sleep(0.4)
        radio_no_kids.click(timeout=8000, force=True)

        btn_siguiente = page_yt.locator('#next-button')
        for _ in range(3):
            time.sleep(1.5)
            cerrar_dialogo_cancelar_si_aparece(page_yt)
            btn_siguiente.click(timeout=8000)

        time.sleep(2.0)
        cerrar_dialogo_cancelar_si_aparece(page_yt)

        # 3. Fecha y hora verificadas (independientes del idioma regional)
        ok_fh, dt_aplicada = configurar_fecha_hora_youtube(page_yt, dt_prog)
        if not ok_fh:
            registrar_log_programador(f"[YT Abortado] No se pudo fijar fecha/hora válida para '{nombre_vid}'.")
            return False

        if dry_run:
            guardar_captura_debug(
                page_yt,
                f"dryrun_yt_{Path(video_abs).stem}",
                f"Dry-run YT listo para {dt_aplicada.strftime('%Y-%m-%d %H:%M')}",
            )
            return True

        # 4. Verificar botón Programar/Schedule habilitado antes de pulsar
        time.sleep(1.2)
        btn_done = (
            page_yt.locator('ytcp-button#done-button')
            .or_(page_yt.get_by_role("button", name="Programar", exact=True))
            .or_(page_yt.get_by_role("button", name="Schedule", exact=True))
        ).last

        btn_done.scroll_into_view_if_needed()
        time.sleep(0.3)
        if not (btn_done.is_visible() and btn_done.is_enabled()):
            guardar_captura_debug(page_yt, f"yt_done_deshabilitado_{Path(video_abs).stem}", "Botón #done-button deshabilitado")
            return False

        btn_done.click(timeout=10000, force=True)
        _confirmar_programacion_youtube(page_yt, timeout_seg=16)
        registrar_log_programador(
            f"   [¡ÉXITO YOUTUBE!] '{nombre_vid}' programado para {dt_aplicada.strftime('%Y-%m-%d %H:%M')}."
        )
        time.sleep(3)
        return True
    except Exception as e:
        guardar_captura_debug(page_yt, f"yt_excepcion_{Path(video_abs).stem}", f"Error programando YT: {e}")
        return False


def programar_reel_nativo_en_meta(
    context,
    video_abs: str,
    titulo_yt_fb: str,
    dt_prog: datetime,
    dry_run: bool = False,
) -> bool:
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)
    dt_prog = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=False)
    nombre_vid = Path(video_abs).name

    registrar_log_programador(
        f"-> [Meta Reel Nativo] Subiendo '{nombre_vid}' para {dt_prog.strftime('%Y-%m-%d %H:%M')}"
        + (" [DRY-RUN]" if dry_run else "")
    )
    page_meta = context.new_page()
    _vincular_auto_dialogo(page_meta)
    try:
        navegar_seguro(page_meta, "https://business.facebook.com/latest/reels_composer")
        time.sleep(5)
        cerrar_popups_intrusivos(page_meta)

        inputs_file = page_meta.locator('input[type="file"]')
        if inputs_file.count() > 0:
            inputs_file.first.set_input_files(video_abs, timeout=12000)
        else:
            with page_meta.expect_file_chooser(timeout=15000) as fc_info:
                btn_add = page_meta.get_by_text("Add video", exact=False).or_(
                    page_meta.get_by_text("Agregar video", exact=False)
                ).first
                btn_add.click()
            fc_info.value.set_files(video_abs)

        ok_carga, err_carga = esperar_carga_completa_meta(page_meta, es_video=True, timeout_seg=240)
        if not ok_carga:
            registrar_log_programador(f"[Meta Reel Abortado] {err_carga}")
            return False
        registrar_log_programador("[Meta 1/5] Carga 100% confirmada")

        registrar_log_programador("[Meta 2/5] Scroll y foco en Text")
        if not escribir_descripcion_segura_meta(page_meta, titulo_meta_final):
            registrar_log_programador(f"[Meta Reel Abortado] Descripción no verificada para '{nombre_vid}'.")
            return False
        registrar_log_programador("[Meta 3/5] Descripción verificada")

        registrar_log_programador("[Meta 4/5] Navegando a Share (Next -> Next)")
        time.sleep(2.5)
        for _ in range(2):
            btn_next = page_meta.get_by_role("button", name="Next").or_(
                page_meta.get_by_role("button", name="Siguiente")
            ).last
            if btn_next.is_visible() and btn_next.is_enabled():
                btn_next.click()
                time.sleep(3)

        btn_opt_schedule = (
            page_meta.get_by_text("Schedule", exact=True)
            .or_(page_meta.get_by_text("Programar", exact=True))
        ).first
        if btn_opt_schedule.is_visible():
            btn_opt_schedule.click()
            time.sleep(1.5)

        ok_fh, dt_aplicada = configurar_fecha_hora_meta(page_meta, dt_prog)
        if not ok_fh:
            registrar_log_programador(f"[Meta Reel Abortado] Fecha/hora rechazada para '{nombre_vid}'.")
            return False
        registrar_log_programador("[Meta 5/5] Fecha y hora verificadas")

        err_final = _hay_error_fecha_meta(page_meta)
        if err_final:
            guardar_captura_debug(page_meta, f"meta_reel_error_final_{Path(video_abs).stem}", f"Error antes de Schedule: {err_final}")
            return False

        btn_confirm_sched = (
            page_meta.get_by_role("button", name="Schedule", exact=True)
            .or_(page_meta.get_by_role("button", name="Programar", exact=True))
        ).last

        if dry_run:
            habilitado_dry = False
            try:
                habilitado_dry = btn_confirm_sched.is_visible() and btn_confirm_sched.is_enabled()
            except Exception:
                pass
            guardar_captura_debug(
                page_meta,
                f"dryrun_meta_reel_{Path(video_abs).stem}",
                f"Dry-run Meta Reel listo para {dt_aplicada.strftime('%Y-%m-%d %H:%M')} | Botón Schedule habilitado={habilitado_dry}",
            )
            return True

        for _ in range(35):
            if _hay_error_fecha_meta(page_meta):
                guardar_captura_debug(page_meta, f"meta_reel_error_rojo_{Path(video_abs).stem}", "Apareció error rojo de fecha en Meta")
                return False
            if btn_confirm_sched.is_visible() and btn_confirm_sched.is_enabled():
                btn_confirm_sched.click()
                registrar_log_programador(
                    f"   [¡PROGRAMADO EN META REELS!] '{nombre_vid}' -> {dt_aplicada.strftime('%Y-%m-%d %H:%M')}"
                )
                time.sleep(10)
                return True
            time.sleep(2.5)

        guardar_captura_debug(page_meta, f"meta_reel_btn_timeout_{Path(video_abs).stem}", "Botón Schedule no se habilitó")
    except Exception as e:
        guardar_captura_debug(page_meta, f"meta_reel_excepcion_{Path(video_abs).stem}", f"Error Meta Reel: {e}")
    finally:
        try:
            page_meta.close()
        except Exception:
            pass
    return False


def programar_imagen_nativa_en_meta(
    context,
    img_abs: str,
    caption_completo: str,
    dt_prog: datetime,
    dry_run: bool = False,
) -> bool:
    if not (caption_completo or "").strip():
        registrar_log_programador(f"[Meta Foto Abortado] Caption vacío para '{Path(img_abs).name}'.")
        return False

    dt_prog = validar_fecha_hora_programacion(dt_prog, min_adelanto_min=25, redondear_15=False)
    nombre_img = Path(img_abs).name

    registrar_log_programador(
        f"-> [Meta Foto Nativo] Subiendo '{nombre_img}' para {dt_prog.strftime('%Y-%m-%d %H:%M')}"
        + (" [DRY-RUN]" if dry_run else "")
    )
    page_meta = context.new_page()
    _vincular_auto_dialogo(page_meta)
    try:
        navegar_seguro(page_meta, "https://business.facebook.com/latest/composer")
        time.sleep(5)
        cerrar_popups_intrusivos(page_meta)

        inputs_f = page_meta.locator('input[type="file"]')
        if inputs_f.count() > 0:
            inputs_f.first.set_input_files(img_abs, timeout=12000)
        else:
            with page_meta.expect_file_chooser(timeout=15000) as fc_info:
                btn_foto = (
                    page_meta.get_by_text("Add photo/video", exact=False)
                    .or_(page_meta.get_by_text("Add photo", exact=False))
                    .or_(page_meta.get_by_text("Agregar foto", exact=False))
                ).first
                btn_foto.click()
            fc_info.value.set_files(img_abs)

        ok_carga, err_carga = esperar_carga_completa_meta(page_meta, es_video=False, timeout_seg=60)
        if not ok_carga:
            registrar_log_programador(f"[Meta Foto Abortado] {err_carga}")
            return False

        if not escribir_descripcion_segura_meta(page_meta, caption_completo):
            registrar_log_programador(f"[Meta Foto Abortado] Descripción no verificada para '{nombre_img}'.")
            return False

        time.sleep(1.5)
        page_meta.mouse.move(260, 500)
        page_meta.mouse.wheel(0, 750)
        time.sleep(1.2)

        lbl_sched = (
            page_meta.get_by_text("Set date and time", exact=False)
            .or_(page_meta.get_by_text("Definir fecha y hora", exact=False))
            .or_(page_meta.get_by_text("Programar", exact=True))
        ).first

        if lbl_sched.count() > 0 and lbl_sched.is_visible():
            box_s = lbl_sched.bounding_box()
            lbl_sched.click(force=True)
            time.sleep(1.0)
            if box_s and page_meta.get_by_role("button", name="Schedule", exact=True).count() == 0:
                switches = page_meta.locator('input[role="switch"], div[role="switch"]')
                for idx_sw in range(switches.count()):
                    sw = switches.nth(idx_sw)
                    if sw.is_visible():
                        b_sw = sw.bounding_box()
                        if b_sw and abs(b_sw["y"] - box_s["y"]) < 40:
                            sw.click(force=True)
                            time.sleep(1.2)
                            break

        page_meta.mouse.wheel(0, 450)
        time.sleep(1.0)

        ok_fh, dt_aplicada = configurar_fecha_hora_meta(page_meta, dt_prog)
        if not ok_fh:
            registrar_log_programador(f"[Meta Foto Abortado] Fecha/hora rechazada para '{nombre_img}'.")
            return False

        if dry_run:
            guardar_captura_debug(
                page_meta,
                f"dryrun_meta_img_{Path(img_abs).stem}",
                f"Dry-run Meta Imagen lista para {dt_aplicada.strftime('%Y-%m-%d %H:%M')}",
            )
            return True

        for _ in range(20):
            btn_sched = (
                page_meta.get_by_role("button", name="Schedule", exact=True)
                .or_(page_meta.get_by_role("button", name="Programar", exact=True))
                .or_(page_meta.locator('div[role="button"]:has-text("Schedule"), div[role="button"]:has-text("Programar")'))
            ).last

            if btn_sched.is_visible() and btn_sched.is_enabled():
                btn_sched.click(force=True)
                registrar_log_programador(
                    f"   [¡IMAGEN PROGRAMADA EN META!] '{nombre_img}' -> {dt_aplicada.strftime('%Y-%m-%d %H:%M')}"
                )
                time.sleep(8)
                return True
            time.sleep(2)

        guardar_captura_debug(page_meta, f"meta_img_btn_timeout_{Path(img_abs).stem}", "Botón Schedule imagen no habilitado")
    except Exception as e:
        guardar_captura_debug(page_meta, f"meta_img_excepcion_{Path(img_abs).stem}", f"Error Meta Imagen: {e}")
    finally:
        try:
            page_meta.close()
        except Exception:
            pass
    return False


def _parsear_hora_programada(valor: str) -> datetime:
    try:
        return datetime.strptime((valor or "").strip(), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now() + timedelta(minutes=30)


def _procesar_item_video(
    context,
    page_yt,
    item: dict,
    ruta_cola: Path,
    clave_lista: str,
    registrar_fn,
    redes_objetivo: tuple[str, ...] = ("yt", "meta"),
    dry_run: bool = False,
    texto_defecto: str = "Momento épico en GTA VI 🔥 #GTA6 #GTAVI #ChikenClips",
):
    ruta_v = item.get("ruta_mp4", "")
    if not ruta_v or not Path(ruta_v).exists():
        registrar_log_programador(f"[{clave_lista}] Saltando archivo inexistente: {ruta_v}")
        return

    dt_p = _parsear_hora_programada(item.get("hora_programada", ""))
    texto_pub = item.get("titulo_yt_fb") or item.get("nombre") or texto_defecto

    estado_redes = dict(item.get("estado_redes") or {"yt": "pendiente", "meta": "pendiente"})
    errores_redes = dict(item.get("errores_redes") or {})
    ultima_captura = item.get("debug_captura", "")

    if "yt" in redes_objetivo and estado_redes.get("yt") != "ok":
        resetear_estado_error_bot()
        ok_yt = programar_video_nativo_en_youtube(page_yt, ruta_v, texto_pub, dt_p, dry_run=dry_run)
        if not dry_run:
            if ok_yt:
                estado_redes["yt"] = "ok"
                errores_redes.pop("yt", None)
            else:
                motivo_yt, cap_yt = obtener_ultimo_error_bot()
                estado_redes["yt"] = "fallo"
                errores_redes["yt"] = motivo_yt or "YouTube: falló la programación nativa"
                if cap_yt:
                    ultima_captura = cap_yt
            _actualizar_estado_item_en_cola(
                ruta_cola, clave_lista, "ruta_mp4", ruta_v, estado_redes, errores_redes, ultima_captura
            )

    if "meta" in redes_objetivo and estado_redes.get("meta") != "ok":
        resetear_estado_error_bot()
        ok_meta = programar_reel_nativo_en_meta(context, ruta_v, texto_pub, dt_p, dry_run=dry_run)
        if not dry_run:
            if ok_meta:
                estado_redes["meta"] = "ok"
                errores_redes.pop("meta", None)
            else:
                motivo_m, cap_m = obtener_ultimo_error_bot()
                estado_redes["meta"] = "fallo"
                errores_redes["meta"] = motivo_m or "Meta: falló la programación nativa"
                if cap_m:
                    ultima_captura = cap_m
            _actualizar_estado_item_en_cola(
                ruta_cola, clave_lista, "ruta_mp4", ruta_v, estado_redes, errores_redes, ultima_captura
            )

    if not dry_run and estado_redes.get("yt") == "ok" and estado_redes.get("meta") == "ok":
        if clave_lista == "clips":
            registrar_fn(item, ["yt_programado", "meta_programado"])
        else:
            registrar_fn(item)


def _procesar_item_meme_img(
    context,
    item: dict,
    dry_run: bool = False,
):
    ruta_j = item.get("ruta_jpg", "")
    if not ruta_j or not Path(ruta_j).exists():
        registrar_log_programador(f"[Memes Img] Saltando archivo inexistente: {ruta_j}")
        return

    dt_p = _parsear_hora_programada(item.get("hora_programada", ""))
    texto_meme = (
        item.get("caption_completo")
        or item.get("titulo_imagen")
        or "La espera por GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
    )
    estado_redes = dict(item.get("estado_redes") or {"meta": "pendiente"})
    errores_redes = dict(item.get("errores_redes") or {})
    ultima_captura = item.get("debug_captura", "")

    if estado_redes.get("meta") != "ok":
        resetear_estado_error_bot()
        ok_img = programar_imagen_nativa_en_meta(context, ruta_j, texto_meme, dt_p, dry_run=dry_run)
        if not dry_run:
            if ok_img:
                estado_redes["meta"] = "ok"
                errores_redes.pop("meta", None)
                registrar_meme_publicado(item)
            else:
                motivo_m, cap_m = obtener_ultimo_error_bot()
                estado_redes["meta"] = "fallo"
                errores_redes["meta"] = motivo_m or "Meta: falló la programación de imagen"
                if cap_m:
                    ultima_captura = cap_m
                _actualizar_estado_item_en_cola(
                    COLA_PROG_MEMES_FILE, "memes", "ruta_jpg", ruta_j, estado_redes, errores_redes, ultima_captura
                )


def _coincide_id_item(item: dict, id_objetivo: str, campo_ruta: str) -> bool:
    obj = (id_objetivo or "").strip()
    if not obj:
        return False
    candidatos = [
        str(item.get("uid", "")).strip(),
        str(item.get("id", "")).strip(),
        str(item.get(campo_ruta, "")).strip(),
    ]
    if item.get(campo_ruta):
        try:
            candidatos.append(str(Path(item[campo_ruta]).resolve()))
        except Exception:
            pass
    return obj in candidatos


def reintentar_item_en_cola(
    tipo_cola: str,
    id_o_uid: str,
    red_objetivo: str = "ambas",
    dry_run: bool = False,
):
    """
    Reintenta únicamente un ítem específico de una cola en la(s) red(es) solicitadas ('yt', 'meta', 'ambas')
    sin duplicar plataformas que ya terminaron en 'ok'.
    """
    preparar_perfil_programador()
    red_norm = (red_objetivo or "ambas").strip().lower()
    if red_norm == "yt":
        redes_tupla = ("yt",)
    elif red_norm == "meta":
        redes_tupla = ("meta",)
    else:
        redes_tupla = ("yt", "meta")

    registrar_log_programador(
        f"=== REINTENTO PUNTUAL: cola={tipo_cola} | id={id_o_uid} | red={red_norm}"
        + (" [DRY-RUN]" if dry_run else "")
        + " ==="
    )

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_PROGRAMADOR.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        context.on("page", _vincular_auto_dialogo)
        page_yt = context.pages[0] if context.pages else context.new_page()
        _vincular_auto_dialogo(page_yt)

        try:
            if tipo_cola == "clips" and COLA_JSON_FILE.exists():
                with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
                for clip in list(datos.get("clips", [])):
                    if _coincide_id_item(clip, id_o_uid, "ruta_mp4"):
                        # Permitir reintentar explícitamente la red pedida aunque tuviera estado previo 'fallo'
                        est = dict(clip.get("estado_redes") or {"yt": "pendiente", "meta": "pendiente"})
                        for r in redes_tupla:
                            if est.get(r) == "fallo":
                                est[r] = "pendiente"
                        clip["estado_redes"] = est
                        _procesar_item_video(
                            context, page_yt, clip, COLA_JSON_FILE, "clips",
                            registrar_clip_publicado, redes_objetivo=redes_tupla, dry_run=dry_run
                        )
                        break
            elif tipo_cola == "memes_img" and COLA_PROG_MEMES_FILE.exists():
                with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
                for meme in list(datos.get("memes", [])):
                    if _coincide_id_item(meme, id_o_uid, "ruta_jpg"):
                        est = dict(meme.get("estado_redes") or {"meta": "pendiente"})
                        if est.get("meta") == "fallo":
                            est["meta"] = "pendiente"
                        meme["estado_redes"] = est
                        _procesar_item_meme_img(context, meme, dry_run=dry_run)
                        break
            elif tipo_cola == "memes_vid" and COLA_PROG_VMEMES_FILE.exists():
                with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
                for vm in list(datos.get("videos_meme", [])):
                    if _coincide_id_item(vm, id_o_uid, "ruta_mp4"):
                        est = dict(vm.get("estado_redes") or {"yt": "pendiente", "meta": "pendiente"})
                        for r in redes_tupla:
                            if est.get(r) == "fallo":
                                est[r] = "pendiente"
                        vm["estado_redes"] = est
                        _procesar_item_video(
                            context, page_yt, vm, COLA_PROG_VMEMES_FILE, "videos_meme",
                            registrar_vmeme_publicado, redes_objetivo=redes_tupla, dry_run=dry_run,
                            texto_defecto="Esperando GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                        )
                        break
            time.sleep(2)
        finally:
            try:
                context.close()
            except Exception:
                pass


def programar_toda_la_cola_en_servidores(tipo_cola: str = "todos", dry_run: bool = False):
    preparar_perfil_programador()
    registrar_log_programador(
        f"=== INICIANDO PROGRAMACIÓN NATIVA EN YOUTUBE Y META ({tipo_cola.upper()})"
        + (" [MODO DRY-RUN]" if dry_run else "")
        + " ==="
    )

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_PROGRAMADOR.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        context.on("page", _vincular_auto_dialogo)
        page_yt = context.pages[0] if context.pages else context.new_page()
        _vincular_auto_dialogo(page_yt)

        try:
            # 1. COLA DE CLIPS (.MP4)
            if tipo_cola in ("todos", "clips") and COLA_JSON_FILE.exists():
                with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                    datos_c = json.load(f)
                for clip in list(datos_c.get("clips", [])):
                    try:
                        _procesar_item_video(
                            context, page_yt, clip, COLA_JSON_FILE, "clips",
                            registrar_clip_publicado, redes_objetivo=("yt", "meta"), dry_run=dry_run
                        )
                    except Exception as e_clip:
                        registrar_log_programador(f"[Error aislado Clip] {clip.get('nombre')}: {e_clip}")
                        continue

            # 2. COLA DE MEMES EN IMAGEN (.JPG)
            if tipo_cola in ("todos", "memes_img") and COLA_PROG_MEMES_FILE.exists():
                with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                    datos_m = json.load(f)
                for meme in list(datos_m.get("memes", [])):
                    try:
                        _procesar_item_meme_img(context, meme, dry_run=dry_run)
                    except Exception as e_m:
                        registrar_log_programador(f"[Error aislado Meme Img] {meme.get('nombre')}: {e_m}")
                        continue

            # 3. COLA DE MEMES EN VIDEO (.MP4)
            if tipo_cola in ("todos", "memes_vid") and COLA_PROG_VMEMES_FILE.exists():
                with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                    datos_vm = json.load(f)
                for vm in list(datos_vm.get("videos_meme", [])):
                    try:
                        _procesar_item_video(
                            context, page_yt, vm, COLA_PROG_VMEMES_FILE, "videos_meme",
                            registrar_vmeme_publicado, redes_objetivo=("yt", "meta"), dry_run=dry_run,
                            texto_defecto="Esperando GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                        )
                    except Exception as e_vm:
                        registrar_log_programador(f"[Error aislado Meme Vid] {vm.get('nombre')}: {e_vm}")
                        continue

            registrar_log_programador(
                "🎉 === PROGRAMACIÓN NATIVA FINALIZADA"
                + (" (DRY-RUN — REVISA ./data/debug_bot/)" if dry_run else "")
                + " ==="
            )
            time.sleep(3)
        finally:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    es_dry = "--dry-run" in sys.argv
    args_limpios = [a for a in sys.argv[1:] if a != "--dry-run"]
    if len(args_limpios) >= 3 and args_limpios[0] == "reintentar":
        reintentar_item_en_cola(
            tipo_cola=args_limpios[1],
            id_o_uid=args_limpios[2],
            red_objetivo=args_limpios[3] if len(args_limpios) >= 4 else "ambas",
            dry_run=es_dry,
        )
    else:
        modo_arg = args_limpios[0] if len(args_limpios) > 0 else "todos"
        programar_toda_la_cola_en_servidores(tipo_cola=modo_arg, dry_run=es_dry)
