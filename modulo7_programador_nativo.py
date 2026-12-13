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

BASE_DIR = Path(__file__).resolve().parent
PERFIL_PROGRAMADOR = BASE_DIR / "perfil_programador_nativo"

MESES_ES = {
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sept", 10: "oct", 11: "nov", 12: "dic"
}

MESES_EN = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"
}

def preparar_perfil_programador():
    if not PERFIL_PROGRAMADOR.exists():
        if PERFIL_BASE_CLIPS.exists():
            try:
                print("-> [Programador Nativo] Preparando perfil './perfil_programador_nativo'...")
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

def navegar_seguro(page, url: str):
    for intento in range(3):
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
    """
    Abre la casilla de hora ('0:00') ubicada justo a la derecha del selector de fecha
    y selecciona el ítem exacto en formato 24h dentro del menú desplegable.
    """
    hora_sin_cero = f"{dt_prog.hour}:{dt_prog.strftime('%M')}"   # Ej: "8:00" o "16:30"
    hora_con_cero = f"{dt_prog.strftime('%H:%M')}"               # Ej: "08:00" o "16:30"
    objetivos = {hora_sin_cero, hora_con_cero}

    print(f"   -> Abriendo casilla de hora en YouTube para elegir '{hora_sin_cero}'...")

    abierto = False
    # Método 1: Clic en el input interno de ytcp-time-of-day-picker
    inp_hora = page_yt.locator('ytcp-time-of-day-picker input, ytcp-visibility-scheduler input').last
    if inp_hora.count() > 0 and inp_hora.is_visible():
        inp_hora.scroll_into_view_if_needed()
        time.sleep(0.2)
        inp_hora.click(force=True)
        abierto = True
        time.sleep(0.8)

    # Método 2: Clic físico por coordenadas justo a la derecha de #datepicker-trigger (donde está '0:00')
    if not abierto or page_yt.locator('tp-yt-paper-item').count() == 0:
        trigger_fecha = page_yt.locator('#datepicker-trigger').first
        if trigger_fecha.count() > 0 and trigger_fecha.is_visible():
            box_f = trigger_fecha.bounding_box()
            if box_f:
                # La caja '0:00' siempre está 65px a la derecha del borde derecho de la caja de fecha
                x_hora = box_f["x"] + box_f["width"] + 65
                y_hora = box_f["y"] + (box_f["height"] / 2)
                page_yt.mouse.click(x_hora, y_hora)
                time.sleep(0.9)

    # Buscar y clicar el ítem exacto dentro del menú desplegable (incluyendo Shadow DOM)
    seleccionado_js = page_yt.evaluate("""(targets) => {
        function buscarItems(root) {
            let encontrados = [];
            const nodos = root.querySelectorAll('tp-yt-paper-item, [role="option"]');
            for (const n of nodos) encontrados.push(n);
            for (const el of root.querySelectorAll('*')) {
                if (el.shadowRoot) {
                    encontrados = encontrados.concat(buscarItems(el.shadowRoot));
                }
            }
            return encontrados;
        }
        const items = buscarItems(document);
        for (const el of items) {
            const t = (el.innerText || el.textContent || '').trim();
            if (targets.includes(t)) {
                el.scrollIntoView({block: 'center'});
                el.click();
                return t;
            }
        }
        return null;
    }""", list(objetivos))

    if seleccionado_js:
        print(f"   -> ¡Hora '{seleccionado_js}' seleccionada en YouTube Studio!")
        time.sleep(0.6)
        return True

    # Respaldo final: escribir directamente en la caja activa y confirmar con Enter
    page_yt.keyboard.press("Control+A")
    page_yt.keyboard.press("Backspace")
    page_yt.keyboard.insert_text(hora_sin_cero)
    time.sleep(0.3)
    page_yt.keyboard.press("Enter")
    time.sleep(0.6)
    print(f"   -> Hora '{hora_sin_cero}' ingresada por teclado.")
    return True

def programar_video_nativo_en_youtube(page_yt, video_abs: str, titulo_yt_fb: str, dt_prog: datetime) -> bool:
    titulo_yt_final = formatear_titulo_youtube_seguro(titulo_yt_fb)
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)

    if dt_prog < datetime.now() + timedelta(minutes=20):
        dt_prog = datetime.now() + timedelta(minutes=25)
    dt_prog = redondear_a_15_minutos(dt_prog)

    fecha_yt_str = f"{dt_prog.day} {MESES_ES[dt_prog.month]} {dt_prog.year}"
    hora_yt_str = f"{dt_prog.hour}:{dt_prog.strftime('%M')}"

    print(f"-> [YouTube Nativo] Subiendo '{Path(video_abs).name}' -> Fecha: '{fecha_yt_str}' | Hora: '{hora_yt_str}'...")
    navegar_seguro(page_yt, "https://studio.youtube.com")
    try:
        btn_crear = page_yt.locator('#create-icon, ytcp-button#create-icon, [aria-label="Crear"], [aria-label="Create"], [aria-label="Subir videos"]').first
        btn_crear.click(timeout=12000)
        page_yt.locator('tp-yt-paper-item#text-item-0, [test-id="upload-beta"]').first.click(timeout=5000)

        page_yt.locator('input[type="file"]').first.set_input_files(video_abs, timeout=12000)
        time.sleep(4)

        cajas_texto = page_yt.locator('#textbox[contenteditable="true"]')
        caja_titulo = cajas_texto.first
        caja_titulo.wait_for(state="visible", timeout=15000)
        caja_titulo.click()
        page_yt.keyboard.press("Control+A")
        page_yt.keyboard.press("Backspace")
        time.sleep(0.3)
        page_yt.keyboard.insert_text(titulo_yt_final + " ")
        time.sleep(0.5)

        if cajas_texto.count() > 1:
            caja_desc_yt = cajas_texto.nth(1)
            caja_desc_yt.click()
            time.sleep(0.3)
            page_yt.keyboard.insert_text(titulo_meta_final + " ")
            time.sleep(0.5)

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

        # 1. Abrir desplegable "Programar"
        if not page_yt.locator('#datepicker-trigger').first.is_visible():
            for sel in ['#second-container-expand-button', '#second-container', 'ytcp-visibility-scheduler']:
                loc = page_yt.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    loc.scroll_into_view_if_needed()
                    loc.click()
                    time.sleep(1.2)
                    if page_yt.locator('#datepicker-trigger').first.is_visible():
                        break

        # 2. Configurar Fecha en YouTube Studio
        try:
            trigger_fecha = page_yt.locator('#datepicker-trigger').first
            texto_fecha_actual = re.sub(r"\s+", " ", trigger_fecha.inner_text()).strip().lower()
            dia_str = str(dt_prog.day)
            mes_corto = MESES_ES[dt_prog.month][:3].lower()

            if dia_str in texto_fecha_actual.split() and mes_corto in texto_fecha_actual:
                print("   -> La fecha deseada ya está puesta por defecto en YouTube.")
            else:
                trigger_fecha.click(timeout=5000)
                time.sleep(0.8)
                inp_cal = page_yt.locator('ytcp-date-picker input').first
                if inp_cal.count() > 0 and inp_cal.is_visible():
                    inp_cal.click()
                    inp_cal.evaluate("el => el.select()")
                    page_yt.keyboard.press("Backspace")
                    page_yt.keyboard.insert_text(fecha_yt_str)
                    page_yt.keyboard.press("Enter")
                else:
                    page_yt.keyboard.press("Control+A")
                    page_yt.keyboard.insert_text(fecha_yt_str)
                    page_yt.keyboard.press("Enter")
                time.sleep(0.8)
                if page_yt.locator('ytcp-date-picker').is_visible():
                    page_yt.keyboard.press("Escape")
                    time.sleep(0.5)
        except Exception as e_f:
            print(f"   [Aviso Fecha YT] {e_f}")
            page_yt.keyboard.press("Escape")
            time.sleep(0.4)

        # 3. Seleccionar Hora en el menú desplegable de 24 horas
        seleccionar_hora_en_menu_youtube(page_yt, dt_prog)

        # 4. Pulsar botón final "Programar"
        time.sleep(1.2)
        btn_done = (
            page_yt.locator('ytcp-button#done-button')
            .or_(page_yt.get_by_role("button", name="Programar", exact=True))
            .or_(page_yt.get_by_role("button", name="Schedule", exact=True))
        ).last

        btn_done.scroll_into_view_if_needed()
        time.sleep(0.3)
        btn_done.click(timeout=10000, force=True)
        print(f"   [¡ÉXITO YOUTUBE!] Video programado para el {fecha_yt_str} a las {hora_yt_str}.")
        time.sleep(6)
        return True
    except Exception as e:
        print(f"   [Error Programando YT] {e}")
        return False

def escribir_descripcion_segura_meta(page_meta, texto: str) -> bool:
    texto_limpio = (texto or "").strip()
    if not texto_limpio:
        return False

    print(f"   -> Escribiendo descripción en la caja 'Text' de Meta ({len(texto_limpio)} caracteres)...")
    try:
        cajas = page_meta.locator('div[role="textbox"][contenteditable="true"], div[contenteditable="true"][data-lexical-editor="true"]')
        clic_exitoso = False

        for i in range(cajas.count()):
            caja = cajas.nth(i)
            if not caja.is_visible():
                continue
            box = caja.bounding_box()
            if box and box["width"] > 180 and box["y"] > 120:
                caja.click()
                time.sleep(0.4)
                clic_exitoso = True
                break

        if not clic_exitoso:
            lbl = page_meta.get_by_text("Text", exact=True).or_(page_meta.get_by_text("Texto", exact=True)).first
            if lbl.count() > 0 and lbl.is_visible():
                b = lbl.bounding_box()
                if b:
                    page_meta.mouse.click(b["x"] + 40, b["y"] + 45)
                    time.sleep(0.4)

        lineas = texto_limpio.split("\n")
        for idx_l, linea in enumerate(lineas):
            if idx_l > 0:
                page_meta.keyboard.press("Shift+Enter")
                time.sleep(0.15)
            if linea.strip():
                page_meta.keyboard.insert_text(linea)
                time.sleep(0.1)

        page_meta.keyboard.type(" ", delay=30)
        time.sleep(0.8)
        print("   -> ¡Texto insertado en la caja 'Text'!")
        return True
    except Exception as e:
        print(f"   [Error escribiendo descripción Meta] {e}")
        return False

def rellenar_fecha_y_hora_meta(page_meta, dt_prog: datetime):
    dia_num = str(dt_prog.day)
    fecha_mmddyyyy = dt_prog.strftime("%m/%d/%Y")
    fecha_en_texto = f"{MESES_EN[dt_prog.month]} {dt_prog.day}, {dt_prog.year}"

    hora_h = dt_prog.strftime("%I")
    hora_m = dt_prog.strftime("%M")
    deseado_ampm = dt_prog.strftime("%p").upper()

    print(f"   -> Ajustando Fecha Meta al día {dia_num} ({fecha_en_texto}) y Hora a {hora_h}:{hora_m} {deseado_ampm}...")

    try:
        cajas_fecha = page_meta.locator('input[value*="202"], input[placeholder*="mm"], input[placeholder*="dd"]')
        if cajas_fecha.count() == 0:
            cajas_fecha = page_meta.locator('div:has(> svg) + div input, input[type="text"]')

        total_f = cajas_fecha.count()
        for i in range(total_f):
            inp = cajas_fecha.nth(i)
            if not inp.is_visible():
                continue
            box = inp.bounding_box()
            if not box or box["y"] < 150 or box["width"] < 60:
                continue

            inp.click()
            time.sleep(0.5)

            dia_cal = page_meta.locator(f'div[role="gridcell"]:has-text("{dia_num}"), td:has-text("{dia_num}"), button:has-text("{dia_num}")')
            clic_calendario = False
            for d_idx in range(dia_cal.count()):
                celda = dia_cal.nth(d_idx)
                if celda.is_visible() and celda.inner_text().strip() == dia_num:
                    celda.click()
                    time.sleep(0.5)
                    clic_calendario = True
                    break

            if not clic_calendario:
                inp.evaluate("el => { el.focus(); if (el.select) el.select(); }")
                time.sleep(0.15)
                page_meta.keyboard.press("Backspace")
                page_meta.keyboard.insert_text(fecha_mmddyyyy)
                page_meta.keyboard.press("Enter")
                time.sleep(0.4)
    except Exception as e_f:
        print(f"   [Aviso Fecha Meta] {e_f}")

    try:
        spins = page_meta.locator('[role="spinbutton"]')
        total_sp = spins.count()
        for idx_sp in range(total_sp):
            sp = spins.nth(idx_sp)
            if not sp.is_visible():
                continue

            sp.click()
            time.sleep(0.2)
            pos = idx_sp % 3

            if pos == 0:
                page_meta.keyboard.type(hora_h, delay=60)
            elif pos == 1:
                page_meta.keyboard.type(hora_m, delay=60)
            elif pos == 2:
                txt_actual = sp.inner_text().strip().upper()
                if deseado_ampm not in txt_actual:
                    page_meta.keyboard.press("ArrowDown")
                    time.sleep(0.2)
                    txt_nuevo = sp.inner_text().strip().upper()
                    if deseado_ampm not in txt_nuevo:
                        page_meta.keyboard.press("KeyP" if deseado_ampm == "PM" else "KeyA")
            time.sleep(0.25)

        page_meta.keyboard.press("Tab")
        time.sleep(0.8)
    except Exception as e_h:
        print(f"   [Aviso Hora Meta] {e_h}")

def programar_reel_nativo_en_meta(context, video_abs: str, titulo_yt_fb: str, dt_prog: datetime) -> bool:
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)
    if dt_prog < datetime.now() + timedelta(minutes=25):
        dt_prog = datetime.now() + timedelta(minutes=30)

    print(f"-> [Meta Reel Nativo] Subiendo '{Path(video_abs).name}' para programar el {dt_prog.strftime('%Y-%m-%d %I:%M %p')}...")
    page_meta = context.new_page()
    try:
        navegar_seguro(page_meta, "https://business.facebook.com/latest/reels_composer")
        time.sleep(5)
        inputs_file = page_meta.locator('input[type="file"]')
        if inputs_file.count() > 0:
            inputs_file.first.set_input_files(video_abs, timeout=10000)
        else:
            with page_meta.expect_file_chooser(timeout=12000) as fc_info:
                btn_add = page_meta.get_by_text("Add video", exact=False).or_(
                    page_meta.get_by_text("Agregar video", exact=False)
                ).first
                btn_add.click()
            fc_info.value.set_files(video_abs)

        time.sleep(4)
        escribir_descripcion_segura_meta(page_meta, titulo_meta_final)
        time.sleep(5)

        for _ in range(2):
            btn_next = page_meta.get_by_role("button", name="Next").or_(
                page_meta.get_by_role("button", name="Siguiente")
            ).last
            if btn_next.is_visible():
                btn_next.click()
                time.sleep(3)

        btn_opt_schedule = (
            page_meta.get_by_text("Schedule", exact=True)
            .or_(page_meta.get_by_text("Programar", exact=True))
        ).first
        if btn_opt_schedule.is_visible():
            btn_opt_schedule.click()
            time.sleep(1.5)

        rellenar_fecha_y_hora_meta(page_meta, dt_prog)

        btn_confirm_sched = (
            page_meta.get_by_role("button", name="Schedule", exact=True)
            .or_(page_meta.get_by_role("button", name="Programar", exact=True))
        ).last

        for _ in range(20):
            if btn_confirm_sched.is_visible() and btn_confirm_sched.is_enabled():
                btn_confirm_sched.click()
                print(f"   [¡PROGRAMADO EN META REELS!] {dt_prog.strftime('%Y-%m-%d %I:%M %p')}")
                time.sleep(8)
                page_meta.close()
                return True
            time.sleep(2)
    except Exception as e:
        print(f"   [Error Programando Meta Reel] {e}")
    try:
        page_meta.close()
    except Exception:
        pass
    return False

def programar_imagen_nativa_en_meta(context, img_abs: str, caption_completo: str, dt_prog: datetime) -> bool:
    if dt_prog < datetime.now() + timedelta(minutes=25):
        dt_prog = datetime.now() + timedelta(minutes=30)

    print(f"-> [Meta Foto Nativo] Subiendo '{Path(img_abs).name}' para programar el {dt_prog.strftime('%Y-%m-%d %I:%M %p')}...")
    page_meta = context.new_page()
    try:
        navegar_seguro(page_meta, "https://business.facebook.com/latest/composer")
        time.sleep(6)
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

        time.sleep(5)
        escribir_descripcion_segura_meta(page_meta, caption_completo)
        time.sleep(1.5)

        page_meta.mouse.move(260, 500)
        page_meta.mouse.wheel(0, 750)
        time.sleep(1.5)

        lbl_sched = (
            page_meta.get_by_text("Set date and time", exact=False)
            .or_(page_meta.get_by_text("Definir fecha y hora", exact=False))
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
                        if b_sw and abs(b_sw["y"] - box_s["y"]) < 35:
                            sw.click(force=True)
                            time.sleep(1.2)
                            break

        page_meta.mouse.wheel(0, 450)
        time.sleep(1.0)

        rellenar_fecha_y_hora_meta(page_meta, dt_prog)

        for _ in range(15):
            btn_sched = (
                page_meta.get_by_role("button", name="Schedule", exact=True)
                .or_(page_meta.get_by_role("button", name="Programar", exact=True))
                .or_(page_meta.locator('div[role="button"]:has-text("Schedule"), div[role="button"]:has-text("Programar")'))
            ).last

            if btn_sched.is_visible() and btn_sched.is_enabled():
                btn_sched.click(force=True)
                print(f"   [¡IMAGEN PROGRAMADA EN META!] Agendada para {dt_prog.strftime('%Y-%m-%d %I:%M %p')}.")
                time.sleep(8)
                page_meta.close()
                return True
            time.sleep(2)

    except Exception as e:
        print(f"   [Error Programando Imagen Meta] {e}")
    try:
        page_meta.close()
    except Exception:
        pass
    return False

def programar_toda_la_cola_en_servidores(tipo_cola: str = "todos"):
    preparar_perfil_programador()
    print(f"=== INICIANDO PROGRAMACIÓN NATIVA EN YOUTUBE Y META ({tipo_cola.upper()}) ===")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_PROGRAMADOR.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        page_yt = context.pages[0] if context.pages else context.new_page()

        if tipo_cola in ("todos", "clips") and COLA_JSON_FILE.exists():
            with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                datos_c = json.load(f)
            for clip in list(datos_c.get("clips", [])):
                ruta_v = clip["ruta_mp4"]
                if not Path(ruta_v).exists():
                    continue
                try:
                    dt_p = datetime.strptime(clip.get("hora_programada", ""), "%Y-%m-%d %H:%M:%S")
                except Exception:
                    dt_p = datetime.now() + timedelta(minutes=30)

                texto_clip = clip.get("titulo_yt_fb") or clip.get("nombre") or "Momento épico en GTA VI 🔥 #GTA6 #GTAVI #ChikenClips"
                ok_yt = programar_video_nativo_en_youtube(page_yt, ruta_v, texto_clip, dt_p)
                ok_meta = programar_reel_nativo_en_meta(context, ruta_v, texto_clip, dt_p)
                if ok_yt or ok_meta:
                    registrar_clip_publicado(clip, ["yt_programado", "meta_programado"])

        if tipo_cola in ("todos", "memes_img") and COLA_PROG_MEMES_FILE.exists():
            with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                datos_m = json.load(f)
            for meme in list(datos_m.get("memes", [])):
                ruta_j = meme["ruta_jpg"]
                if not Path(ruta_j).exists():
                    continue
                try:
                    dt_p = datetime.strptime(meme.get("hora_programada", ""), "%Y-%m-%d %H:%M:%S")
                except Exception:
                    dt_p = datetime.now() + timedelta(minutes=30)

                texto_meme = meme.get("caption_completo") or meme.get("titulo_imagen") or "La espera por GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                ok_img = programar_imagen_nativa_en_meta(context, ruta_j, texto_meme, dt_p)
                if ok_img:
                    registrar_meme_publicado(meme)

        if tipo_cola in ("todos", "memes_vid") and COLA_PROG_VMEMES_FILE.exists():
            with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                datos_vm = json.load(f)
            for vm in list(datos_vm.get("videos_meme", [])):
                ruta_vm = vm["ruta_mp4"]
                if not Path(ruta_vm).exists():
                    continue
                try:
                    dt_p = datetime.strptime(vm.get("hora_programada", ""), "%Y-%m-%d %H:%M:%S")
                except Exception:
                    dt_p = datetime.now() + timedelta(minutes=30)

                texto_vm = vm.get("titulo_yt_fb") or vm.get("nombre") or "Esperando GTA VI 😂🔥 #GTA6 #GTAVI #ChikenClips"
                ok_yt = programar_video_nativo_en_youtube(page_yt, ruta_vm, texto_vm, dt_p)
                ok_meta = programar_reel_nativo_en_meta(context, ruta_vm, texto_vm, dt_p)
                if ok_yt or ok_meta:
                    registrar_vmeme_publicado(vm)

        print("\n🎉 === ¡TODA LA COLA QUEDÓ PROGRAMADA EN LAS HERRAMIENTAS DE YOUTUBE Y META! ===")
        time.sleep(5)
        context.close()

if __name__ == "__main__":
    modo_arg = sys.argv[1] if len(sys.argv) > 1 else "todos"
    programar_toda_la_cola_en_servidores(tipo_cola=modo_arg)