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
    cerrar_popups_intrusivos,
    configurar_fecha_hora_meta,
    configurar_fecha_hora_youtube,
    escribir_texto_robusto,
    esperar_carga_media_meta,
    guardar_captura_debug,
    registrar_log_programador,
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
    'div[contenteditable="true"][data-lexical-editor="true"]',
    'div[role="textbox"][contenteditable="true"]',
    'div[aria-label*="text" i][contenteditable="true"]',
    'div[aria-label*="texto" i][contenteditable="true"]',
]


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


def _confirmar_programacion_youtube(page_yt, timeout_seg: int = 18) -> bool:
    inicio = time.time()
    while time.time() - inicio < timeout_seg:
        try:
            confirm = page_yt.locator(
                'ytcp-video-share-dialog, '
                ':text("Video programado"), :text("Video scheduled"), '
                ':text("Se programó el video"), :text("Se ha programado el vídeo")'
            ).first
            if confirm.count() > 0 and confirm.is_visible():
                btn_close = page_yt.locator('ytcp-video-share-dialog #close-button, #close-button').first
                if btn_close.count() > 0 and btn_close.is_visible():
                    btn_close.click(force=True)
                    time.sleep(0.6)
                return True
        except Exception:
            pass
        time.sleep(1.0)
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

        esperar_carga_media_meta(page_meta, es_video=True, timeout_seg=45)

        if not escribir_descripcion_segura_meta(page_meta, titulo_meta_final):
            registrar_log_programador(f"[Meta Reel Abortado] Descripción no verificada para '{nombre_vid}'.")
            return False

        time.sleep(3)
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

        if dry_run:
            guardar_captura_debug(
                page_meta,
                f"dryrun_meta_reel_{Path(video_abs).stem}",
                f"Dry-run Meta Reel listo para {dt_aplicada.strftime('%Y-%m-%d %H:%M')}",
            )
            return True

        btn_confirm_sched = (
            page_meta.get_by_role("button", name="Schedule", exact=True)
            .or_(page_meta.get_by_role("button", name="Programar", exact=True))
        ).last

        for _ in range(35):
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

        esperar_carga_media_meta(page_meta, es_video=False, timeout_seg=35)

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
        page_yt = context.pages[0] if context.pages else context.new_page()

        try:
            # 1. COLA DE CLIPS (.MP4)
            if tipo_cola in ("todos", "clips") and COLA_JSON_FILE.exists():
                with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                    datos_c = json.load(f)
                for clip in list(datos_c.get("clips", [])):
                    try:
                        ruta_v = clip.get("ruta_mp4", "")
                        if not ruta_v or not Path(ruta_v).exists():
                            registrar_log_programador(f"[Clips] Saltando archivo inexistente: {ruta_v}")
                            continue
                        dt_p = _parsear_hora_programada(clip.get("hora_programada", ""))
                        texto_clip = (
                            clip.get("titulo_yt_fb")
                            or clip.get("nombre")
                            or "Momento épico en GTA VI 🔥 #GTA6 #GTAVI #ChikenClips"
                        )
                        ok_yt = programar_video_nativo_en_youtube(page_yt, ruta_v, texto_clip, dt_p, dry_run=dry_run)
                        ok_meta = programar_reel_nativo_en_meta(context, ruta_v, texto_clip, dt_p, dry_run=dry_run)
                        if not dry_run and (ok_yt or ok_meta):
                            redes_ok = []
                            if ok_yt:
                                redes_ok.append("yt_programado")
                            if ok_meta:
                                redes_ok.append("meta_programado")
                            registrar_clip_publicado(clip, redes_ok)
                    except Exception as e_clip:
                        registrar_log_programador(f"[Error aislado Clip] {clip.get('nombre')}: {e_clip}")
                        continue

            # 2. COLA DE MEMES EN IMAGEN (.JPG)
            if tipo_cola in ("todos", "memes_img") and COLA_PROG_MEMES_FILE.exists():
                with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                    datos_m = json.load(f)
                for meme in list(datos_m.get("memes", [])):
                    try:
                        ruta_j = meme.get("ruta_jpg", "")
                        if not ruta_j or not Path(ruta_j).exists():
                            registrar_log_programador(f"[Memes Img] Saltando archivo inexistente: {ruta_j}")
                            continue
                        dt_p = _parsear_hora_programada(meme.get("hora_programada", ""))
                        texto_meme = (
                            meme.get("caption_completo")
                            or meme.get("titulo_imagen")
                            or "La espera por GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                        )
                        ok_img = programar_imagen_nativa_en_meta(context, ruta_j, texto_meme, dt_p, dry_run=dry_run)
                        if not dry_run and ok_img:
                            registrar_meme_publicado(meme)
                    except Exception as e_m:
                        registrar_log_programador(f"[Error aislado Meme Img] {meme.get('nombre')}: {e_m}")
                        continue

            # 3. COLA DE MEMES EN VIDEO (.MP4)
            if tipo_cola in ("todos", "memes_vid") and COLA_PROG_VMEMES_FILE.exists():
                with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                    datos_vm = json.load(f)
                for vm in list(datos_vm.get("videos_meme", [])):
                    try:
                        ruta_vm = vm.get("ruta_mp4", "")
                        if not ruta_vm or not Path(ruta_vm).exists():
                            registrar_log_programador(f"[Memes Vid] Saltando archivo inexistente: {ruta_vm}")
                            continue
                        dt_p = _parsear_hora_programada(vm.get("hora_programada", ""))
                        texto_vm = (
                            vm.get("titulo_yt_fb")
                            or vm.get("nombre")
                            or "Esperando GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                        )
                        ok_yt = programar_video_nativo_en_youtube(page_yt, ruta_vm, texto_vm, dt_p, dry_run=dry_run)
                        ok_meta = programar_reel_nativo_en_meta(context, ruta_vm, texto_vm, dt_p, dry_run=dry_run)
                        if not dry_run and (ok_yt or ok_meta):
                            registrar_vmeme_publicado(vm)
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
    modo_arg = args_limpios[0] if len(args_limpios) > 0 else "todos"
    programar_toda_la_cola_en_servidores(tipo_cola=modo_arg, dry_run=es_dry)
