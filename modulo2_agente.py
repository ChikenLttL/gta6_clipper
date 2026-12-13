import os
import re
import sys
import json
import time
import hashlib
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
if not API_KEY:
    print("ERROR: No se encontró GEMINI_API_KEY en tu archivo .env")
    sys.exit(1)

client = genai.Client(api_key=API_KEY)
DATA_DIR = Path("./data")
HISTORIAL_FILE = DATA_DIR / "historial_clips.json"

MODELOS_RESPALDO = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-2.5-pro",
]

_MODELOS_NO_DISPONIBLES: set[str] = set()
_ULTIMO_MODELO_OK: str | None = None

PALABRAS_COLGADAS = {
    "EL", "LA", "LOS", "LAS", "UN", "UNA", "UNOS", "UNAS",
    "DE", "DEL", "AL", "A", "EN", "CON", "POR", "PARA", "SIN",
    "QUE", "Y", "O", "NI", "PERO", "COMO", "CUANDO", "DONDE", "SI", "SU", "SUS", "MI", "HASTA"
}

PALABRAS_CLAVE_VIRAL = {
    "GTA", "VI", "6", "VICE", "LUCIA", "JASON", "ROCKSTAR", "TRAILER", "MAPA",
    "LOCURA", "BRUTAL", "INCREÍBLE", "MENTIRA", "IMPOSIBLE", "MIERDA", "HOSTIA",
    "DIOS", "WTF", "DINERO", "MILLONES", "POLICÍA", "MISION", "MISIÓN", "SECRETO"
}

class CorreccionPalabra(BaseModel):
    error: str = Field(description="Palabra mal escrita en la transcripción")
    correcto: str = Field(description="Corrección exacta (ej. GTA VI, Vice City, Lucia)")

class ClipCandidato(BaseModel):
    clip_id: int
    start_time: float = Field(description="Segundo exacto donde inicia la idea completa")
    end_time: float = Field(description="Segundo exacto DESPUÉS de que el streamer termina por completo su frase y remate (entre 25 y 58s de duración)")
    viral_score: int = Field(description="Puntuación de viralidad de 1 a 100")
    hook_pantalla: str = Field(description="Frase COMPLETA y con sentido de 4 a 7 palabras en MAYÚSCULAS para arriba del video. Si abre con ¿ o ¡, DEBE cerrar con ? o ! y NUNCA terminar en preposiciones sueltas")
    titulo_yt_fb: str = Field(description="Oración completa, atractiva y cerrada para el título de YouTube Shorts / Instagram / Facebook (máximo 55 caracteres, sin hashtags)")
    post_x: str = Field(description="Oración completa con gancho para X/Twitter o pie de foto (sin hashtags)")
    hashtags: str = Field(description="De 4 a 5 hashtags relevantes separados por espacio, cada uno empezando OBLIGATORIAMENTE con '#'. Incluye #NombreDelStreamer SOLO si el video es de un streamer")
    correcciones: list[CorreccionPalabra] = Field(default_factory=list)

class PlanDeClips(BaseModel):
    clips: list[ClipCandidato]

class SugerenciaClipManual(BaseModel):
    hook_pantalla: str = Field(description="Frase corta y completa de 4 a 7 palabras en MAYÚSCULAS para arriba del video. Sin terminar en preposiciones sueltas")
    post_x: str = Field(description="Pie de foto o descripción natural y atractiva acorde al contenido del clip (máximo 140 caracteres, sin hashtags)")
    hashtags: str = Field(description="De 4 a 5 hashtags relevantes separados por espacio empezando con '#'. Incluye #NombreDelStreamer SOLO si es un clip de streamer")

class SugerenciaVideoPartes(BaseModel):
    titulo_base: str = Field(description="Título corto, llamativo y limpio (máximo 48 caracteres) para acompañar a 'Parte 1 | ...', 'Parte 2 | ...'. NO escribas 'Parte 1' dentro de este campo")
    post_x: str = Field(description="Pie de foto base atractivo para la serie de partes (máximo 130 caracteres, sin hashtags)")
    hashtags: str = Field(description="De 4 a 5 hashtags relevantes separados por espacio empezando con '#'. Incluye #NombreDelStreamer SOLO si el video es de un streamer")

def _limpiar_tag_streamer(nombre_streamer: str) -> str:
    if not nombre_streamer:
        return ""
    limpio = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", nombre_streamer.strip())
    return f"#{limpio}" if limpio else ""

def _regla_prompt_hashtags(nombre_streamer: str = "") -> str:
    tag_s = _limpiar_tag_streamer(nombre_streamer)
    if tag_s:
        return (
            f"De 4 a 5 hashtags en total separados por espacio. CADA UNO DEBE EMPEZAR CON '#'. "
            f"Este video corresponde al streamer '{nombre_streamer.strip()}', así que INCLUYE obligatoriamente '{tag_s}' "
            f"dentro de los 4 a 5 hashtags (sin pasarte de 5 en total)."
        )
    return (
        "De 4 a 5 hashtags en total separados por espacio. CADA UNO DEBE EMPEZAR CON '#'. "
        "Incluye un hashtag con el #NombreDelStreamer (sin espacios) ÚNICAMENTE si el contenido corresponde claramente a un streamer. "
        "Si es un video general, tráiler, noticia o no hay streamer identificado, NO inventes ni fuerces ningún hashtag de streamer."
    )

def _llamar_gemini_con_respaldo(contents: list[str], response_schema, temperature: float = 0.35):
    global _ULTIMO_MODELO_OK
    respuesta = None
    ultimo_error = None

    for ronda in range(2):
        orden_modelos = []
        if _ULTIMO_MODELO_OK and _ULTIMO_MODELO_OK not in _MODELOS_NO_DISPONIBLES:
            orden_modelos.append(_ULTIMO_MODELO_OK)
        for m in MODELOS_RESPALDO:
            if m not in _MODELOS_NO_DISPONIBLES and m not in orden_modelos:
                orden_modelos.append(m)

        if not orden_modelos:
            break

        for idx, modelo_actual in enumerate(orden_modelos):
            try:
                print(f"[Módulo 2] Ronda {ronda+1} - Intento {idx+1}/{len(orden_modelos)}: Consultando '{modelo_actual}'...")
                respuesta = client.models.generate_content(
                    model=modelo_actual,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=response_schema,
                        temperature=temperature,
                    ),
                )
                if respuesta and respuesta.text:
                    _ULTIMO_MODELO_OK = modelo_actual
                    print(f"      -> ¡Respuesta exitosa recibida desde '{modelo_actual}'!")
                    return respuesta, None
            except Exception as e:
                ultimo_error = e
                msg_err = str(e)
                if "404" in msg_err or "NOT_FOUND" in msg_err:
                    _MODELOS_NO_DISPONIBLES.add(modelo_actual)
                    if _ULTIMO_MODELO_OK == modelo_actual:
                        _ULTIMO_MODELO_OK = None
                    print(f"      [Aviso] '{modelo_actual}' no disponible en esta cuenta (404). Recordado y saltando inmediato...")
                    continue
                espera = 1.5 + (ronda * 2.5)
                print(f"      [Aviso] '{modelo_actual}' saturado ({e}). Probando siguiente en {espera}s...")
                time.sleep(espera)
        if respuesta and respuesta.text:
            break

    return None, ultimo_error

def normalizar_hashtags(texto_hashtags: str, nombre_streamer: str = "") -> str:
    """
    Garantiza que TODAS las palabras del campo hashtags lleven su símbolo '#' delante,
    sin duplicados y con un máximo de 5 tags (4–5 tags recomendados).
    Si se especifica nombre_streamer, asegura que su #NombreDelStreamer esté incluido.
    """
    tag_streamer = _limpiar_tag_streamer(nombre_streamer)
    base_defecto = ["#GTA6", "#GTAVI", "#ChikenClips", "#Gaming", "#Shorts"]

    tags_limpios = []
    vistos = set()

    if texto_hashtags and texto_hashtags.strip():
        tokens = re.split(r"[\s,]+", texto_hashtags.strip())
        for tok in tokens:
            limpio = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", tok)
            if not limpio:
                continue
            tag = f"#{limpio}"
            clave = tag.lower()
            if clave not in vistos:
                vistos.add(clave)
                tags_limpios.append(tag)

    if not tags_limpios:
        for tag in base_defecto:
            tags_limpios.append(tag)
            vistos.add(tag.lower())

    if tag_streamer and tag_streamer.lower() not in vistos:
        if len(tags_limpios) >= 5:
            tags_limpios = [tag_streamer] + tags_limpios[:4]
        else:
            tags_limpios.insert(0, tag_streamer)

    return " ".join(tags_limpios[:5])

def saneamiento_gramatical_titulo(texto: str, es_mayuscula: bool = False) -> str:
    if not texto:
        return ""
    t = re.sub(r"\s+", " ", texto).strip()
    t = t.rstrip(",;:-—")

    cierre_final = ""
    if t.endswith(("?", "!", ".")):
        cierre_final = t[-1]
        t_cuerpo = t[:-1].strip()
    else:
        t_cuerpo = t

    palabras = t_cuerpo.split()
    while len(palabras) > 3:
        ultima_limpia = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", palabras[-1]).upper()
        if ultima_limpia in PALABRAS_COLGADAS:
            palabras.pop()
        else:
            break

    t_reconstruido = " ".join(palabras)

    if ("¿" in t_reconstruido or t.startswith("¿")) and cierre_final != "?":
        cierre_final = "?"
    elif ("¡" in t_reconstruido or t.startswith("¡")) and cierre_final != "!":
        cierre_final = "!"

    resultado = f"{t_reconstruido}{cierre_final}".strip()
    return resultado.upper() if es_mayuscula else resultado

def ajustar_fin_a_cierre_de_segmento(start: float, end: float, segments: list[dict]) -> float:
    nuevo_end = float(end)
    for idx, seg in enumerate(segments):
        s_ini = float(seg.get("start", 0))
        s_fin = float(seg.get("end", 0))
        texto_s = str(seg.get("text", "")).strip()

        if s_ini < nuevo_end <= s_fin:
            nuevo_end = s_fin
            if idx + 1 < len(segments) and not texto_s.endswith((".", "?", "!", "…")):
                sig = segments[idx + 1]
                pausa_sig = float(sig.get("start", 0)) - s_fin
                if pausa_sig < 0.45 and (float(sig.get("end", 0)) - start) <= 62.0:
                    nuevo_end = float(sig.get("end", 0))
            break

    return round(nuevo_end + 0.5, 2)

def obtener_vod_key(source: str) -> str:
    limpio = source.strip().lower()
    return hashlib.md5(limpio.encode("utf-8")).hexdigest()[:12]

def cargar_historial(source: str) -> list[list[float]]:
    if not HISTORIAL_FILE.exists():
        return []
    try:
        with open(HISTORIAL_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get(obtener_vod_key(source), [])
    except Exception:
        return []

def registrar_en_historial(source: str, nuevos_rangos: list[list[float]]):
    DATA_DIR.mkdir(exist_ok=True)
    data = {}
    if HISTORIAL_FILE.exists():
        try:
            with open(HISTORIAL_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    key = obtener_vod_key(source)
    existentes = data.get(key, [])
    existentes.extend(nuevos_rangos)
    data[key] = existentes
    with open(HISTORIAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def limpiar_historial_vod(source: str):
    if not HISTORIAL_FILE.exists():
        return
    try:
        with open(HISTORIAL_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        key = obtener_vod_key(source)
        if key in data:
            del data[key]
            with open(HISTORIAL_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def se_solapa_con_usados(ini: float, fin: float, usados: list[list[float]], margen: float = 8.0) -> bool:
    for u_ini, u_fin in usados:
        if ini < (u_fin - margen) and fin > (u_ini + margen):
            return True
    return False

def generar_plan_respaldo_local(
    segmentos_disponibles: list[dict],
    cantidad_clips: int,
    usados: list[list[float]],
    nombre_streamer: str = ""
) -> list[dict]:
    print("      -> [Modo Respaldo Local] Seleccionando mejores momentos por densidad de energía verbal o mencion de Puffco...")
    ventanas_candidatas = []
    n = len(segmentos_disponibles)

    for i in range(n):
        ini = float(segmentos_disponibles[i]["start"])
        if se_solapa_con_usados(ini, ini + 36.0, usados):
            continue

        fin = ini
        textos_ventana = []
        puntaje = 78

        for j in range(i, n):
            s_fin = float(segmentos_disponibles[j]["end"])
            if s_fin - ini > 44.0:
                break
            fin = s_fin
            txt = str(segmentos_disponibles[j].get("text", "")).strip()
            textos_ventana.append(txt)
            if "!" in txt or "?" in txt:
                puntaje += 3
            palabras_up = {re.sub(r"[^\w]", "", w).upper() for w in txt.split()}
            puntaje += len(palabras_up.intersection(PALABRAS_CLAVE_VIRAL)) * 2

        dur = fin - ini
        if 26.0 <= dur <= 55.0 and textos_ventana:
            frase_base = max(textos_ventana[:4], key=len)
            palabras_h = [w for w in frase_base.split() if len(w) > 2][:6]
            hook_auto = saneamiento_gramatical_titulo(" ".join(palabras_h) or "¡MOMENTO CLAVE EN DIRECTO!", es_mayuscula=True)
            if not hook_auto.endswith(("!", "?")):
                hook_auto = f"¡{hook_auto}!"

            ventanas_candidatas.append({
                "start_time": round(ini, 2),
                "end_time": round(fin, 2),
                "viral_score": min(98, puntaje),
                "hook_pantalla": hook_auto,
                "titulo_yt_fb": saneamiento_gramatical_titulo(f"{frase_base[:50]}", es_mayuscula=False),
                "post_x": saneamiento_gramatical_titulo(f"Mira este momento del directo: {frase_base[:55]}", es_mayuscula=False),
                "hashtags": normalizar_hashtags("#GTA6 #GTAVI #Gaming #Clips", nombre_streamer=nombre_streamer),
                "correcciones": []
            })

    ventanas_candidatas.sort(key=lambda x: x["viral_score"], reverse=True)
    elegidos = []
    rangos_temp = list(usados)

    for cand in ventanas_candidatas:
        if len(elegidos) >= cantidad_clips:
            break
        if not se_solapa_con_usados(cand["start_time"], cand["end_time"], rangos_temp, margen=15.0):
            cand["clip_id"] = len(elegidos) + 1
            elegidos.append(cand)
            rangos_temp.append([cand["start_time"], cand["end_time"]])

    return elegidos

def sugerir_copy_clip_manual(
    texto_tramo: str,
    titulo_usuario: str = "",
    nombre_streamer: str = "",
    idioma: str = "es"
) -> dict:
    """
    Sugiere Hook en pantalla, pie de foto (post_x) y 4–5 hashtags editables
    a partir del texto hablado del tramo manual y el título elegido por el usuario.
    """
    regla_tags = _regla_prompt_hashtags(nombre_streamer)
    contexto_tramo = (texto_tramo or "").strip()[:12000]
    titulo_ref = (titulo_usuario or "").strip()

    prompt_manual = f"""
    Eres el editor de redes de 'ChikenClips'. El usuario seleccionó manualmente un clip y necesita sugerencias editables de:
    1. 'hook_pantalla': Frase corta, llamativa y COMPLETA de 4 a 7 palabras en MAYÚSCULAS para la parte superior del video. Prohibido terminar en preposiciones sueltas.
    2. 'post_x': Pie de foto / descripción natural y atractiva acorde a lo que sucede en el clip (máximo 140 caracteres, SIN hashtags adentro).
    3. 'hashtags': {regla_tags}

    Idioma de referencia del audio: '{idioma}'.
    Si el audio está vacío o es muy corto, apóyate principalmente en el título indicado por el usuario.
    """

    contenido_usuario = (
        f"TÍTULO DEL USUARIO: {titulo_ref or '(Sin título aún)'}\n"
        f"STREAMER INDICADO: {nombre_streamer.strip() or '(Ninguno especificado)'}\n"
        f"CONTENIDO HABLADO DEL TRAMO:\n{contexto_tramo or '(Sin transcripción disponible)'}"
    )

    respuesta, _ = _llamar_gemini_con_respaldo(
        contents=[contenido_usuario, prompt_manual],
        response_schema=SugerenciaClipManual,
        temperature=0.45
    )

    if respuesta and respuesta.text:
        try:
            datos = json.loads(respuesta.text)
            return {
                "hook_pantalla": saneamiento_gramatical_titulo(datos.get("hook_pantalla", ""), es_mayuscula=True),
                "post_x": saneamiento_gramatical_titulo(datos.get("post_x", ""), es_mayuscula=False),
                "hashtags": normalizar_hashtags(datos.get("hashtags", ""), nombre_streamer=nombre_streamer)
            }
        except Exception:
            pass

    # Respaldo local si la API no responde
    base_txt = titulo_ref or (contexto_tramo[:60] if contexto_tramo else "MOMENTO IMPERDIBLE DEL VIDEO")
    palabras_h = [w for w in base_txt.split() if len(w) > 1][:6]
    hook_fb = saneamiento_gramatical_titulo(" ".join(palabras_h), es_mayuscula=True)
    post_fb = saneamiento_gramatical_titulo(titulo_ref or f"Mira este momento: {base_txt[:70]}", es_mayuscula=False)
    tags_fb = normalizar_hashtags("#GTA6 #Gaming #Clips #Shorts", nombre_streamer=nombre_streamer)
    return {
        "hook_pantalla": hook_fb,
        "post_x": post_fb,
        "hashtags": tags_fb
    }

def sugerir_titulo_video_partes(
    titulo_original: str,
    nombre_streamer: str = "",
    idioma: str = "es"
) -> dict:
    """
    Sugiere un título base corto (sin 'Parte X'), un pie de foto base y 4–5 hashtags
    para una serie de Video Completo por Partes.
    """
    regla_tags = _regla_prompt_hashtags(nombre_streamer)
    regla_idioma_titulo = (
        "Como el video está en inglés ('en'), escribe 'titulo_base' en inglés natural y atractivo."
        if idioma == "en"
        else "Escribe 'titulo_base' en español natural y atractivo."
    )

    prompt_partes = f"""
    Eres el editor de redes de 'ChikenClips'. El usuario va a subir un video completo dividido en varias partes consecutivas para TikTok, Reels y Shorts.
    Genera:
    1. 'titulo_base': Título atractivo, claro y corto (máximo 48 caracteres) que irá al lado de 'Parte 1 | ...', 'Parte 2 | ...'. NO pongas 'Parte 1' ni números de parte adentro de este campo. {regla_idioma_titulo}
    2. 'post_x': Pie de foto base atractivo para la serie (máximo 130 caracteres, SIN hashtags adentro).
    3. 'hashtags': {regla_tags}
    """

    contenido = (
        f"TÍTULO ORIGINAL DEL VIDEO: {titulo_original.strip()}\n"
        f"STREAMER INDICADO: {nombre_streamer.strip() or '(Ninguno especificado)'}"
    )

    respuesta, _ = _llamar_gemini_con_respaldo(
        contents=[contenido, prompt_partes],
        response_schema=SugerenciaVideoPartes,
        temperature=0.45
    )

    if respuesta and respuesta.text:
        try:
            datos = json.loads(respuesta.text)
            tit = re.sub(r"^(parte|part)\s*\d+\s*[\|\-:]\s*", "", str(datos.get("titulo_base", "")).strip(), flags=re.IGNORECASE)
            tit_limpio = saneamiento_gramatical_titulo(tit or titulo_original[:48], es_mayuscula=False)
            return {
                "titulo_base": tit_limpio,
                "post_x": saneamiento_gramatical_titulo(datos.get("post_x", ""), es_mayuscula=False),
                "hashtags": normalizar_hashtags(datos.get("hashtags", ""), nombre_streamer=nombre_streamer)
            }
        except Exception:
            pass

    tit_fb = saneamiento_gramatical_titulo(titulo_original[:48], es_mayuscula=False)
    return {
        "titulo_base": tit_fb,
        "post_x": tit_fb,
        "hashtags": normalizar_hashtags("#GTA6 #Gaming #Clips #Shorts", nombre_streamer=nombre_streamer)
    }

def analizar_transcripcion(
    nombre_proyecto: str = "illojuan_gta",
    cantidad_clips: int = 5,
    minuto_inicio: int = 0,
    minuto_fin: int = 0,
    enfoque_usuario: str = "",
    nombre_streamer: str = "",
    idioma: str = "es"
) -> list[int]:
    archivo_entrada = DATA_DIR / f"{nombre_proyecto}_transcript.json"
    if not archivo_entrada.exists():
        print(f"ERROR: No existe {archivo_entrada}")
        sys.exit(1)

    with open(archivo_entrada, "r", encoding="utf-8") as f:
        data = json.load(f)

    source = data.get("source", nombre_proyecto)
    segments = data.get("segments", [])
    idioma_real = idioma or data.get("language", "es")
    usados = cargar_historial(source)

    seg_min = minuto_inicio * 60.0
    seg_max = (minuto_fin * 60.0) if minuto_fin > minuto_inicio else float("inf")

    lineas = []
    segmentos_rango = []
    for s in segments:
        ini = float(s["start"])
        fin = float(s["end"])
        if fin < seg_min or ini > seg_max:
            continue
        if not se_solapa_con_usados(ini, fin, usados):
            lineas.append(f"[{ini:.2f}s - {fin:.2f}s] {s['text']}")
            segmentos_rango.append(s)

    if not lineas:
        print("AVISO: No quedan segmentos nuevos sin usar en este rango de minutos.")
        return []

    texto_transcripcion = "\n".join(lineas)
    if len(texto_transcripcion) > 350000:
        texto_transcripcion = texto_transcripcion[:350000]

    bloque_enfoque = ""
    if enfoque_usuario and enfoque_usuario.strip():
        bloque_enfoque = f"""
    DIRECTIVA PRIORITARIA DE BÚSQUEDA DEL USUARIO:
    El usuario pidió buscar específicamente este tipo de momentos/temas: "{enfoque_usuario.strip()}".
    Prioriza estrictamente fragmentos que encajen con esa búsqueda. Solo si no hay suficientes momentos que coincidan exactamente, completa el cupo con los momentos más virales restantes.
    """

    regla_titulo_idioma = (
        "3. 'titulo_yt_fb': Oración completa, atractiva y bien cerrada EN INGLÉS (porque el video está en inglés), máximo 55 caracteres y SIN hashtags adentro."
        if idioma_real == "en"
        else "3. 'titulo_yt_fb': Oración completa, atractiva y bien cerrada (máximo 55 caracteres, SIN incluir hashtags adentro de este campo)."
    )

    regla_hashtags = _regla_prompt_hashtags(nombre_streamer)

    prompt_sistema = f"""
    Eres el director de contenido viral de 'ChikenClips' (canal de GTA VI, gaming y reacciones).
    Selecciona exactamente los {cantidad_clips} mejores momentos de esta transcripción para TikTok, Reels y Shorts.
    {bloque_enfoque}
    REGLAS OBLIGATORIAS DE CORTE, TÍTULOS Y HASHTAGS:
    1. PROHIBIDO CORTAR ANTES DE QUE TERMINE LA FRASE: El 'end_time' DEBE colocarse siempre DESPUÉS de que el hablante termine por completo su oración, remate, broma o reflexión. Duración entre 28 y 58 segundos.
    2. 'hook_pantalla' COMPLETO Y CERRADO: Frase completa de 4 a 7 palabras en MAYÚSCULAS. Prohibido terminar en preposiciones ('EN', 'LA', 'DE', 'QUE').
    {regla_titulo_idioma}
    4. 'hashtags': {regla_hashtags}
    """

    respuesta, ultimo_error = _llamar_gemini_con_respaldo(
        contents=[
            f"RANGO SOLICITADO: Minuto {minuto_inicio} a {minuto_fin if minuto_fin > 0 else 'Final'}.\n"
            f"STREAMER INDICADO: {nombre_streamer.strip() or '(No especificado)'}\n"
            f"TRANSCRIPCIÓN DISPONIBLE:\n{texto_transcripcion}",
            prompt_sistema
        ],
        response_schema=PlanDeClips,
        temperature=0.35
    )

    if respuesta and respuesta.text:
        plan_nuevo = json.loads(respuesta.text)
        clips_nuevos = plan_nuevo.get("clips", [])
    else:
        print(f"      [Aviso Crítico] API saturada ({ultimo_error}). Activando planificador local de emergencia...")
        clips_nuevos = generar_plan_respaldo_local(
            segmentos_rango, cantidad_clips, usados, nombre_streamer=nombre_streamer
        )

    archivo_plan = DATA_DIR / f"{nombre_proyecto}_clips_plan.json"
    clips_previos = []
    if archivo_plan.exists():
        try:
            with open(archivo_plan, "r", encoding="utf-8") as f:
                data_prev = json.load(f)
                clips_previos = data_prev.get("clips", [])
        except Exception:
            clips_previos = []

    # Reparar también cualquier clip previo guardado que tuviera hashtags sin '#'
    for cp_old in clips_previos:
        cp_old["hashtags"] = normalizar_hashtags(cp_old.get("hashtags", ""))

    max_id_previo = max([c.get("clip_id", 0) for c in clips_previos], default=0)
    nuevos_ids_generados = []
    nuevos_rangos_historial = []

    for i, c in enumerate(clips_nuevos):
        nuevo_id = max_id_previo + i + 1
        c["clip_id"] = nuevo_id
        c["source"] = source

        c["end_time"] = ajustar_fin_a_cierre_de_segmento(
            float(c["start_time"]), float(c["end_time"]), segments
        )

        c["hook_pantalla"] = saneamiento_gramatical_titulo(c.get("hook_pantalla", ""), es_mayuscula=True)
        c["titulo_yt_fb"] = saneamiento_gramatical_titulo(c.get("titulo_yt_fb", ""), es_mayuscula=False)
        c["post_x"] = saneamiento_gramatical_titulo(c.get("post_x", ""), es_mayuscula=False)
        c["hashtags"] = normalizar_hashtags(c.get("hashtags", ""), nombre_streamer=nombre_streamer)

        clips_previos.append(c)
        nuevos_ids_generados.append(nuevo_id)
        nuevos_rangos_historial.append([float(c["start_time"]), float(c["end_time"])])

    registrar_en_historial(source, nuevos_rangos_historial)

    salida_final = {
        "project_name": nombre_proyecto,
        "source": source,
        "clips": clips_previos
    }

    with open(archivo_plan, "w", encoding="utf-8") as f:
        json.dump(salida_final, f, ensure_ascii=False, indent=2)

    return nuevos_ids_generados

if __name__ == "__main__":
    p_name = sys.argv[1] if len(sys.argv) > 1 else "illojuan_gta"
    cant = int(sys.argv[2]) if len(sys.argv[2:]) > 0 else 5
    analizar_transcripcion(nombre_proyecto=p_name, cantidad_clips=cant)