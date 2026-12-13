import os
import re
import sys
import json
import time
import shutil
import ctypes
import hashlib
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
POSTS_OUT_DIR = BASE_DIR / "posts_imagenes_listos"
TEMP_IMG_DIR = BASE_DIR / "temp_img"
WATERMARK_FILE = BASE_DIR / "watermark.png"

PERFIL_NAVEGADOR_CLIPS = BASE_DIR / "perfil_redes_bot"
PERFIL_NAVEGADOR_MEMES = BASE_DIR / "perfil_memes_bot"

HISTORIAL_POSTS_FILE = DATA_DIR / "historial_memes_noticias.json"
BANDEJA_POSTS_FILE = DATA_DIR / "cola_memes_noticias.json"
COLA_PROG_MEMES_FILE = DATA_DIR / "cola_programada_memes.json"
ESTADO_COLA_MEMES_FILE = DATA_DIR / "estado_cola_memes.json"
PUBLICADOS_MEMES_FILE = DATA_DIR / "memes_publicados.json"
PID_MEMES_FILE = DATA_DIR / "publicador_memes.pid"

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=API_KEY) if API_KEY else None

MODELOS_VISION = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash",
]

class EvaluacionPostGTA6(BaseModel):
    es_valido: bool = Field(
        description=(
            "True si la imagen sirve para una página de GTA 6 en español: "
            "1) Es un meme gracioso en español sobre GTA 6 / videojuegos / esperar GTA 6, o "
            "2) Es una captura oficial, imagen de Lucía/Jason, Vice City, mapa, vehículos o comparativa limpia de GTA 6 para acompañar con una curiosidad/noticia. "
            "False SOLO si tiene párrafos largos en inglés incrustados en medio de la foto, si es anime/dibujo sin relación, o si tiene marcas de agua gigantes."
        )
    )
    categoria: str = Field(description="Exactamente uno de: 'MEME', 'CURIOSIDAD' o 'NOTICIA'")
    ya_tiene_texto_adentro: bool = Field(
        description="True si la imagen ya tiene texto de meme escrito adentro (para NO agregarle rectángulo blanco arriba)."
    )
    poner_rectangulo_blanco: bool = Field(
        description="False si ya tiene texto adentro o si es una imagen limpia de CURIOSIDAD/NOTICIA. True solo si es una plantilla de meme muda que requiere encabezado corto arriba."
    )
    texto_rectangulo_blanco: str = Field(
        description="Deja vacío '' salvo que poner_rectangulo_blanco sea True (máximo 10 palabras en español)."
    )
    crop_top_pct: int = Field(
        description="0 por defecto. Pon entre 10 y 35 solo si arriba hay una barra de usuario o texto en inglés que se deba recortar."
    )
    crop_bottom_pct: int = Field(
        description="0 por defecto. Pon entre 8 y 20 solo si abajo hay una barra de likes/comentarios de captura de pantalla."
    )
    titular_grito: str = Field(
        description="Titular explosivo en MAYÚSCULAS entre signos dobles '¡¡...!!' estilo página de gaming latinoamericana (ej. '¡¡GTA VI NO TENDRÁ NI UN SOLO NPC REPETIDO!!')"
    )
    parrafo_explicacion: str = Field(
        description=(
            "Párrafo de 3 a 4 líneas en español latino explicando con detalle concreto la curiosidad técnica de Grand Theft Auto VI "
            "(ej. identidad visual única de cada NPC en Vice City, sistema de IA patentado por Rockstar, físicas del agua y clima, interiores accesibles, redes sociales dentro del juego, etc.) "
            "o comentando el meme con humor gamer."
        )
    )
    parrafo_cierre_hype: str = Field(
        description="Segundo párrafo corto que empiece con '#Rockstar está apostando por...' y cierre con '¡UNA COMPLETA LOCURA!'"
    )
    hashtags: str = Field(
        description="7 hashtags separados por espacio empezando TODOS con # (ej. #ChikenClips #Rockstar #Videojuegos #Gaming #Gamer #GTA6 #GTAVI)"
    )

def preparar_perfil_navegador_memes():
    if not PERFIL_NAVEGADOR_MEMES.exists():
        if PERFIL_NAVEGADOR_CLIPS.exists():
            try:
                print("-> [Publicador Memes] Clonando sesión de Meta en perfil './perfil_memes_bot'...")
                shutil.copytree(
                    PERFIL_NAVEGADOR_CLIPS,
                    PERFIL_NAVEGADOR_MEMES,
                    ignore=shutil.ignore_patterns("Singleton*", "lockfile", "*.lock")
                )
                return
            except Exception:
                pass
        PERFIL_NAVEGADOR_MEMES.mkdir(exist_ok=True)

def proceso_sigue_vivo_memes(pid: int) -> bool:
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

def hay_otro_vigilante_memes_activo() -> bool:
    if not PID_MEMES_FILE.exists():
        return False
    try:
        with open(PID_MEMES_FILE, "r", encoding="utf-8") as f:
            datos_pid = json.load(f)
        pid_guardado = int(datos_pid.get("pid", 0))
        latido = float(datos_pid.get("heartbeat", 0))
        if pid_guardado != os.getpid() and proceso_sigue_vivo_memes(pid_guardado) and (time.time() - latido) < 40:
            return True
    except Exception:
        pass
    return False

def registrar_latido_pid_memes():
    DATA_DIR.mkdir(exist_ok=True)
    with open(PID_MEMES_FILE, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "heartbeat": time.time()}, f)

def limpiar_pid_memes():
    if PID_MEMES_FILE.exists():
        try:
            os.remove(PID_MEMES_FILE)
        except OSError:
            pass

def actualizar_estado_cola_memes(estado: dict):
    DATA_DIR.mkdir(exist_ok=True)
    estado["heartbeat"] = time.time()
    estado["pid"] = os.getpid()
    with open(ESTADO_COLA_MEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)

def quitar_meme_de_cola_programada(ruta_jpg: str):
    if not COLA_PROG_MEMES_FILE.exists():
        return
    try:
        with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
            datos = json.load(f)
        ruta_norm = str(Path(ruta_jpg).resolve())
        restantes = [
            m for m in datos.get("memes", [])
            if str(Path(m["ruta_jpg"]).resolve()) != ruta_norm
        ]
        datos["memes"] = restantes
        with open(COLA_PROG_MEMES_FILE, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def registrar_meme_publicado(item: dict):
    DATA_DIR.mkdir(exist_ok=True)
    publicados = {}
    if PUBLICADOS_MEMES_FILE.exists():
        try:
            with open(PUBLICADOS_MEMES_FILE, "r", encoding="utf-8") as f:
                publicados = json.load(f)
        except Exception:
            publicados = {}

    ruta_key = str(Path(item["ruta_jpg"]).resolve())
    publicados[ruta_key] = {
        "id": item.get("id", Path(ruta_key).stem),
        "categoria": item.get("categoria", "MEME"),
        "titulo_imagen": item.get("titulo_imagen", ""),
        "caption_completo": item.get("caption_completo", ""),
        "ruta_jpg": ruta_key,
        "fecha_publicacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    with open(PUBLICADOS_MEMES_FILE, "w", encoding="utf-8") as f:
        json.dump(publicados, f, ensure_ascii=False, indent=2)

    quitar_meme_de_cola_programada(ruta_key)

    if BANDEJA_POSTS_FILE.exists():
        try:
            with open(BANDEJA_POSTS_FILE, "r", encoding="utf-8") as fb:
                lista_b = json.load(fb)
            for b_it in lista_b:
                if str(Path(b_it.get("ruta_jpg", "")).resolve()) == ruta_key:
                    b_it["publicado"] = True
            with open(BANDEJA_POSTS_FILE, "w", encoding="utf-8") as fb:
                json.dump(lista_b, fb, ensure_ascii=False, indent=2)
        except Exception:
            pass

def preparar_directorios_posts():
    DATA_DIR.mkdir(exist_ok=True)
    POSTS_OUT_DIR.mkdir(exist_ok=True)
    TEMP_IMG_DIR.mkdir(exist_ok=True)

def cargar_historial_posts() -> set[str]:
    if not HISTORIAL_POSTS_FILE.exists():
        return set()
    try:
        with open(HISTORIAL_POSTS_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()

def guardar_en_historial_posts(post_id: str):
    usados = cargar_historial_posts()
    usados.add(post_id)
    with open(HISTORIAL_POSTS_FILE, "w", encoding="utf-8") as f:
        json.dump(list(usados), f, ensure_ascii=False, indent=2)

def limpiar_historial_busqueda_memes():
    if HISTORIAL_POSTS_FILE.exists():
        try:
            os.remove(HISTORIAL_POSTS_FILE)
        except OSError:
            pass

def normalizar_hashtags_post(tags_str: str) -> str:
    default_tags = "#ChikenClips #Rockstar #Videojuegos #Gaming #Gamer #GTA6 #GTAVI"
    if not tags_str:
        return default_tags
    tokens = re.split(r"[\s,]+", tags_str.strip())
    limpios = []
    for t in tokens:
        w = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", t)
        if w:
            limpios.append(f"#{w}")
    return " ".join(limpios[:7]) if limpios else default_tags

def recolectar_candidatos_masivos(page, usados: set[str], modo_busqueda: str) -> list[dict]:
    """
    Extrae +60 imágenes candidatas combinando:
    1) Listados directos de Reddit (NUNCA /search? porque old.reddit oculta data-url en búsquedas)
    2) Bing Images con selectores múltiples (a.iusc + img.mimg)
    3) Google Images como respaldo adicional
    """
    candidatos = []

    # 1. Listados directos de Reddit (que sí tienen div.thing con data-url)
    urls_listados_reddit = [
        "https://old.reddit.com/r/GTA6/hot/",
        "https://old.reddit.com/r/GTA6/top/?sort=top&t=week",
        "https://old.reddit.com/r/GTA6/top/?sort=top&t=month",
        "https://old.reddit.com/r/GTA6/top/?sort=top&t=year",
        "https://old.reddit.com/r/GrandTheftAutoVI/top/?sort=top&t=month",
        "https://old.reddit.com/r/okbuddyalligator/top/?sort=top&t=month",
    ]
    for u_red in urls_listados_reddit:
        try:
            print(f"   -> Escaneando listado directo: {u_red} ...")
            page.goto(u_red, wait_until="domcontentloaded", timeout=18000)
            time.sleep(1.2)
            items = page.evaluate("""() => {
                const results = [];
                document.querySelectorAll('div.thing').forEach(el => {
                    const id = el.getAttribute('data-fullname') || el.id || '';
                    const dataUrl = el.getAttribute('data-url') || '';
                    const score = parseInt(el.getAttribute('data-score') || '150', 10);
                    const titleEl = el.querySelector('a.title');
                    const title = titleEl ? titleEl.innerText.trim() : '';
                    const flairEl = el.querySelector('span.linkflairlabel');
                    const flair = flairEl ? flairEl.innerText.trim() : 'GTA VI';
                    if (id && dataUrl && title) {
                        results.push({id, dataUrl, score, title, flair});
                    }
                });
                return results;
            }""")
            for it in items:
                pid = re.sub(r"[^\w]", "", it["id"].replace("t3_", ""))[:12]
                u_img = it["dataUrl"].replace("&amp;", "&")
                u_low = u_img.lower().split("?")[0]
                if pid and pid not in usados and (u_low.endswith((".jpg", ".jpeg", ".png", ".webp")) or "i.redd.it/" in u_low):
                    candidatos.append({
                        "id": pid,
                        "titulo_original": it["title"],
                        "flair": it["flair"],
                        "score": it["score"],
                        "url_img": u_img
                    })
        except Exception as e:
            print(f"   [Aviso Reddit] {e}")

    # 2. Consultas en Bing Images en Español y Curiosidades de GTA 6
    consultas = []
    if modo_busqueda in ("todos", "memes"):
        consultas.extend([
            "memes de GTA 6 en español",
            "cuando salga GTA 6 meme",
            "esperando GTA 6 meme PS5",
            "GTA 6 humor español Rockstar",
        ])
    if modo_busqueda in ("todos", "noticias_curiosidades"):
        consultas.extend([
            "Grand Theft Auto VI Lucia Jason Vice City 4k",
            "GTA 6 trailer detalles ocultos Vice City",
            "GTA VI Rockstar Games capturas oficiales",
            "GTA 6 NPCs Vice City realismo detalles",
        ])

    for q in consultas:
        try:
            url_q = f"https://www.bing.com/images/search?q={urllib.parse.quote(q)}&qft=+filterui:imagesize-large"
            print(f"   -> Buscando lote de imágenes: '{q}'...")
            page.goto(url_q, wait_until="domcontentloaded", timeout=18000)
            time.sleep(1.5)
            # Hacer scroll para cargar más resultados
            page.evaluate("window.scrollBy(0, 1200)")
            time.sleep(0.8)

            items = page.evaluate("""() => {
                const res = [];
                document.querySelectorAll('a.iusc').forEach((c, idx) => {
                    try {
                        const m = JSON.parse(c.getAttribute('m') || '{}');
                        if (m.murl) {
                            res.push({
                                url: m.murl,
                                title: (m.t || '') + ' ' + (m.desc || ''),
                                rank: 500 - (idx * 3)
                            });
                        }
                    } catch(e) {}
                });
                return res;
            }""")

            for it in items:
                u_img = it["url"]
                pid = hashlib.md5(u_img.encode("utf-8")).hexdigest()[:10]
                if pid in usados:
                    continue
                u_clean = u_img.lower().split("?")[0]
                if not u_clean.endswith((".jpg", ".jpeg", ".png", ".webp")):
                    continue
                titulo_limpio = re.sub(r"\s+", " ", it["title"]).strip() or "GTA VI"
                if any(bad in titulo_limpio.lower() for bad in ("waifu", "anime", "gtaverse", "tiktok")):
                    continue
                candidatos.append({
                    "id": pid,
                    "titulo_original": titulo_limpio,
                    "flair": "GTA VI",
                    "score": it["rank"],
                    "url_img": u_img
                })
        except Exception as e:
            print(f"   [Aviso Buscador] {e}")

    return candidatos

def evaluar_post_con_vision(ruta_imagen: Path, titulo_orig: str, modo_busqueda: str) -> dict | None:
    prompt = f"""
    Eres el redactor principal de 'ChikenClips', página líder de GTA VI en Latinoamérica.
    Analiza esta imagen candidata. Contexto: "{titulo_orig}" (Modo pedido: {modo_busqueda}).

    REGLAS DE FILTRADO:
    1. RECHAZA (es_valido = False) si la imagen:
       - Tiene frases en inglés incrustadas sobre los personajes (ej. "Me staring at my storage", "How it feels...").
       - Es una foto random que no tiene nada que ver con GTA (ej. Iron Man solo, anime, dibujos).
       - Tiene marcas de agua molestas de otras cuentas o bordes morados/rojos gigantes a los lados.
    2. APRUEBA (es_valido = True) si:
       - Es un meme en español que ya tiene su chiste adentro y da risa ('ya_tiene_texto_adentro' = True, 'poner_rectangulo_blanco' = False).
       - Es una imagen limpia, captura del tráiler, arte oficial o comparativa de GTA VI ideal para publicar una CURIOSIDAD o NOTICIA ('poner_rectangulo_blanco' = False).

    ESTILO OBLIGATORIO PARA LA DESCRIPCIÓN DEL POST (COMO XBOX LATINOAMERICA MASTERS):
    - 'titular_grito': ¡¡EN MAYÚSCULAS ENTRE SIGNOS DOBLES!! (ej. '¡¡GTA VI NO TENDRÁ NPC REPETIDO!!' o '¡¡EL NIVEL DE REALISMO EN LAS CALLES DE VICE CITY SERÁ HISTÓRICO!!').
    - 'parrafo_explicacion': Párrafo de 3 a 4 líneas en español latino explicando un detalle técnico concreto y real de Grand Theft Auto VI relacionado con lo que muestra la imagen (identidad visual única de cada NPC, patentes de IA de Rockstar, físicas del agua y clima en Leonida, interiores accesibles, redes sociales dentro del juego, detalles ocultos de Lucía y Jason, etc.).
    - 'parrafo_cierre_hype': Empieza con '#Rockstar está apostando por...' y termina con '¡UNA COMPLETA LOCURA!'.
    """

    if not client:
        return None

    try:
        with open(ruta_imagen, "rb") as f:
            bytes_img = f.read()
        mime = "image/png" if ruta_imagen.suffix.lower() == ".png" else "image/jpeg"
        parte_img = types.Part.from_bytes(data=bytes_img, mime_type=mime)

        for modelo in MODELOS_VISION:
            try:
                resp = client.models.generate_content(
                    model=modelo,
                    contents=[parte_img, prompt],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=EvaluacionPostGTA6,
                        temperature=0.3,
                    ),
                )
                if resp and resp.text:
                    datos = json.loads(resp.text)
                    datos["hashtags"] = normalizar_hashtags_post(datos.get("hashtags", ""))
                    t_grito = datos.get("titular_grito", "").strip().upper()
                    if not t_grito.startswith("¡"):
                        t_grito = f"¡¡{t_grito.lstrip('!')}!!"
                    datos["titular_grito"] = t_grito
                    return datos
            except Exception as e:
                if "404" in str(e):
                    continue
                time.sleep(1.5)
    except Exception as e:
        print(f"   [Aviso Vision] {e}")

    return None

def obtener_dimensiones_imagen(ruta_img: Path) -> tuple[int, int]:
    cmd = [FFMPEG_EXE, "-i", str(ruta_img.resolve())]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    m = re.search(r"Stream #0.*Video:.* (\d{2,5})x(\d{2,5})", res.stderr)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 1080, 1080

def dividir_texto_en_lineas(texto: str, max_chars_por_linea: int = 32) -> list[str]:
    palabras = texto.strip().split()
    lineas = []
    actual = []
    for p in palabras:
        candidato = " ".join(actual + [p])
        if len(candidato) <= max_chars_por_linea or not actual:
            actual.append(p)
        else:
            lineas.append(" ".join(actual))
            actual = [p]
    if actual:
        lineas.append(" ".join(actual))
    return lineas[:3]

def renderizar_imagen_con_cabezal_blanco(
    ruta_raw: Path,
    texto_blanco: str,
    poner_blanco: bool,
    c_top: int,
    c_bot: int,
    c_left: int,
    c_right: int,
    post_id: str
) -> Path:
    fecha_hoy = datetime.now().strftime("%Y-%m-%d")
    carpeta_hoy = POSTS_OUT_DIR / fecha_hoy
    carpeta_hoy.mkdir(parents=True, exist_ok=True)
    salida_jpg = carpeta_hoy / f"post_gta6_{post_id}.jpg"
    ruta_ass = TEMP_IMG_DIR / f"post_sub_{post_id}.ass"

    w_orig, h_orig = obtener_dimensiones_imagen(ruta_raw)

    c_top_seguro = min(55, max(0, int(c_top)))
    c_bot_seguro = min(35, max(0, int(c_bot)))
    c_left_seguro = min(25, max(0, int(c_left)))
    c_right_seguro = min(25, max(0, int(c_right)))

    frac_x = round(c_left_seguro / 100.0, 3)
    frac_y = round(c_top_seguro / 100.0, 3)
    frac_w = round(max(0.50, (100 - c_left_seguro - c_right_seguro) / 100.0), 3)
    frac_h = round(max(0.40, (100 - c_top_seguro - c_bot_seguro) / 100.0), 3)

    w_recortado = max(100, w_orig * frac_w)
    h_recortado = max(100, h_orig * frac_h)
    alto_foto_escalada = int(round(h_recortado * (1080.0 / w_recortado)))
    if alto_foto_escalada > 1300:
        alto_foto_escalada = 1300
        post_scale_crop = ",crop=1080:1300:0:0"
    else:
        post_scale_crop = ""

    texto_limpio = re.sub(r"\s+", " ", texto_blanco).strip()
    lineas = dividir_texto_en_lineas(texto_limpio, max_chars_por_linea=32) if (poner_blanco and texto_limpio) else []
    texto_ass_multilinea = r"\N".join(lineas)

    if lineas:
        font_size = 44 if len(lineas) >= 3 else 50
        alto_caja_blanca = 70 + (len(lineas) * (font_size + 18))
        pad_expr = f",pad=1080:ih+{alto_caja_blanca}:0:{alto_caja_blanca}:color=white"
        margin_v_top = max(28, (alto_caja_blanca - (len(lineas) * (font_size + 10))) // 2)
    else:
        font_size = 48
        alto_caja_blanca = 0
        pad_expr = ""
        margin_v_top = 25

    alto_lienzo_final = alto_foto_escalada + alto_caja_blanca

    crop_expr = f"crop=iw*{frac_w}:ih*{frac_h}:iw*{frac_x}:ih*{frac_y},"
    filtro_base = f"[0:v]{crop_expr}scale=1080:-2{post_scale_crop}{pad_expr},format=yuv420p[base]"

    eventos_ass = []
    if lineas:
        eventos_ass.append(
            f"Dialogue: 2,0:00:00.00,0:00:05.00,TextoNegroMeme,,0,0,0,,{texto_ass_multilinea}"
        )
    eventos_ass.append(
        "Dialogue: 2,0:00:00.00,0:00:05.00,FirmaAbajo,,0,0,0,,@CHIKENCLIPS"
    )

    cabecera_ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: {alto_lienzo_final}
WrapStyle: 1

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TextoNegroMeme,Arial,{font_size},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,8,45,45,{margin_v_top},1
Style: FirmaAbajo,Arial Black,22,&H20FFFFFF,&H20FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,3,2,3,22,22,12,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(eventos_ass) + "\n"

    with open(ruta_ass, "w", encoding="utf-8") as f:
        f.write(cabecera_ass)

    try:
        ruta_ass_rel = ruta_ass.resolve().relative_to(Path.cwd().resolve())
        ruta_ass_ff = str(ruta_ass_rel).replace("\\", "/")
    except Exception:
        ruta_ass_ff = str(ruta_ass.resolve()).replace("\\", "/").replace(":", "\\:")

    tiene_wm = WATERMARK_FILE.exists()
    if tiene_wm:
        filtro = (
            f"{filtro_base};"
            f"[1:v]scale=110:-2,format=rgba,colorchannelmixer=aa=0.85[wm];"
            f"[base][wm]overlay=W-w-22:H-h-38[base_wm];"
            f"[base_wm]ass='{ruta_ass_ff}'[v]"
        )
        cmd = [
            FFMPEG_EXE, "-y",
            "-i", str(ruta_raw.resolve()),
            "-i", str(WATERMARK_FILE.resolve()),
            "-filter_complex", filtro,
            "-map", "[v]",
            "-frames:v", "1",
            "-q:v", "2",
            str(salida_jpg.resolve())
        ]
    else:
        filtro = f"{filtro_base};[base]ass='{ruta_ass_ff}'[v]"
        cmd = [
            FFMPEG_EXE, "-y",
            "-i", str(ruta_raw.resolve()),
            "-filter_complex", filtro,
            "-map", "[v]",
            "-frames:v", "1",
            "-q:v", "2",
            str(salida_jpg.resolve())
        ]

    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return salida_jpg

def reestampar_post_existente(post_id: str, nuevo_texto_blanco: str, nuevo_caption: str, recorte_top_manual: int | None = None) -> bool:
    if not BANDEJA_POSTS_FILE.exists():
        return False
    with open(BANDEJA_POSTS_FILE, "r", encoding="utf-8") as f:
        lista = json.load(f)

    actualizado = False
    for item in lista:
        if item.get("id") == post_id:
            ruta_raw = Path(item.get("ruta_raw", ""))
            if not ruta_raw.exists():
                return False
            c_top = recorte_top_manual if recorte_top_manual is not None else int(item.get("crop_top_pct", 0))
            c_bot = int(item.get("crop_bottom_pct", 0))
            c_left = int(item.get("crop_left_pct", 0))
            c_right = int(item.get("crop_right_pct", 0))
            poner_b = bool(nuevo_texto_blanco.strip())

            nueva_jpg = renderizar_imagen_con_cabezal_blanco(
                ruta_raw=ruta_raw,
                texto_blanco=nuevo_texto_blanco,
                poner_blanco=poner_b,
                c_top=c_top,
                c_bot=c_bot,
                c_left=c_left,
                c_right=c_right,
                post_id=post_id
            )
            item["titulo_imagen"] = nuevo_texto_blanco.strip()
            item["caption_completo"] = nuevo_caption.strip()
            item["crop_top_pct"] = c_top
            item["ruta_jpg"] = str(nueva_jpg.resolve())
            actualizado = True
            break

    if actualizado:
        with open(BANDEJA_POSTS_FILE, "w", encoding="utf-8") as f:
            json.dump(lista, f, ensure_ascii=False, indent=2)
    return actualizado

def generar_tanda_memes_noticias_curiosidades(cantidad_deseada: int = 10, modo_busqueda: str = "todos") -> list[dict]:
    preparar_directorios_posts()
    usados = cargar_historial_posts()
    candidatos = []

    print(f"-> [Motor Masivo v3] Buscando {cantidad_deseada} posts de GTA 6 ({modo_busqueda})...")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--window-position=-2000,0",
                "--window-size=1280,800"
            ]
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800}
        )
        page = context.new_page()

        candidatos.extend(recolectar_candidatos_masivos(page, usados, modo_busqueda))

        # Si el historial ya bloqueó casi todo, limpiarlo automáticamente para no quedarse en 0
        if len(candidatos) < cantidad_deseada:
            print("   -> [Auto-Reset Historial] Limpiando historial de descartes previos para traer candidatos frescos...")
            limpiar_historial_busqueda_memes()
            usados = set()
            candidatos.extend(recolectar_candidatos_masivos(page, usados, modo_busqueda))

        vistos = set()
        unicos = []
        for c in sorted(candidatos, key=lambda x: x["score"], reverse=True):
            if c["id"] not in vistos:
                vistos.add(c["id"])
                unicos.append(c)

        print(f"-> ¡{len(unicos)} candidatos encontrados! Evaluando y redactando hasta completar {cantidad_deseada}...")

        aprobados = []
        for cand in unicos:
            if len(aprobados) >= cantidad_deseada:
                break

            pid = cand["id"]
            url_limpia = cand["url_img"].split("?")[0]
            ext = Path(url_limpia).suffix.lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                ext = ".jpg"
            ruta_raw = TEMP_IMG_DIR / f"raw_{pid}{ext}"

            try:
                img_resp = context.request.get(
                    cand["url_img"],
                    headers={"Referer": "https://www.google.com/"},
                    timeout=15000
                )
                ctype = img_resp.headers.get("content-type", "").lower()
                if img_resp.status != 200 or "image" not in ctype:
                    continue
                with open(ruta_raw, "wb") as f_out:
                    f_out.write(img_resp.body())
                if not ruta_raw.exists() or ruta_raw.stat().st_size < 12000:
                    continue
            except Exception:
                continue

            evaluacion = evaluar_post_con_vision(ruta_raw, cand["titulo_original"], modo_busqueda)
            if not evaluacion:
                continue

            if not evaluacion.get("es_valido", False):
                print(f"   [Descartado por Filtro] #{pid}")
                continue

            # Solo guardamos en el historial los que SÍ se aprobaron para no quemar candidatos
            guardar_en_historial_posts(pid)

            cat = evaluacion.get("categoria", "CURIOSIDAD").upper()
            c_top = int(evaluacion.get("crop_top_pct", 0))
            c_bot = int(evaluacion.get("crop_bottom_pct", 0))

            titular_grito = evaluacion.get("titular_grito", "").strip()
            p_explicacion = evaluacion.get("parrafo_explicacion", "").strip()
            p_hype = evaluacion.get("parrafo_cierre_hype", "").strip()
            tags_post = evaluacion.get("hashtags", "").strip()

            caption_estructurado = (
                f"{titular_grito}\n\n"
                f"{p_explicacion}\n\n"
                f"{p_hype}\n\n"
                f"{tags_post}"
            ).strip()

            # Sin rectángulo blanco automático al descargar (poner_blanco=False)
            ruta_final_jpg = renderizar_imagen_con_cabezal_blanco(
                ruta_raw=ruta_raw,
                texto_blanco="",
                poner_blanco=False,
                c_top=c_top,
                c_bot=c_bot,
                c_left=0,
                c_right=0,
                post_id=pid
            )

            aprobados.append({
                "id": pid,
                "categoria": cat,
                "titulo_imagen": "",
                "caption_completo": caption_estructurado,
                "ruta_raw": str(ruta_raw.resolve()),
                "ruta_jpg": str(ruta_final_jpg.resolve()),
                "crop_top_pct": c_top,
                "crop_bottom_pct": c_bot,
                "crop_left_pct": 0,
                "crop_right_pct": 0,
                "score_reddit": 92,
                "fecha_creacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "publicado": False
            })
            print(f"   [+{len(aprobados)}/{cantidad_deseada} {cat} LISTO] {titular_grito} -> {ruta_final_jpg.name}")

        browser.close()

    existentes = []
    if BANDEJA_POSTS_FILE.exists():
        try:
            with open(BANDEJA_POSTS_FILE, "r", encoding="utf-8") as f:
                existentes = json.load(f)
        except Exception:
            existentes = []

    existentes = aprobados + existentes
    with open(BANDEJA_POSTS_FILE, "w", encoding="utf-8") as f:
        json.dump(existentes, f, ensure_ascii=False, indent=2)

    return aprobados

def insertar_texto_en_compositor_meta(page, caption_completo: str) -> bool:
    """
    Localiza exactamente la etiqueta 'Text' en Post details, hace clic en el centro
    del área blanca editable y escribe el texto completo con saltos de línea reales.
    """
    texto_limpio = caption_completo.strip()
    if not texto_limpio:
        return False

    try:
        # 1. Buscar la etiqueta 'Text' o 'Post details' y hacer clic justo debajo de ella
        lbl_text = page.get_by_text("Text", exact=True).or_(
            page.get_by_text("Texto", exact=True)
        ).first

        caja_encontrada = False
        if lbl_text.count() > 0 and lbl_text.is_visible():
            box_lbl = lbl_text.bounding_box()
            if box_lbl:
                # Hacer clic 45px debajo de la palabra 'Text' (pleno centro de la caja blanca)
                page.mouse.click(box_lbl["x"] + 60, box_lbl["y"] + 50)
                time.sleep(0.5)
                caja_encontrada = True

        if not caja_encontrada:
            cajas = page.locator('div[role="textbox"][contenteditable="true"]')
            for i in range(cajas.count()):
                c = cajas.nth(i)
                if c.is_visible():
                    b = c.bounding_box()
                    if b and b["height"] >= 40 and b["y"] > 200:
                        page.mouse.click(b["x"] + 50, b["y"] + 30)
                        time.sleep(0.5)
                        caja_encontrada = True
                        break

        # 2. Limpiar por si había algo y escribir línea por línea con teclado nativo
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        time.sleep(0.2)

        lineas = texto_limpio.split("\n")
        for idx, linea in enumerate(lineas):
            if idx > 0:
                page.keyboard.press("Shift+Enter")
            if linea.strip():
                page.keyboard.insert_text(linea)
        page.keyboard.insert_text(" ")
        time.sleep(0.8)
        print("   -> ¡Texto escrito correctamente en el cuadro 'Text' de Meta!")
        return True
    except Exception as e:
        print(f"   [Aviso escritura Meta] {e}")
        return False 

def publicar_imagen_meta(ruta_jpg: str, caption_completo: str, cerrar_al_terminar: bool = False) -> bool:
    preparar_perfil_navegador_memes()
    img_abs = str(Path(ruta_jpg).resolve())
    if not Path(img_abs).exists():
        print(f"ERROR: No existe la imagen {img_abs}")
        quitar_meme_de_cola_programada(img_abs)
        return False

    exito = False
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PERFIL_NAVEGADOR_MEMES.resolve()),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True
        )
        page = context.pages[0] if context.pages else context.new_page()
        print("-> [Publicador Memes] Abriendo compositor de fotos en Meta Business Suite (FB + IG)...")
        page.goto("https://business.facebook.com/latest/composer", wait_until="domcontentloaded")

        try:
            time.sleep(6)
            inputs_f = page.locator('input[type="file"]')
            if inputs_f.count() > 0:
                inputs_f.first.set_input_files(img_abs, timeout=12000)
            else:
                with page.expect_file_chooser(timeout=15000) as fc_info:
                    btn_foto = (
                        page.get_by_text("Add photo", exact=False)
                        .or_(page.get_by_text("Agregar foto", exact=False))
                        .or_(page.get_by_text("Upload from desktop", exact=False))
                        .or_(page.get_by_text("Subir desde la computadora", exact=False))
                    ).first
                    btn_foto.click()
                fc = fc_info.value
                fc.set_files(img_abs)

            print("   -> Imagen cargada. Esperando previsualización (5s)...")
            time.sleep(5)

            insertar_texto_en_compositor_meta(page, caption_completo)
            time.sleep(2)

            print("   -> Buscando botón azul 'Publish' / 'Publicar'...")
            for _ in range(20):
                btn_pub = (
                    page.get_by_role("button", name="Publish", exact=True)
                    .or_(page.get_by_role("button", name="Publicar", exact=True))
                    .or_(page.get_by_role("button", name="Share", exact=True))
                    .or_(page.get_by_role("button", name="Compartir", exact=True))
                    .or_(page.locator('div[role="button"]:has-text("Publish"), div[role="button"]:has-text("Publicar")'))
                ).last

                if btn_pub.is_visible() and btn_pub.is_enabled():
                    btn_pub.scroll_into_view_if_needed()
                    time.sleep(0.5)
                    btn_pub.click(force=True)
                    print("   [¡ÉXITO MEME/NOTICIA!] Clic en 'Publish' realizado. Esperando 10s para confirmar subida...")
                    exito = True
                    time.sleep(10)
                    break
                time.sleep(2)

        except Exception as e:
            print(f"   [Aviso Publicador Imagen] {e}")

        if exito:
            registrar_meme_publicado({
                "id": Path(img_abs).stem.replace("post_gta6_", ""),
                "categoria": "MEME",
                "titulo_imagen": caption_completo.split("\n")[0][:55],
                "caption_completo": caption_completo,
                "ruta_jpg": img_abs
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

def ejecutar_lote_imagenes(archivo_cola_json: str = ""):
    if hay_otro_vigilante_memes_activo():
        print("-> Ya hay un vigilante de IMÁGENES/MEMES activo.")
        return

    registrar_latido_pid_memes()
    print("=== VIGILANTE INDEPENDIENTE DE MEMES & NOTICIAS (.JPG) INICIADO ===")

    try:
        while True:
            registrar_latido_pid_memes()
            if not COLA_PROG_MEMES_FILE.exists():
                break

            try:
                with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                    datos = json.load(f)
            except Exception:
                time.sleep(3)
                continue

            cola = datos.get("memes", [])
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
                actualizar_estado_cola_memes({
                    "activo": True,
                    "actual": 1,
                    "total": total_rest,
                    "meme_actual": proximo["nombre"],
                    "estado": f"En espera: '{proximo['nombre']}' ({total_rest} imágenes en cola)",
                    "proxima_hora": hora_bonita
                })
                time.sleep(min(5.0, seg_espera))
                continue

            print(f"\n🖼️ Turno de subir IMAGEN: {proximo['nombre']} (Programado: {hora_prog_str})...")
            actualizar_estado_cola_memes({
                "activo": True,
                "actual": 1,
                "total": total_rest,
                "meme_actual": proximo["nombre"],
                "estado": f"Publicando imagen '{proximo['nombre']}' ({total_rest} restantes)...",
                "proxima_hora": "Subiendo ahora mismo"
            })

            exito = publicar_imagen_meta(
                ruta_jpg=proximo["ruta_jpg"],
                caption_completo=proximo["caption_completo"],
                cerrar_al_terminar=True
            )

            if not exito and Path(proximo["ruta_jpg"]).exists():
                print("   [Aviso Memes] No se confirmó subida; reintentando en 10 minutos...")
                nuevo_dt = (datetime.now() + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
                try:
                    with open(COLA_PROG_MEMES_FILE, "r", encoding="utf-8") as f:
                        d_retry = json.load(f)
                    for m_it in d_retry.get("memes", []):
                        if str(Path(m_it["ruta_jpg"]).resolve()) == str(Path(proximo["ruta_jpg"]).resolve()):
                            m_it["hora_programada"] = nuevo_dt
                    with open(COLA_PROG_MEMES_FILE, "w", encoding="utf-8") as f:
                        json.dump(d_retry, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            time.sleep(3)

        actualizar_estado_cola_memes({
            "activo": False,
            "actual": 0,
            "total": 0,
            "meme_actual": "Completado",
            "estado": "¡Todas las imágenes programadas fueron publicadas!",
            "proxima_hora": "-"
        })
        print("\n🎉 === ¡TODA LA COLA DE IMÁGENES/MEMES SE PUBLICÓ CON ÉXITO! ===")
    finally:
        limpiar_pid_memes()

if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "subir_img":
        publicar_imagen_meta(sys.argv[2], sys.argv[3], cerrar_al_terminar=False)
    elif len(sys.argv) >= 2 and sys.argv[1] == "lote_img":
        ejecutar_lote_imagenes(sys.argv[2] if len(sys.argv) > 2 else "")
    else:
        cant = int(sys.argv[1]) if len(sys.argv[1:]) > 0 else 10
        modo = sys.argv[2] if len(sys.argv[2:]) > 0 else "todos"
        generar_tanda_memes_noticias_curiosidades(cantidad_deseada=cant, modo_busqueda=modo)