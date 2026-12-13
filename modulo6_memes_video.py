import os
import re
import sys
import json
import time
import shutil
import ctypes
import urllib.parse
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright
import imageio_ffmpeg

load_dotenv()
FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
VID_MEMES_OUT_DIR = BASE_DIR / "memes_video_listos"
TEMP_VID_DIR = BASE_DIR / "temp_vmemes"
PERFIL_NAVEGADOR_CLIPS = BASE_DIR / "perfil_redes_bot"
PERFIL_NAVEGADOR_VMEMES = BASE_DIR / "perfil_vmemes_bot"

HISTORIAL_VMEMES_FILE = DATA_DIR / "historial_memes_video.json"
BANDEJA_VMEMES_FILE = DATA_DIR / "bandeja_memes_video.json"
COLA_PROG_VMEMES_FILE = DATA_DIR / "cola_programada_videos_meme.json"
ESTADO_COLA_VMEMES_FILE = DATA_DIR / "estado_cola_videos_meme.json"
PUBLICADOS_VMEMES_FILE = DATA_DIR / "videos_meme_publicados.json"
PID_VMEMES_FILE = DATA_DIR / "publicador_vmemes.pid"

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=API_KEY) if API_KEY else None

try:
    from modulo2_agente import MODELOS_RESPALDO as _MODELOS_BASE_VM
except Exception:
    _MODELOS_BASE_VM = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite-preview",
        "gemini-2.5-pro",
    ]

MODELOS_TEXTO = list(_MODELOS_BASE_VM)
_MODELOS_VM_NO_DISPONIBLES: set[str] = set()
_ULTIMO_MODELO_VM_OK: str | None = None

def _args_cookies_ytdlp() -> list[str]:
    for cand in (BASE_DIR / "cookies.txt", Path("./cookies.txt")):
        if cand.is_file():
            return ["--cookies", str(cand.resolve())]
    return []

class CopyVideoMemeEspanol(BaseModel):
    titulo_redes: str = Field(
        description="Título corto, muy gracioso y natural en español latino sobre GTA 6 para YouTube Shorts, Instagram Reels y Facebook (máximo 55 caracteres, sin hashtags)."
    )
    hashtags: str = Field(
        description="5 hashtags empezando todos con # (ej. #GTA6 #GTAVI #ChikenClips #Gaming #Memes)"
    )

def preparar_directorios_vmemes():
    DATA_DIR.mkdir(exist_ok=True)
    VID_MEMES_OUT_DIR.mkdir(exist_ok=True)
    TEMP_VID_DIR.mkdir(exist_ok=True)

def preparar_perfil_navegador_vmemes():
    if not PERFIL_NAVEGADOR_VMEMES.exists():
        if PERFIL_NAVEGADOR_CLIPS.exists():
            try:
                shutil.copytree(
                    PERFIL_NAVEGADOR_CLIPS,
                    PERFIL_NAVEGADOR_VMEMES,
                    ignore=shutil.ignore_patterns("Singleton*", "lockfile", "*.lock")
                )
                return
            except Exception:
                pass
        PERFIL_NAVEGADOR_VMEMES.mkdir(exist_ok=True)

def proceso_sigue_vivo_vmemes(pid: int) -> bool:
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

def hay_otro_vigilante_vmemes_activo() -> bool:
    if not PID_VMEMES_FILE.exists():
        return False
    try:
        with open(PID_VMEMES_FILE, "r", encoding="utf-8") as f:
            datos_pid = json.load(f)
        pid_guardado = int(datos_pid.get("pid", 0))
        latido = float(datos_pid.get("heartbeat", 0))
        if pid_guardado != os.getpid() and proceso_sigue_vivo_vmemes(pid_guardado) and (time.time() - latido) < 40:
            return True
    except Exception:
        pass
    return False

def registrar_latido_pid_vmemes():
    DATA_DIR.mkdir(exist_ok=True)
    with open(PID_VMEMES_FILE, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "heartbeat": time.time()}, f)

def limpiar_pid_vmemes():
    if PID_VMEMES_FILE.exists():
        try:
            os.remove(PID_VMEMES_FILE)
        except OSError:
            pass

def actualizar_estado_cola_vmemes(estado: dict):
    DATA_DIR.mkdir(exist_ok=True)
    estado["heartbeat"] = time.time()
    estado["pid"] = os.getpid()
    with open(ESTADO_COLA_VMEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)

def quitar_vmeme_de_cola_programada(ruta_mp4: str):
    if not COLA_PROG_VMEMES_FILE.exists():
        return
    try:
        with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
            datos = json.load(f)
        ruta_norm = str(Path(ruta_mp4).resolve())
        restantes = [
            v for v in datos.get("videos_meme", [])
            if str(Path(v["ruta_mp4"]).resolve()) != ruta_norm
        ]
        datos["videos_meme"] = restantes
        with open(COLA_PROG_VMEMES_FILE, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def registrar_vmeme_publicado(item: dict):
    DATA_DIR.mkdir(exist_ok=True)
    publicados = {}
    if PUBLICADOS_VMEMES_FILE.exists():
        try:
            with open(PUBLICADOS_VMEMES_FILE, "r", encoding="utf-8") as f:
                publicados = json.load(f)
        except Exception:
            publicados = {}

    ruta_key = str(Path(item["ruta_mp4"]).resolve())
    publicados[ruta_key] = {
        "id": item.get("id", Path(ruta_key).stem),
        "nombre": item.get("nombre", Path(ruta_key).name),
        "titulo_yt_fb": item.get("titulo_yt_fb", ""),
        "ruta_mp4": ruta_key,
        "fecha_publicacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    with open(PUBLICADOS_VMEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(publicados, f, ensure_ascii=False, indent=2)

    quitar_vmeme_de_cola_programada(ruta_key)

    if BANDEJA_VMEMES_FILE.exists():
        try:
            with open(BANDEJA_VMEMES_FILE, "r", encoding="utf-8") as fb:
                lista_b = json.load(fb)
            for b_it in lista_b:
                if str(Path(b_it.get("ruta_mp4", "")).resolve()) == ruta_key:
                    b_it["publicado"] = True
            with open(BANDEJA_VMEMES_FILE, "w", encoding="utf-8") as fb:
                json.dump(lista_b, fb, ensure_ascii=False, indent=2)
        except Exception:
            pass

def cargar_historial_vmemes() -> set[str]:
    if not HISTORIAL_VMEMES_FILE.exists():
        return set()
    try:
        with open(HISTORIAL_VMEMES_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()

def guardar_en_historial_vmemes(vid_id: str):
    usados = cargar_historial_vmemes()
    usados.add(vid_id)
    with open(HISTORIAL_VMEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(list(usados), f, ensure_ascii=False, indent=2)

def limpiar_historial_vmemes():
    if HISTORIAL_VMEMES_FILE.exists():
        try:
            os.remove(HISTORIAL_VMEMES_FILE)
        except OSError:
            pass

def normalizar_hashtags_vmeme(tags_str: str) -> str:
    default_t = "#GTA6 #GTAVI #ChikenClips #Gaming #Memes"
    if not tags_str:
        return default_t
    tokens = re.split(r"[\s,]+", tags_str.strip())
    limpios = []
    vistos = set()
    for t in tokens:
        w = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", t)
        if w:
            tag = f"#{w}"
            if tag.lower() not in vistos:
                vistos.add(tag.lower())
                limpios.append(tag)
    return " ".join(limpios[:5]) if limpios else default_t

def obtener_resolucion_y_duracion_video(ruta_mp4: Path) -> tuple[int, int, float]:
    cmd = [FFMPEG_EXE, "-i", str(ruta_mp4.resolve())]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
    ancho, alto = 0, 0
    duracion = 15.0

    m_res = re.search(r"Stream #0.*Video:.* (\d{2,5})x(\d{2,5})", res.stderr)
    if m_res:
        ancho = int(m_res.group(1))
        alto = int(m_res.group(2))

    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
    if m_dur:
        h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
        duracion = h * 3600 + m * 60 + s

    return ancho, alto, duracion

def generar_copy_espanol_para_vmeme(titulo_orig: str) -> dict:
    global _ULTIMO_MODELO_VM_OK
    titulo_limpio = re.sub(r"#\S+", "", titulo_orig).strip()
    prompt = f"""
    Eres el creador de 'ChikenClips' (página hispana de GTA VI).
    Este es el título de un video corto de humor sobre GTA 6: "{titulo_limpio}".
    Escribe un título muy gracioso y llamativo en español latino (máximo 55 caracteres, sin hashtags)
    y de 4 a 5 hashtags relevantes separados por espacio empezando con #.
    """
    if client:
        orden_modelos = []
        if _ULTIMO_MODELO_VM_OK and _ULTIMO_MODELO_VM_OK not in _MODELOS_VM_NO_DISPONIBLES:
            orden_modelos.append(_ULTIMO_MODELO_VM_OK)
        for mod in MODELOS_TEXTO:
            if mod not in _MODELOS_VM_NO_DISPONIBLES and mod not in orden_modelos:
                orden_modelos.append(mod)

        for mod in orden_modelos:
            try:
                resp = client.models.generate_content(
                    model=mod,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=CopyVideoMemeEspanol,
                        temperature=0.35,
                    ),
                )
                if resp and resp.text:
                    _ULTIMO_MODELO_VM_OK = mod
                    d = json.loads(resp.text)
                    d["hashtags"] = normalizar_hashtags_vmeme(d.get("hashtags", ""))
                    return d
            except Exception as e:
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    _MODELOS_VM_NO_DISPONIBLES.add(mod)
                    if _ULTIMO_MODELO_VM_OK == mod:
                        _ULTIMO_MODELO_VM_OK = None
                continue

    base_t = titulo_limpio[:52] if len(titulo_limpio) > 5 else "Esperando a que por fin salga GTA 6 😂🔥"
    return {
        "titulo_redes": base_t,
        "hashtags": "#GTA6 #GTAVI #ChikenClips #Gaming #Memes"
    }

def es_titulo_valido_espanol_gta6(titulo: str) -> bool:
    """
    Garantiza:
    1) Que el título mencione OBLIGATORIAMENTE a GTA / Rockstar / Vice City.
    2) Que no tenga frases típicas en inglés ni spam/clickbait/marcas de agua (TikTok, Reels, APK, etc.).
    """
    if not titulo:
        return False
    t_low = f" {titulo.lower()} "

    # 1. Obligatorio que hable de GTA
    if not any(g in t_low for g in ("gta", "rockstar", "vice city", "lucia", "grand theft auto")):
        return False

    # 2. Bloquear inglés
    palabras_ing = (
        " when ", " waiting ", " before gta ", " we got ", " bro ", " what ",
        " how it feels ", " me and the boys ", " leaked ", " trailer breakdown ",
        " everything we know ", " release date ", " reaction ", " finally "
    )
    if any(p in t_low for p in palabras_ing):
        return False

    # 3. Bloquear marcas de agua obvias (TikTok/Reels/CapCut) y clickbait/spam
    palabras_spam = (
        "tiktok", "tik tok", "reels", "capcut", "descargar gratis", "apk",
        "android download", "free download", "mediafire", "link en",
        "sorteo", "giveaway", "compilacion", "compilación", "compilation",
        "gameplay filtrado real", "beta gratis"
    )
    if any(s in t_low for s in palabras_spam):
        return False

    return True

def _buscar_candidatos_vmemes_ytdlp(usados: set[str]) -> list[dict]:
    """
    Busca Shorts/videos cortos de memes de GTA 6 usando yt-dlp (sin scraping HTML frágil),
    filtrando por duración corta real (5s–55s) y título limpio antes de descargar.
    """
    candidatos = []
    cookies_args = _args_cookies_ytdlp()
    consultas = [
        "cuando salga gta 6 meme shorts",
        "esperando gta 6 meme shorts",
        "gta 6 humor español shorts",
        "mi pc con gta 6 meme shorts",
        "pov gta 6 español shorts",
        "gta 6 memes en español shorts",
    ]

    for q in consultas:
        cmd_search = [
            sys.executable, "-m", "yt_dlp",
            *cookies_args,
            "--flat-playlist",
            "--dump-single-json",
            "--no-warnings",
            f"ytsearch12:{q}",
        ]
        try:
            print(f"   -> [yt-dlp Search] Buscando Shorts de memes: '{q}'...")
            res = subprocess.run(
                cmd_search,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=35
            )
            if res.returncode != 0 or not res.stdout.strip():
                continue
            data = json.loads(res.stdout)
            for ent in data.get("entries", []) or []:
                if not ent:
                    continue
                vid_id = str(ent.get("id") or "").strip()
                titulo = str(ent.get("title") or "").strip()
                dur = ent.get("duration")
                if not vid_id or vid_id in usados:
                    continue
                if dur is not None and not (5 <= float(dur) <= 55):
                    continue
                if not es_titulo_valido_espanol_gta6(titulo):
                    continue
                candidatos.append({
                    "id": vid_id,
                    "titulo_original": titulo,
                    "url_video": f"https://www.youtube.com/shorts/{vid_id}",
                    "views": int(ent.get("view_count") or 0),
                })
        except Exception as e:
            print(f"   [Aviso Búsqueda Shorts] {e}")

    return candidatos

def _descargar_vmeme_seguro(url_video: str, ruta_mp4: Path) -> bool:
    """Descarga un Short usando clientes por defecto de yt-dlp (+ cookies.txt si existe) y fallback tv_samsung."""
    cookies_args = _args_cookies_ytdlp()
    intentos = [
        [
            sys.executable, "-m", "yt_dlp",
            *cookies_args,
            "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
            "--ffmpeg-location", FFMPEG_EXE,
            "--merge-output-format", "mp4",
            "--no-playlist",
            "-o", str(ruta_mp4.resolve()),
            url_video
        ],
        [
            sys.executable, "-m", "yt_dlp",
            "--extractor-args", "youtube:player_client=tv_samsung,web_embedded",
            *cookies_args,
            "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
            "--ffmpeg-location", FFMPEG_EXE,
            "--merge-output-format", "mp4",
            "--no-playlist",
            "-o", str(ruta_mp4.resolve()),
            url_video
        ],
    ]
    for cmd in intentos:
        if ruta_mp4.exists():
            try:
                os.remove(ruta_mp4)
            except OSError:
                pass
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=55
        )
        if res.returncode == 0 and ruta_mp4.exists() and ruta_mp4.stat().st_size >= 25000:
            return True
    return False

def extraer_shorts_verticales_reales_youtube(page, usados: set[str]) -> list[dict]:
    """
    Usa el parámetro nativo de YouTube (&sp=EgIYAQ%253D%253D -> Filtro exclusivo de SHORTS verticales 9:16)
    y extrae únicamente enlaces /shorts/ID reales cuyo título hable de GTA 6 en español.
    """
    candidatos = []
    consultas = [
        "cuando salga gta 6 meme",
        "esperando gta 6 meme",
        "gta 6 humor español",
        "mi ps4 gta 6 meme",
        "mi pc con gta 6 meme",
        "pov gta 6 español",
        "gta 6 memes en español",
        "yo cuando salga gta 6",
    ]

    for q in consultas:
        # sp=EgIYAQ%3D%3D fuerza a YouTube a devolver ÚNICAMENTE YouTube Shorts (100% verticales)
        url_shorts = f"https://www.youtube.com/results?search_query={urllib.parse.quote(q)}&sp=EgIYAQ%253D%253D"
        try:
            print(f"   -> Escaneando pestaña exclusiva de Shorts verticales: '{q}'...")
            page.goto(url_shorts, wait_until="domcontentloaded", timeout=20000)
            time.sleep(1.8)
            page.evaluate("window.scrollBy(0, 1500)")
            time.sleep(1.0)

            items = page.evaluate("""() => {
                const res = [];
                // Capturar todos los links que apunten a /shorts/VIDEO_ID
                document.querySelectorAll('a[href*="/shorts/"]').forEach(a => {
                    const href = a.getAttribute('href') || '';
                    const m = href.match(/\\/shorts\\/([a-zA-Z0-9_-]{11})/);
                    if (!m) return;
                    const vidId = m[1];

                    // Buscar el título en el contenedor del Short
                    let card = a.closest('ytd-reel-item-renderer, ytd-rich-item-renderer, ytm-shorts-lockup-view-model, ytd-video-renderer');
                    let title = '';
                    if (card) {
                        const tEl = card.querySelector('#video-title, h3, span[role="text"], .shortsLockupViewModelHostOutsideMetadataTitle');
                        if (tEl) title = tEl.innerText.trim();
                    }
                    if (!title) {
                        title = a.getAttribute('title') || a.innerText.trim() || '';
                    }
                    if (vidId && title) {
                        res.push({id: vidId, title: title.replace(/\\n+/g, ' ').trim()});
                    }
                });
                return res;
            }""")

            for it in items:
                vid_id = it["id"]
                titulo = it["title"]
                if vid_id not in usados and es_titulo_valido_espanol_gta6(titulo):
                    candidatos.append({
                        "id": vid_id,
                        "titulo_original": titulo,
                        "url_video": f"https://www.youtube.com/shorts/{vid_id}"
                    })
        except Exception as e:
            print(f"   [Aviso Escaneo Shorts] {e}")

    return candidatos

def buscar_y_descargar_memes_video_gta6(cantidad_deseada: int = 8) -> list[dict]:
    preparar_directorios_vmemes()
    usados = cargar_historial_vmemes()

    print("-> [Cazador de Shorts Verticales GTA 6 v2] Buscando Shorts 9:16 en español vía yt-dlp...")
    candidatos = _buscar_candidatos_vmemes_ytdlp(usados)

    if len(candidatos) < cantidad_deseada:
        print("   -> [Auto-Reset Historial] Pocos Shorts nuevos; limpiando historial previo para traer resultados frescos...")
        limpiar_historial_vmemes()
        usados = set()
        candidatos = _buscar_candidatos_vmemes_ytdlp(usados)

    # Eliminar duplicados priorizando los de mayor alcance
    vistos = set()
    unicos = []
    for c in sorted(candidatos, key=lambda x: x.get("views", 0), reverse=True):
        if c["id"] not in vistos:
            vistos.add(c["id"])
            unicos.append(c)

    print(f"-> ¡{len(unicos)} Shorts candidatos de GTA 6 encontrados! Descargando hasta {cantidad_deseada}...")

    fecha_hoy = datetime.now().strftime("%Y-%m-%d")
    carpeta_hoy = VID_MEMES_OUT_DIR / fecha_hoy
    carpeta_hoy.mkdir(parents=True, exist_ok=True)

    aprobados = []
    for cand in unicos:
        if len(aprobados) >= cantidad_deseada:
            break
        vid_id = cand["id"]
        ruta_mp4 = carpeta_hoy / f"vmeme_gta6_{vid_id}.mp4"
        print(f"   -> Descargando Short #{vid_id}: {cand['titulo_original'][:58]}...")

        try:
            if not _descargar_vmeme_seguro(cand["url_video"], ruta_mp4):
                print(f"      [Saltado] No se pudo bajar #{vid_id}.")
                continue

            ancho, alto, dur_real = obtener_resolucion_y_duracion_video(ruta_mp4)
            if ancho <= 0 or alto <= 0 or ancho >= alto or min(ancho, alto) < 480:
                print(f"      [Descartado por Resolución/Orientación ({ancho}x{alto})] #{vid_id} eliminado.")
                os.remove(ruta_mp4)
                guardar_en_historial_vmemes(vid_id)
                continue

            if dur_real < 5.0 or dur_real > 55.0:
                print(f"      [Descartado por Duración ({dur_real:.1f}s, fuera de 5–55s)] #{vid_id} eliminado.")
                os.remove(ruta_mp4)
                guardar_en_historial_vmemes(vid_id)
                continue

            guardar_en_historial_vmemes(vid_id)
            copy_ia = generar_copy_espanol_para_vmeme(cand["titulo_original"])
            titulo_completo = f"{copy_ia['titulo_redes']} {copy_ia['hashtags']}".strip()

            obj_v = {
                "id": vid_id,
                "titulo_original": cand["titulo_original"],
                "titulo_yt_fb": titulo_completo,
                "ruta_mp4": str(ruta_mp4.resolve()),
                "fecha_creacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "publicado": False
            }
            aprobados.append(obj_v)
            print(f"   [+{len(aprobados)}/{cantidad_deseada} SHORT VERTICAL GUARDADO ({ancho}x{alto}, {dur_real:.0f}s)] {titulo_completo}")
        except Exception as e:
            print(f"      [Aviso Descarga] {e}")
            continue

    existentes = []
    if BANDEJA_VMEMES_FILE.exists():
        try:
            with open(BANDEJA_VMEMES_FILE, "r", encoding="utf-8") as f:
                existentes = json.load(f)
        except Exception:
            existentes = []

    existentes = aprobados + existentes
    with open(BANDEJA_VMEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(existentes, f, ensure_ascii=False, indent=2)

    return aprobados

def publicar_vmeme_individual(ruta_mp4: str, titulo_yt_fb: str, cerrar_al_terminar: bool = False) -> bool:
    from modulo4_publicador import (
        formatear_titulo_youtube_seguro,
        reparar_hashtags_en_titulo_completo,
        cerrar_dialogo_cancelar_si_aparece,
    )

    preparar_perfil_navegador_vmemes()
    video_abs = str(Path(ruta_mp4).resolve())
    if not Path(video_abs).exists():
        quitar_vmeme_de_cola_programada(video_abs)
        return False

    titulo_yt_final = formatear_titulo_youtube_seguro(titulo_yt_fb)
    titulo_meta_final = reparar_hashtags_en_titulo_completo(titulo_yt_fb)
    exito = False

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_NAVEGADOR_VMEMES.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        page_yt = context.pages[0] if context.pages else context.new_page()
        page_yt.goto("https://studio.youtube.com", wait_until="domcontentloaded")
        try:
            btn_crear = page_yt.locator('#create-icon, ytcp-button#create-icon, [aria-label="Crear"], [aria-label="Create"], [aria-label="Subir videos"]').first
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
            cerrar_dialogo_cancelar_si_aparece(page_yt)
            radio_no_kids = page_yt.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').first
            radio_no_kids.scroll_into_view_if_needed()
            radio_no_kids.click(timeout=8000, force=True)
            btn_siguiente = page_yt.locator('#next-button')
            for _ in range(3):
                time.sleep(1.5)
                cerrar_dialogo_cancelar_si_aparece(page_yt)
                btn_siguiente.click(timeout=8000)
            time.sleep(1.5)
            radio_publico = page_yt.locator('tp-yt-paper-radio-button[name="PUBLIC"]').first
            radio_publico.scroll_into_view_if_needed()
            radio_publico.click(timeout=8000, force=True)
            time.sleep(3)
            page_yt.locator('#done-button').click(timeout=10000)
            exito = True
            time.sleep(5)
        except Exception as e:
            print(f"   [Aviso YT Video Meme] {e}")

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
                fc_info.value.set_files(video_abs)
            time.sleep(3)
            caja_desc = page_meta.locator('div[role="textbox"][contenteditable="true"]').first
            caja_desc.click(timeout=10000)
            page_meta.keyboard.insert_text(titulo_meta_final + " ")
            time.sleep(8)
            for _ in range(2):
                btn_next_meta = page_meta.get_by_role("button", name="Siguiente").or_(
                    page_meta.get_by_role("button", name="Next")
                ).last
                if btn_next_meta.is_visible():
                    btn_next_meta.click()
                    time.sleep(3)
            btn_share = (
                page_meta.get_by_role("button", name="Share", exact=True)
                .or_(page_meta.get_by_role("button", name="Compartir", exact=True))
                .or_(page_meta.get_by_role("button", name="Publicar", exact=True))
                .or_(page_meta.get_by_role("button", name="Publish", exact=True))
            ).last
            for _ in range(25):
                if btn_share.is_visible() and btn_share.is_enabled():
                    btn_share.click()
                    exito = True
                    time.sleep(10)
                    break
                time.sleep(3)
        except Exception as e:
            print(f"   [Aviso Meta Video Meme] {e}")

        if exito:
            registrar_vmeme_publicado({
                "id": Path(video_abs).stem.replace("vmeme_gta6_", ""),
                "nombre": Path(video_abs).name,
                "titulo_yt_fb": titulo_meta_final,
                "ruta_mp4": video_abs
            })

        if cerrar_al_terminar:
            context.close()
        else:
            try:
                while len(context.pages) > 0:
                    time.sleep(1)
            except Exception:
                pass
    return exito

def ejecutar_lote_vmemes(archivo_cola_json: str = ""):
    if hay_otro_vigilante_vmemes_activo():
        print("-> Ya hay un vigilante de VIDEOS MEME activo.")
        return

    registrar_latido_pid_vmemes()
    print("=== VIGILANTE INDEPENDIENTE DE VIDEOS MEME (.MP4) INICIADO ===")

    try:
        while True:
            registrar_latido_pid_vmemes()
            if not COLA_PROG_VMEMES_FILE.exists():
                break

            try:
                with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
            except Exception:
                time.sleep(3)
                continue

            cola = datos.get("videos_meme", [])
            if not cola:
                break

            cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))
            proximo = cola[0]
            total_rest = len(cola)
            hora_prog_str = proximo.get("hora_programada", "")

            try:
                dt_obj = datetime.strptime(hora_prog_str, "%Y-%m-%d %H:%M:%S")
            except Exception:
                dt_obj = datetime.now()

            seg_espera = (dt_obj - datetime.now()).total_seconds()
            if seg_espera > 2:
                hora_bonita = dt_obj.strftime("%d/%m/%Y a las %H:%M")
                actualizar_estado_cola_vmemes({
                    "activo": True,
                    "actual": 1,
                    "total": total_rest,
                    "vmeme_actual": proximo["nombre"],
                    "estado": f"En espera: '{proximo['nombre']}' ({total_rest} en cola)",
                    "proxima_hora": hora_bonita
                })
                time.sleep(min(5.0, seg_espera))
                continue

            print(f"\n🎥 Turno de subir VIDEO MEME: {proximo['nombre']} (Programado: {hora_prog_str})...")
            actualizar_estado_cola_vmemes({
                "activo": True,
                "actual": 1,
                "total": total_rest,
                "vmeme_actual": proximo["nombre"],
                "estado": f"Publicando '{proximo['nombre']}' ({total_rest} restantes)...",
                "proxima_hora": "Subiendo ahora mismo"
            })

            exito = publicar_vmeme_individual(
                ruta_mp4=proximo["ruta_mp4"],
                titulo_yt_fb=proximo["titulo_yt_fb"],
                cerrar_al_terminar=True
            )

            if not exito and Path(proximo["ruta_mp4"]).exists():
                nuevo_dt = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
                try:
                    with open(COLA_PROG_VMEMES_FILE, "r", encoding="utf-8") as f:
                        d_retry = json.load(f)
                    for v_it in d_retry.get("videos_meme", []):
                        if str(Path(v_it["ruta_mp4"]).resolve()) == str(Path(proximo["ruta_mp4"]).resolve()):
                            v_it["hora_programada"] = nuevo_dt
                    with open(COLA_PROG_VMEMES_FILE, "w", encoding="utf-8") as f:
                        json.dump(d_retry, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            time.sleep(3)

        actualizar_estado_cola_vmemes({
            "activo": False,
            "actual": 0,
            "total": 0,
            "vmeme_actual": "Completado",
            "estado": "¡Todos los videos meme programados fueron publicados!",
            "proxima_hora": "-"
        })
    finally:
        limpiar_pid_vmemes()

if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "subir_vmeme":
        publicar_vmeme_individual(sys.argv[2], sys.argv[3], cerrar_al_terminar=False)
    elif len(sys.argv) >= 2 and sys.argv[1] == "lote_vmemes":
        ejecutar_lote_vmemes(sys.argv[2] if len(sys.argv) > 2 else "")
    else:
        cant = int(sys.argv[1]) if len(sys.argv[1:]) > 0 else 6
        buscar_y_descargar_memes_video_gta6(cantidad_deseada=cant)