import os
import sys
import re
import time
import json
import ctypes
from datetime import datetime, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
PERFIL_NAVEGADOR = BASE_DIR / "perfil_redes_bot"
DATA_DIR = BASE_DIR / "data"
ESTADO_COLA_FILE = DATA_DIR / "estado_cola.json"
COLA_JSON_FILE = DATA_DIR / "cola_publicacion.json"
PUBLICADOS_FILE = DATA_DIR / "clips_publicados.json"
METRICAS_FILE = DATA_DIR / "metricas_redes.json"
PID_FILE = DATA_DIR / "publicador.pid"
BROWSER_LOCK_FILE = DATA_DIR / "navegador_bot.lock"

def adquirir_candado_navegador(origen: str = "videos", timeout_seg: int = 240):
    """Evita que el bot de videos y el de memes abran el mismo perfil de Chromium en el mismo segundo."""
    DATA_DIR.mkdir(exist_ok=True)
    inicio = time.time()
    while BROWSER_LOCK_FILE.exists():
        try:
            edad = time.time() - BROWSER_LOCK_FILE.stat().st_mtime
            if edad > 300:
                os.remove(BROWSER_LOCK_FILE)
                break
        except OSError:
            break
        if time.time() - inicio > timeout_seg:
            break
        print(f"   [Candado Navegador] '{origen}' esperando a que termine otra subida en curso...")
        time.sleep(4)
    try:
        with open(BROWSER_LOCK_FILE, "w", encoding="utf-8") as f:
            json.dump({"origen": origen, "pid": os.getpid(), "ts": time.time()}, f)
    except Exception:
        pass

def liberar_candado_navegador():
    if BROWSER_LOCK_FILE.exists():
        try:
            os.remove(BROWSER_LOCK_FILE)
        except OSError:
            pass

def reparar_hashtags_en_titulo_completo(texto_completo: str) -> str:
    if not texto_completo:
        return "Momento épico en directo #GTA6 #ChikenClips #Gaming #Shorts"

    palabras = texto_completo.strip().split()
    if not palabras:
        return texto_completo

    PALABRAS_TAG_COMUNES = {
        "GTA6", "GTAVI", "ROCKSTAR", "ROCKSTARCAFE", "GAMING", "VLOGS", "CLIPS",
        "SHORTS", "CHIKENCLIPS", "STREAM", "TWITCH", "YOUTUBE", "KICK", "ILLUJUAN",
        "ILLOJUAN", "VICECITY", "LUCIA", "JASON", "GAMER", "VIRAL", "HUMOR", "REELS"
    }

    for i in range(len(palabras) - 1, max(-1, len(palabras) - 7), -1):
        w = palabras[i]
        w_limpia = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", w)
        if not w_limpia:
            break
        es_camel_case = any(c.isupper() for c in w_limpia[1:]) and any(c.islower() for c in w_limpia)
        es_tag_conocido = w_limpia.upper() in PALABRAS_TAG_COMUNES
        ya_tiene_hash = w.startswith("#")

        if ya_tiene_hash or es_camel_case or es_tag_conocido:
            palabras[i] = f"#{w_limpia}"
        else:
            break

    resultado = " ".join(palabras)
    if "#" not in resultado:
        resultado = f"{resultado.strip()} #GTA6 #ChikenClips #Gaming #Shorts"
    return resultado

def formatear_titulo_youtube_seguro(titulo_completo: str) -> str:
    reparado = reparar_hashtags_en_titulo_completo(titulo_completo)
    if len(reparado) <= 98:
        return reparado

    partes = reparado.split()
    cuerpo = [p for p in partes if not p.startswith("#")]
    tags = [p for p in partes if p.startswith("#")]

    texto_cuerpo = " ".join(cuerpo).strip()
    if len(texto_cuerpo) > 62:
        texto_cuerpo = texto_cuerpo[:62].rsplit(" ", 1)[0].rstrip(",;:-")

    resultado = texto_cuerpo
    for t in tags:
        if len(resultado) + 1 + len(t) <= 98:
            resultado = f"{resultado} {t}".strip()
        else:
            break
    return resultado

def actualizar_estado_cola(estado: dict):
    DATA_DIR.mkdir(exist_ok=True)
    estado["heartbeat"] = time.time()
    estado["pid"] = os.getpid()
    with open(ESTADO_COLA_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)

def proceso_sigue_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        SYNCHRONIZE = 0x00100000
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

def hay_otro_demonio_activo() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        with open(PID_FILE, "r", encoding="utf-8") as f:
            datos_pid = json.load(f)
        pid_guardado = int(datos_pid.get("pid", 0))
        latido = float(datos_pid.get("heartbeat", 0))
        if pid_guardado != os.getpid() and proceso_sigue_vivo(pid_guardado) and (time.time() - latido) < 40:
            return True
    except Exception:
        pass
    return False

def registrar_latido_pid():
    DATA_DIR.mkdir(exist_ok=True)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "heartbeat": time.time()}, f)

def limpiar_pid():
    if PID_FILE.exists():
        try:
            os.remove(PID_FILE)
        except OSError:
            pass

def quitar_clip_de_cola_json(ruta_mp4: str):
    if not COLA_JSON_FILE.exists():
        return
    try:
        with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
            datos = json.load(f)
        ruta_norm = str(Path(ruta_mp4).resolve())
        clips_restantes = [
            c for c in datos.get("clips", [])
            if str(Path(c["ruta_mp4"]).resolve()) != ruta_norm
        ]
        datos["clips"] = clips_restantes
        with open(COLA_JSON_FILE, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def registrar_clip_publicado(item: dict, redes: list[str]):
    DATA_DIR.mkdir(exist_ok=True)
    publicados = {}
    if PUBLICADOS_FILE.exists():
        try:
            with open(PUBLICADOS_FILE, "r", encoding="utf-8") as f:
                publicados = json.load(f)
        except Exception:
            publicados = {}

    ruta_key = str(Path(item["ruta_mp4"]).resolve())
    publicados[ruta_key] = {
        "uid": item.get("uid", ruta_key),
        "nombre": item.get("nombre", Path(ruta_key).name),
        "ruta_mp4": ruta_key,
        "titulo_yt_fb": item.get("titulo_yt_fb", ""),
        "post_x": item.get("post_x", ""),
        "redes": redes,
        "fecha_publicacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    with open(PUBLICADOS_FILE, "w", encoding="utf-8") as f:
        json.dump(publicados, f, ensure_ascii=False, indent=2)

    quitar_clip_de_cola_json(ruta_key)

def cerrar_dialogo_cancelar_si_aparece(page_yt):
    try:
        btn_seguir = page_yt.locator(
            'ytcp-confirmation-dialog #cancel-button, '
            'tp-yt-paper-dialog ytcp-button#cancel-button, '
            'ytcp-button:has-text("Seguir"), '
            'ytcp-button:has-text("No cancelar")'
        ).first
        if btn_seguir.is_visible(timeout=500):
            btn_seguir.click()
            time.sleep(0.5)
    except Exception:
        pass

def configurar_sesiones():
    PERFIL_NAVEGADOR.mkdir(exist_ok=True)
    print("=== CONFIGURACIÓN DE CUENTAS ===")
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_NAVEGADOR.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        p1 = context.pages[0] if context.pages else context.new_page()
        p1.goto("https://studio.youtube.com")

        p2 = context.new_page()
        p2.goto("https://business.facebook.com/latest/reels_composer")

        print("Inicia sesión en ambas pestañas y CIERRA el navegador al terminar...")
        try:
            while len(context.pages) > 0:
                time.sleep(1)
        except Exception:
            pass

def publicar_un_clip(ruta_mp4: str, titulo_yt_fb: str, post_x: str, redes: list[str], cerrar_al_terminar: bool = False) -> bool:
    PERFIL_NAVEGADOR.mkdir(exist_ok=True)
    video_abs = str(Path(ruta_mp4).resolve())

    if not Path(video_abs).exists():
        print(f"ERROR: No existe el video {video_abs}")
        quitar_clip_de_cola_json(video_abs)
        return False

    titulo_yt_final = formatear_titulo_youtube_seguro(titulo_yt_fb)
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)
    exito_al_menos_una = False

    adquirir_candado_navegador("videos")
    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(PERFIL_NAVEGADOR.resolve()),
                headless=False,
                args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
                no_viewport=True
            )

            # 1. YOUTUBE SHORTS
            if "yt" in redes:
                print(f"-> [1/2] Subiendo a YouTube Studio con título: {titulo_yt_final}")
                page_yt = context.pages[0] if context.pages else context.new_page()
                page_yt.goto("https://studio.youtube.com", wait_until="domcontentloaded")
                try:
                    btn_crear = page_yt.locator('#create-icon, ytcp-button#create-icon, [aria-label="Crear"], [aria-label="Subir videos"]').first
                    btn_crear.click(timeout=12000)
                    page_yt.locator('tp-yt-paper-item#text-item-0, [test-id="upload-beta"]').first.click(timeout=5000)

                    page_yt.locator('input[type="file"]').first.set_input_files(video_abs, timeout=10000)
                    time.sleep(4)
                    cajas_texto = page_yt.locator('#textbox[contenteditable="true"]')
                    caja_titulo = cajas_texto.first
                    caja_titulo.wait_for(state="visible", timeout=15000)
                    caja_titulo.click()
                    page_yt.keyboard.press("Control+A")
                    page_yt.keyboard.press("Backspace")
                    time.sleep(0.3)

                    page_yt.keyboard.insert_text(titulo_yt_final + " ")
                    time.sleep(0.4)

                    if cajas_texto.count() > 1:
                        caja_desc_yt = cajas_texto.nth(1)
                        caja_desc_yt.click()
                        time.sleep(0.2)
                        page_yt.keyboard.insert_text(titulo_meta_final + " ")
                        time.sleep(0.3)

                    cerrar_dialogo_cancelar_si_aparece(page_yt)

                    radio_no_kids = page_yt.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').first
                    radio_no_kids.scroll_into_view_if_needed()
                    time.sleep(0.5)
                    radio_no_kids.click(timeout=8000, force=True)

                    btn_siguiente = page_yt.locator('#next-button')
                    for _ in range(3):
                        time.sleep(1.5)
                        cerrar_dialogo_cancelar_si_aparece(page_yt)
                        btn_siguiente.click(timeout=8000)

                    time.sleep(1.5)
                    cerrar_dialogo_cancelar_si_aparece(page_yt)
                    radio_publico = page_yt.locator('tp-yt-paper-radio-button[name="PUBLIC"]').first
                    radio_publico.scroll_into_view_if_needed()
                    radio_publico.click(timeout=8000, force=True)

                    time.sleep(3)
                    btn_publicar = page_yt.locator('#done-button')
                    btn_publicar.click(timeout=10000)
                    print("   [¡ÉXITO YT!] Short publicado en YouTube con sus #hashtags.")
                    exito_al_menos_una = True
                    time.sleep(5)
                except Exception as e:
                    print(f"   [Aviso YT] {e}")

            # 2. META BUSINESS SUITE (FB + IG REELS)
            if "meta" in redes:
                print("-> [2/2] Subiendo a Meta Business Suite (FB + IG)...")
                page_meta = context.new_page()
                page_meta.goto("https://business.facebook.com/latest/reels_composer", wait_until="domcontentloaded")
                try:
                    time.sleep(5)
                    inputs_file = page_meta.locator('input[type="file"]')
                    if inputs_file.count() > 0:
                        inputs_file.first.set_input_files(video_abs, timeout=10000)
                    else:
                        with page_meta.expect_file_chooser(timeout=12000) as fc_info:
                            btn_add = page_meta.get_by_text("Agregar video", exact=False).or_(
                                page_meta.get_by_text("Add video", exact=False)
                            ).first
                            btn_add.click()
                        file_chooser = fc_info.value
                        file_chooser.set_files(video_abs)

                    time.sleep(3)
                    caja_desc = page_meta.locator('div[role="textbox"][contenteditable="true"]').first
                    caja_desc.click(timeout=10000)
                    page_meta.keyboard.insert_text(titulo_meta_final + " ")
                    time.sleep(0.4)

                    time.sleep(8)
                    for _ in range(2):
                        btn_next_meta = page_meta.get_by_role("button", name="Siguiente").or_(
                            page_meta.get_by_role("button", name="Next")
                        ).last
                        if btn_next_meta.is_visible():
                            btn_next_meta.click()
                            time.sleep(3)

                    print("   -> Esperando carga al 100% en Meta para pulsar Share/Compartir...")
                    btn_share = (
                        page_meta.get_by_role("button", name="Share", exact=True)
                        .or_(page_meta.get_by_role("button", name="Compartir", exact=True))
                        .or_(page_meta.get_by_role("button", name="Publicar", exact=True))
                        .or_(page_meta.get_by_role("button", name="Publish", exact=True))
                    ).last

                    for _ in range(25):
                        if btn_share.is_visible() and btn_share.is_enabled():
                            btn_share.click()
                            print("   [¡ÉXITO META!] Clic en Share realizado. Esperando 10s de confirmación...")
                            exito_al_menos_una = True
                            time.sleep(10)
                            break
                        time.sleep(3)
                except Exception as e:
                    print(f"   [Aviso Meta] {e}")

            if exito_al_menos_una:
                registrar_clip_publicado({
                    "ruta_mp4": video_abs,
                    "nombre": Path(video_abs).name,
                    "titulo_yt_fb": titulo_meta_final,
                    "post_x": post_x
                }, redes)

            if cerrar_al_terminar:
                print("-> Cerrando navegador para liberar RAM hasta el próximo turno...")
                context.close()
            else:
                print("\n=== NAVEGADOR LISTO ===")
                try:
                    while len(context.pages) > 0:
                        time.sleep(1)
                except Exception:
                    pass
    finally:
        liberar_candado_navegador()

    return exito_al_menos_una

def ejecutar_lote(archivo_cola_json: str):
    if hay_otro_demonio_activo():
        print("-> Ya hay un proceso vigilante de VIDEOS activo.")
        return

    registrar_latido_pid()
    print("=== VIGILANTE DE COLA DE VIDEOS (.MP4) INICIADO ===")

    try:
        while True:
            registrar_latido_pid()
            if not COLA_JSON_FILE.exists():
                break

            try:
                with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
            except Exception:
                time.sleep(3)
                continue

            redes = datos.get("redes", ["yt", "meta"])
            cola = datos.get("clips", [])

            if not cola:
                break

            cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))
            proximo_clip = cola[0]
            total_restantes = len(cola)
            hora_prog_str = proximo_clip.get("hora_programada", "")

            try:
                dt_objetivo = datetime.strptime(hora_prog_str, "%Y-%m-%d %H:%M:%S")
            except Exception:
                dt_objetivo = datetime.now()

            segundos_espera = (dt_objetivo - datetime.now()).total_seconds()

            if segundos_espera > 2:
                hora_bonita = dt_objetivo.strftime("%d/%m/%Y a las %H:%M")
                actualizar_estado_cola({
                    "activo": True,
                    "actual": 1,
                    "total": total_restantes,
                    "clip_actual": proximo_clip["nombre"],
                    "estado": f"En espera: '{proximo_clip['nombre']}' ({total_restantes} videos en cola)",
                    "proxima_hora": hora_bonita
                })
                time.sleep(min(5.0, segundos_espera))
                continue

            print(f"\n🚀 Turno de subir VIDEO: {proximo_clip['nombre']} (Programado: {hora_prog_str})...")
            actualizar_estado_cola({
                "activo": True,
                "actual": 1,
                "total": total_restantes,
                "clip_actual": proximo_clip["nombre"],
                "estado": f"Publicando video '{proximo_clip['nombre']}' ({total_restantes} restantes)...",
                "proxima_hora": "Subiendo ahora mismo"
            })

            exito = publicar_un_clip(
                ruta_mp4=proximo_clip["ruta_mp4"],
                titulo_yt_fb=proximo_clip["titulo_yt_fb"],
                post_x=proximo_clip["post_x"],
                redes=redes,
                cerrar_al_terminar=True
            )

            if not exito and Path(proximo_clip["ruta_mp4"]).exists():
                print("   [Aviso] No se pudo confirmar subida de video; reintentando en 10 minutos...")
                nuevo_dt = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
                try:
                    with open(COLA_JSON_FILE, "r", encoding="utf-8") as f:
                        d_retry = json.load(f)
                    for c_item in d_retry.get("clips", []):
                        if str(Path(c_item["ruta_mp4"]).resolve()) == str(Path(proximo_clip["ruta_mp4"]).resolve()):
                            c_item["hora_programada"] = nuevo_dt
                    with open(COLA_JSON_FILE, "w", encoding="utf-8") as f:
                        json.dump(d_retry, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            time.sleep(3)

        actualizar_estado_cola({
            "activo": False,
            "actual": 0,
            "total": 0,
            "clip_actual": "Completado",
            "estado": "¡Todos los videos programados fueron publicados!",
            "proxima_hora": "-"
        })
        print("\n🎉 === ¡TODA LA COLA DE VIDEOS SE PUBLICÓ CON ÉXITO! ===")
    finally:
        limpiar_pid()

def extraer_filas_yt(page_yt, tipo_label: str) -> list[dict]:
    resultados = []
    try:
        page_yt.wait_for_selector("ytcp-video-row", timeout=7000)
    except Exception:
        return resultados

    filas = page_yt.locator("ytcp-video-row")
    total_filas = min(filas.count(), 15)
    for i in range(total_filas):
        try:
            fila = filas.nth(i)
            titulo = fila.locator("#video-title").inner_text(timeout=2000).strip()
            fecha = fila.locator(".tablecell-date").inner_text(timeout=2000).strip().split("\n")[0]
            vistas = fila.locator(".tablecell-views").inner_text(timeout=2000).strip()
            comentarios = fila.locator(".tablecell-comments").inner_text(timeout=2000).strip()
            likes = fila.locator(".tablecell-likes").inner_text(timeout=2000).strip().split("\n")[0]
            resultados.append({
                "Tipo": tipo_label,
                "Título": titulo,
                "Fecha / Estado": fecha,
                "Vistas": vistas,
                "Likes": likes,
                "Comentarios": comentarios
            })
        except Exception:
            continue
    return resultados

def sincronizar_metricas_redes():
    PERFIL_NAVEGADOR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)
    print("=== ESCANEANDO MÉTRICAS EN YOUTUBE STUDIO Y META BUSINESS SUITE ===")

    datos_metricas = {
        "ultima_actualizacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "youtube": [],
        "meta": []
    }

    adquirir_candado_navegador("metricas")
    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(PERFIL_NAVEGADOR.resolve()),
                headless=False,
                args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
                no_viewport=True
            )

            print("-> [1/2] Abriendo YouTube Studio para leer Shorts...")
            page_yt = context.pages[0] if context.pages else context.new_page()
            try:
                page_yt.goto("https://studio.youtube.com", wait_until="domcontentloaded")
                time.sleep(5)

                btn_contenido = page_yt.locator(
                    'a#menu-paper-icon-item-1, [aria-label="Contenido"], [aria-label="Content"], a[href*="/videos"]'
                ).first
                btn_contenido.click(timeout=10000)
                time.sleep(4)

                tab_shorts = page_yt.locator(
                    'tp-yt-paper-tab:has-text("Shorts"), #video-list-shorts-tab, [role="tab"]:has-text("Shorts")'
                ).first
                if tab_shorts.is_visible():
                    tab_shorts.click()
                    time.sleep(4)
                    datos_metricas["youtube"].extend(extraer_filas_yt(page_yt, "Short"))

                tab_videos = page_yt.locator(
                    'tp-yt-paper-tab:has-text("Videos"), tp-yt-paper-tab:has-text("Vídeos"), #video-list-uploads-tab'
                ).first
                if tab_videos.is_visible():
                    tab_videos.click()
                    time.sleep(3)
                    datos_metricas["youtube"].extend(extraer_filas_yt(page_yt, "Video"))
            except Exception as e:
                print(f"   [Aviso Métricas YT] {e}")

            print("-> [2/2] Abriendo Meta Business Suite para leer Reels...")
            page_meta = context.new_page()
            try:
                page_meta.goto("https://business.facebook.com/latest/posts/published_posts", wait_until="domcontentloaded")
                time.sleep(8)
                filas_meta = page_meta.locator('[role="row"]')
                total_m = min(filas_meta.count(), 16)
                for i in range(1, total_m):
                    texto_fila = filas_meta.nth(i).inner_text(timeout=2000)
                    partes = [p.strip() for p in texto_fila.split("\n") if p.strip()]
                    if len(partes) >= 2:
                        titulo_post = partes[0][:80]
                        numeros = [p for p in partes[1:] if re.match(r"^[\d.,]+[KkMm]?$", p)]
                        vistas_meta = numeros[0] if len(numeros) > 0 else "0"
                        likes_meta = numeros[1] if len(numeros) > 1 else "0"
                        datos_metricas["meta"].append({
                            "Plataforma": "Meta (FB/IG Reel)",
                            "Título": titulo_post,
                            "Vistas / Alcance": vistas_meta,
                            "Likes / Reacciones": likes_meta
                        })
            except Exception as e:
                print(f"   [Aviso Métricas Meta] {e}")

            context.close()
    finally:
        liberar_candado_navegador()

    with open(METRICAS_FILE, "w", encoding="utf-8") as f:
        json.dump(datos_metricas, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        configurar_sesiones()
    elif len(sys.argv) >= 6 and sys.argv[1] == "subir":
        publicar_un_clip(
            ruta_mp4=sys.argv[2],
            titulo_yt_fb=sys.argv[3],
            post_x=sys.argv[4],
            redes=sys.argv[5].split(","),
            cerrar_al_terminar=False
        )
    elif len(sys.argv) >= 3 and sys.argv[1] == "lote":
        ejecutar_lote(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "metricas":
        sincronizar_metricas_redes()
    else:
        configurar_sesiones()