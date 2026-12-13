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
import xml.etree.ElementTree as ET
from html import unescape
from datetime import datetime, timedelta
from pathlib import Path
import requests
from PIL import Image
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright
import imageio_ffmpeg
from bot_ui_helpers import (
    cerrar_popups_intrusivos,
    escribir_texto_robusto,
    esperar_carga_media_meta,
    guardar_captura_debug,
    registrar_log_programador,
)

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

try:
    from modulo2_agente import MODELOS_RESPALDO as _MODELOS_BASE
except Exception:
    _MODELOS_BASE = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite-preview",
        "gemini-2.5-pro",
    ]

MODELOS_VISION = list(_MODELOS_BASE)
_MODELOS_VISION_NO_DISPONIBLES: set[str] = set()
_ULTIMO_MODELO_VISION_OK: str | None = None

DOMINIOS_BLOQUEADOS_IMG = (
    "ifunny", "9gag", "memedroid", "shutterstock", "gettyimages",
    "alamy", "istockphoto", "dreamstime", "depositphotos", "watermark",
    "tiktok.com", "tiktokcdn"
)

HTTP_HEADERS_BUSQUEDA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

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
        description="De 4 a 5 hashtags relevantes separados por espacio empezando TODOS con # (ej. #GTA6 #GTAVI #Rockstar #Gaming #ChikenClips)"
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
    default_tags = "#GTA6 #GTAVI #Rockstar #Gaming #ChikenClips"
    if not tags_str:
        return default_tags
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
    return " ".join(limpios[:5]) if limpios else default_tags

def _calcular_dhash_imagen(im: Image.Image) -> str:
    """Hash perceptual ligero (8x8) para detectar memes/capturas duplicadas aunque cambie la URL."""
    gris = im.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    px = list(gris.getdata())
    bits = []
    for fila in range(8):
        offset = fila * 9
        for col in range(8):
            bits.append("1" if px[offset + col] > px[offset + col + 1] else "0")
    return f"dhash_{int(''.join(bits), 2):016x}"

def _validar_calidad_imagen_local(ruta_imagen: Path) -> tuple[bool, str, tuple[int, int], str]:
    """
    Filtros duros de calidad antes de llamar a Gemini:
    - Tamaño mínimo >= 25 KB
    - Resolución mínima >= 600px en el lado corto
    - Relación de aspecto válida entre 0.55 y 2.10 (sin banners alargados ni miniaturas)
    - Devuelve (ok, motivo, (w, h), dhash)
    """
    if not ruta_imagen.exists() or ruta_imagen.stat().st_size < 25000:
        return False, "archivo muy pequeño (<25KB)", (0, 0), ""
    try:
        with Image.open(ruta_imagen) as im:
            im.load()
            w, h = im.size
            if min(w, h) < 600:
                return False, f"baja resolución ({w}x{h})", (w, h), ""
            ratio = w / max(1, h)
            if ratio < 0.55 or ratio > 2.10:
                return False, f"proporción inválida ({w}x{h}, ratio {ratio:.2f})", (w, h), ""
            dhash = _calcular_dhash_imagen(im)
            return True, "ok", (w, h), dhash
    except Exception as e:
        return False, f"imagen corrupta ({e})", (0, 0), ""

def _es_url_imagen_limpia(url_img: str) -> bool:
    if not url_img or not url_img.startswith(("http://", "https://")):
        return False
    u_low = url_img.lower()
    if any(dom in u_low for dom in DOMINIOS_BLOQUEADOS_IMG):
        return False
    u_sin_q = u_low.split("?")[0]
    return (
        u_sin_q.endswith((".jpg", ".jpeg", ".png", ".webp"))
        or "i.redd.it/" in u_low
        or "preview.redd.it/" in u_low
    )

def _recolectar_reddit_json(usados: set[str], modo_busqueda: str) -> list[dict]:
    candidatos = []
    endpoints = [
        ("GTA6", "https://www.reddit.com/r/GTA6/top.json?t=week&limit=35", 50),
        ("GTA6", "https://www.reddit.com/r/GTA6/top.json?t=month&limit=35", 80),
        ("GTA6", "https://www.reddit.com/r/GTA6/hot.json?limit=30", 40),
        ("GrandTheftAutoVI", "https://www.reddit.com/r/GrandTheftAutoVI/top.json?t=month&limit=30", 35),
        ("RockstarGames", "https://www.reddit.com/r/RockstarGames/top.json?t=month&limit=25", 25),
    ]
    if modo_busqueda in ("todos", "memes"):
        endpoints.extend([
            ("okbuddyalligator", "https://www.reddit.com/r/okbuddyalligator/top.json?t=month&limit=30", 35),
            ("GTA", "https://www.reddit.com/r/GTA/top.json?t=week&limit=30", 60),
            ("videojuegos", "https://www.reddit.com/r/videojuegos/top.json?t=month&limit=25", 15),
        ])

    headers_red = {
        "User-Agent": "ChikenClipsCurator/2.0 (by /u/chikenclips_bot)",
        "Accept": "application/json",
    }

    for sub, url_ep, min_score in endpoints:
        try:
            print(f"   -> [Reddit JSON] Consultando r/{sub}...")
            resp = requests.get(url_ep, headers=headers_red, timeout=14)
            if resp.status_code != 200:
                continue
            hijos = resp.json().get("data", {}).get("children", [])
            for child in hijos:
                d = child.get("data", {})
                if not d:
                    continue
                if d.get("over_18") or d.get("spoiler") or d.get("stickied") or d.get("is_video"):
                    continue
                score = int(d.get("score") or 0)
                if score < min_score:
                    continue

                titulo = str(d.get("title") or "").strip()
                if not titulo:
                    continue
                if sub in ("GTA", "videojuegos", "RockstarGames"):
                    t_low = titulo.lower()
                    if not any(k in t_low for k in ("gta 6", "gta6", "gta vi", "vice city", "rockstar", "lucia", "jason", "leonida")):
                        continue

                url_img = str(d.get("url_overridden_by_dest") or d.get("url") or "").strip()
                url_img = unescape(url_img)
                if not _es_url_imagen_limpia(url_img):
                    prev_imgs = d.get("preview", {}).get("images", [])
                    if prev_imgs:
                        url_img = unescape(str(prev_imgs[0].get("source", {}).get("url") or ""))
                if not _es_url_imagen_limpia(url_img):
                    continue

                pid = re.sub(r"[^\w]", "", str(d.get("id") or ""))[:12]
                if not pid:
                    pid = hashlib.md5(url_img.encode("utf-8")).hexdigest()[:10]
                url_hash = f"url_{hashlib.md5(url_img.encode('utf-8')).hexdigest()[:12]}"
                if pid in usados or url_hash in usados:
                    continue

                candidatos.append({
                    "id": pid,
                    "url_hash": url_hash,
                    "titulo_original": titulo,
                    "flair": str(d.get("link_flair_text") or sub),
                    "score": score,
                    "url_img": url_img,
                    "fuente": f"reddit:r/{sub}",
                })
        except Exception as e:
            print(f"   [Aviso Reddit JSON r/{sub}] {e}")

    return candidatos

def _extraer_imagen_de_item_rss(item_el) -> str:
    # 1. <media:content url="..."> o <media:thumbnail url="...">
    for elem in item_el.iter():
        tag_low = elem.tag.lower()
        if tag_low.endswith(("content", "thumbnail", "enclosure")):
            u = elem.attrib.get("url", "")
            tipo = elem.attrib.get("type", "").lower()
            if u and ("image" in tipo or _es_url_imagen_limpia(u)):
                return unescape(u.strip())
    # 2. <img src="..."> dentro de description o content:encoded
    for elem in item_el.iter():
        if elem.tag.lower().endswith(("description", "encoded")) and elem.text:
            m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', elem.text, flags=re.IGNORECASE)
            if m:
                return unescape(m.group(1).strip())
    return ""

def _recolectar_rss_noticias(usados: set[str]) -> list[dict]:
    candidatos = []
    feeds = [
        ("RockstarIntel", "https://rockstarintel.com/feed/"),
        ("Vandal", "https://vandal.elespanol.com/xml.cgi"),
        ("3DJuegos", "https://www.3djuegos.com/universo/rss/rss.php"),
        ("IGN_ES", "https://es.ign.com/feed.xml"),
        ("VidaExtra", "https://www.vidaextra.com/feedburner.xml"),
        ("Eurogamer_ES", "https://www.eurogamer.es/feed"),
    ]
    kws_gta = ("gta 6", "gta6", "gta vi", "grand theft auto vi", "grand theft auto 6", "rockstar", "vice city", "leonida")

    for nombre_feed, url_feed in feeds:
        try:
            print(f"   -> [RSS Noticias] Leyendo {nombre_feed}...")
            resp = requests.get(url_feed, headers=HTTP_HEADERS_BUSQUEDA, timeout=14)
            if resp.status_code != 200 or not resp.content:
                continue
            root = ET.fromstring(resp.content)
            items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
            for it in items[:25]:
                tit_el = it.find("title")
                if tit_el is None:
                    tit_el = it.find("{http://www.w3.org/2005/Atom}title")
                titulo = (tit_el.text or "").strip() if tit_el is not None else ""
                if not titulo:
                    continue

                t_low = titulo.lower()
                es_rockstar_feed = nombre_feed == "RockstarIntel"
                if not es_rockstar_feed and not any(k in t_low for k in kws_gta):
                    continue

                url_img = _extraer_imagen_de_item_rss(it)
                if not _es_url_imagen_limpia(url_img):
                    continue

                pid = hashlib.md5(url_img.encode("utf-8")).hexdigest()[:10]
                url_hash = f"url_{hashlib.md5(url_img.encode('utf-8')).hexdigest()[:12]}"
                if pid in usados or url_hash in usados:
                    continue

                candidatos.append({
                    "id": pid,
                    "url_hash": url_hash,
                    "titulo_original": titulo,
                    "flair": f"NOTICIA {nombre_feed}",
                    "score": 420 if es_rockstar_feed else 380,
                    "url_img": url_img,
                    "fuente": f"rss:{nombre_feed}",
                })
        except Exception as e:
            print(f"   [Aviso RSS {nombre_feed}] {e}")

    return candidatos

def recolectar_candidatos_masivos(page, usados: set[str], modo_busqueda: str) -> list[dict]:
    """
    Recolecta candidatos de alta señal sin scraping frágil de Bing:
    1) Endpoints JSON públicos de Reddit (subreddits activos de GTA VI / Rockstar / gaming).
    2) Feeds RSS confiables de noticias de videojuegos para el modo noticias/curiosidades.
    (Conserva la firma con `page` por compatibilidad.)
    """
    candidatos = []
    candidatos.extend(_recolectar_reddit_json(usados, modo_busqueda))
    if modo_busqueda in ("todos", "noticias_curiosidades"):
        candidatos.extend(_recolectar_rss_noticias(usados))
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

    global _ULTIMO_MODELO_VISION_OK
    if not client:
        return None

    try:
        with open(ruta_imagen, "rb") as f:
            bytes_img = f.read()
        ext_low = ruta_imagen.suffix.lower()
        mime = "image/png" if ext_low == ".png" else ("image/webp" if ext_low == ".webp" else "image/jpeg")
        parte_img = types.Part.from_bytes(data=bytes_img, mime_type=mime)

        orden_modelos = []
        if _ULTIMO_MODELO_VISION_OK and _ULTIMO_MODELO_VISION_OK not in _MODELOS_VISION_NO_DISPONIBLES:
            orden_modelos.append(_ULTIMO_MODELO_VISION_OK)
        for m in MODELOS_VISION:
            if m not in _MODELOS_VISION_NO_DISPONIBLES and m not in orden_modelos:
                orden_modelos.append(m)

        for modelo in orden_modelos:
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
                    _ULTIMO_MODELO_VISION_OK = modelo
                    datos = json.loads(resp.text)
                    datos["hashtags"] = normalizar_hashtags_post(datos.get("hashtags", ""))
                    t_grito = datos.get("titular_grito", "").strip().upper()
                    if not t_grito.startswith("¡"):
                        t_grito = f"¡¡{t_grito.lstrip('!')}!!"
                    datos["titular_grito"] = t_grito
                    return datos
            except Exception as e:
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    _MODELOS_VISION_NO_DISPONIBLES.add(modelo)
                    if _ULTIMO_MODELO_VISION_OK == modelo:
                        _ULTIMO_MODELO_VISION_OK = None
                    continue
                time.sleep(1.2)
    except Exception as e:
        print(f"   [Aviso Vision] {e}")

    return None

def obtener_dimensiones_imagen(ruta_img: Path) -> tuple[int, int]:
    try:
        with Image.open(ruta_img) as im:
            return im.size
    except Exception:
        pass
    cmd = [FFMPEG_EXE, "-i", str(ruta_img.resolve())]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore")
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

    print(f"-> [Motor Curado v4] Buscando {cantidad_deseada} posts de GTA 6 ({modo_busqueda}) vía Reddit JSON + RSS...")
    candidatos = recolectar_candidatos_masivos(None, usados, modo_busqueda)

    if len(candidatos) < cantidad_deseada:
        print("   -> [Auto-Reset Historial] Pocos candidatos nuevos; limpiando historial previo para traer contenido fresco...")
        limpiar_historial_busqueda_memes()
        usados = set()
        candidatos = recolectar_candidatos_masivos(None, usados, modo_busqueda)

    vistos = set()
    unicos = []
    for c in sorted(candidatos, key=lambda x: x["score"], reverse=True):
        clave_u = c.get("url_hash") or c["id"]
        if c["id"] not in vistos and clave_u not in vistos:
            vistos.add(c["id"])
            vistos.add(clave_u)
            unicos.append(c)

    print(f"-> ¡{len(unicos)} candidatos de alta señal encontrados! Filtrando calidad y curando hasta {cantidad_deseada}...")

    aprobados = []
    hashes_sesion = set()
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
            img_resp = requests.get(
                cand["url_img"],
                headers={"User-Agent": HTTP_HEADERS_BUSQUEDA["User-Agent"], "Referer": "https://www.reddit.com/"},
                timeout=15
            )
            ctype = img_resp.headers.get("content-type", "").lower()
            if img_resp.status_code != 200 or "image" not in ctype:
                continue
            contenido_bytes = img_resp.content
            md5_img = f"md5_{hashlib.md5(contenido_bytes).hexdigest()[:14]}"
            if md5_img in usados or md5_img in hashes_sesion:
                continue
            with open(ruta_raw, "wb") as f_out:
                f_out.write(contenido_bytes)
        except Exception:
            continue

        ok_calidad, motivo_cal, dims, dhash = _validar_calidad_imagen_local(ruta_raw)
        if not ok_calidad:
            print(f"   [Descartado Calidad] #{pid}: {motivo_cal}")
            try:
                os.remove(ruta_raw)
            except OSError:
                pass
            continue

        if dhash in usados or dhash in hashes_sesion:
            print(f"   [Descartado Duplicado Visual] #{pid}")
            try:
                os.remove(ruta_raw)
            except OSError:
                pass
            continue

        evaluacion = evaluar_post_con_vision(ruta_raw, cand["titulo_original"], modo_busqueda)
        if not evaluacion:
            try:
                os.remove(ruta_raw)
            except OSError:
                pass
            continue

        if not evaluacion.get("es_valido", False):
            print(f"   [Descartado por Curación IA] #{pid}")
            try:
                os.remove(ruta_raw)
            except OSError:
                pass
            continue

        guardar_en_historial_posts(pid)
        if cand.get("url_hash"):
            guardar_en_historial_posts(cand["url_hash"])
        guardar_en_historial_posts(md5_img)
        guardar_en_historial_posts(dhash)
        hashes_sesion.add(md5_img)
        hashes_sesion.add(dhash)

        cat = evaluacion.get("categoria", "CURIOSIDAD").upper()
        c_top = int(evaluacion.get("crop_top_pct", 0))
        c_bot = int(evaluacion.get("crop_bottom_pct", 0))

        titular_grito = evaluacion.get("titular_grito", "").strip()
        p_explicacion = evaluacion.get("parrafo_explicacion", "").strip()
        p_hype = evaluacion.get("parrafo_cierre_hype", "").strip()
        tags_post = normalizar_hashtags_post(evaluacion.get("hashtags", "").strip())

        caption_estructurado = (
            f"{titular_grito}\n\n"
            f"{p_explicacion}\n\n"
            f"{p_hype}\n\n"
            f"{tags_post}"
        ).strip()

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
            "score_reddit": int(cand.get("score") or 92),
            "fecha_creacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "publicado": False
        })
        print(f"   [+{len(aprobados)}/{cantidad_deseada} {cat} LISTO ({dims[0]}x{dims[1]})] {titular_grito} -> {ruta_final_jpg.name}")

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
    Localiza el editor Lexical/contenteditable de Meta Business Suite, escribe el texto
    preservando saltos de línea y VERIFICA en el DOM que quedó escrito antes de devolver True.
    """
    selectores_meta = [
        'div[contenteditable="true"][data-lexical-editor="true"]',
        'div[role="textbox"][contenteditable="true"]',
        'div[aria-label*="text" i][contenteditable="true"]',
        'div[aria-label*="texto" i][contenteditable="true"]',
    ]
    return escribir_texto_robusto(
        page=page,
        locator_o_candidatos=selectores_meta,
        texto=caption_completo,
        nombre_campo="caption_meta_imagen",
        esperar_ms=12000,
    )

def publicar_imagen_meta(
    ruta_jpg: str,
    caption_completo: str,
    cerrar_al_terminar: bool = False,
    dry_run: bool = False
) -> bool:
    preparar_perfil_navegador_memes()
    img_abs = str(Path(ruta_jpg).resolve())
    if not Path(img_abs).exists():
        registrar_log_programador(f"[Memes Img] ERROR: No existe la imagen {img_abs}")
        quitar_meme_de_cola_programada(img_abs)
        return False

    if not (caption_completo or "").strip():
        registrar_log_programador(f"[Memes Img] ABORTADO: Caption vacío para {Path(img_abs).name}. Nunca se publica sin descripción.")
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
        registrar_log_programador(f"[Memes Img] Abriendo compositor de fotos en Meta Business Suite ({Path(img_abs).name})...")
        page.goto("https://business.facebook.com/latest/composer", wait_until="domcontentloaded")

        try:
            time.sleep(5)
            cerrar_popups_intrusivos(page)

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

            registrar_log_programador("   -> Esperando a que Meta procese la imagen antes de escribir la descripción...")
            esperar_carga_media_meta(page, es_video=False, timeout_seg=35)

            ok_texto = insertar_texto_en_compositor_meta(page, caption_completo)
            if not ok_texto:
                registrar_log_programador(
                    f"[Memes Img] ABORTADO '{Path(img_abs).name}': no se pudo verificar la descripción en Meta."
                )
                return False

            time.sleep(1.5)
            if dry_run:
                guardar_captura_debug(page, f"dryrun_meme_img_{Path(img_abs).stem}", "Dry-run OK antes de pulsar Publish")
                registrar_log_programador("[Memes Img DRY-RUN] Captura guardada sin publicar.")
                return True

            registrar_log_programador("   -> Buscando botón azul 'Publish' / 'Publicar'...")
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
                    registrar_log_programador("   [¡ÉXITO MEME/NOTICIA!] Clic en 'Publish' realizado. Esperando confirmación...")
                    exito = True
                    time.sleep(10)
                    break
                time.sleep(2)

            if not exito:
                guardar_captura_debug(page, f"meta_sin_boton_pub_{Path(img_abs).stem}", "Botón Publish no habilitado tras 40s")

        except Exception as e:
            guardar_captura_debug(page, f"error_meme_img_{Path(img_abs).stem}", f"Excepción subiendo imagen: {e}")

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
    es_dry = "--dry-run" in sys.argv
    args_limpios = [a for a in sys.argv[1:] if a != "--dry-run"]
    if len(args_limpios) >= 3 and args_limpios[0] == "subir_img":
        publicar_imagen_meta(args_limpios[1], args_limpios[2], cerrar_al_terminar=es_dry, dry_run=es_dry)
    elif len(args_limpios) >= 1 and args_limpios[0] == "lote_img":
        ejecutar_lote_imagenes(args_limpios[1] if len(args_limpios) > 1 else "")
    else:
        cant = int(args_limpios[0]) if len(args_limpios) > 0 else 10
        modo = args_limpios[1] if len(args_limpios) > 1 else "todos"
        generar_tanda_memes_noticias_curiosidades(cantidad_deseada=cant, modo_busqueda=modo)