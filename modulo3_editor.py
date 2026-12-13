import os
import re
import sys
import json
import glob
import wave
import hashlib
import subprocess
from datetime import datetime
from pathlib import Path
import numpy as np
import imageio_ffmpeg
from faster_whisper import WhisperModel

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TEMP_VID_DIR = BASE_DIR / "temp_video"
OUTPUT_BASE = BASE_DIR / "clips_listos"
WATERMARK_FILE = BASE_DIR / "watermark.png"

_WHISPER_SYNC_MODEL = None

def _args_cookies_ytdlp() -> list[str]:
    for cand in (BASE_DIR / "cookies.txt", Path("./cookies.txt")):
        if cand.is_file():
            return ["--cookies", str(cand.resolve())]
    return []

PALABRAS_INCOMPLETAS_FINAL = {
    "EL", "LA", "LOS", "LAS", "UN", "UNA", "UNOS", "UNAS",
    "DE", "DEL", "AL", "A", "EN", "CON", "POR", "PARA", "SIN",
    "QUE", "Y", "O", "NI", "PERO", "COMO", "CUANDO", "DONDE", "SI", "SU", "MI", "HASTA"
}

SET_ROJO_FUEGO = {
    "LOCO", "LOCURA", "BRUTAL", "MUERTO", "MUERE", "MATAR", "EXPLOTA", "MENTIRA",
    "IMPOSIBLE", "MIERDA", "HOSTIA", "COÑO", "JODER", "DIOS", "WTF", "INCREÍBLE",
    "BESTIA", "ROTO", "POLICÍA", "ROBO", "DISPARO", "PROBLEMA", "ERROR", "PELIGRO"
}

SET_VERDE_NEON = {
    "MEJOR", "BUENÍSIMO", "DINERO", "MILLONES", "DÓLARES", "GANAR", "GANA", "GRATIS",
    "NUEVO", "NUEVA", "REAL", "VERDAD", "CONFIRMADO", "OFICIAL", "ÉXITO", "PERFECTO",
    "GENIAL", "CINE", "HISTORIA", "GIGANTE"
}

SET_CIAN_ELECTRICO = {
    "GTA", "VI", "6", "PLAY", "PS5", "PS6", "PC", "ROCKSTAR", "MAPA", "VICE", "CITY",
    "LUCIA", "JASON", "TRAILER", "MUNDO", "COCHE", "AVIÓN", "HELICÓPTERO", "MISIÓN",
    "NPC", "FÍSICAS", "GRÁFICOS", "MOD", "MODS", "STREAM", "DIRECTO"
}

def obtener_modelo_whisper_sync() -> WhisperModel:
    global _WHISPER_SYNC_MODEL
    if _WHISPER_SYNC_MODEL is None:
        print("      -> [Auto-Sync] Cargando motor acústico Faster-Whisper para sincronización exacta...")
        _WHISPER_SYNC_MODEL = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=4)
    return _WHISPER_SYNC_MODEL

def leer_wav_float32(ruta_wav: str) -> np.ndarray:
    """Lee un WAV PCM 16kHz mono directo a numpy float32 para evitar el conflicto de av.open en Python 3.14."""
    with wave.open(ruta_wav, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        sampwidth = wf.getsampwidth()
    if sampwidth == 2:
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if sampwidth == 4:
        return np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    return (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0

def obtener_info_video(source: str) -> dict:
    """
    Devuelve {'duracion': float_segundos, 'titulo': str, 'canal': str}
    tanto para URLs (YouTube/Twitch/Kick vía yt-dlp) como para archivos locales (vía FFmpeg).
    """
    source_clean = source.strip().strip('"')
    if source_clean.startswith("http://") or source_clean.startswith("https://"):
        cookies_args = _args_cookies_ytdlp()
        comandos = [
            [
                sys.executable, "-m", "yt_dlp",
                *cookies_args,
                "--dump-single-json",
                "--no-playlist",
                "--skip-download",
                source_clean
            ],
            [
                sys.executable, "-m", "yt_dlp",
                "--extractor-args", "youtube:player_client=tv_samsung,web_embedded",
                *cookies_args,
                "--dump-single-json",
                "--no-playlist",
                "--skip-download",
                source_clean
            ]
        ]
        for cmd in comandos:
            try:
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="ignore", timeout=45)
                if res.returncode == 0 and res.stdout.strip():
                    info = json.loads(res.stdout)
                    dur = float(info.get("duration") or 0.0)
                    tit = str(info.get("title") or "").strip()
                    canal = str(info.get("channel") or info.get("uploader") or "").strip()
                    if dur > 0:
                        return {"duracion": dur, "titulo": tit, "canal": canal}
            except Exception:
                continue
        return {"duracion": 0.0, "titulo": "", "canal": ""}

    # Archivo local: leer duración desde stderr de FFmpeg
    ruta_local = Path(source_clean)
    if not ruta_local.exists():
        return {"duracion": 0.0, "titulo": "", "canal": ""}
    try:
        res = subprocess.run(
            [FFMPEG_EXE, "-i", str(ruta_local)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=20
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
        dur = 0.0
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return {"duracion": dur, "titulo": ruta_local.stem, "canal": ""}
    except Exception:
        return {"duracion": 0.0, "titulo": ruta_local.stem, "canal": ""}

def descargar_video_completo_cache(source: str, nombre_proyecto: str = "serie") -> str:
    """
    Para el modo Video por Partes: si la fuente es una URL, la descarga UNA sola vez
    en temp_video y reutiliza ese archivo local para cortar todas las partes sin saturar yt-dlp.
    Si ya es un archivo local, devuelve su ruta tal cual.
    """
    source_clean = source.strip().strip('"')
    if not (source_clean.startswith("http://") or source_clean.startswith("https://")):
        return source_clean

    TEMP_VID_DIR.mkdir(exist_ok=True)
    url_hash = hashlib.md5(source_clean.encode("utf-8")).hexdigest()[:10]
    prefijo = re.sub(r"[^\w\-]", "_", (nombre_proyecto or "serie").strip())[:24]
    ruta_cache = TEMP_VID_DIR / f"full_cache_{prefijo}_{url_hash}.mp4"
    meta_cache = TEMP_VID_DIR / f"full_cache_{prefijo}_{url_hash}.meta.json"

    if meta_cache.exists():
        try:
            with open(meta_cache, "r", encoding="utf-8") as f:
                meta = json.load(f)
            archivo_guardado = Path(meta.get("archivo", ""))
            if meta.get("source") == source_clean and archivo_guardado.exists() and archivo_guardado.stat().st_size > 50000:
                print(f"      -> [Caché Serie] Reutilizando video completo en disco: '{archivo_guardado.name}'")
                return str(archivo_guardado.resolve())
        except Exception:
            pass

    for f in glob.glob(str(TEMP_VID_DIR / f"full_cache_{prefijo}_{url_hash}.*")):
        try:
            os.remove(f)
        except OSError:
            pass

    print(f"      -> [Caché Serie] Descargando video completo una única vez...")
    cookies_args = _args_cookies_ytdlp()
    ultimo_stderr = ""
    intentos_full = [
        (
            "clientes por defecto",
            [
                sys.executable, "-m", "yt_dlp",
                *cookies_args,
                "-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba/b",
                "--ffmpeg-location", FFMPEG_EXE,
                "--merge-output-format", "mp4",
                "--no-playlist",
                "-o", str(ruta_cache),
                source_clean
            ]
        ),
        (
            "tv_samsung,web_embedded",
            [
                sys.executable, "-m", "yt_dlp",
                "--extractor-args", "youtube:player_client=tv_samsung,web_embedded",
                *cookies_args,
                "-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba/b",
                "--ffmpeg-location", FFMPEG_EXE,
                "--merge-output-format", "mp4",
                "--no-playlist",
                "-o", str(ruta_cache),
                source_clean
            ]
        ),
    ]

    candidatos = []
    for idx_i, (nombre_cli, cmd_i) in enumerate(intentos_full):
        if idx_i > 0:
            for f in glob.glob(str(TEMP_VID_DIR / f"full_cache_{prefijo}_{url_hash}.*")):
                try:
                    os.remove(f)
                except OSError:
                    pass
            print(f"      -> [Caché Serie] Reintentando con {nombre_cli}...")
        res = subprocess.run(
            cmd_i,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore"
        )
        if res.stderr:
            ultimo_stderr = res.stderr
        candidatos = [
            p for p in TEMP_VID_DIR.glob(f"full_cache_{prefijo}_{url_hash}.*")
            if not p.name.endswith(".meta.json") and not p.name.endswith(".part")
        ]
        if res.returncode == 0 and candidatos:
            break

    if not candidatos:
        detalle = (ultimo_stderr or "").strip()[-600:]
        raise RuntimeError(
            f"No se pudo descargar el video completo a caché local con yt-dlp. Detalle stderr:\n{detalle or '(sin salida en stderr)'}"
        )

    archivo_final = candidatos[0].resolve()
    with open(meta_cache, "w", encoding="utf-8") as f:
        json.dump({"source": source_clean, "archivo": str(archivo_final)}, f, ensure_ascii=False, indent=2)

    return str(archivo_final)

def procesar_y_guardar_logo_watermark(origen, destino: Path = WATERMARK_FILE) -> Path:
    """
    Convierte una imagen (ruta o bytes) a watermark.png RGBA limpio (máx 512x512).
    Si la imagen no trae canal alfa real (ej. JPG o PNG opaco), limpia el fondo uniforme
    detectado en las esquinas para dejar transparencia limpia.
    """
    import io
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image

        if isinstance(origen, (bytes, bytearray)):
            im = Image.open(io.BytesIO(origen))
        else:
            im = Image.open(Path(origen))

        im = im.convert("RGBA")
        arr = np.array(im)
        alpha = arr[:, :, 3]
        tiene_transparencia = bool((alpha < 250).any())

        if not tiene_transparencia:
            # Detectar color de fondo predominante en las 4 esquinas y volverlo transparente si es uniforme
            h_im, w_im = arr.shape[:2]
            esquinas = np.array([
                arr[0, 0, :3],
                arr[0, w_im - 1, :3],
                arr[h_im - 1, 0, :3],
                arr[h_im - 1, w_im - 1, :3],
            ], dtype=np.int16)
            bg_ref = np.median(esquinas, axis=0)
            disp_esq = np.max(np.abs(esquinas - bg_ref))
            if disp_esq <= 30:
                dist = np.max(np.abs(arr[:, :, :3].astype(np.int16) - bg_ref), axis=2)
                mascara_bg = dist <= 28
                arr[mascara_bg, 3] = 0
                im = Image.fromarray(arr, mode="RGBA")

        bbox = im.getbbox()
        if bbox:
            im = im.crop(bbox)

        im.thumbnail((512, 512), Image.Resampling.LANCZOS)
        im.save(destino, format="PNG", optimize=True)
        return destino
    except Exception as e_pil:
        if isinstance(origen, (bytes, bytearray)):
            raise RuntimeError(f"No se pudo procesar el logo con Pillow: {e_pil}")
        cmd_wm = [
            FFMPEG_EXE, "-y",
            "-i", str(Path(origen).resolve()),
            "-vf", "scale=512:512:force_original_aspect_ratio=decrease,format=rgba",
            str(destino.resolve())
        ]
        res_wm = subprocess.run(
            cmd_wm,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore"
        )
        if res_wm.returncode != 0 or not destino.exists():
            detalle = (res_wm.stderr or "").strip()[-400:]
            raise RuntimeError(f"Falló conversión de logo (Pillow: {e_pil} | FFmpeg: {detalle})")
        return destino

def asegurar_marca_de_agua() -> Path | None:
    if WATERMARK_FILE.exists() and WATERMARK_FILE.stat().st_size > 100:
        print(f"      -> [Marca de Agua] Logo activo: {WATERMARK_FILE.resolve()}")
        return WATERMARK_FILE

    carpetas_busqueda = [BASE_DIR, BASE_DIR / "assets"]
    patrones = [
        "watermark.png", "watermark.webp", "watermark.jpg", "watermark.jpeg",
        "logo*.png", "logo*.webp", "logo*.jpg", "logo*.jpeg",
        "*chiken*.png", "*chiken*.webp", "*chiken*.jpg", "*chiken*.jpeg",
        "icono.png",
    ]
    candidatos: list[Path] = []
    vistos: set[Path] = set()
    for carpeta in carpetas_busqueda:
        if not carpeta.exists():
            continue
        for pat in patrones:
            for p in sorted(carpeta.glob(pat)):
                if p.is_file() and p.stat().st_size > 100:
                    rp = p.resolve()
                    if rp not in vistos:
                        vistos.add(rp)
                        candidatos.append(p)

    for cand in candidatos:
        try:
            print(f"      -> [Marca de Agua] Generando watermark.png RGBA desde '{cand}'...")
            procesar_y_guardar_logo_watermark(cand, WATERMARK_FILE)
            if WATERMARK_FILE.exists() and WATERMARK_FILE.stat().st_size > 100:
                print(f"      -> [Marca de Agua] Logo listo en: {WATERMARK_FILE.resolve()}")
                return WATERMARK_FILE
        except Exception as e_wm:
            print(f"      [Aviso Marca de Agua] No se pudo convertir '{cand.name}': {e_wm}")

    print("      [Aviso Marca de Agua] No se encontró ningún logo en la raíz ni en ./assets/. Sube uno desde la barra lateral.")
    return None

def preparar_carpetas(nombre_proyecto: str) -> Path:
    TEMP_VID_DIR.mkdir(exist_ok=True)
    fecha_hoy = datetime.now().strftime("%Y-%m-%d")
    carpeta_final = OUTPUT_BASE / fecha_hoy / nombre_proyecto
    carpeta_final.mkdir(parents=True, exist_ok=True)
    return carpeta_final

def segundos_a_tiempo_ass(segundos: float) -> str:
    if segundos < 0:
        segundos = 0.0
    horas = int(segundos // 3600)
    minutos = int((segundos % 3600) // 60)
    segs = int(segundos % 60)
    centisegundos = int(round((segundos - int(segundos)) * 100))
    if centisegundos >= 100:
        centisegundos = 99
    return f"{horas}:{minutos:02d}:{segs:02d}.{centisegundos:02d}"

def limpiar_palabra_individual(texto: str) -> str:
    if not texto:
        return ""
    limpio = re.sub(r"\[.*?\]", "", texto)
    limpio = re.sub(r"\(.*?\)", "", limpio)
    if "[" in limpio or "]" in limpio or "_" in limpio or "♪" in limpio:
        return ""
    return limpio.strip()

def limpiar_hook_completo(hook_texto: str) -> str:
    if not hook_texto or not str(hook_texto).strip():
        return ""
    t = re.sub(r"\s+", " ", str(hook_texto)).strip().upper()
    t = t.rstrip(",;:-—")

    cierre = ""
    if t.endswith(("?", "!", ".")):
        cierre = t[-1]
        cuerpo = t[:-1].strip()
    else:
        cuerpo = t

    palabras = cuerpo.split()
    if len(palabras) > 10:
        palabras = palabras[:10]

    while len(palabras) > 3:
        ult = re.sub(r"[^\wÁÉÍÓÚÜÑ]", "", palabras[-1])
        if ult in PALABRAS_INCOMPLETAS_FINAL:
            palabras.pop()
        else:
            break

    res = " ".join(palabras)
    if ("¿" in res or t.startswith("¿")) and cierre != "?":
        cierre = "?"
    elif ("¡" in res or t.startswith("¡")) and cierre != "!":
        cierre = "!"

    return f"{res}{cierre}".strip()

def ajustar_corte_fin_de_frase(start: float, end: float, words: list[dict], max_extra: float = 11.0) -> float:
    if not words:
        return round(end + 0.5, 2)

    idx_corte = -1
    for i, w in enumerate(words):
        w_s = float(w.get("start", 0))
        if w_s <= end:
            idx_corte = i
        else:
            break

    if idx_corte == -1:
        return round(end + 0.5, 2)

    limite_absoluto = end + max_extra
    nuevo_end = max(end, float(words[idx_corte].get("end", end)))

    while idx_corte < len(words) - 1:
        w_actual = words[idx_corte]
        w_sig = words[idx_corte + 1]

        txt_actual = limpiar_palabra_individual(str(w_actual.get("word", "")))
        limpia_mayus = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", txt_actual).upper()
        fin_actual = float(w_actual.get("end", nuevo_end))
        ini_sig = float(w_sig.get("start", fin_actual))
        pausa = ini_sig - fin_actual

        if fin_actual >= limite_absoluto:
            break

        termina_en_punto = txt_actual.endswith((".", "?", "!", "…"))
        es_palabra_colgada = limpia_mayus in PALABRAS_INCOMPLETAS_FINAL

        if (termina_en_punto and not es_palabra_colgada) or (pausa >= 0.55 and not es_palabra_colgada):
            nuevo_end = fin_actual
            break

        idx_corte += 1
        nuevo_end = float(words[idx_corte].get("end", fin_actual))

    return round(nuevo_end + 0.55, 2)

def aplicar_correcciones(texto: str, lista_correcciones: list[dict]) -> str:
    resultado = texto
    for item in lista_correcciones:
        err = item.get("error", "")
        corr = item.get("correcto", "")
        if err and corr:
            resultado = resultado.replace(err, corr).replace(err.lower(), corr).replace(err.upper(), corr.upper())
    return resultado

def obtener_palabras_sincronizadas_del_mp4(
    video_raw: Path,
    clip_id: int,
    clip_start: float,
    clip_end: float,
    words_respaldo: list[dict],
    idioma: str = "es"
) -> list[dict]:
    """
    Transcribe directamente el audio del archivo raw_clip_{clip_id}.mp4 ya cortado y normalizado,
    CON vad_filter=False para que Faster-Whisper NO recorte silencios ni desplace los tiempos.
    Devuelve las palabras con tiempos RELATIVOS exactos (de 0.00s a duracion_clip).
    """
    cache_words = TEMP_VID_DIR / f"raw_clip_{clip_id}.sync_v2.json"
    if not video_raw.exists():
        return []

    idioma_usar = idioma or "es"
    firma_actual = f"v2_{idioma_usar}_{video_raw.stat().st_size}_{round(clip_start, 2)}_{round(clip_end, 2)}"
    if cache_words.exists():
        try:
            with open(cache_words, "r", encoding="utf-8") as f:
                datos_cache = json.load(f)
            if datos_cache.get("firma") == firma_actual and datos_cache.get("words"):
                return datos_cache["words"]
        except Exception:
            pass

    wav_sync = TEMP_VID_DIR / f"sync_exact_{clip_id}.wav"
    try:
        print(f"      -> [Sincronización Exacta] Midiendo tiempos de voz directamente en '{video_raw.name}' ({idioma_usar})...")
        cmd_wav = [
            FFMPEG_EXE, "-y",
            "-i", str(video_raw),
            "-vn", "-ac", "1", "-ar", "16000",
            "-af", "aresample=async=1:first_pts=0",
            str(wav_sync)
        ]
        subprocess.run(cmd_wav, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        modelo = obtener_modelo_whisper_sync()
        # CRÍTICO: pasar array float32 (evita av.open en Python 3.14) y vad_filter=False para alinear 0.00s
        segs, _ = modelo.transcribe(
            leer_wav_float32(str(wav_sync)),
            language=idioma_usar,
            word_timestamps=True,
            vad_filter=False,
            condition_on_previous_text=False
        )

        palabras_relativas = []
        for s in segs:
            if not s.words:
                continue
            for w in s.words:
                w_limpia = limpiar_palabra_individual(w.word)
                if not w_limpia:
                    continue
                t_ini = round(max(0.0, float(w.start)), 3)
                t_fin = round(max(t_ini + 0.08, float(w.end)), 3)
                palabras_relativas.append({
                    "word": w_limpia,
                    "start": t_ini,
                    "end": t_fin
                })

        # Limpiar solapamientos entre palabras consecutivas sin mover jamás su 'start'
        palabras_relativas.sort(key=lambda x: x["start"])
        for k in range(len(palabras_relativas) - 1):
            act = palabras_relativas[k]
            sig = palabras_relativas[k + 1]
            if act["end"] > sig["start"]:
                act["end"] = max(act["start"] + 0.05, sig["start"])

        if len(palabras_relativas) >= 4:
            with open(cache_words, "w", encoding="utf-8") as f:
                json.dump({"firma": firma_actual, "words": palabras_relativas}, f, ensure_ascii=False)
            return palabras_relativas
    except Exception as e:
        print(f"      [Aviso Sync] Falló lectura directa ({e}), usando respaldo...")
    finally:
        if wav_sync.exists():
            try:
                os.remove(wav_sync)
            except OSError:
                pass

    # Respaldo convirtiendo a tiempo relativo
    fallback = []
    for w in words_respaldo:
        if float(w.get("end", 0)) > clip_start and float(w.get("start", 0)) < clip_end:
            w_l = limpiar_palabra_individual(str(w.get("word", "")))
            if w_l:
                ini_r = round(max(0.0, float(w["start"]) - clip_start), 3)
                fin_r = round(max(ini_r + 0.12, float(w["end"]) - clip_start), 3)
                fallback.append({"word": w_l, "start": ini_r, "end": fin_r})
    return fallback

def agrupar_tres_o_cuatro_palabras(palabras_relativas: list[dict]) -> list[list[dict]]:
    """
    Agrupa de 3 a 4 palabras por bloque en pantalla conservando los tiempos individuales
    de cada palabra para el iluminado progresivo (karaoke).
    """
    grupos = []
    grupo_actual = []

    for w in palabras_relativas:
        if not grupo_actual:
            grupo_actual.append(w)
            continue

        texto_previo = " ".join(x["word"] for x in grupo_actual)
        texto_candidato = f"{texto_previo} {w['word']}"
        pausa = w["start"] - grupo_actual[-1]["end"]
        duracion_acumulada = w["end"] - grupo_actual[0]["start"]
        termina_frase = texto_previo.endswith((".", "?", "!", ",", ":"))

        limite_palabras = 4 if len(texto_candidato) <= 18 else 3

        if (
            len(grupo_actual) < limite_palabras
            and len(texto_candidato) <= 22
            and pausa <= 0.35
            and duracion_acumulada <= 1.60
            and not termina_frase
        ):
            grupo_actual.append(w)
        else:
            grupos.append(grupo_actual)
            grupo_actual = [w]

    if grupo_actual:
        grupos.append(grupo_actual)

    return grupos

def color_para_palabra_activa(palabra_str: str) -> str:
    """
    Elige el color con el que se ilumina la palabra cuando le toca hablar:
    - Por defecto: Amarillo Clásico (&H0000FFFF&)
    - Si es una palabra de impacto/clave: Verde Neón, Cian o Rojo Fuego.
    """
    limpia = re.sub(r"[^\wÁÉÍÓÚÜÑ]", "", palabra_str).upper()
    if limpia in SET_ROJO_FUEGO or "!" in palabra_str:
        return r"\c&H001E3FFF&"  # Rojo/Naranja intenso
    if limpia in SET_VERDE_NEON:
        return r"\c&H0033FF33&"  # Verde Neón
    if limpia in SET_CIAN_ELECTRICO or "?" in palabra_str:
        return r"\c&H00FFFF00&"  # Cian
    return r"\c&H0000FFFF&"      # Amarillo clásico

def generar_archivo_ass(
    video_raw: Path,
    clip_id: int,
    words_respaldo: list[dict],
    clip_start: float,
    clip_end: float,
    hook_texto: str,
    correcciones: list[dict],
    ruta_ass: Path,
    modo_camara: str = "blur",
    con_subtitulos: bool = True,
    idioma: str = "es",
    duracion_extra: float = 0.4
):
    """
    Genera el archivo ASS con:
    - Hook superior solo si hook_texto no viene vacío.
    - Marca @CHIKENCLIPS.
    - Subtítulos con efecto KARAOKE PROGRESIVO palabra por palabra solo si con_subtitulos=True.
    """
    duracion_clip = max(1.0, (clip_end - clip_start) + duracion_extra)
    fin_ass_total = segundos_a_tiempo_ass(duracion_clip)
    hook_limpio = limpiar_hook_completo(hook_texto)
    font_size_hook = 54 if len(hook_limpio) > 36 else (58 if len(hook_limpio) > 28 else 64)

    # En modo split, el título va en la costura entre cámara y juego (MarginV=595); en blur va arriba (MarginV=210)
    margin_v_hook = 210 if modo_camara == "blur" else 595
    # Subtítulos en la parte baja segura (MarginV=430)
    margin_v_sub = 430

    cabecera_ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 1

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HookTop,Arial Black,{font_size_hook},&H0000FFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,3,8,45,45,{margin_v_hook},1
Style: SubDinamico,Arial Black,72,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,7,4,2,55,55,{margin_v_sub},1
Style: MarcaTexto,Arial Black,26,&H40FFFFFF,&H40FFFFFF,&H80000000,&H00000000,-1,0,0,0,100,100,1,0,1,3,2,8,20,20,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    pos_arroba = r"{\an8\pos(955,850)}" if modo_camara != "blur" else r"{\an8\pos(955,535)}"

    lineas_eventos = []
    if hook_limpio:
        lineas_eventos.append(f"Dialogue: 3,0:00:00.00,{fin_ass_total},HookTop,,0,0,0,,{hook_limpio}")
    lineas_eventos.append(f"Dialogue: 3,0:00:00.00,{fin_ass_total},MarcaTexto,,0,0,0,,{pos_arroba}@CHIKENCLIPS")

    if con_subtitulos:
        palabras_rel = obtener_palabras_sincronizadas_del_mp4(
            video_raw, clip_id, clip_start, clip_end, words_respaldo, idioma=idioma
        )
        grupos = agrupar_tres_o_cuatro_palabras(palabras_rel)

        # Ajustar los finales de cada grupo para que nunca se pisen dos grupos distintos en pantalla
        for idx_g in range(len(grupos)):
            g_act = grupos[idx_g]
            if idx_g + 1 < len(grupos):
                inicio_prox_grupo = grupos[idx_g + 1][0]["start"]
                if g_act[-1]["end"] > inicio_prox_grupo:
                    g_act[-1]["end"] = max(g_act[-1]["start"] + 0.05, inicio_prox_grupo)

        # Construir el iluminado progresivo palabra por palabra dentro de cada grupo
        for grupo in grupos:
            if not grupo:
                continue

            textos_palabras = []
            for w in grupo:
                txt_w = aplicar_correcciones(w["word"], correcciones).upper().strip()
                textos_palabras.append(txt_w if txt_w else w["word"].upper())

            n_pal = len(grupo)
            for idx_activa in range(n_pal):
                t_ini_w = grupo[idx_activa]["start"]
                if idx_activa + 1 < n_pal:
                    t_fin_w = grupo[idx_activa + 1]["start"]
                else:
                    t_fin_w = min(t_ini_w + 0.55, max(t_ini_w + 0.14, grupo[idx_activa]["end"] + 0.08))

                if t_fin_w <= t_ini_w:
                    t_fin_w = t_ini_w + 0.08

                ini_str = segundos_a_tiempo_ass(t_ini_w)
                fin_str = segundos_a_tiempo_ass(t_fin_w)

                partes_linea = []
                for j, pal_txt in enumerate(textos_palabras):
                    if j == idx_activa:
                        tag_col = color_para_palabra_activa(pal_txt)
                        partes_linea.append(r"{" + tag_col + r"\fscx108\fscy108}" + pal_txt + r"{\fscx100\fscy100\c&H00FFFFFF&}")
                    else:
                        partes_linea.append(r"{\c&H00FFFFFF&}" + pal_txt)

                prefijo_anim = r"{\fscx106\fscy106\t(0,55,\fscx100\fscy100)}" if idx_activa == 0 else ""
                linea_final = prefijo_anim + " ".join(partes_linea)

                lineas_eventos.append(
                    f"Dialogue: 2,{ini_str},{fin_str},SubDinamico,,0,0,0,,{linea_final}"
                )

    with open(ruta_ass, "w", encoding="utf-8") as f:
        f.write(cabecera_ass + "\n".join(lineas_eventos) + "\n")

def raw_clip_es_valido(clip_id: int, source: str, start: float, end: float, corte_exacto: bool = False) -> bool:
    video_raw = TEMP_VID_DIR / f"raw_clip_{clip_id}.mp4"
    meta_raw = TEMP_VID_DIR / f"raw_clip_{clip_id}.meta.json"
    if not video_raw.exists() or not meta_raw.exists():
        return False
    try:
        with open(meta_raw, "r", encoding="utf-8") as f:
            meta = json.load(f)
        return (
            meta.get("source") == source
            and meta.get("normalizado_pts") is True
            and bool(meta.get("corte_exacto", False)) == bool(corte_exacto)
            and abs(float(meta.get("start", -1)) - float(start)) < 0.1
            and abs(float(meta.get("end", -1)) - float(end)) < 0.1
        )
    except Exception:
        return False

def descargar_fragmento_video(
    source: str,
    start: float,
    end: float,
    clip_id: int,
    corte_exacto: bool = False
) -> Path:
    """
    Descarga o recorta el fragmento y normaliza sus timestamps a 0.000s exactos (-avoid_negative_ts make_zero)
    para que nunca haya desfase entre el audio, el video y los subtítulos.
    """
    TEMP_VID_DIR.mkdir(exist_ok=True)
    salida_temp = TEMP_VID_DIR / f"raw_clip_{clip_id}.mp4"
    descarga_bruta = TEMP_VID_DIR / f"dl_bruto_{clip_id}.mp4"
    meta_temp = TEMP_VID_DIR / f"raw_clip_{clip_id}.meta.json"

    if raw_clip_es_valido(clip_id, source, start, end, corte_exacto=corte_exacto):
        print(f"      -> Reusando fragmento ya sincronizado en caché ({start}s a {end}s)...")
        return salida_temp

    for f in (
        glob.glob(str(TEMP_VID_DIR / f"raw_clip_{clip_id}.*"))
        + glob.glob(str(TEMP_VID_DIR / f"dl_bruto_{clip_id}.*"))
        + glob.glob(str(TEMP_VID_DIR / f"dl_full_{clip_id}.*"))
    ):
        try:
            os.remove(f)
        except OSError:
            pass

    margen_fin = 0.0 if corte_exacto else 0.4
    duracion = max(1.0, (end - start) + margen_fin)

    if source.startswith("http://") or source.startswith("https://"):
        print(f"      -> Descargando fragmento ({start}s a {end}s)...")
        rango = f"*{max(0, start)}-{end + margen_fin}"
        cookies_args = _args_cookies_ytdlp()
        ultimo_stderr = ""

        try:
            cmd_dl = [
                sys.executable, "-m", "yt_dlp",
                *cookies_args,
                "-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba/b",
                "--ffmpeg-location", FFMPEG_EXE,
                "--download-sections", rango,
                "--merge-output-format", "mp4",
                "--no-playlist",
                "-o", str(descarga_bruta),
                source
            ]
            res_dl = subprocess.run(
                cmd_dl,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore"
            )
            if res_dl.stderr:
                ultimo_stderr = res_dl.stderr

            # Respaldo si yt-dlp falla con --download-sections: descarga el video completo y recorta con FFmpeg
            if res_dl.returncode != 0 or not descarga_bruta.exists() or descarga_bruta.stat().st_size < 10000:
                descarga_completa = TEMP_VID_DIR / f"dl_full_{clip_id}.mp4"
                fallbacks_full = [
                    (
                        "clientes por defecto (descarga completa)",
                        [
                            sys.executable, "-m", "yt_dlp",
                            *cookies_args,
                            "-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba/b",
                            "--ffmpeg-location", FFMPEG_EXE,
                            "--merge-output-format", "mp4",
                            "--no-playlist",
                            "-o", str(descarga_completa),
                            source
                        ]
                    ),
                    (
                        "tv_samsung,web_embedded (descarga completa)",
                        [
                            sys.executable, "-m", "yt_dlp",
                            "--extractor-args", "youtube:player_client=tv_samsung,web_embedded",
                            *cookies_args,
                            "-f", "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba/b",
                            "--ffmpeg-location", FFMPEG_EXE,
                            "--merge-output-format", "mp4",
                            "--no-playlist",
                            "-o", str(descarga_completa),
                            source
                        ]
                    ),
                ]

                candidatos = []
                for nombre_fb, cmd_fb in fallbacks_full:
                    for f in glob.glob(str(TEMP_VID_DIR / f"dl_full_{clip_id}.*")):
                        try:
                            os.remove(f)
                        except OSError:
                            pass
                    print(f"      -> Reintentando descarga completa con {nombre_fb}...")
                    res_fb = subprocess.run(
                        cmd_fb,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="ignore"
                    )
                    if res_fb.stderr:
                        ultimo_stderr = res_fb.stderr
                    candidatos = [
                        p for p in TEMP_VID_DIR.glob(f"dl_full_{clip_id}.*")
                        if not p.name.endswith(".part")
                    ]
                    if res_fb.returncode == 0 and candidatos:
                        break

                if not candidatos:
                    detalle = (ultimo_stderr or "").strip()[-600:]
                    raise RuntimeError(
                        f"No se pudo descargar fuente para clip {clip_id} con yt-dlp. Detalle stderr:\n{detalle or '(sin salida en stderr)'}"
                    )
                fuente_local = candidatos[0]

                cmd_recorte = [
                    FFMPEG_EXE, "-y",
                    "-ss", str(max(0.0, start)),
                    "-i", str(fuente_local),
                    "-t", str(duracion),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                    "-c:a", "aac", "-b:a", "128k",
                    str(descarga_bruta)
                ]
                subprocess.run(cmd_recorte, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            # Normalizar el archivo descargado para resetear sus relojes de audio y video exactamente a 0.000s
            cmd_norm = [
                FFMPEG_EXE, "-y",
                "-i", str(descarga_bruta),
                "-t", str(duracion),
                "-r", "30",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                "-c:a", "aac", "-b:a", "128k",
                "-af", "aresample=async=1:first_pts=0",
                "-avoid_negative_ts", "make_zero",
                str(salida_temp)
            ]
            subprocess.run(cmd_norm, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        finally:
            if descarga_bruta.exists():
                try:
                    os.remove(descarga_bruta)
                except OSError:
                    pass
            for f in glob.glob(str(TEMP_VID_DIR / f"dl_full_{clip_id}.*")):
                try:
                    os.remove(f)
                except OSError:
                    pass
    else:
        print(f"      -> Extrayendo fragmento ({start}s a {end}s) del archivo local...")
        cmd = [
            FFMPEG_EXE, "-y",
            "-ss", str(max(0.0, start)),
            "-i", source,
            "-t", str(duracion),
            "-r", "30",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
            "-c:a", "aac", "-b:a", "128k",
            "-af", "aresample=async=1:first_pts=0",
            "-avoid_negative_ts", "make_zero",
            str(salida_temp)
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    with open(meta_temp, "w", encoding="utf-8") as f:
        json.dump({
            "source": source,
            "start": start,
            "end": end,
            "normalizado_pts": True,
            "corte_exacto": bool(corte_exacto)
        }, f)

    return salida_temp

def renderizar_vertical_con_subtitulos(video_in: Path, ruta_ass: Path, video_out: Path, modo_camara: str = "blur"):
    wm_path = asegurar_marca_de_agua()
    tiene_wm = wm_path is not None and wm_path.exists()
    print(f"      -> Renderizando video 9:16 ({modo_camara}) | Marca de agua: {'SÍ (' + wm_path.name + ')' if tiene_wm else 'Solo texto'}...")

    try:
        ruta_ass_rel = ruta_ass.resolve().relative_to(Path.cwd().resolve())
        ruta_ass_ffmpeg = str(ruta_ass_rel).replace("\\", "/")
    except Exception:
        ruta_ass_ffmpeg = str(ruta_ass.resolve()).replace("\\", "/").replace(":", "\\:")

    if modo_camara == "split_izq":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:0:0,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    elif modo_camara == "split_der":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:iw*0.72:0,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    elif modo_camara == "split_abajo_izq":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:0:ih*0.72,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    elif modo_camara == "split_abajo_der":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:iw*0.72:ih*0.72,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    elif modo_camara == "split_centro_izq":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:0:ih*0.36,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    elif modo_camara == "split_centro_der":
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]crop=iw*0.28:ih*0.28:iw*0.72:ih*0.36,scale=1080:640[cam];"
            f"[v2]crop=iw*0.60:ih:iw*0.20:0,scale=1080:1280[game];"
            f"[cam][game]vstack=inputs=2,format=yuv420p[base]"
        )
    else:
        base_v = (
            f"[0:v]split=2[v1][v2];"
            f"[v1]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,scale=1080:1920:flags=bilinear[bg];"
            f"[v2]scale=1080:-2[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[base]"
        )

    arroba_y = 850 if modo_camara != "blur" else 535

    if tiene_wm:
        print(f"      -> [Marca de Agua] Aplicando overlay desde: {wm_path.resolve()}")
        filtro_complejo = (
            f"{base_v};"
            f"[1:v]scale=150:150:force_original_aspect_ratio=decrease,format=rgba,colorchannelmixer=aa=0.82[wm];"
            f"[base][wm]overlay=x='min(W-w-20,max(20,955-w/2))':y='max(20,{arroba_y}-h-8)':eof_action=pass[base_wm];"
            f"[base_wm]format=yuv420p,ass='{ruta_ass_ffmpeg}'[v]"
        )
        cmd = [
            FFMPEG_EXE, "-y",
            "-i", str(video_in),
            "-i", str(wm_path.resolve()),
            "-filter_complex", filtro_complejo,
            "-map", "[v]",
            "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(video_out)
        ]
    else:
        filtro_complejo = f"{base_v};[base]format=yuv420p,ass='{ruta_ass_ffmpeg}'[v]"
        cmd = [
            FFMPEG_EXE, "-y",
            "-i", str(video_in),
            "-filter_complex", filtro_complejo,
            "-map", "[v]",
            "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(video_out)
        ]

    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

def producir_clips(nombre_proyecto: str = "prueba_dia1", modo_camara: str = "blur", solo_ids: list[int] | None = None, forzar_reemplazo: bool = False):
    archivo_transcript = DATA_DIR / f"{nombre_proyecto}_transcript.json"
    archivo_plan = DATA_DIR / f"{nombre_proyecto}_clips_plan.json"

    if not archivo_plan.exists():
        print("ERROR: Falta el archivo _clips_plan.json del módulo 2.")
        sys.exit(1)

    data_trans = {}
    if archivo_transcript.exists():
        with open(archivo_transcript, "r", encoding="utf-8") as f:
            data_trans = json.load(f)

    with open(archivo_plan, "r", encoding="utf-8") as f:
        data_plan = json.load(f)

    source = data_trans.get("source") or data_plan.get("source")
    words = data_trans.get("words", [])
    idioma_proyecto = data_trans.get("language", "es")
    clips = data_plan.get("clips", [])

    carpeta_final = preparar_carpetas(nombre_proyecto)
    resumen_posts = []
    hubo_ajuste_plan = False

    for c in clips:
        cid = c["clip_id"]
        nombre_mp4 = f"clip_{cid:02d}_score{c['viral_score']}.mp4"
        ruta_mp4_final = carpeta_final / nombre_mp4

        if solo_ids and cid not in solo_ids:
            continue
        if not forzar_reemplazo and not solo_ids and ruta_mp4_final.exists():
            continue

        source_clip = c.get("source") or source
        start = float(c["start_time"])
        end_original = float(c["end_time"])
        es_corte_exacto = bool(c.get("sin_anti_corte")) or (c.get("origen") in ("manual", "partes"))
        con_subtitulos = bool(c.get("con_subtitulos", True))
        idioma_clip = c.get("idioma") or idioma_proyecto

        if es_corte_exacto:
            end = end_original
        else:
            end = ajustar_corte_fin_de_frase(start, end_original, words)
            if abs(end - end_original) > 0.1:
                print(f"      -> [Anti-Corte] Extendido final del clip #{cid} de {end_original}s a {end}s para terminar la frase.")
                c["end_time"] = end
                hubo_ajuste_plan = True

        hook_raw = str(c.get("hook_pantalla", "") or "").strip()
        hook = limpiar_hook_completo(hook_raw) if hook_raw else ""
        c["hook_pantalla"] = hook
        correcciones = c.get("correcciones", [])

        print(f"=== PROCESANDO CLIP #{cid}: '{hook or '(Sin hook)'}' ({start}s -> {end}s) | Subs: {con_subtitulos} ===")
        # 1. Descargar/extraer y normalizar el MP4 a timestamp 0.000s
        video_raw = descargar_fragmento_video(source_clip, start, end, cid, corte_exacto=es_corte_exacto)

        # 2. Generar archivo ASS (hook opcional + marca + subtítulos karaoke opcionales)
        ruta_ass = TEMP_VID_DIR / f"subs_clip_{cid}.ass"
        generar_archivo_ass(
            video_raw=video_raw,
            clip_id=cid,
            words_respaldo=words,
            clip_start=start,
            clip_end=end,
            hook_texto=hook,
            correcciones=correcciones,
            ruta_ass=ruta_ass,
            modo_camara=modo_camara,
            con_subtitulos=con_subtitulos,
            idioma=idioma_clip,
            duracion_extra=0.0 if es_corte_exacto else 0.4
        )

        # 3. Renderizar vertical
        renderizar_vertical_con_subtitulos(video_raw, ruta_ass, ruta_mp4_final, modo_camara=modo_camara)

        info_txt = (
            f"=== CLIP #{cid} ({nombre_mp4}) ===\n"
            f"SCORE VIRAL : {c['viral_score']}/100\n"
            f"HOOK VIDEO  : {hook or '(Sin hook)'}\n"
            f"YOUTUBE/IG  : {c['titulo_yt_fb']} {c['hashtags']}\n"
            f"POST EN X   : {c['post_x']} {c['hashtags']}\n"
            f"{'-'*50}\n"
        )
        resumen_posts.append(info_txt)
        print(f"      [OK] Guardado en: {ruta_mp4_final}\n")

    if hubo_ajuste_plan:
        with open(archivo_plan, "w", encoding="utf-8") as f:
            json.dump(data_plan, f, ensure_ascii=False, indent=2)

    archivo_textos = carpeta_final / "TEXTOS_PARA_REDES.txt"
    with open(archivo_textos, "a", encoding="utf-8") as f:
        f.write("\n".join(resumen_posts))

if __name__ == "__main__":
    p_name = sys.argv[1] if len(sys.argv) > 1 else "illojuan_gta"
    m_cam = sys.argv[2] if len(sys.argv) > 2 else "blur"
    producir_clips(nombre_proyecto=p_name, modo_camara=m_cam, forzar_reemplazo=True)