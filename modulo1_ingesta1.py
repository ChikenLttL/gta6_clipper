import os
import re
import sys
import json
import glob
import wave
import subprocess
from pathlib import Path
import numpy as np
import imageio_ffmpeg
from faster_whisper import WhisperModel

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
TEMP_DIR = Path("./temp_audio")
OUTPUT_DIR = Path("./data")

_WHISPER_INGESTA_MODEL = None

def obtener_modelo_whisper_ingesta() -> WhisperModel:
    global _WHISPER_INGESTA_MODEL
    if _WHISPER_INGESTA_MODEL is None:
        print("[Módulo 1] Cargando Faster-Whisper (base, int8) en CPU...")
        _WHISPER_INGESTA_MODEL = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=4)
    return _WHISPER_INGESTA_MODEL

def _args_cookies_ytdlp() -> list[str]:
    for cand in (Path(__file__).resolve().parent / "cookies.txt", Path("./cookies.txt")):
        if cand.is_file():
            return ["--cookies", str(cand.resolve())]
    return []

def preparar_directorios():
    TEMP_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)

def limpiar_ruido_subtitulos(texto: str) -> str:
    """
    Elimina etiquetas entre corchetes o paréntesis como [Música], [Risas], [__], [Inaudible],
    notas musicales (♪) y guiones bajos de censura/ininteligible.
    """
    if not texto:
        return ""
    # Eliminar todo lo que esté entre [ ] o ( )
    limpio = re.sub(r"\[.*?\]", " ", texto)
    limpio = re.sub(r"\(.*?\)", " ", limpio)
    # Eliminar símbolos musicales y líneas de guiones bajos
    limpio = re.sub(r"[♪♫]+", " ", limpio)
    limpio = re.sub(r"_+", " ", limpio)
    # Limpiar espacios múltiples
    limpio = re.sub(r"\s+", " ", limpio).strip()
    return limpio

def leer_wav_float32(ruta_wav: str) -> np.ndarray:
    with wave.open(ruta_wav, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        sampwidth = wf.getsampwidth()
    if sampwidth == 2:
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if sampwidth == 4:
        return np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    return (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0

def intentar_subtitulos_ytdlp_android(
    url: str,
    idioma: str = "es",
    minuto_inicio: int = 0,
    minuto_fin: int = 0
) -> dict | None:
    """Extrae subtítulos nativos de YouTube limpiando etiquetas [Música]/[__] y conservando el timestamp exacto."""
    print("[Módulo 1] Buscando subtítulos rápidos en YouTube...")
    patron_sub = str(TEMP_DIR / "sub_temp")
    for f in glob.glob(f"{patron_sub}*"):
        try:
            os.remove(f)
        except OSError:
            pass

    cookies_args = _args_cookies_ytdlp()
    intentos_sub = [
        [
            sys.executable, "-m", "yt_dlp",
            "--extractor-args", "youtube:player_client=android",
            *cookies_args,
            "--skip-download",
            "--write-auto-sub",
            "--write-sub",
            "--sub-lang", idioma,
            "--sub-format", "json3",
            "-o", patron_sub,
            url
        ],
        [
            sys.executable, "-m", "yt_dlp",
            *cookies_args,
            "--skip-download",
            "--write-auto-sub",
            "--write-sub",
            "--sub-lang", idioma,
            "--sub-format", "json3",
            "-o", patron_sub,
            url
        ],
    ]

    archivos_json3 = []
    for cmd in intentos_sub:
        try:
            subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=35
            )
        except Exception:
            continue
        archivos_json3 = glob.glob(f"{patron_sub}*.json3")
        if archivos_json3:
            break

    if not archivos_json3:
        return None

    try:
        with open(archivos_json3[0], "r", encoding="utf-8") as f:
            data = json.load(f)

        seg_ini_filtro = minuto_inicio * 60.0
        seg_fin_filtro = (minuto_fin * 60.0) if minuto_fin > minuto_inicio else float("inf")

        segments = []
        words = []
        eventos = data.get("events", [])

        for ev in eventos:
            if "segs" not in ev:
                continue
            t_start = ev.get("tStartMs", 0) / 1000.0
            d_dur = ev.get("dDurationMs", 2000) / 1000.0
            t_end = t_start + d_dur

            if t_end < seg_ini_filtro or t_start > seg_fin_filtro:
                continue

            palabras_evento = []
            texto_seg_bruto = ""

            for s in ev["segs"]:
                raw_utf8 = s.get("utf8", "")
                if not raw_utf8 or raw_utf8 == "\n":
                    continue
                texto_seg_bruto += raw_utf8 + " "
                w_limpia = limpiar_ruido_subtitulos(raw_utf8)
                if not w_limpia:
                    continue

                offset = s.get("tOffsetMs", 0) / 1000.0
                # Si un segmento trae varias palabras juntas sin offset individual, separarlas
                sub_tokens = w_limpia.split()
                for idx_t, tok in enumerate(sub_tokens):
                    w_ini = round(t_start + offset + (idx_t * 0.18), 2)
                    palabras_evento.append({"word": tok, "start": w_ini, "end": round(w_ini + 0.25, 2)})

            # Ajustar el end de cada palabra al inicio de la siguiente dentro del mismo evento
            for i in range(len(palabras_evento) - 1):
                if palabras_evento[i + 1]["start"] > palabras_evento[i]["start"]:
                    palabras_evento[i]["end"] = palabras_evento[i + 1]["start"]
                else:
                    palabras_evento[i + 1]["start"] = round(palabras_evento[i]["start"] + 0.16, 2)
                    palabras_evento[i]["end"] = palabras_evento[i + 1]["start"]

            words.extend(palabras_evento)

            texto_seg_limpio = limpiar_ruido_subtitulos(texto_seg_bruto)
            if texto_seg_limpio:
                segments.append({
                    "start": round(t_start, 2),
                    "end": round(min(t_end, t_start + 5.0), 2),
                    "text": texto_seg_limpio
                })

        if len(segments) > 10:
            print(f"      -> ¡Subtítulos limpios extraídos ({len(segments)} frases sin ruido de corchetes)!")
            return {
                "language": idioma,
                "rango_min": [minuto_inicio, minuto_fin],
                "segments": segments,
                "words": words
            }
    except Exception:
        pass
    return None

def obtener_audio_wav(source: str, minuto_inicio: int = 0, minuto_fin: int = 0) -> Path:
    """Descarga o extrae únicamente el rango de minutos solicitado en WAV 16kHz mono."""
    wav_out = TEMP_DIR / "audio_ready.wav"
    if wav_out.exists():
        try:
            os.remove(wav_out)
        except OSError:
            pass

    for f in glob.glob(str(TEMP_DIR / "raw_input.*")):
        try:
            os.remove(f)
        except OSError:
            pass

    seg_ini = max(0, int(minuto_inicio * 60))
    seg_fin = int(minuto_fin * 60) if minuto_fin > minuto_inicio else 0
    recorte_en_ffmpeg = False

    if source.startswith("http://") or source.startswith("https://"):
        raw_path = str(TEMP_DIR / "raw_input.%(ext)s")
        cookies_args = _args_cookies_ytdlp()
        ultimo_stderr = ""

        def _limpiar_raw():
            for f in glob.glob(str(TEMP_DIR / "raw_input.*")):
                try:
                    os.remove(f)
                except OSError:
                    pass

        cmd_dl = [
            sys.executable, "-m", "yt_dlp",
            *cookies_args,
            "-f", "ba[ext=m4a]/ba/b",
            "--ffmpeg-location", FFMPEG_EXE,
            "--no-playlist",
        ]
        if seg_ini > 0 or seg_fin > 0:
            fin_str = str(seg_fin) if seg_fin > 0 else "inf"
            print(f"[Módulo 1] Descargando audio del minuto {minuto_inicio} al {minuto_fin if seg_fin > 0 else 'final'}...")
            cmd_dl.extend([
                "--download-sections", f"*{seg_ini}-{fin_str}",
                "--force-keyframes-at-cuts"
            ])
        else:
            print("[Módulo 1] Descargando pista de audio completa...")

        cmd_dl.extend(["-o", raw_path, source])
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

        descargados = glob.glob(str(TEMP_DIR / "raw_input.*"))
        if res_dl.returncode != 0 or not descargados:
            fallbacks = [
                (
                    "clientes por defecto (descarga completa)",
                    [
                        sys.executable, "-m", "yt_dlp",
                        *cookies_args,
                        "-f", "ba[ext=m4a]/ba/b",
                        "--ffmpeg-location", FFMPEG_EXE,
                        "--no-playlist",
                        "-o", raw_path,
                        source
                    ]
                ),
                (
                    "tv_samsung,web_embedded (descarga completa)",
                    [
                        sys.executable, "-m", "yt_dlp",
                        "--extractor-args", "youtube:player_client=tv_samsung,web_embedded",
                        *cookies_args,
                        "-f", "ba[ext=m4a]/ba/b",
                        "--ffmpeg-location", FFMPEG_EXE,
                        "--no-playlist",
                        "-o", raw_path,
                        source
                    ]
                ),
            ]
            for nombre_fb, cmd_fb in fallbacks:
                _limpiar_raw()
                print(f"[Módulo 1] Reintentando descarga de audio con {nombre_fb}...")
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
                descargados = glob.glob(str(TEMP_DIR / "raw_input.*"))
                if res_fb.returncode == 0 and descargados:
                    recorte_en_ffmpeg = True
                    break

        if not descargados:
            detalle = (ultimo_stderr or "").strip()[-600:]
            raise RuntimeError(
                f"No se pudo descargar el audio del stream con yt-dlp. Detalle stderr:\n{detalle or '(sin salida en stderr)'}"
            )
        archivo_fuente = descargados[0]

        cmd_ff = [FFMPEG_EXE, "-y"]
        if recorte_en_ffmpeg and seg_ini > 0:
            cmd_ff.extend(["-ss", str(seg_ini)])
        cmd_ff.extend(["-i", archivo_fuente])
        if recorte_en_ffmpeg and seg_fin > seg_ini:
            cmd_ff.extend(["-t", str(seg_fin - seg_ini)])
        cmd_ff.extend(["-vn", "-ac", "1", "-ar", "16000", str(wav_out)])
        res_ff = subprocess.run(
            cmd_ff,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore"
        )
        if res_ff.returncode != 0:
            detalle_ff = (res_ff.stderr or "").strip()[-600:]
            raise RuntimeError(f"FFmpeg falló al convertir el audio a WAV:\n{detalle_ff}")
    else:
        print(f"[Módulo 1] Extrayendo rango de audio local (Minuto {minuto_inicio} a {minuto_fin})...")
        cmd_ff = [FFMPEG_EXE, "-y"]
        if seg_ini > 0:
            cmd_ff.extend(["-ss", str(seg_ini)])
        cmd_ff.extend(["-i", source])
        if seg_fin > seg_ini:
            cmd_ff.extend(["-t", str(seg_fin - seg_ini)])
        cmd_ff.extend(["-vn", "-ac", "1", "-ar", "16000", str(wav_out)])
        subprocess.run(cmd_ff, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    return wav_out

def transcribir_local_por_bloques(
    wav_path: Path,
    idioma: str = "es",
    minuto_inicio: int = 0,
    minuto_fin: int = 0
) -> dict:
    """Transcribe con Faster-Whisper filtrando alucinaciones o etiquetas entre corchetes."""
    model = obtener_modelo_whisper_ingesta()

    offset_base_segundos = float(minuto_inicio * 60.0)
    if minuto_fin > minuto_inicio:
        max_segundos_analizar = (minuto_fin - minuto_inicio) * 60
    else:
        max_segundos_analizar = 36000

    bloque_segundos = 600
    segments_totales = []
    words_totales = []
    offset_relativo = 0

    while offset_relativo < max_segundos_analizar:
        chunk_wav = TEMP_DIR / "chunk_temp.wav"
        dur_actual = min(bloque_segundos, max_segundos_analizar - offset_relativo)

        cmd_chunk = [
            FFMPEG_EXE, "-y",
            "-ss", str(offset_relativo),
            "-i", str(wav_path),
            "-t", str(dur_actual),
            "-c", "copy",
            str(chunk_wav)
        ]
        subprocess.run(cmd_chunk, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if not chunk_wav.exists() or chunk_wav.stat().st_size < 4000:
            break

        min_real_ini = int((offset_base_segundos + offset_relativo) // 60)
        min_real_fin = int((offset_base_segundos + offset_relativo + dur_actual) // 60)
        print(f"      -> Transcribiendo del minuto {min_real_ini} al {min_real_fin} del stream...")

        segs, _ = model.transcribe(
            leer_wav_float32(str(chunk_wav)),
            language=idioma,
            word_timestamps=True,
            vad_filter=True
        )

        hubo_audio = False
        for s in segs:
            hubo_audio = True
            texto_limpio = limpiar_ruido_subtitulos(s.text)
            if not texto_limpio:
                continue

            s_ini = round(offset_base_segundos + offset_relativo + s.start, 2)
            s_fin = round(offset_base_segundos + offset_relativo + s.end, 2)
            segments_totales.append({
                "start": s_ini,
                "end": s_fin,
                "text": texto_limpio
            })
            if s.words:
                for w in s.words:
                    w_limpia = limpiar_ruido_subtitulos(w.word)
                    if not w_limpia:
                        continue
                    words_totales.append({
                        "word": w_limpia,
                        "start": round(offset_base_segundos + offset_relativo + w.start, 2),
                        "end": round(offset_base_segundos + offset_relativo + w.end, 2)
                    })

        if not hubo_audio and offset_relativo > 0:
            break

        offset_relativo += dur_actual

    return {
        "language": idioma,
        "rango_min": [minuto_inicio, minuto_fin],
        "segments": segments_totales,
        "words": words_totales
    }