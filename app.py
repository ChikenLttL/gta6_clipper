import os
import re
import sys
import time
import json
import glob
import ctypes
import random
import importlib
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
import streamlit as st

from modulo1_ingesta1 import (
    preparar_directorios,
    intentar_subtitulos_ytdlp_android,
    obtener_audio_wav,
    transcribir_local_por_bloques,
    TEMP_DIR,
    OUTPUT_DIR,
)
from modulo2_agente import (
    analizar_transcripcion,
    sugerir_copy_clip_manual,
    sugerir_titulo_video_partes,
    cargar_historial,
    limpiar_historial_vod,
    normalizar_hashtags,
)
from modulo3_editor import (
    producir_clips,
    OUTPUT_BASE,
    TEMP_VID_DIR,
    WATERMARK_FILE,
    procesar_y_guardar_logo_watermark,
    obtener_info_video,
    descargar_video_completo_cache,
)
from modulo4_publicador import reparar_hashtags_en_titulo_completo
import modulo5_memes_noticias
from modulo5_memes_noticias import (
    BANDEJA_POSTS_FILE,
    COLA_PROG_MEMES_FILE,
    ESTADO_COLA_MEMES_FILE,
    PUBLICADOS_MEMES_FILE,
    PID_MEMES_FILE,
    POSTS_OUT_DIR,
)
import modulo6_memes_video
from modulo6_memes_video import (
    BANDEJA_VMEMES_FILE,
    COLA_PROG_VMEMES_FILE,
    ESTADO_COLA_VMEMES_FILE,
    PUBLICADOS_VMEMES_FILE,
    PID_VMEMES_FILE,
    VID_MEMES_OUT_DIR,
)
from modulo8_tiktok_studio import (
    COLA_TIKTOK_FILE,
    PROGRAMADOS_TIKTOK_FILE,
    ESTADO_TIKTOK_FILE,
)

ESTADO_COLA_FILE = OUTPUT_DIR / "estado_cola.json"
COLA_JSON_FILE = OUTPUT_DIR / "cola_publicacion.json"
PUBLICADOS_FILE = OUTPUT_DIR / "clips_publicados.json"
CUSTOM_CLIPS_FILE = OUTPUT_DIR / "clips_propios.json"
ULTIMA_TANDA_FILE = OUTPUT_DIR / "ultima_tanda.json"
METRICAS_FILE = OUTPUT_DIR / "metricas_redes.json"
PID_FILE = OUTPUT_DIR / "publicador.pid"
CONFIG_SESION_FILE = OUTPUT_DIR / "config_sesion.json"

FLAGS_SUBPROCESO = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0

st.set_page_config(page_title="ChikenClips Auto-Factory", page_icon="🎬", layout="wide")

st.markdown(
    """
    <style>
    div[data-testid="stVideo"] video {
        max-height: 330px !important;
        width: auto !important;
        margin: 0 auto !important;
        display: block !important;
        border-radius: 10px !important;
        background-color: #0e1117 !important;
    }
    div[data-testid="stImage"] img {
        max-height: 350px !important;
        width: auto !important;
        margin: 0 auto !important;
        display: block !important;
        border-radius: 10px !important;
    }
    div[data-testid="stVerticalBlockBorderWrapper"] button {
        padding-top: 0.25rem !important;
        padding-bottom: 0.25rem !important;
        font-size: 0.86rem !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

def cargar_json_seguro(ruta: Path, defecto):
    if not ruta.exists():
        return defecto
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto

def guardar_json_seguro(ruta: Path, datos):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)

def parsear_tiempo_a_segundos(texto_tiempo: str) -> float | None:
    """
    Acepta estrictamente 'MM:SS' (ej. 00:00, 14:30) para videos cortos
    o 'H:MM:SS' (ej. 1:00:00, 1:25:10) para streams largos.
    """
    if not texto_tiempo or not texto_tiempo.strip():
        return None
    partes = texto_tiempo.strip().split(":")
    if len(partes) not in (2, 3):
        return None
    try:
        nums = [int(p) for p in partes]
    except ValueError:
        return None
    if any(n < 0 for n in nums):
        return None
    if len(nums) == 2:
        minutos, segs = nums
        if segs >= 60:
            return None
        return float(minutos * 60 + segs)
    horas, minutos, segs = nums
    if minutos >= 60 or segs >= 60:
        return None
    return float(horas * 3600 + minutos * 60 + segs)

def formatear_segundos_a_reloj(segundos: float) -> str:
    s_tot = max(0, int(round(segundos)))
    h = s_tot // 3600
    m = (s_tot % 3600) // 60
    s = s_tot % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

def calcular_tramos_por_partes(
    duracion_total: float,
    modo_division: str,
    duracion_parte_seg: float,
    cantidad_partes: int,
    solapamiento_seg: float,
    inicio_seg: float = 0.0,
    fin_seg: float = 0.0
) -> list[tuple[float, float]]:
    if duracion_total <= 0:
        return []
    ini_real = max(0.0, min(inicio_seg, duracion_total))
    fin_real = min(duracion_total, fin_seg) if fin_seg > ini_real else duracion_total
    tramo_total = fin_real - ini_real
    if tramo_total <= 2.0:
        return []

    solap = max(0.0, min(2.0, float(solapamiento_seg)))
    partes = []

    if modo_division == "cantidad":
        n_partes = max(1, int(cantidad_partes))
        paso = tramo_total / n_partes
        for i in range(n_partes):
            t_ini = ini_real + (i * paso)
            if i > 0:
                t_ini = max(ini_real, t_ini - solap)
            t_fin = fin_real if i == n_partes - 1 else min(fin_real, ini_real + ((i + 1) * paso))
            partes.append((round(t_ini, 2), round(t_fin, 2)))
    else:
        paso = max(10.0, float(duracion_parte_seg))
        cursor = ini_real
        while cursor < fin_real:
            t_ini = cursor if not partes else max(ini_real, cursor - solap)
            t_fin = min(fin_real, cursor + paso)
            restante = fin_real - t_fin
            if 0 < restante < min(25.0, paso * 0.35):
                t_fin = fin_real
            partes.append((round(t_ini, 2), round(t_fin, 2)))
            if t_fin >= fin_real:
                break
            cursor = t_fin

    return partes

def combinar_hashtags_con_parte(tags_base: str, num_parte: int, incluir_tag_parte: bool) -> str:
    tags_limpios = normalizar_hashtags(tags_base)
    if not incluir_tag_parte:
        return tags_limpios
    lista = tags_limpios.split()
    tag_p = f"#Parte{num_parte}"
    lista = [t for t in lista if t.lower() != tag_p.lower()]
    if len(lista) >= 5:
        lista = lista[:4] + [tag_p]
    else:
        lista.append(tag_p)
    return " ".join(lista[:5])

def obtener_texto_tramo_manual(
    source_clean: str,
    nombre_proyecto: str,
    idioma: str,
    start_seg: float,
    end_seg: float
) -> str:
    """
    Obtiene el texto hablado únicamente del tramo [start_seg, end_seg].
    Primero revisa si ya existe en _transcript.json; si no, extrae solo esos minutos.
    """
    archivo_trans = OUTPUT_DIR / f"{nombre_proyecto}_transcript.json"
    segmentos_fuente = []

    if archivo_trans.exists():
        prev_t = cargar_json_seguro(archivo_trans, {})
        if prev_t.get("source") == source_clean:
            for s in prev_t.get("segments", []):
                if float(s.get("end", 0)) >= start_seg and float(s.get("start", 0)) <= end_seg:
                    segmentos_fuente.append(s)

    if not segmentos_fuente:
        preparar_directorios()
        min_ini = max(0, int(start_seg // 60))
        min_fin = int(end_seg // 60) + 1
        res_tramo = None
        if source_clean.startswith("http"):
            res_tramo = intentar_subtitulos_ytdlp_android(
                source_clean, idioma=idioma, minuto_inicio=min_ini, minuto_fin=min_fin
            )
        if not res_tramo:
            wav_tramo = obtener_audio_wav(source_clean, minuto_inicio=min_ini, minuto_fin=min_fin)
            res_tramo = transcribir_local_por_bloques(
                wav_tramo, idioma=idioma, minuto_inicio=min_ini, minuto_fin=min_fin
            )
        if res_tramo:
            for s in res_tramo.get("segments", []):
                if float(s.get("end", 0)) >= start_seg and float(s.get("start", 0)) <= end_seg:
                    segmentos_fuente.append(s)

    lineas = [str(s.get("text", "")).strip() for s in segmentos_fuente if str(s.get("text", "")).strip()]
    return " ".join(lineas)

def asegurar_transcript_minimo(nombre_proyecto: str, source_clean: str, idioma: str):
    archivo_trans = OUTPUT_DIR / f"{nombre_proyecto}_transcript.json"
    if not archivo_trans.exists():
        guardar_json_seguro(archivo_trans, {
            "source": source_clean,
            "project_name": nombre_proyecto,
            "language": idioma,
            "rango_min": [0, 0],
            "segments": [],
            "words": []
        })

def reparar_cola_y_planes_existentes():
    for plan_file in OUTPUT_DIR.glob("*_clips_plan.json"):
        datos_p = cargar_json_seguro(plan_file, {})
        modificado = False
        for c in datos_p.get("clips", []):
            tags_orig = c.get("hashtags", "")
            tags_norm = normalizar_hashtags(tags_orig)
            if tags_orig != tags_norm:
                c["hashtags"] = tags_norm
                modificado = True
        if modificado:
            guardar_json_seguro(plan_file, datos_p)

    if COLA_JSON_FILE.exists():
        datos_c = cargar_json_seguro(COLA_JSON_FILE, {})
        mod_cola = False
        for c_item in datos_c.get("clips", []):
            t_orig = c_item.get("titulo_yt_fb", "")
            t_rep = reparar_hashtags_en_titulo_completo(t_orig)
            if t_orig != t_rep:
                c_item["titulo_yt_fb"] = t_rep
                mod_cola = True
        if mod_cola:
            guardar_json_seguro(COLA_JSON_FILE, datos_c)

if not st.session_state.get("_init_reparacion_hecha"):
    reparar_cola_y_planes_existentes()
    st.session_state["_init_reparacion_hecha"] = True

def proceso_existe_windows(pid: int) -> bool:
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

def publicador_esta_corriendo() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        datos_pid = cargar_json_seguro(PID_FILE, {})
        pid = int(datos_pid.get("pid", 0))
        latido = float(datos_pid.get("heartbeat", 0))
        if pid <= 0 or (time.time() - latido) > 45:
            return False
        return proceso_existe_windows(pid)
    except Exception:
        return False

def asegurar_cola_activa_tras_apagon() -> bool:
    datos_cola = cargar_json_seguro(COLA_JSON_FILE, {})
    clips_en_cola = datos_cola.get("clips", [])
    if clips_en_cola and not publicador_esta_corriendo():
        subprocess.Popen(
            [sys.executable, "modulo4_publicador.py", "lote", str(COLA_JSON_FILE.resolve())],
            creationflags=FLAGS_SUBPROCESO
        )
        return True
    return False

def publicador_memes_esta_corriendo() -> bool:
    if not PID_MEMES_FILE.exists():
        return False
    try:
        datos_pid = cargar_json_seguro(PID_MEMES_FILE, {})
        pid = int(datos_pid.get("pid", 0))
        latido = float(datos_pid.get("heartbeat", 0))
        if pid <= 0 or (time.time() - latido) > 45:
            return False
        return proceso_existe_windows(pid)
    except Exception:
        return False

def asegurar_cola_memes_activa() -> bool:
    datos_cola_m = cargar_json_seguro(COLA_PROG_MEMES_FILE, {})
    memes_en_cola = datos_cola_m.get("memes", [])
    if memes_en_cola and not publicador_memes_esta_corriendo():
        subprocess.Popen(
            [sys.executable, "modulo5_memes_noticias.py", "lote_img", str(COLA_PROG_MEMES_FILE.resolve())],
            creationflags=FLAGS_SUBPROCESO
        )
        return True
    return False

se_reactivo_cola = False
se_reactivo_memes = False
if not st.session_state.get("_init_colas_verificadas"):
    se_reactivo_cola = asegurar_cola_activa_tras_apagon()
    se_reactivo_memes = asegurar_cola_memes_activa()
    st.session_state["_init_colas_verificadas"] = True

cfg_mem = cargar_json_seguro(CONFIG_SESION_FILE, {
    "nombre_proyecto": "illojuan_gta",
    "nombre_streamer": "",
    "enfoque_ia": "",
    "source_input": "",
    "minuto_inicio": 20,
    "minuto_fin": 85,
    "cantidad_clips": 5,
    "modo_camara_label": "Central (Blur)",
    "horarios_str": "08:00, 12:15, 12:45, 16:00, 20:00, 20:30",
    "horarios_memes_str": "09:30, 11:30, 14:30, 17:30, 19:30, 21:30",
    "horarios_vmemes_str": "10:30, 13:30, 16:30, 19:00, 21:00"
})
if "_cfg_sesion_guardada" not in st.session_state:
    st.session_state["_cfg_sesion_guardada"] = dict(cfg_mem)

def guardar_config_sesion_si_cambio(nueva_cfg: dict):
    cfg_prev = st.session_state.get("_cfg_sesion_guardada")
    if nueva_cfg != cfg_prev:
        guardar_json_seguro(CONFIG_SESION_FILE, nueva_cfg)
        st.session_state["_cfg_sesion_guardada"] = dict(nueva_cfg)
    cfg_mem.clear()
    cfg_mem.update(nueva_cfg)

def limpiar_cache_temporal() -> tuple[int, float]:
    """Limpia archivos residuales en temp_audio y temp_video sin tocar data/ ni clips_listos/."""
    eliminados = 0
    bytes_liberados = 0

    patrones_audio = ("audio_ready.wav", "raw_input.*", "chunk_temp.wav", "sub_temp*")
    if TEMP_DIR.exists():
        for pat in patrones_audio:
            for ruta_f in TEMP_DIR.glob(pat):
                if ruta_f.is_file():
                    try:
                        bytes_liberados += ruta_f.stat().st_size
                        os.remove(ruta_f)
                        eliminados += 1
                    except OSError:
                        pass

    patrones_video = ("dl_bruto_*", "dl_full_*", "sync_exact_*", "full_cache_*", "raw_clip_*", "subs_clip_*")
    if TEMP_VID_DIR.exists():
        for pat in patrones_video:
            for ruta_f in TEMP_VID_DIR.glob(pat):
                if ruta_f.is_file():
                    try:
                        bytes_liberados += ruta_f.stat().st_size
                        os.remove(ruta_f)
                        eliminados += 1
                    except OSError:
                        pass

    return eliminados, round(bytes_liberados / (1024 * 1024), 2)

def buscar_mp4_de_clip(proj: str, cid: int, score: int) -> Path | None:
    nombre_archivo = f"clip_{cid:02d}_score{score}.mp4"
    coincidencias = sorted(list(OUTPUT_BASE.glob(f"*/{proj}/{nombre_archivo}")), reverse=True)
    return coincidencias[0] if coincidencias else None

def eliminar_clips_permanentemente(lista_items_borrar: list[dict]):
    for item in lista_items_borrar:
        ruta_mp4 = Path(item["ruta_mp4"])
        proj = item.get("project", "")
        cid = item.get("clip_id")
        uid = item.get("uid", "")

        if ruta_mp4.exists():
            try:
                os.remove(ruta_mp4)
            except OSError:
                pass

        chk_key = f"pend_chk_{uid}"
        if chk_key in st.session_state:
            del st.session_state[chk_key]

        if proj == "manual":
            propios = cargar_json_seguro(CUSTOM_CLIPS_FILE, [])
            propios_filtrados = [cp for cp in propios if cp.get("uid") != uid]
            guardar_json_seguro(CUSTOM_CLIPS_FILE, propios_filtrados)
        else:
            plan_file = OUTPUT_DIR / f"{proj}_clips_plan.json"
            if plan_file.exists():
                datos_plan = cargar_json_seguro(plan_file, {})
                clips_restantes = [c for c in datos_plan.get("clips", []) if c.get("clip_id") != cid]
                datos_plan["clips"] = clips_restantes
                guardar_json_seguro(plan_file, datos_plan)

            ult = cargar_json_seguro(ULTIMA_TANDA_FILE, {})
            if ult.get("project") == proj and cid in ult.get("ids", []):
                ult["ids"] = [i for i in ult["ids"] if i != cid]
                guardar_json_seguro(ULTIMA_TANDA_FILE, ult)

def eliminar_memes_permanentemente(lista_ids_borrar: list[str]):
    bandeja = cargar_json_seguro(BANDEJA_POSTS_FILE, [])
    nuevos_bandeja = []
    for item in bandeja:
        pid = item.get("id", "")
        if pid in lista_ids_borrar:
            for k_path in ("ruta_jpg", "ruta_raw"):
                p = Path(item.get(k_path, ""))
                if p.exists():
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            chk_k = f"chk_img_{pid}"
            if chk_k in st.session_state:
                del st.session_state[chk_k]
        else:
            nuevos_bandeja.append(item)
    guardar_json_seguro(BANDEJA_POSTS_FILE, nuevos_bandeja)

def eliminar_vmemes_permanentemente(lista_ids_borrar: list[str]):
    bandeja = cargar_json_seguro(BANDEJA_VMEMES_FILE, [])
    nuevos_bandeja = []
    for item in bandeja:
        vid_id = item.get("id", "")
        if vid_id in lista_ids_borrar:
            p = Path(item.get("ruta_mp4", ""))
            if p.exists():
                try:
                    os.remove(p)
                except OSError:
                    pass
            chk_k = f"chk_vm_{vid_id}"
            if chk_k in st.session_state:
                del st.session_state[chk_k]
        else:
            nuevos_bandeja.append(item)
    guardar_json_seguro(BANDEJA_VMEMES_FILE, nuevos_bandeja)

HORAS_15_MIN = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]

def calcular_siguiente_horario_auto(
    cola_actual: list,
    min_minutos: int,
    max_minutos: int,
    historial_programados=None,
    multiplo_min: int = 5
) -> datetime:
    """
    Calcula el siguiente horario automático encadenado:
    - Toma la hora_programada futura más tardía combinando cola_actual + historial_programados
      (solo registros con hora_programada > datetime.now(); si no hay ninguno, parte de ahora).
    - Suma un intervalo aleatorio entre min_minutos y max_minutos.
    - Garantiza al menos +25 min desde ahora y redondea hacia arriba al múltiplo de multiplo_min (5 min).
    """
    ahora = datetime.now()
    base = ahora

    registros = list(cola_actual or [])
    if isinstance(historial_programados, dict):
        registros.extend(historial_programados.values())
    elif isinstance(historial_programados, (list, tuple, set)):
        registros.extend(historial_programados)

    for item in registros:
        if not isinstance(item, dict):
            continue
        hp = str(item.get("hora_programada", "") or "").strip()
        if not hp:
            continue
        try:
            dt_it = datetime.strptime(hp, "%Y-%m-%d %H:%M:%S")
            if dt_it > ahora and dt_it > base:
                base = dt_it
        except Exception:
            continue

    salto = random.randint(int(min_minutos), int(max_minutos))
    candidato = base + timedelta(minutes=salto)
    minimo_seguro = ahora + timedelta(minutes=25)
    if candidato < minimo_seguro:
        candidato = minimo_seguro

    if multiplo_min > 1:
        resto = candidato.minute % multiplo_min
        if resto != 0:
            candidato = candidato + timedelta(minutes=(multiplo_min - resto))

    return candidato.replace(second=0, microsecond=0)

def render_selector_fecha_hora_tarjeta(
    key_prefix: str,
    modo: str = "disponible",
    dt_inicial: datetime | None = None,
    texto_auto: str = "⏱️ Auto: +1h a 2h tras el último en cola",
    max_dias: int = 28
) -> tuple[bool, datetime | None, str]:
    """
    Widget reutilizable por tarjeta:
    - En modo 'disponible': checkbox '📅 Fijar fecha/hora manual' (False por defecto).
      Si es False muestra texto_auto y devuelve (False, None, "").
      Si es True despliega Fecha + Desplegable 15 min + Hora exacta opcional (HH:MM).
    - En modo 'cola': despliega directamente los 3 controles precargados con dt_inicial.
    """
    hoy = datetime.now().date()
    max_fecha = hoy + timedelta(days=max_dias)

    if modo == "disponible":
        usar_manual = st.checkbox("📅 Fijar fecha/hora manual", value=False, key=f"{key_prefix}_chk_man")
        if not usar_manual:
            st.caption(texto_auto)
            return False, None, ""
        dt_ref = dt_inicial or (datetime.now() + timedelta(minutes=35))
        resto = dt_ref.minute % 15
        if resto != 0:
            dt_ref = dt_ref + timedelta(minutes=(15 - resto))
        dt_ref = dt_ref.replace(second=0, microsecond=0)
        slot_def = dt_ref.strftime("%H:%M")
        idx_slot = HORAS_15_MIN.index(slot_def) if slot_def in HORAS_15_MIN else 0
        manual_def = ""
        fecha_def = max(hoy, min(max_fecha, dt_ref.date()))
    else:
        usar_manual = True
        dt_ref = dt_inicial or (datetime.now() + timedelta(minutes=35))
        slot_act = dt_ref.strftime("%H:%M")
        idx_slot = HORAS_15_MIN.index(slot_act) if slot_act in HORAS_15_MIN else 0
        manual_def = "" if slot_act in HORAS_15_MIN else slot_act
        fecha_def = max(hoy, min(max_fecha, dt_ref.date()))

    cf1, cf2 = st.columns(2)
    with cf1:
        fecha_sel = st.date_input(
            "📅 Fecha:",
            value=fecha_def,
            min_value=hoy,
            max_value=max_fecha,
            key=f"{key_prefix}_fecha"
        )
    with cf2:
        slot_sel = st.selectbox(
            "🕒 Hora (cada 15 min):",
            options=HORAS_15_MIN,
            index=idx_slot,
            key=f"{key_prefix}_slot"
        )

    hora_txt_man = st.text_input(
        "⌨️ O escribe hora exacta (HH:MM):",
        value=manual_def,
        placeholder="Opcional ej. 14:20",
        key=f"{key_prefix}_hman"
    )

    hora_elegida = (hora_txt_man or "").strip() or slot_sel
    m_h = re.match(r"^(\d{1,2}):(\d{2})$", hora_elegida)
    if not m_h:
        return True, None, "Formato de hora inválido. Usa HH:MM (ej. 14:20)."
    hh, mm = int(m_h.group(1)), int(m_h.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return True, None, "Hora fuera de rango (00:00 a 23:59)."

    dt_obj = datetime(fecha_sel.year, fecha_sel.month, fecha_sel.day, hh, mm, 0)
    ahora_v = datetime.now()
    if dt_obj < ahora_v + timedelta(minutes=20):
        return True, None, "La hora debe estar al menos 20 minutos en el futuro."
    if dt_obj > ahora_v + timedelta(days=max_dias):
        return True, None, f"La fecha supera el límite máximo de {max_dias} días."
    return True, dt_obj, ""

def calcular_fechas_de_subida(
    modo_prog: str,
    fecha_inicio_str: str,
    intervalo_min: int,
    lista_horas_str: list[str],
    cantidad_clips: int,
    horas_ya_ocupadas: set[str] | None = None
) -> list[str]:
    ocupadas = horas_ya_ocupadas or set()
    ahora = datetime.now()
    try:
        f_base = datetime.strptime(fecha_inicio_str, "%Y-%m-%d")
    except Exception:
        f_base = ahora

    fechas_str = []
    if modo_prog == "horarios_fijos" and lista_horas_str:
        ultimo_dt = f_base.replace(hour=0, minute=0, second=0, microsecond=0) if f_base.date() > ahora.date() else ahora
        idx_slot = 0
        while len(fechas_str) < cantidad_clips:
            hora_txt = lista_horas_str[idx_slot % len(lista_horas_str)].strip()
            try:
                partes = hora_txt.split(":")
                h = int(partes[0])
                m = int(partes[1]) if len(partes) > 1 else 0
            except Exception:
                h, m = 12, 0
            candidato = ultimo_dt.replace(hour=h, minute=m, second=0, microsecond=0)
            while candidato <= ultimo_dt or candidato <= ahora:
                candidato += timedelta(days=1)

            cand_str = candidato.strftime("%Y-%m-%d %H:%M:%S")
            if cand_str not in ocupadas:
                fechas_str.append(cand_str)
                ocupadas.add(cand_str)

            ultimo_dt = candidato + timedelta(minutes=1)
            idx_slot += 1
    else:
        if f_base.date() > ahora.date():
            base_dt = f_base.replace(hour=8, minute=0, second=0, microsecond=0)
        else:
            base_dt = ahora + timedelta(seconds=15)
        for i in range(cantidad_clips):
            turno_dt = base_dt + timedelta(minutes=i * intervalo_min)
            cand_str = turno_dt.strftime("%Y-%m-%d %H:%M:%S")
            while cand_str in ocupadas:
                turno_dt += timedelta(minutes=max(5, intervalo_min))
                cand_str = turno_dt.strftime("%Y-%m-%d %H:%M:%S")
            fechas_str.append(cand_str)
            ocupadas.add(cand_str)

    return fechas_str

def agregar_clips_a_cola_persistente(
    nuevos_clips: list[dict],
    modo_clave: str,
    fecha_str: str,
    intervalo_minutos: int,
    lista_horas: list[str]
):
    datos_actuales = cargar_json_seguro(COLA_JSON_FILE, {"redes": ["yt", "meta"], "clips": []})
    publicados_dict = cargar_json_seguro(PUBLICADOS_FILE, {})

    clips_previos = [
        c for c in datos_actuales.get("clips", [])
        if str(Path(c["ruta_mp4"]).resolve()) not in publicados_dict
    ]
    rutas_previas = {str(Path(c["ruta_mp4"]).resolve()) for c in clips_previos}
    horas_ocupadas = {c.get("hora_programada", "") for c in clips_previos if c.get("hora_programada")}

    clips_realmente_nuevos = [
        c for c in nuevos_clips
        if str(Path(c["ruta_mp4"]).resolve()) not in rutas_previas
    ]

    if modo_clave == "auto_aleatorio":
        for item_c in clips_realmente_nuevos:
            if not item_c.get("hora_programada"):
                dt_auto = calcular_siguiente_horario_auto(
                    clips_previos,
                    min_minutos=60,
                    max_minutos=120,
                    historial_programados=publicados_dict,
                    multiplo_min=5
                )
                item_c["hora_programada"] = dt_auto.strftime("%Y-%m-%d %H:%M:%S")
            item_c["titulo_yt_fb"] = reparar_hashtags_en_titulo_completo(item_c.get("titulo_yt_fb", ""))
            clips_previos.append(item_c)
    else:
        sin_hora = [c for c in clips_realmente_nuevos if not c.get("hora_programada")]
        fechas_nuevas = calcular_fechas_de_subida(
            modo_clave,
            fecha_str,
            intervalo_minutos,
            lista_horas,
            len(sin_hora),
            horas_ya_ocupadas=horas_ocupadas
        )
        it_fechas = iter(fechas_nuevas)
        for item_c in clips_realmente_nuevos:
            if not item_c.get("hora_programada"):
                item_c["hora_programada"] = next(it_fechas)
            item_c["titulo_yt_fb"] = reparar_hashtags_en_titulo_completo(item_c.get("titulo_yt_fb", ""))
            clips_previos.append(item_c)

    clips_previos.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    datos_unificados = {
        "modo_programacion": modo_clave,
        "fecha_inicio": fecha_str,
        "intervalo_minutos": intervalo_minutos,
        "horarios_fijos": lista_horas,
        "redes": ["yt", "meta"],
        "clips": clips_previos
    }
    guardar_json_seguro(COLA_JSON_FILE, datos_unificados)
    asegurar_cola_activa_tras_apagon()

def agregar_memes_a_cola_persistente(
    nuevos_memes: list[dict],
    modo_clave: str,
    fecha_str: str,
    intervalo_minutos: int,
    lista_horas: list[str]
):
    datos_actuales = cargar_json_seguro(COLA_PROG_MEMES_FILE, {"memes": []})
    publicados_m_dict = cargar_json_seguro(PUBLICADOS_MEMES_FILE, {})

    memes_previos = [
        m for m in datos_actuales.get("memes", [])
        if str(Path(m["ruta_jpg"]).resolve()) not in publicados_m_dict
    ]
    rutas_previas = {str(Path(m["ruta_jpg"]).resolve()) for m in memes_previos}
    horas_ocupadas = {m.get("hora_programada", "") for m in memes_previos if m.get("hora_programada")}

    memes_realmente_nuevos = [
        m for m in nuevos_memes
        if str(Path(m["ruta_jpg"]).resolve()) not in rutas_previas
    ]

    if modo_clave == "auto_aleatorio":
        for item_m in memes_realmente_nuevos:
            if not item_m.get("hora_programada"):
                dt_auto = calcular_siguiente_horario_auto(
                    memes_previos,
                    min_minutos=60,
                    max_minutos=120,
                    historial_programados=publicados_m_dict,
                    multiplo_min=5
                )
                item_m["hora_programada"] = dt_auto.strftime("%Y-%m-%d %H:%M:%S")
            item_m["caption_completo"] = reparar_hashtags_en_titulo_completo(item_m.get("caption_completo", ""))
            memes_previos.append(item_m)
    else:
        sin_hora = [m for m in memes_realmente_nuevos if not m.get("hora_programada")]
        fechas_nuevas = calcular_fechas_de_subida(
            modo_clave,
            fecha_str,
            intervalo_minutos,
            lista_horas,
            len(sin_hora),
            horas_ya_ocupadas=horas_ocupadas
        )
        it_fechas = iter(fechas_nuevas)
        for item_m in memes_realmente_nuevos:
            if not item_m.get("hora_programada"):
                item_m["hora_programada"] = next(it_fechas)
            item_m["caption_completo"] = reparar_hashtags_en_titulo_completo(item_m.get("caption_completo", ""))
            memes_previos.append(item_m)

    memes_previos.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    datos_unificados = {
        "modo_programacion": modo_clave,
        "fecha_inicio": fecha_str,
        "intervalo_minutos": intervalo_minutos,
        "horarios_fijos": lista_horas,
        "memes": memes_previos
    }
    guardar_json_seguro(COLA_PROG_MEMES_FILE, datos_unificados)
    asegurar_cola_memes_activa()

def agregar_vmemes_a_cola_persistente(
    nuevos_vmemes: list[dict],
    modo_clave: str,
    fecha_str: str,
    intervalo_minutos: int,
    lista_horas: list[str]
):
    datos_actuales = cargar_json_seguro(COLA_PROG_VMEMES_FILE, {"videos_meme": []})
    publicados_vm_dict = cargar_json_seguro(PUBLICADOS_VMEMES_FILE, {})

    vm_previos = [
        v for v in datos_actuales.get("videos_meme", [])
        if str(Path(v["ruta_mp4"]).resolve()) not in publicados_vm_dict
    ]
    rutas_previas = {str(Path(v["ruta_mp4"]).resolve()) for v in vm_previos}
    horas_ocupadas = {v.get("hora_programada", "") for v in vm_previos if v.get("hora_programada")}

    vm_realmente_nuevos = [
        v for v in nuevos_vmemes
        if str(Path(v["ruta_mp4"]).resolve()) not in rutas_previas
    ]

    if modo_clave == "auto_aleatorio":
        for item_v in vm_realmente_nuevos:
            if not item_v.get("hora_programada"):
                dt_auto = calcular_siguiente_horario_auto(
                    vm_previos,
                    min_minutos=60,
                    max_minutos=120,
                    historial_programados=publicados_vm_dict,
                    multiplo_min=5
                )
                item_v["hora_programada"] = dt_auto.strftime("%Y-%m-%d %H:%M:%S")
            item_v["titulo_yt_fb"] = reparar_hashtags_en_titulo_completo(item_v.get("titulo_yt_fb", ""))
            vm_previos.append(item_v)
    else:
        sin_hora = [v for v in vm_realmente_nuevos if not v.get("hora_programada")]
        fechas_nuevas = calcular_fechas_de_subida(
            modo_clave,
            fecha_str,
            intervalo_minutos,
            lista_horas,
            len(sin_hora),
            horas_ya_ocupadas=horas_ocupadas
        )
        it_fechas = iter(fechas_nuevas)
        for item_v in vm_realmente_nuevos:
            if not item_v.get("hora_programada"):
                item_v["hora_programada"] = next(it_fechas)
            item_v["titulo_yt_fb"] = reparar_hashtags_en_titulo_completo(item_v.get("titulo_yt_fb", ""))
            vm_previos.append(item_v)

    vm_previos.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    datos_unificados = {
        "modo_programacion": modo_clave,
        "fecha_inicio": fecha_str,
        "intervalo_minutos": intervalo_minutos,
        "horarios_fijos": lista_horas,
        "videos_meme": vm_previos
    }
    guardar_json_seguro(COLA_PROG_VMEMES_FILE, datos_unificados)

def obtener_mapa_programados() -> dict[str, dict]:
    datos_cola = cargar_json_seguro(COLA_JSON_FILE, {})
    publicados_dict = cargar_json_seguro(PUBLICADOS_FILE, {})
    clips_en_cola = datos_cola.get("clips", [])
    clips_en_cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    mapa = {}
    for idx, item in enumerate(clips_en_cola):
        ruta_norm = str(Path(item["ruta_mp4"]).resolve())
        if ruta_norm in publicados_dict:
            continue
        hora_prog = item.get("hora_programada", "En cola")
        mapa[ruta_norm] = {
            "orden_en_cola": idx + 1,
            "total_en_cola": len(clips_en_cola),
            "hora_programada": hora_prog,
            "titulo_cola": item.get("titulo_yt_fb", ""),
            "uid": item.get("uid", ruta_norm),
            "estado_redes": item.get("estado_redes", {}),
            "errores_redes": item.get("errores_redes", {}),
            "ultimo_intento": item.get("ultimo_intento", ""),
            "debug_captura": item.get("debug_captura", ""),
        }
    return mapa

def obtener_mapa_memes_programados() -> dict[str, dict]:
    datos_cola_m = cargar_json_seguro(COLA_PROG_MEMES_FILE, {})
    publicados_m = cargar_json_seguro(PUBLICADOS_MEMES_FILE, {})
    memes_en_cola = datos_cola_m.get("memes", [])
    memes_en_cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    mapa = {}
    for idx, item in enumerate(memes_en_cola):
        ruta_norm = str(Path(item["ruta_jpg"]).resolve())
        if ruta_norm in publicados_m:
            continue
        mapa[ruta_norm] = {
            "orden_en_cola": idx + 1,
            "total_en_cola": len(memes_en_cola),
            "hora_programada": item.get("hora_programada", "En cola"),
            "nombre": item.get("nombre", "Meme GTA 6"),
            "caption_completo": item.get("caption_completo", ""),
            "ruta_jpg": ruta_norm,
            "id": item.get("id", "") or ruta_norm,
            "estado_redes": item.get("estado_redes", {}),
            "errores_redes": item.get("errores_redes", {}),
            "ultimo_intento": item.get("ultimo_intento", ""),
            "debug_captura": item.get("debug_captura", ""),
        }
    return mapa

def obtener_mapa_vmemes_programados() -> dict[str, dict]:
    datos_cola_vm = cargar_json_seguro(COLA_PROG_VMEMES_FILE, {})
    publicados_vm = cargar_json_seguro(PUBLICADOS_VMEMES_FILE, {})
    vm_en_cola = datos_cola_vm.get("videos_meme", [])
    vm_en_cola.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))

    mapa = {}
    for idx, item in enumerate(vm_en_cola):
        ruta_norm = str(Path(item["ruta_mp4"]).resolve())
        if ruta_norm in publicados_vm:
            continue
        mapa[ruta_norm] = {
            "orden_en_cola": idx + 1,
            "total_en_cola": len(vm_en_cola),
            "hora_programada": item.get("hora_programada", "En cola"),
            "nombre": item.get("nombre", "Video Meme GTA 6"),
            "titulo_yt_fb": item.get("titulo_yt_fb", ""),
            "ruta_mp4": ruta_norm,
            "id": item.get("id", "") or ruta_norm,
            "estado_redes": item.get("estado_redes", {}),
            "errores_redes": item.get("errores_redes", {}),
            "ultimo_intento": item.get("ultimo_intento", ""),
            "debug_captura": item.get("debug_captura", ""),
        }
    return mapa

def mostrar_aviso_fallos_cola(lista_estados_redes: list[dict], etiqueta: str):
    fallos_yt = sum(1 for est in lista_estados_redes if est.get("yt") == "fallo")
    fallos_meta = sum(1 for est in lista_estados_redes if est.get("meta") == "fallo")
    total_items_fallo = sum(1 for est in lista_estados_redes if "fallo" in est.values())
    if total_items_fallo > 0:
        detalle = []
        if fallos_yt:
            detalle.append(f"YouTube: **{fallos_yt}**")
        if fallos_meta:
            detalle.append(f"Meta: **{fallos_meta}**")
        st.warning(
            f"⚠️ **{total_items_fallo} tarea(s) de {etiqueta} tuvieron fallos** ({' | '.join(detalle)}). "
            "Usa los botones de reintento puntual en cada tarjeta para rehacer solo la red que falló sin duplicar las demás."
        )

def renderizar_estado_y_reintento_redes(
    tipo_cola: str,
    item_id: str,
    estado_redes: dict,
    errores_redes: dict,
    incluye_yt: bool,
    key_prefix: str
):
    est = estado_redes or {}
    errs = errores_redes or {}
    if not est and not errs:
        return

    def _fmt_red(nombre: str, clave: str) -> str:
        val = est.get(clave, "pendiente")
        if val == "ok":
            return f"{nombre}: ✅ OK"
        if val == "fallo":
            mot = errs.get(clave, "Error desconocido")
            return f"{nombre}: ❌ Falló — {mot[:90]}"
        return f"{nombre}: ⏳ Pendiente"

    partes_est = []
    if incluye_yt:
        partes_est.append(_fmt_red("YouTube", "yt"))
    partes_est.append(_fmt_red("Meta", "meta"))

    fallo_yt = incluye_yt and est.get("yt") == "fallo"
    fallo_meta = est.get("meta") == "fallo"

    if fallo_yt or fallo_meta:
        st.error(" | ".join(partes_est))
    else:
        st.caption(" | ".join(partes_est))

    if fallo_yt and fallo_meta:
        if st.button("🔁 Rehacer tarea completa", key=f"{key_prefix}_retry_all", type="primary", width="stretch"):
            subprocess.Popen(
                [sys.executable, "modulo7_programador_nativo.py", "reintentar", tipo_cola, str(item_id), "ambas"],
                creationflags=FLAGS_SUBPROCESO
            )
            st.toast("🔁 Reintentando YouTube y Meta para esta tarea...")
        cr1, cr2 = st.columns(2)
        with cr1:
            if st.button("🔁 Solo YouTube", key=f"{key_prefix}_retry_yt", width="stretch"):
                subprocess.Popen(
                    [sys.executable, "modulo7_programador_nativo.py", "reintentar", tipo_cola, str(item_id), "yt"],
                    creationflags=FLAGS_SUBPROCESO
                )
                st.toast("🔁 Reintentando solo YouTube...")
        with cr2:
            if st.button("🔁 Solo Meta", key=f"{key_prefix}_retry_meta", width="stretch"):
                subprocess.Popen(
                    [sys.executable, "modulo7_programador_nativo.py", "reintentar", tipo_cola, str(item_id), "meta"],
                    creationflags=FLAGS_SUBPROCESO
                )
                st.toast("🔁 Reintentando solo Meta...")
    elif fallo_yt:
        if st.button("🔁 Reintentar solo YouTube", key=f"{key_prefix}_retry_yt", type="primary", width="stretch"):
            subprocess.Popen(
                [sys.executable, "modulo7_programador_nativo.py", "reintentar", tipo_cola, str(item_id), "yt"],
                creationflags=FLAGS_SUBPROCESO
            )
            st.toast("🔁 Reintentando solo YouTube...")
    elif fallo_meta:
        if st.button("🔁 Reintentar solo Meta", key=f"{key_prefix}_retry_meta", type="primary", width="stretch"):
            subprocess.Popen(
                [sys.executable, "modulo7_programador_nativo.py", "reintentar", tipo_cola, str(item_id), "meta"],
                creationflags=FLAGS_SUBPROCESO
            )
            st.toast("🔁 Reintentando solo Meta...")

def recopilar_todos_los_clips() -> list[dict]:
    publicados_dict = cargar_json_seguro(PUBLICADOS_FILE, {})
    programados_dict = obtener_mapa_programados()
    ultima_tanda = cargar_json_seguro(ULTIMA_TANDA_FILE, {"project": "", "ids": []})
    lista_total = []

    mapa_mp4: dict[tuple[str, str], Path] = {}
    if OUTPUT_BASE.exists():
        for p_mp4 in sorted(OUTPUT_BASE.rglob("*.mp4"), reverse=True):
            clave_mp4 = (p_mp4.parent.name, p_mp4.name)
            if clave_mp4 not in mapa_mp4:
                mapa_mp4[clave_mp4] = p_mp4

    archivos_plan = sorted(list(OUTPUT_DIR.glob("*_clips_plan.json")), key=os.path.getmtime, reverse=True)
    for plan_file in archivos_plan:
        datos_plan = cargar_json_seguro(plan_file, {})
        proj = datos_plan.get("project_name", plan_file.stem.replace("_clips_plan", ""))
        for c in datos_plan.get("clips", []):
            cid = c["clip_id"]
            score = c["viral_score"]
            mp4_path = mapa_mp4.get((proj, f"clip_{cid:02d}_score{score}.mp4"))
            if not mp4_path or not mp4_path.exists():
                continue
            ruta_abs = str(mp4_path.resolve())
            es_publicado = ruta_abs in publicados_dict
            es_programado = (not es_publicado) and (ruta_abs in programados_dict)
            es_recien = (proj == ultima_tanda.get("project")) and (cid in ultima_tanda.get("ids", []))

            tags_con_hash = normalizar_hashtags(c.get("hashtags", ""))
            titulo_armado = reparar_hashtags_en_titulo_completo(f"{c.get('titulo_yt_fb', '')} {tags_con_hash}".strip())
            post_x_armado = reparar_hashtags_en_titulo_completo(f"{c.get('post_x', '')} {tags_con_hash}".strip())

            tipo_origen = c.get("origen", "ia")
            if tipo_origen == "manual":
                etiqueta_origen = f"Manual ({proj})"
            elif tipo_origen == "partes":
                etiqueta_origen = f"Partes ({proj})"
            else:
                etiqueta_origen = f"IA ({proj})"

            hook_mostrar = c.get("hook_pantalla") or c.get("titulo_yt_fb") or f"Clip #{cid}"

            lista_total.append({
                "uid": f"{proj}_{cid}",
                "origen": etiqueta_origen,
                "project": proj,
                "clip_id": cid,
                "hook": hook_mostrar,
                "score": score,
                "rango_str": f"{formatear_segundos_a_reloj(float(c.get('start_time', 0)))} -> {formatear_segundos_a_reloj(float(c.get('end_time', 0)))}",
                "ruta_mp4": ruta_abs,
                "titulo_yt_fb": titulo_armado,
                "post_x": post_x_armado,
                "publicado": es_publicado,
                "info_publicado": publicados_dict.get(ruta_abs, {}),
                "programado": es_programado,
                "info_programado": programados_dict.get(ruta_abs, {}),
                "recien_generado": es_recien,
            })

    clips_propios = cargar_json_seguro(CUSTOM_CLIPS_FILE, [])
    for cp in reversed(clips_propios):
        ruta_p = Path(cp["ruta_mp4"])
        if not ruta_p.exists():
            continue
        ruta_abs = str(ruta_p.resolve())
        es_publicado = ruta_abs in publicados_dict
        es_programado = (not es_publicado) and (ruta_abs in programados_dict)
        lista_total.append({
            "uid": cp["uid"],
            "origen": "Subido por mí",
            "project": "manual",
            "clip_id": cp["clip_id"],
            "hook": cp.get("hook", "CLIP PROPIO"),
            "score": 100,
            "rango_str": "Clip Manual / Externo",
            "ruta_mp4": ruta_abs,
            "titulo_yt_fb": reparar_hashtags_en_titulo_completo(cp.get("titulo_yt_fb", "")),
            "post_x": reparar_hashtags_en_titulo_completo(cp.get("post_x", "")),
            "publicado": es_publicado,
            "info_publicado": publicados_dict.get(ruta_abs, {}),
            "programado": es_programado,
            "info_programado": programados_dict.get(ruta_abs, {}),
            "recien_generado": False,
        })

    return lista_total

st.title("🎬 ChikenClips — Centro de Producción & Programación Multidía")
if se_reactivo_cola:
    st.toast("⚡ Cola pendiente de clips detectada tras reinicio: el Reloj Publicador se reanudó automáticamente.")
if se_reactivo_memes:
    st.toast("🖼️ Cola de Memes/Noticias reanudada automáticamente.")

# --- BARRA LATERAL ---
with st.sidebar:
    st.header("⚙️ Configuración de Producción")
    nombre_proyecto = st.text_input("Nombre del Streamer / Lote", value=cfg_mem.get("nombre_proyecto", "illojuan_gta"))
    nombre_streamer = st.text_input(
        "🎮 Streamer para #hashtag (opcional)",
        value=cfg_mem.get("nombre_streamer", ""),
        placeholder="Ej. IlloJuan (déjalo vacío si NO es de un streamer)"
    )
    idioma = st.selectbox("Idioma del Stream", options=["es", "en"], index=0)
    cantidad_clips = st.slider("Nuevos clips a generar en esta tanda", min_value=1, max_value=10, value=int(cfg_mem.get("cantidad_clips", 5)))

    st.markdown("**⏱️ Rango del Stream a revisar (Minutos)**")
    col_m1, col_m2 = st.columns(2)
    with col_m1:
        minuto_inicio = st.number_input("Desde min:", min_value=0, max_value=600, value=int(cfg_mem.get("minuto_inicio", 20)), step=5)
    with col_m2:
        minuto_fin = st.number_input("Hasta min (0=Fin):", min_value=0, max_value=600, value=int(cfg_mem.get("minuto_fin", 85)), step=5)

    opciones_camara = {
        "Central (Blur)": "blur",
        "Superior Izquierda": "split_izq",
        "Superior Derecha": "split_der",
        "Inferior Izquierda": "split_abajo_izq",
        "Inferior Derecha": "split_abajo_der",
        "Centro Izquierda": "split_centro_izq",
        "Centro Derecha": "split_centro_der",
    }
    lista_cams = list(opciones_camara.keys())
    idx_cam = lista_cams.index(cfg_mem.get("modo_camara_label", "Central (Blur)")) if cfg_mem.get("modo_camara_label") in lista_cams else 0
    modo_camara_label = st.selectbox("🎥 Posición de Cámara (7 Opciones)", options=lista_cams, index=idx_cam)
    modo_camara = opciones_camara[modo_camara_label]

    st.divider()
    st.subheader("☁️ Programador Nativo en Redes")
    st.caption("Deja todas tus colas programadas directamente en las herramientas nativas de YouTube Studio y Meta en una sola pasada:")
    if st.button("☁️ Programar TODO en YouTube/Meta Ahora", type="primary", width="stretch"):
        subprocess.Popen([sys.executable, "modulo7_programador_nativo.py", "todos"], creationflags=FLAGS_SUBPROCESO)
        st.toast("☁️ Subiendo y dejando programadas todas las colas directamente en YouTube Studio y Meta Business Suite...")

    st.divider()
    st.subheader("🔑 Cuentas y Carpetas")
    if st.button("🔑 1. Conectar Cuentas en Navegador Bot", width="stretch"):
        subprocess.Popen([sys.executable, "modulo4_publicador.py", "login"], creationflags=FLAGS_SUBPROCESO)
        st.toast("Navegador abierto. Inicia sesión y ciérralo al terminar.")

    if st.button("📂 Abrir Carpeta de Clips de Hoy", width="stretch"):
        carpeta_hoy = OUTPUT_BASE / datetime.now().strftime("%Y-%m-%d")
        carpeta_hoy.mkdir(parents=True, exist_ok=True)
        os.startfile(str(carpeta_hoy.resolve()))

    if st.button("🖼️ Abrir Carpeta de Memes Imagen", width="stretch"):
        POSTS_OUT_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(POSTS_OUT_DIR.resolve()))

    if st.button("🎥 Abrir Carpeta de Memes Video", width="stretch"):
        VID_MEMES_OUT_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(VID_MEMES_OUT_DIR.resolve()))

    if st.button("🧹 Limpiar caché temporal", width="stretch"):
        n_borrados, mb_lib = limpiar_cache_temporal()
        if n_borrados > 0:
            st.toast(f"🧹 Caché temporal limpia: {n_borrados} archivos eliminados ({mb_lib} MB liberados).")
        else:
            st.toast("✨ La caché temporal ya estaba limpia.")

    st.divider()
    st.subheader("🎨 Logo de Marca de Agua")
    if WATERMARK_FILE.exists() and WATERMARK_FILE.stat().st_size > 100:
        st.image(str(WATERMARK_FILE), caption="Logo activo (watermark.png)", width=110)
    else:
        st.warning("⚠️ Sin `watermark.png` activo. Sube un logo abajo para estamparlo sobre `@CHIKENCLIPS`.")

    logo_subido = st.file_uploader(
        "Subir / reemplazar logo:",
        type=["png", "jpg", "jpeg", "webp"],
        key="upl_logo_watermark"
    )
    if logo_subido is not None:
        firma_logo = f"{logo_subido.name}_{logo_subido.size}"
        if st.session_state.get("_ultimo_logo_guardado") != firma_logo:
            try:
                procesar_y_guardar_logo_watermark(logo_subido.getvalue(), WATERMARK_FILE)
                st.session_state["_ultimo_logo_guardado"] = firma_logo
                st.success("✅ Logo guardado en `watermark.png` con transparencia limpia.")
                st.rerun()
            except Exception as e_logo:
                st.error(f"No se pudo guardar el logo: {e_logo}")

    st.divider()
    st.subheader("📡 Vigilante de Clips (.MP4)")
    bot_vivo = publicador_esta_corriendo()
    est = cargar_json_seguro(ESTADO_COLA_FILE, {})
    if bot_vivo and est.get("activo"):
        st.success(f"🟢 **CLIPS ACTIVO:** {est.get('estado')}")
        st.caption(f"⏰ Próxima subida: **{est.get('proxima_hora')}**")
    elif est:
        st.info(f"💤 {est.get('estado', 'Sin cola activa')}")

    st.subheader("📡 Vigilante Aparte de Memes (.JPG)")
    bot_mem_vivo = publicador_memes_esta_corriendo()
    est_mem = cargar_json_seguro(ESTADO_COLA_MEMES_FILE, {})
    if bot_mem_vivo and est_mem.get("activo"):
        st.success(f"🟢 **MEMES ACTIVO:** {est_mem.get('estado')}")
        st.caption(f"⏰ Próximo meme: **{est_mem.get('proxima_hora')}**")
    else:
        st.info(f"💤 {est_mem.get('estado', 'Sin cola de memes activa')}")

    if st.button("🔄 Actualizar estado", width="stretch"):
        asegurar_cola_activa_tras_apagon()
        asegurar_cola_memes_activa()
        st.rerun()

# --- PANEL SUPERIOR: FUENTE COMPARTIDA + 3 MODOS DE PRODUCCIÓN ---
col_input, col_mem = st.columns([2, 1])

with col_input:
    source_input = st.text_input(
        "🔗 Pega la URL del VOD (YouTube / Twitch / Kick) o ruta local de tu .mp4:",
        value=cfg_mem.get("source_input", ""),
        placeholder="https://www.youtube.com/watch?v=... o C:\\Videos\\stream.mp4"
    )

with col_mem:
    st.markdown("**🧠 Memoria Histórica de este VOD**")
    if source_input.strip():
        usados_vod = cargar_historial(source_input.strip().strip('"'))
        st.metric("Clips ya creados de este VOD", f"{len(usados_vod)} clips")
        if len(usados_vod) > 0:
            if st.button("🗑️ Reiniciar memoria de este VOD", width="stretch"):
                limpiar_historial_vod(source_input.strip().strip('"'))
                st.success("Memoria reiniciada.")
                st.rerun()
    else:
        st.caption("Pega un link para ver cuántos clips llevas extraídos de ese stream.")

modo_prod_ia, modo_prod_manual, modo_prod_partes = st.tabs([
    "🤖 Modo Base (Automático con IA)",
    "✂️ Crear Clip Manual",
    "🧩 Video Completo por Partes"
])

# === MODO 1: AUTOMÁTICO CON IA ===
with modo_prod_ia:
    enfoque_ia = st.text_input(
        "🎯 ¿Qué estamos buscando en este video? (Opcional — si lo dejas vacío usa los parámetros predeterminados):",
        value=cfg_mem.get("enfoque_ia", ""),
        placeholder="Ej. momentos graciosos, fails, teorías de GTA VI, sustos, reacciones fuertes..."
    )
    reusar_audio = st.checkbox("⚡ Reusar transcripción si ya cubre este rango de minutos", value=True)
    btn_iniciar = st.button(
        f"🎬 EXTRAER {cantidad_clips} CLIPS NUEVOS",
        type="primary",
        width="stretch"
    )

    if btn_iniciar:
        if not source_input.strip():
            st.error("Por favor ingresa un link o ruta de archivo válido.")
        elif minuto_fin > 0 and minuto_fin <= minuto_inicio:
            st.error("El 'Hasta min' debe ser mayor que el 'Desde min' (o 0 para llegar hasta el final).")
        else:
            source_clean = source_input.strip().strip('"')
            with st.status(f"Analizando VOD del minuto {minuto_inicio} al {minuto_fin if minuto_fin > 0 else 'final'}...", expanded=True) as status:
                preparar_directorios()
                archivo_trans = OUTPUT_DIR / f"{nombre_proyecto}_transcript.json"
                archivo_plan = OUTPUT_DIR / f"{nombre_proyecto}_clips_plan.json"

                necesita_transcribir = True
                if reusar_audio and archivo_trans.exists():
                    prev_t = cargar_json_seguro(archivo_trans, {})
                    rango_prev = prev_t.get("rango_min", [0, 0])
                    if (
                        prev_t.get("source") == source_clean
                        and rango_prev[0] <= minuto_inicio
                        and (rango_prev[1] >= minuto_fin if minuto_fin > 0 else rango_prev[1] == 0)
                    ):
                        necesita_transcribir = False
                        st.write("⚡ **[Módulo 1/3]** Reutilizando transcripción en caché de este mismo link.")

                if necesita_transcribir:
                    st.write(f"⏳ **[Módulo 1/3]** Descargando y transcribiendo el VOD (min {minuto_inicio} al {minuto_fin if minuto_fin > 0 else 'final'})...")
                    resultado_trans = None
                    if source_clean.startswith("http"):
                        resultado_trans = intentar_subtitulos_ytdlp_android(
                            source_clean, idioma=idioma, minuto_inicio=int(minuto_inicio), minuto_fin=int(minuto_fin)
                        )
                    if not resultado_trans:
                        wav_path = obtener_audio_wav(source_clean, minuto_inicio=int(minuto_inicio), minuto_fin=int(minuto_fin))
                        resultado_trans = transcribir_local_por_bloques(
                            wav_path, idioma=idioma, minuto_inicio=int(minuto_inicio), minuto_fin=int(minuto_fin)
                        )
                    resultado_trans["source"] = source_clean
                    resultado_trans["project_name"] = nombre_proyecto
                    guardar_json_seguro(archivo_trans, resultado_trans)

                if archivo_plan.exists():
                    plan_previo = cargar_json_seguro(archivo_plan, {})
                    if plan_previo.get("source") != source_clean:
                        plan_previo["source"] = source_clean
                        guardar_json_seguro(archivo_plan, plan_previo)

                st.write("🧠 **[Módulo 2/3]** Buscando momentos virales con frases completas...")
                nuevos_ids = analizar_transcripcion(
                    nombre_proyecto=nombre_proyecto,
                    cantidad_clips=cantidad_clips,
                    minuto_inicio=int(minuto_inicio),
                    minuto_fin=int(minuto_fin),
                    enfoque_usuario=enfoque_ia.strip(),
                    nombre_streamer=nombre_streamer.strip(),
                    idioma=idioma
                )

                if nuevos_ids and archivo_plan.exists():
                    plan_act = cargar_json_seguro(archivo_plan, {})
                    plan_act["source"] = source_clean
                    for c_item in plan_act.get("clips", []):
                        if c_item.get("clip_id") in nuevos_ids:
                            c_item["source"] = source_clean
                            c_item["idioma"] = idioma
                    guardar_json_seguro(archivo_plan, plan_act)

                if nuevos_ids:
                    st.write(f"🎬 **[Módulo 3]** Sincronizando voz al milisegundo y renderizando {len(nuevos_ids)} clips en modo '{modo_camara_label}'...")
                    producir_clips(nombre_proyecto=nombre_proyecto, modo_camara=modo_camara, solo_ids=nuevos_ids, forzar_reemplazo=True)

                    guardar_json_seguro(ULTIMA_TANDA_FILE, {
                        "project": nombre_proyecto,
                        "ids": nuevos_ids,
                        "timestamp": datetime.now().strftime("%H:%M:%S")
                    })
                    status.update(label=f"¡{len(nuevos_ids)} clips nuevos creados! Revisa la Pestaña 1.", state="complete", expanded=False)
                    st.balloons()
                else:
                    status.update(label="No quedaban momentos sin clipear en ese rango de minutos.", state="error", expanded=True)

# === MODO 2: CREAR CLIP MANUAL ===
with modo_prod_manual:
    st.caption("Define el minuto exacto, la duración y el estilo de edición. Puedes pedirle a la IA que sugiera el Hook, el pie de foto y los # según lo que pasa en ese tramo y editarlos a tu gusto.")

    if "manual_hook_val" not in st.session_state:
        st.session_state["manual_hook_val"] = ""
    if "manual_post_x_val" not in st.session_state:
        st.session_state["manual_post_x_val"] = ""
    if "manual_tags_val" not in st.session_state:
        st.session_state["manual_tags_val"] = ""

    cm1, cm2, cm3, cm4 = st.columns([1.1, 1.0, 1.4, 0.9])
    with cm1:
        manual_inicio_str = st.text_input(
            "⏱️ Inicio (00:00 o 1:00:00):",
            value="00:00",
            placeholder="Ej. 04:30 o 1:12:05",
            key="inp_manual_ini"
        )
    with cm2:
        manual_duracion = st.number_input(
            "⌛ Duración (segundos):",
            min_value=5,
            max_value=600,
            value=45,
            step=5,
            key="inp_manual_dur"
        )
    with cm3:
        manual_cam_label = st.selectbox(
            "🎥 Modo de cámara para este clip:",
            options=lista_cams,
            index=idx_cam,
            key="sel_manual_cam"
        )
        manual_cam_key = opciones_camara[manual_cam_label]
    with cm4:
        st.write("")
        st.write("")
        manual_con_subs = st.checkbox("💬 Subtítulos", value=True, key="chk_manual_subs")

    manual_titulo = st.text_input(
        "📝 Título del clip (YT / IG / FB):",
        value="",
        placeholder="Escribe el título principal que quieres para este clip...",
        key="inp_manual_titulo"
    )

    btn_sugerir_manual = st.button(
        "✨ Sugerir Hook, Pie de foto y # según el contenido del clip",
        width="stretch",
        key="btn_sug_manual"
    )

    if btn_sugerir_manual:
        start_s = parsear_tiempo_a_segundos(manual_inicio_str)
        if not source_input.strip():
            st.error("Primero pega la URL o ruta del video arriba.")
        elif start_s is None:
            st.error("Formato de inicio inválido. Usa `00:00` (MM:SS) o `1:00:00` (H:MM:SS).")
        else:
            source_clean = source_input.strip().strip('"')
            end_s = start_s + float(manual_duracion)
            with st.spinner(f"Leyendo el tramo {formatear_segundos_a_reloj(start_s)} -> {formatear_segundos_a_reloj(end_s)} y generando sugerencias..."):
                texto_tramo = obtener_texto_tramo_manual(source_clean, nombre_proyecto, idioma, start_s, end_s)
                sug = sugerir_copy_clip_manual(
                    texto_tramo=texto_tramo,
                    titulo_usuario=manual_titulo.strip(),
                    nombre_streamer=nombre_streamer.strip(),
                    idioma=idioma
                )
                st.session_state["manual_hook_val"] = sug.get("hook_pantalla", "")
                st.session_state["manual_post_x_val"] = sug.get("post_x", "")
                st.session_state["manual_tags_val"] = normalizar_hashtags(sug.get("hashtags", ""))
            st.rerun()

    col_me1, col_me2 = st.columns(2)
    with col_me1:
        manual_hook = st.text_input(
            "🔥 Hook en pantalla (opcional — déjalo vacío si no quieres texto arriba):",
            key="manual_hook_val",
            placeholder="Ej. ¡NO SE ESPERABA ESTE FINAL!"
        )
        manual_tags = st.text_input(
            "🏷️ Hashtags (4–5 tags, editables):",
            key="manual_tags_val",
            placeholder="#GTA6 #Gaming #Clips #Shorts"
        )
    with col_me2:
        manual_post_x = st.text_area(
            "✍️ Pie de foto / Descripción (editable):",
            key="manual_post_x_val",
            height=115,
            placeholder="Descripción o pie de foto sugerido para publicar..."
        )

    btn_crear_manual = st.button(
        "🎬 CREAR Y EDITAR CLIP MANUAL",
        type="primary",
        width="stretch",
        key="btn_gen_manual"
    )

    if btn_crear_manual:
        start_s = parsear_tiempo_a_segundos(manual_inicio_str)
        if not source_input.strip():
            st.error("Por favor ingresa una URL o ruta de archivo local arriba.")
        elif start_s is None:
            st.error("Formato de inicio inválido. Usa `00:00` (MM:SS) para cortos o `1:00:00` (H:MM:SS) para largos.")
        else:
            source_clean = source_input.strip().strip('"')
            end_s = round(start_s + float(manual_duracion), 2)
            with st.status(
                f"Creando clip manual ({formatear_segundos_a_reloj(start_s)} -> {formatear_segundos_a_reloj(end_s)})...",
                expanded=True
            ) as status_m:
                preparar_directorios()
                asegurar_transcript_minimo(nombre_proyecto, source_clean, idioma)

                archivo_plan = OUTPUT_DIR / f"{nombre_proyecto}_clips_plan.json"
                datos_plan = cargar_json_seguro(archivo_plan, {
                    "project_name": nombre_proyecto,
                    "source": source_clean,
                    "clips": []
                })
                clips_previos = datos_plan.get("clips", [])
                nuevo_id = max([int(c.get("clip_id", 0)) for c in clips_previos], default=0) + 1

                titulo_final = manual_titulo.strip() or f"Clip manual #{nuevo_id}"
                post_x_final = manual_post_x.strip() or titulo_final
                tags_final = normalizar_hashtags(manual_tags.strip()) if manual_tags.strip() else normalizar_hashtags("")

                nuevo_clip = {
                    "clip_id": nuevo_id,
                    "source": source_clean,
                    "origen": "manual",
                    "idioma": idioma,
                    "con_subtitulos": bool(manual_con_subs),
                    "sin_anti_corte": True,
                    "start_time": round(start_s, 2),
                    "end_time": end_s,
                    "viral_score": 100,
                    "hook_pantalla": manual_hook.strip(),
                    "titulo_yt_fb": titulo_final,
                    "post_x": post_x_final,
                    "hashtags": tags_final,
                    "correcciones": []
                }
                clips_previos.append(nuevo_clip)
                datos_plan["project_name"] = nombre_proyecto
                datos_plan["source"] = source_clean
                datos_plan["clips"] = clips_previos
                guardar_json_seguro(archivo_plan, datos_plan)

                st.write(f"🎬 **[Módulo 3]** Recortando y editando en modo '{manual_cam_label}'...")
                producir_clips(
                    nombre_proyecto=nombre_proyecto,
                    modo_camara=manual_cam_key,
                    solo_ids=[nuevo_id],
                    forzar_reemplazo=True
                )

                guardar_json_seguro(ULTIMA_TANDA_FILE, {
                    "project": nombre_proyecto,
                    "ids": [nuevo_id],
                    "timestamp": datetime.now().strftime("%H:%M:%S")
                })
                status_m.update(label=f"¡Clip manual #{nuevo_id} listo! Revisa la Pestaña 1.", state="complete", expanded=False)
                st.balloons()

# === MODO 3: VIDEO COMPLETO POR PARTES ===
with modo_prod_partes:
    st.caption("Secciona un video completo en partes consecutivas (ideal para series en TikTok). Si es URL, se descarga una sola vez a caché local y puedes renderizar por tandas.")

    if "partes_info_video" not in st.session_state:
        st.session_state["partes_info_video"] = None
    if "partes_titulo_ia" not in st.session_state:
        st.session_state["partes_titulo_ia"] = ""
    if "partes_post_x_val" not in st.session_state:
        st.session_state["partes_post_x_val"] = ""
    if "partes_tags_val" not in st.session_state:
        st.session_state["partes_tags_val"] = ""

    cp_top1, cp_top2, cp_top3 = st.columns([1.4, 1.3, 1.1])
    with cp_top1:
        modo_div_label = st.radio(
            "¿Cómo quieres dividir el video?",
            options=["⏱️ Por duración de cada parte", "🔢 Por cantidad fija de partes"],
            key="rad_modo_div_partes"
        )
        modo_div_key = "cantidad" if "cantidad" in modo_div_label else "duracion"
    with cp_top2:
        if modo_div_key == "duracion":
            c_du1, c_du2 = st.columns(2)
            with c_du1:
                unidad_parte = st.selectbox("Unidad:", options=["Minutos", "Segundos"], index=0, key="sel_uni_parte")
            with c_du2:
                val_dur_parte = st.number_input(
                    "Duración:",
                    min_value=1 if unidad_parte == "Minutos" else 15,
                    max_value=60 if unidad_parte == "Minutos" else 1800,
                    value=1 if unidad_parte == "Minutos" else 60,
                    step=1 if unidad_parte == "Minutos" else 15,
                    key="inp_val_dur_parte"
                )
            duracion_parte_seg = float(val_dur_parte * 60) if unidad_parte == "Minutos" else float(val_dur_parte)
            cantidad_partes_fija = 8
        else:
            cantidad_partes_fija = st.number_input(
                "Cantidad de partes iguales:",
                min_value=2,
                max_value=120,
                value=8,
                step=1,
                key="inp_cant_partes"
            )
            duracion_parte_seg = 60.0

        solapamiento_partes = st.slider(
            "Solapamiento entre partes (segundos):",
            min_value=0.0,
            max_value=2.0,
            value=2.0,
            step=0.5,
            key="sl_solap_partes"
        )
    with cp_top3:
        partes_ini_str = st.text_input("Inicio opcional (00:00 o 1:00:00):", value="00:00", key="inp_partes_ini")
        partes_fin_str = st.text_input("Fin opcional (vacío = final):", value="", placeholder="Ej. 1:30:00", key="inp_partes_fin")

    cp_opt1, cp_opt2, cp_opt3 = st.columns([1.4, 1.0, 1.0])
    with cp_opt1:
        partes_cam_label = st.selectbox(
            "🎥 Modo de cámara para la serie:",
            options=lista_cams,
            index=idx_cam,
            key="sel_partes_cam"
        )
        partes_cam_key = opciones_camara[partes_cam_label]
    with cp_opt2:
        st.write("")
        partes_con_subs = st.checkbox("💬 Incluir subtítulos", value=True, key="chk_partes_subs")
        partes_tag_num = st.checkbox("🏷️ Agregar #Parte1, #Parte2...", value=True, key="chk_partes_tagnum")
    with cp_opt3:
        st.write("")
        partes_hook_con_titulo = st.checkbox("🔥 Mostrar título junto a PARTE X en pantalla", value=True, key="chk_partes_hook_tit")

    if st.button("🔎 1. Analizar Duración y Título del Video", width="stretch", key="btn_analizar_partes"):
        if not source_input.strip():
            st.error("Primero pega la URL o ruta del video arriba.")
        else:
            source_clean = source_input.strip().strip('"')
            with st.spinner("Leyendo duración y metadatos del video..."):
                info_v = obtener_info_video(source_clean)
            if not info_v or float(info_v.get("duracion", 0)) <= 0:
                st.error("No se pudo leer la duración del video. Verifica la URL o ruta local.")
            else:
                st.session_state["partes_info_video"] = {
                    "source": source_clean,
                    "duracion": float(info_v["duracion"]),
                    "titulo": str(info_v.get("titulo") or nombre_proyecto),
                    "canal": str(info_v.get("canal") or "")
                }
                st.rerun()

    info_v_act = st.session_state.get("partes_info_video")
    if info_v_act and info_v_act.get("source") == source_input.strip().strip('"'):
        dur_tot = float(info_v_act["duracion"])
        tit_orig = info_v_act["titulo"]
        ini_p_s = parsear_tiempo_a_segundos(partes_ini_str) or 0.0
        fin_p_s = parsear_tiempo_a_segundos(partes_fin_str) if partes_fin_str.strip() else 0.0
        if fin_p_s is None:
            st.warning("El campo 'Fin opcional' no tiene formato `00:00` o `1:00:00`; se usará hasta el final.")
            fin_p_s = 0.0

        tramos_calc = calcular_tramos_por_partes(
            duracion_total=dur_tot,
            modo_division=modo_div_key,
            duracion_parte_seg=duracion_parte_seg,
            cantidad_partes=int(cantidad_partes_fija),
            solapamiento_seg=float(solapamiento_partes),
            inicio_seg=ini_p_s,
            fin_seg=fin_p_s
        )
        total_partes = len(tramos_calc)
        st.info(
            f"📺 **Video detectado:** `{tit_orig}`  |  "
            f"⏱️ Duración total: **{formatear_segundos_a_reloj(dur_tot)}**  |  "
            f"🧩 Se dividiría en **{total_partes} partes**"
        )

        # Selector de título (3 opciones acordadas)
        opcion_titulo_parte = st.radio(
            "📝 Título que aparecerá al lado de cada 'Parte X | ...':",
            options=[
                "📺 Usar título original del video",
                "✨ Sugerencia de la IA (editable)",
                "✍️ Título personalizado"
            ],
            horizontal=True,
            key="rad_tit_partes"
        )

        if "Sugerencia de la IA" in opcion_titulo_parte:
            if st.button("✨ Generar sugerencia de Título, Pie de foto y # con IA", key="btn_ia_tit_partes"):
                with st.spinner("Generando título sugerido y textos base con IA..."):
                    sug_p = sugerir_titulo_video_partes(
                        titulo_original=tit_orig,
                        nombre_streamer=nombre_streamer.strip(),
                        idioma=idioma
                    )
                    st.session_state["partes_titulo_ia"] = sug_p.get("titulo_base", tit_orig)
                    st.session_state["partes_post_x_val"] = sug_p.get("post_x", "")
                    st.session_state["partes_tags_val"] = normalizar_hashtags(sug_p.get("hashtags", ""))
                st.rerun()
            titulo_base_parte = st.text_input(
                "Título sugerido por la IA (editable):",
                key="partes_titulo_ia",
                placeholder="Pulsa el botón de arriba o escribe el título..."
            )
        elif "personalizado" in opcion_titulo_parte:
            titulo_base_parte = st.text_input(
                "Escribe tu título personalizado:",
                value="",
                placeholder="Ej. La historia completa del tráiler de GTA VI",
                key="inp_tit_pers_partes"
            )
        else:
            titulo_base_parte = tit_orig
            st.caption(f"Vista previa del título: `Parte 1 | {titulo_base_parte}`")

        cp_txt1, cp_txt2 = st.columns(2)
        with cp_txt1:
            partes_post_x_base = st.text_input(
                "✍️ Pie de foto base (editable):",
                key="partes_post_x_val",
                placeholder="Opcional: si queda vacío usará el título de cada parte"
            )
        with cp_txt2:
            partes_tags_base = st.text_input(
                "🏷️ Hashtags base (4–5 tags, editables):",
                key="partes_tags_val",
                placeholder="#GTA6 #Gaming #Clips #Shorts"
            )

        # Rango de tandas a renderizar
        if total_partes > 0:
            c_tan1, c_tan2, c_tan3 = st.columns([1, 1, 2])
            with c_tan1:
                parte_desde = st.number_input(
                    "Renderizar desde Parte:",
                    min_value=1,
                    max_value=total_partes,
                    value=1,
                    step=1,
                    key="inp_parte_desde"
                )
            with c_tan2:
                parte_hasta = st.number_input(
                    "Hasta Parte:",
                    min_value=1,
                    max_value=total_partes,
                    value=min(total_partes, 5),
                    step=1,
                    key="inp_parte_hasta"
                )
            with c_tan3:
                st.write("")
                st.write("")
                btn_generar_partes = st.button(
                    f"🎬 2. GENERAR PARTES ({int(parte_desde)} a {int(parte_hasta)})",
                    type="primary",
                    width="stretch",
                    key="btn_gen_partes"
                )

            with st.expander(f"📋 Ver lista completa de las {total_partes} partes calculadas"):
                preview_filas = [
                    {
                        "Parte": f"Parte {idx_p}",
                        "Inicio": formatear_segundos_a_reloj(t_i),
                        "Fin": formatear_segundos_a_reloj(t_f),
                        "Duración": f"{int(round(t_f - t_i))}s",
                        "Título": f"Parte {idx_p} | {titulo_base_parte or tit_orig}"
                    }
                    for idx_p, (t_i, t_f) in enumerate(tramos_calc, start=1)
                ]
                st.dataframe(preview_filas, width="stretch", hide_index=True)

            if btn_generar_partes:
                if parte_hasta < parte_desde:
                    st.error("'Hasta Parte' debe ser mayor o igual que 'Desde Parte'.")
                else:
                    source_clean = info_v_act["source"]
                    tit_limpio = (titulo_base_parte or tit_orig).strip()
                    with st.status(
                        f"Preparando y generando Partes {int(parte_desde)} a {int(parte_hasta)} de {total_partes}...",
                        expanded=True
                    ) as status_p:
                        preparar_directorios()
                        asegurar_transcript_minimo(nombre_proyecto, source_clean, idioma)

                        st.write("📥 **[Descarga Única]** Asegurando archivo local en caché para cortar todas las partes sin saturar YouTube...")
                        fuente_local_unica = descargar_video_completo_cache(source_clean, nombre_proyecto)

                        archivo_plan = OUTPUT_DIR / f"{nombre_proyecto}_clips_plan.json"
                        datos_plan = cargar_json_seguro(archivo_plan, {
                            "project_name": nombre_proyecto,
                            "source": source_clean,
                            "clips": []
                        })
                        clips_previos = datos_plan.get("clips", [])
                        max_id = max([int(c.get("clip_id", 0)) for c in clips_previos], default=0)

                        nuevos_ids_partes = []
                        tags_base_usar = partes_tags_base.strip()
                        if not tags_base_usar:
                            tag_s = re.sub(r"[^\wÁÉÍÓÚÜÑáéíóúüñ]", "", nombre_streamer.strip())
                            tags_base_usar = f"#{tag_s} #GTA6 #Gaming #Clips" if tag_s else "#GTA6 #Gaming #Clips #Shorts"

                        for num_p in range(int(parte_desde), int(parte_hasta) + 1):
                            t_i, t_f = tramos_calc[num_p - 1]
                            max_id += 1
                            titulo_parte = f"Parte {num_p} | {tit_limpio}"
                            hook_parte = f"PARTE {num_p} | {tit_limpio}" if partes_hook_con_titulo else f"PARTE {num_p}"
                            post_parte = f"Parte {num_p} - {partes_post_x_base.strip()}" if partes_post_x_base.strip() else titulo_parte
                            tags_parte = combinar_hashtags_con_parte(tags_base_usar, num_p, partes_tag_num)

                            clips_previos.append({
                                "clip_id": max_id,
                                "source": fuente_local_unica,
                                "origen": "partes",
                                "idioma": idioma,
                                "con_subtitulos": bool(partes_con_subs),
                                "sin_anti_corte": True,
                                "start_time": t_i,
                                "end_time": t_f,
                                "viral_score": 95,
                                "hook_pantalla": hook_parte,
                                "titulo_yt_fb": titulo_parte,
                                "post_x": post_parte,
                                "hashtags": tags_parte,
                                "correcciones": []
                            })
                            nuevos_ids_partes.append(max_id)

                        datos_plan["project_name"] = nombre_proyecto
                        datos_plan["source"] = source_clean
                        datos_plan["clips"] = clips_previos
                        guardar_json_seguro(archivo_plan, datos_plan)

                        st.write(f"🎬 **[Módulo 3]** Renderizando {len(nuevos_ids_partes)} partes en modo '{partes_cam_label}'...")
                        producir_clips(
                            nombre_proyecto=nombre_proyecto,
                            modo_camara=partes_cam_key,
                            solo_ids=nuevos_ids_partes,
                            forzar_reemplazo=True
                        )

                        guardar_json_seguro(ULTIMA_TANDA_FILE, {
                            "project": nombre_proyecto,
                            "ids": nuevos_ids_partes,
                            "timestamp": datetime.now().strftime("%H:%M:%S")
                        })
                        status_p.update(
                            label=f"¡Partes {int(parte_desde)} a {int(parte_hasta)} listas! Revisa la Pestaña 1.",
                            state="complete",
                            expanded=False
                        )
                        st.balloons()

guardar_config_sesion_si_cambio({
    "nombre_proyecto": nombre_proyecto,
    "nombre_streamer": nombre_streamer,
    "enfoque_ia": enfoque_ia,
    "source_input": source_input,
    "minuto_inicio": int(minuto_inicio),
    "minuto_fin": int(minuto_fin),
    "cantidad_clips": int(cantidad_clips),
    "modo_camara_label": modo_camara_label,
    "horarios_str": cfg_mem.get("horarios_str", "08:00, 12:15, 12:45, 16:00, 20:00, 20:30"),
    "horarios_memes_str": cfg_mem.get("horarios_memes_str", "09:30, 11:30, 14:30, 17:30, 19:30, 21:30"),
    "horarios_vmemes_str": cfg_mem.get("horarios_vmemes_str", "10:30, 13:30, 16:30, 19:00, 21:00")
})

# --- DATOS SEPARADOS: CLIPS (1-5) | MEMES IMAGEN (7) | MEMES VIDEO (8) ---
st.divider()
todos_clips = recopilar_todos_los_clips()
clips_recien = [c for c in todos_clips if c["recien_generado"] and not c["publicado"] and not c["programado"]]
clips_pendientes = [c for c in todos_clips if not c["publicado"] and not c["programado"]]
clips_programados = sorted(
    [c for c in todos_clips if c["programado"] and not c["publicado"]],
    key=lambda x: x["info_programado"].get("orden_en_cola", 999)
)
clips_publicados = [c for c in todos_clips if c["publicado"]]

# Datos de Memes en Imagen (Pestaña 7)
mapa_memes_prog = obtener_mapa_memes_programados()
dict_memes_pub = cargar_json_seguro(PUBLICADOS_MEMES_FILE, {})
bandeja_memes_pendientes = [
    p for p in cargar_json_seguro(BANDEJA_POSTS_FILE, [])
    if Path(p.get("ruta_jpg", "")).exists()
    and not p.get("publicado")
    and str(Path(p.get("ruta_jpg", "")).resolve()) not in mapa_memes_prog
    and str(Path(p.get("ruta_jpg", "")).resolve()) not in dict_memes_pub
]
lista_memes_programados = sorted(list(mapa_memes_prog.values()), key=lambda x: x["orden_en_cola"])
lista_memes_publicados = list(reversed(list(dict_memes_pub.values())))

# Datos de Memes en Video sin edición (Pestaña 8)
mapa_vmemes_prog = obtener_mapa_vmemes_programados()
dict_vmemes_pub = cargar_json_seguro(PUBLICADOS_VMEMES_FILE, {})
bandeja_vmemes_pendientes = [
    v for v in cargar_json_seguro(BANDEJA_VMEMES_FILE, [])
    if Path(v.get("ruta_mp4", "")).exists()
    and not v.get("publicado")
    and str(Path(v.get("ruta_mp4", "")).resolve()) not in mapa_vmemes_prog
    and str(Path(v.get("ruta_mp4", "")).resolve()) not in dict_vmemes_pub
]
lista_vmemes_programados = sorted(list(mapa_vmemes_prog.values()), key=lambda x: x["orden_en_cola"])
lista_vmemes_publicados = list(reversed(list(dict_vmemes_pub.values())))

st.caption(
    f"📊 **Resumen actual:** "
    f"🔥 Recién: **{len(clips_recien)}** | "
    f"⏳ Clips pend: **{len(clips_pendientes)}** | "
    f"📅 Clips cola: **{len(clips_programados)}** | "
    f"✅ Clips subidos: **{len(clips_publicados)}**  —  "
    f"🖼️ Memes Img: **{len(bandeja_memes_pendientes)}** pend ({len(lista_memes_programados)} cola)  —  "
    f"🎥 Memes Video: **{len(bandeja_vmemes_pendientes)}** pend ({len(lista_vmemes_programados)} cola)"
)

tab_nuevos, tab_pendientes, tab_programados, tab_propio, tab_subidos, tab_metricas, tab_memes, tab_vmemes, tab_tiktok = st.tabs([
    "🔥 1. Recién Generados",
    "⏳ 2. Pendientes por Subir",
    "📅 3. En Cola / Programados",
    "📤 4. Subir Clip Propio",
    "✅ 5. Ya Publicados",
    "📊 6. Métricas de Redes",
    "🖼️ 7. Memes & Noticias (Imagen)",
    "🎥 8. Memes en Video (Sin Edición)",
    "🎵 9. TikTok Studio"
])

with tab_nuevos:
    st.subheader(f"🔥 Última tanda generada ({len(clips_recien)} clips aún sin programar)")
    if not clips_recien:
        st.info("Aquí aparecerán los clips de tu última tanda recién generada que aún no hayas enviado a programar.")
    else:
        cols_n = st.columns(3)
        for idx, c in enumerate(clips_recien):
            uid = c["uid"]
            key_new_t = f"new_t_{uid}"
            if key_new_t in st.session_state:
                st.session_state[key_new_t] = reparar_hashtags_en_titulo_completo(st.session_state[key_new_t])

            with cols_n[idx % 3]:
                with st.container(border=True):
                    st.markdown(f"**🎬 Clip #{c['clip_id']} — `{c['hook']}`**")
                    st.caption(f"{c['origen']} | Score: **{c['score']}/100** | ⏱️ {c['rango_str']}")
                    st.video(c["ruta_mp4"])
                    t_edit = st.text_input("Título YT / IG / FB:", value=c["titulo_yt_fb"], key=key_new_t)

                    b_c1, b_c2, b_c3 = st.columns(3)
                    with b_c1:
                        if st.button("🔄 Re-editar", key=f"new_std_{uid}", width="stretch"):
                            with st.spinner("Sincronizando subtítulos y re-editando..."):
                                producir_clips(
                                    nombre_proyecto=c["project"],
                                    modo_camara=modo_camara,
                                    solo_ids=[c["clip_id"]],
                                    forzar_reemplazo=True
                                )
                            st.rerun()
                    with b_c2:
                        if st.button("⚡ Subir ya", key=f"new_btn_{uid}", width="stretch"):
                            subprocess.Popen(
                                [sys.executable, "modulo4_publicador.py", "subir", c["ruta_mp4"], t_edit, c["post_x"], "yt,meta"],
                                creationflags=FLAGS_SUBPROCESO
                            )
                            st.toast(f"Subiendo {c['hook']}...")
                    with b_c3:
                        if st.button("🗑️ Borrar", key=f"new_del_{uid}", width="stretch"):
                            eliminar_clips_permanentemente([c])
                            st.rerun()

with tab_pendientes:
    st.subheader(f"⏳ Clips Pendientes ({len(clips_pendientes)} disponibles)")
    if not clips_pendientes:
        st.success("🎉 ¡No tienes clips pendientes sin programar! Revisa la pestaña '📅 3. En Cola / Programados'.")
    else:
        uids_pendientes = [c["uid"] for c in clips_pendientes]

        def alternar_seleccion_todos():
            estado_maestro = st.session_state.get("master_select_all_pend", False)
            for u in uids_pendientes:
                st.session_state[f"pend_chk_{u}"] = estado_maestro

        with st.container(border=True):
            st.markdown("#### 📅 Agregar Seleccionados a la Cola Programada")
            c_m1, c_m2, c_m3 = st.columns([1.3, 1.7, 1.3])

            with c_m1:
                tipo_prog = st.radio(
                    "Modo de publicación:",
                    options=[
                        "🎲 Auto-espaciado aleatorio (1h–2h)",
                        "📅 Horarios Fijos del Reloj",
                        "⏱️ Por Intervalos"
                    ]
                )
                opcion_dia = st.radio(
                    "¿Para qué día programar esta tanda?",
                    options=["🟢 Para Hoy", "🌅 Para Mañana", "📆 Elegir fecha en calendario"]
                )
                if opcion_dia == "🌅 Para Mañana":
                    fecha_inicio_obj = (datetime.now() + timedelta(days=1)).date()
                elif opcion_dia == "📆 Elegir fecha en calendario":
                    fecha_inicio_obj = st.date_input("Fecha de inicio:", value=datetime.now().date() + timedelta(days=1))
                else:
                    fecha_inicio_obj = datetime.now().date()

            with c_m2:
                hora_actual_str = datetime.now().strftime("%H:%M")
                if "Auto-espaciado" in tipo_prog:
                    horarios_str = ""
                    intervalo_minutos = 90
                    st.info("🎲 **Modo automático activo:** cada clip sin fecha manual se encadena aleatoriamente **+1h a +2h** tras el último en cola (múltiplos de 5 min).")
                elif "Horarios Fijos" in tipo_prog:
                    horarios_str = st.text_input(
                        f"Horas del reloj — 🕒 Hora actual: {hora_actual_str}",
                        value=cfg_mem.get("horarios_str", "08:00, 12:15, 12:45, 16:00, 20:00, 20:30")
                    )
                    if horarios_str != cfg_mem.get("horarios_str"):
                        nueva_cfg_h = dict(cfg_mem)
                        nueva_cfg_h["horarios_str"] = horarios_str
                        guardar_config_sesion_si_cambio(nueva_cfg_h)
                    st.caption(
                        f"📌 Esta tanda se agendará para el: **{fecha_inicio_obj.strftime('%d/%m/%Y')}**  |  "
                        f"🕒 Hora actual: **{hora_actual_str}**"
                    )
                    intervalo_minutos = 45
                else:
                    intervalo_minutos = st.number_input(
                        f"Minutos entre cada clip — 🕒 Hora actual: {hora_actual_str}",
                        min_value=0,
                        max_value=360,
                        value=45,
                        step=5
                    )
                    horarios_str = ""
                    st.caption(
                        f"📌 Esta tanda se agendará para el: **{fecha_inicio_obj.strftime('%d/%m/%Y')}**  |  "
                        f"🕒 Hora actual: **{hora_actual_str}**"
                    )

                st.checkbox(
                    "✅ Seleccionar / Desmarcar todos los clips pendientes",
                    key="master_select_all_pend",
                    on_change=alternar_seleccion_todos
                )

            with c_m3:
                st.write("")
                btn_lanzar_cola = st.button(
                    "➕ SUMAR SELECCIONADOS A LA COLA",
                    type="primary",
                    width="stretch"
                )
                btn_eliminar_seleccionados = st.button(
                    "🗑️ ELIMINAR SELECCIONADOS",
                    width="stretch"
                )

        por_pag_pend = 9
        total_pags_pend = max(1, (len(clips_pendientes) + por_pag_pend - 1) // por_pag_pend)
        pag_pend = 1
        if total_pags_pend > 1:
            cpag1, cpag2 = st.columns([1.2, 3.8])
            with cpag1:
                pag_pend = int(st.number_input(
                    f"Página (1–{total_pags_pend}):",
                    min_value=1,
                    max_value=total_pags_pend,
                    value=1,
                    step=1,
                    key="pag_pendientes"
                ))
            with cpag2:
                ini_m = (pag_pend - 1) * por_pag_pend + 1
                fin_m = min(pag_pend * por_pag_pend, len(clips_pendientes))
                st.caption(f"Mostrando clips **{ini_m}–{fin_m}** de **{len(clips_pendientes)}** pendientes (la selección masiva aplica a todas las páginas).")

        ini_idx_p = (pag_pend - 1) * por_pag_pend
        clips_pendientes_pagina = clips_pendientes[ini_idx_p:ini_idx_p + por_pag_pend]
        uids_en_pagina = {c["uid"] for c in clips_pendientes_pagina}

        clips_elegidos_para_cola = []
        clips_elegidos_para_borrar = []
        cols_p = st.columns(3)

        for idx, clip in enumerate(clips_pendientes_pagina):
            uid = clip["uid"]
            chk_key = f"pend_chk_{uid}"
            if chk_key not in st.session_state:
                st.session_state[chk_key] = False

            key_pend_t = f"pend_tit_{uid}"
            if key_pend_t in st.session_state:
                st.session_state[key_pend_t] = reparar_hashtags_en_titulo_completo(st.session_state[key_pend_t])

            with cols_p[idx % 3]:
                with st.container(border=True):
                    top1, top2 = st.columns([2.3, 1.2])
                    with top1:
                        st.markdown(f"**🎬 `{clip['hook']}`**")
                    with top2:
                        sel = st.checkbox("✅ Elegir", key=chk_key)

                    st.caption(f"{clip['origen']} | ⏱️ {clip['rango_str']}")
                    st.video(clip["ruta_mp4"])
                    t_yt_edit = st.text_input("Título YT / IG / FB:", value=clip["titulo_yt_fb"], key=key_pend_t)

                    usa_man_c, dt_man_c, err_man_c = render_selector_fecha_hora_tarjeta(
                        key_prefix=f"pend_fh_{uid}",
                        modo="disponible",
                        texto_auto="⏱️ Auto: +1h a 2h tras el último en cola",
                        max_dias=28
                    )
                    if st.button("➕ Enviar a Cola (YT/Meta)", key=f"pend_send1_{uid}", type="primary", width="stretch"):
                        if usa_man_c and (err_man_c or dt_man_c is None):
                            st.error(err_man_c)
                        else:
                            item_uno = {
                                "uid": uid,
                                "nombre": f"{clip['hook']} ({clip['origen']})",
                                "ruta_mp4": clip["ruta_mp4"],
                                "titulo_yt_fb": reparar_hashtags_en_titulo_completo(t_yt_edit),
                                "post_x": clip["post_x"]
                            }
                            if usa_man_c and dt_man_c is not None:
                                item_uno["hora_programada"] = dt_man_c.strftime("%Y-%m-%d %H:%M:%S")
                            agregar_clips_a_cola_persistente(
                                nuevos_clips=[item_uno],
                                modo_clave="auto_aleatorio",
                                fecha_str=datetime.now().strftime("%Y-%m-%d"),
                                intervalo_minutos=90,
                                lista_horas=[]
                            )
                            st.toast(f"📅 '{clip['hook']}' enviado a la cola de YT/Meta.")
                            st.rerun()

                    if sel:
                        item_sel = {
                            "uid": uid,
                            "nombre": f"{clip['hook']} ({clip['origen']})",
                            "ruta_mp4": clip["ruta_mp4"],
                            "titulo_yt_fb": reparar_hashtags_en_titulo_completo(t_yt_edit),
                            "post_x": clip["post_x"]
                        }
                        if usa_man_c and dt_man_c is not None:
                            item_sel["hora_programada"] = dt_man_c.strftime("%Y-%m-%d %H:%M:%S")
                        clips_elegidos_para_cola.append(item_sel)
                        clips_elegidos_para_borrar.append(clip)

                    if clip["project"] != "manual":
                        f_b1, f_b2, f_b3, f_b4 = st.columns(4)
                        with f_b1:
                            if st.button("🔄 Re-edit", key=f"pend_std_{uid}", width="stretch"):
                                with st.spinner("Sincronizando subtítulos y re-editando..."):
                                    producir_clips(
                                        nombre_proyecto=clip["project"],
                                        modo_camara=modo_camara,
                                        solo_ids=[clip["clip_id"]],
                                        forzar_reemplazo=True
                                    )
                                st.rerun()
                        with f_b2:
                            if st.button("⚡ Subir", key=f"pend_now_{uid}", width="stretch"):
                                subprocess.Popen(
                                    [sys.executable, "modulo4_publicador.py", "subir", clip["ruta_mp4"], t_yt_edit, clip["post_x"], "yt,meta"],
                                    creationflags=FLAGS_SUBPROCESO
                                )
                                st.toast(f"Subiendo {clip['hook']}...")
                        with f_b3:
                            if st.button("✔️ Subido", key=f"pend_mark_{uid}", width="stretch"):
                                pub_d = cargar_json_seguro(PUBLICADOS_FILE, {})
                                pub_d[clip["ruta_mp4"]] = {
                                    "uid": uid,
                                    "nombre": clip["hook"],
                                    "ruta_mp4": clip["ruta_mp4"],
                                    "titulo_yt_fb": t_yt_edit,
                                    "redes": ["manual"],
                                    "fecha_publicacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                                }
                                guardar_json_seguro(PUBLICADOS_FILE, pub_d)
                                st.rerun()
                        with f_b4:
                            if st.button("🗑️ Borrar", key=f"pend_del_{uid}", width="stretch"):
                                eliminar_clips_permanentemente([clip])
                                st.rerun()
                    else:
                        f2_b1, f2_b2, f2_b3 = st.columns(3)
                        with f2_b1:
                            if st.button("⚡ Subir", key=f"pend_now_{uid}", width="stretch"):
                                subprocess.Popen(
                                    [sys.executable, "modulo4_publicador.py", "subir", clip["ruta_mp4"], t_yt_edit, clip["post_x"], "yt,meta"],
                                    creationflags=FLAGS_SUBPROCESO
                                )
                                st.toast(f"Subiendo {clip['hook']}...")
                        with f2_b2:
                            if st.button("✔️ Subido", key=f"pend_mark_{uid}", width="stretch"):
                                pub_d = cargar_json_seguro(PUBLICADOS_FILE, {})
                                pub_d[clip["ruta_mp4"]] = {
                                    "uid": uid,
                                    "nombre": clip["hook"],
                                    "ruta_mp4": clip["ruta_mp4"],
                                    "titulo_yt_fb": t_yt_edit,
                                    "redes": ["manual"],
                                    "fecha_publicacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                                }
                                guardar_json_seguro(PUBLICADOS_FILE, pub_d)
                                st.rerun()
                        with f2_b3:
                            if st.button("🗑️ Borrar", key=f"pend_del_{uid}", width="stretch"):
                                eliminar_clips_permanentemente([clip])
                                st.rerun()

        # Incluir también clips seleccionados en otras páginas para mantener selección masiva intacta
        for clip_extra in clips_pendientes:
            uid_ex = clip_extra["uid"]
            if uid_ex in uids_en_pagina:
                continue
            if st.session_state.get(f"pend_chk_{uid_ex}", False):
                tit_ex = st.session_state.get(f"pend_tit_{uid_ex}", clip_extra["titulo_yt_fb"])
                clips_elegidos_para_cola.append({
                    "uid": uid_ex,
                    "nombre": f"{clip_extra['hook']} ({clip_extra['origen']})",
                    "ruta_mp4": clip_extra["ruta_mp4"],
                    "titulo_yt_fb": reparar_hashtags_en_titulo_completo(tit_ex),
                    "post_x": clip_extra["post_x"]
                })
                clips_elegidos_para_borrar.append(clip_extra)

        if btn_eliminar_seleccionados:
            if not clips_elegidos_para_borrar:
                st.warning("⚠️ Marca la casilla '✅ Elegir' en al menos un clip para eliminarlo.")
            else:
                eliminar_clips_permanentemente(clips_elegidos_para_borrar)
                st.session_state["master_select_all_pend"] = False
                st.success(f"🗑️ Se eliminaron {len(clips_elegidos_para_borrar)} clips de Pendientes.")
                st.rerun()

        if btn_lanzar_cola:
            if not clips_elegidos_para_cola:
                st.warning("⚠️ Marca la casilla '✅ Elegir' en al menos un clip.")
            else:
                if "Auto-espaciado" in tipo_prog:
                    modo_clave = "auto_aleatorio"
                elif "Horarios Fijos" in tipo_prog:
                    modo_clave = "horarios_fijos"
                else:
                    modo_clave = "intervalos"
                lista_horas = [h.strip() for h in horarios_str.split(",") if h.strip()] if horarios_str else []
                fecha_str = fecha_inicio_obj.strftime("%Y-%m-%d")

                agregar_clips_a_cola_persistente(
                    nuevos_clips=clips_elegidos_para_cola,
                    modo_clave=modo_clave,
                    fecha_str=fecha_str,
                    intervalo_minutos=int(intervalo_minutos),
                    lista_horas=lista_horas
                )
                for c_sel in clips_elegidos_para_cola:
                    k_sel = f"pend_chk_{c_sel['uid']}"
                    if k_sel in st.session_state:
                        del st.session_state[k_sel]
                st.session_state["master_select_all_pend"] = False
                st.rerun()

with tab_programados:
    st.subheader(f"📅 Cola Persistente de Clips Programados ({len(clips_programados)} en cola)")
    if not clips_programados:
        st.info("No hay clips en la cola programada en este momento.")
    else:
        col_top_prog1, col_top_prog2, col_top_prog3 = st.columns([2.2, 1.5, 1])
        with col_top_prog1:
            st.success(
                f"🛡️ **Cola de Clips Activa:** Tienes **{len(clips_programados)} clips** con fecha y hora asignadas."
            )
        with col_top_prog2:
            if st.button("☁️ SUBIR Y DEJAR PROGRAMADO EN YOUTUBE / META", key="btn_nat_clips", type="primary", width="stretch"):
                subprocess.Popen([sys.executable, "modulo7_programador_nativo.py", "clips"], creationflags=FLAGS_SUBPROCESO)
                st.toast("☁️ Programando toda la cola de clips directamente en las herramientas de YouTube Studio y Meta...")
        with col_top_prog3:
            if st.button("🗑️ Vaciar toda la cola", width="stretch"):
                if COLA_JSON_FILE.exists():
                    os.remove(COLA_JSON_FILE)
                st.rerun()

        mostrar_aviso_fallos_cola(
            [c["info_programado"].get("estado_redes", {}) for c in clips_programados],
            "Clips"
        )

        cols_prog = st.columns(3)
        ahora_dt = datetime.now()
        for idx, clip in enumerate(clips_programados):
            info_p = clip["info_programado"]
            hora_prog_str = info_p.get("hora_programada", "")
            falta_str = ""
            etiqueta_dia = ""
            try:
                dt_obj = datetime.strptime(hora_prog_str, "%Y-%m-%d %H:%M:%S")
                if dt_obj.date() == ahora_dt.date():
                    etiqueta_dia = "🟢 HOY"
                elif dt_obj.date() == (ahora_dt + timedelta(days=1)).date():
                    etiqueta_dia = "🌅 MAÑANA"
                else:
                    etiqueta_dia = f"📆 {dt_obj.strftime('%d/%m/%Y')}"

                seg_faltan = int((dt_obj - ahora_dt).total_seconds())
                if seg_faltan <= 0:
                    falta_str = "🔥 En turno"
                else:
                    horas_f = seg_faltan // 3600
                    min_f = (seg_faltan % 3600) // 60
                    falta_str = f"⏳ {horas_f}h {min_f}m" if horas_f > 0 else f"⏳ {min_f} min"
            except Exception:
                falta_str = "En espera"

            with cols_prog[idx % 3]:
                with st.container(border=True):
                    st.markdown(f"**🕒 #{info_p.get('orden_en_cola')} ({etiqueta_dia}) — `{clip['hook']}`**")
                    st.info(f"⏰ `{hora_prog_str}` ({falta_str})")
                    st.video(clip["ruta_mp4"])
                    st.caption(info_p.get("titulo_cola") or clip["titulo_yt_fb"])
                    renderizar_estado_y_reintento_redes(
                        tipo_cola="clips",
                        item_id=info_p.get("uid") or clip["uid"],
                        estado_redes=info_p.get("estado_redes", {}),
                        errores_redes=info_p.get("errores_redes", {}),
                        incluye_yt=True,
                        key_prefix=f"clip_q_{clip['uid']}"
                    )
                    try:
                        dt_ini_cq = datetime.strptime(hora_prog_str, "%Y-%m-%d %H:%M:%S")
                    except Exception:
                        dt_ini_cq = datetime.now() + timedelta(minutes=35)
                    _, dt_edit_cq, err_edit_cq = render_selector_fecha_hora_tarjeta(
                        key_prefix=f"colaclip_fh_{clip['uid']}",
                        modo="cola",
                        dt_inicial=dt_ini_cq,
                        max_dias=28
                    )
                    cq_b1, cq_b2 = st.columns(2)
                    with cq_b1:
                        if st.button("💾 Actualizar horario", key=f"upd_cola_{clip['uid']}", width="stretch"):
                            if err_edit_cq or dt_edit_cq is None:
                                st.error(err_edit_cq)
                            else:
                                datos_c = cargar_json_seguro(COLA_JSON_FILE, {})
                                for x in datos_c.get("clips", []):
                                    if str(Path(x["ruta_mp4"]).resolve()) == clip["ruta_mp4"]:
                                        x["hora_programada"] = dt_edit_cq.strftime("%Y-%m-%d %H:%M:%S")
                                datos_c["clips"] = sorted(
                                    datos_c.get("clips", []),
                                    key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59")
                                )
                                guardar_json_seguro(COLA_JSON_FILE, datos_c)
                                st.rerun()
                    with cq_b2:
                        if st.button("❌ Quitar de la cola", key=f"rem_cola_{clip['uid']}", width="stretch"):
                            datos_c = cargar_json_seguro(COLA_JSON_FILE, {})
                            nuevos_c = [
                                x for x in datos_c.get("clips", [])
                                if str(Path(x["ruta_mp4"]).resolve()) != clip["ruta_mp4"]
                            ]
                            datos_c["clips"] = nuevos_c
                            guardar_json_seguro(COLA_JSON_FILE, datos_c)
                            st.rerun()

with tab_propio:
    st.subheader("📤 Agregar un Clip Propio o Descargado a la Cola de Pendientes")
    with st.container(border=True):
        archivo_subido = st.file_uploader("Selecciona o arrastra tu video .MP4 aquí:", type=["mp4", "mov", "mkv"])
        c_p1, c_p2 = st.columns(2)
        with c_p1:
            hook_propio = st.text_input("Identificador / Nombre corto:", value="CLIP PROPIO GTA VI")
            titulo_propio = st.text_input(
                "Título y Hashtags para YouTube Shorts / Instagram / Facebook:",
                value="¡Momento épico en directo! 🔥 #GTA6 #GTAVI #ChikenClips #Gaming #Clips"
            )
        with c_p2:
            post_x_propio = st.text_input(
                "Texto para X (Opcional):",
                value="Esto acaba de pasar y es cine puro #GTA6 #ChikenClips"
            )

        if st.button("➕ GUARDAR Y ENVIAR A PENDIENTES", type="primary", width="stretch"):
            if not archivo_subido:
                st.error("Primero selecciona un archivo de video .mp4.")
            else:
                carpeta_manual = OUTPUT_BASE / datetime.now().strftime("%Y-%m-%d") / "clips_propios"
                carpeta_manual.mkdir(parents=True, exist_ok=True)
                ts_id = int(datetime.now().timestamp())
                ruta_destino = carpeta_manual / f"propio_{ts_id}_{archivo_subido.name}"
                with open(ruta_destino, "wb") as f_out:
                    f_out.write(archivo_subido.getbuffer())

                lista_propios = cargar_json_seguro(CUSTOM_CLIPS_FILE, [])
                nuevo_id = len(lista_propios) + 1
                lista_propios.append({
                    "uid": f"propio_{ts_id}",
                    "clip_id": nuevo_id,
                    "hook": hook_propio,
                    "ruta_mp4": str(ruta_destino.resolve()),
                    "titulo_yt_fb": reparar_hashtags_en_titulo_completo(titulo_propio),
                    "post_x": reparar_hashtags_en_titulo_completo(post_x_propio),
                    "fecha_creacion": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                })
                guardar_json_seguro(CUSTOM_CLIPS_FILE, lista_propios)
                st.success("✅ ¡Clip propio guardado! Ya lo tienes disponible en '2. Pendientes por Subir'.")
                st.rerun()

with tab_subidos:
    st.subheader(f"✅ Clips que ya se subieron a tus redes ({len(clips_publicados)})")
    if not clips_publicados:
        st.info("Todavía no hay clips registrados como publicados.")
    else:
        por_pag_pub = 9
        total_pags_pub = max(1, (len(clips_publicados) + por_pag_pub - 1) // por_pag_pub)
        csub1, csub2 = st.columns([1.4, 2.6])
        with csub1:
            mostrar_prev_subidos = st.checkbox("👁️ Mostrar vista previa de videos", value=False, key="chk_prev_subidos")
        with csub2:
            if total_pags_pub > 1:
                pag_pub = int(st.number_input(
                    f"Página publicados (1–{total_pags_pub}):",
                    min_value=1,
                    max_value=total_pags_pub,
                    value=1,
                    step=1,
                    key="pag_publicados"
                ))
            else:
                pag_pub = 1

        ini_pub = (pag_pub - 1) * por_pag_pub
        clips_publicados_pagina = clips_publicados[ini_pub:ini_pub + por_pag_pub]

        cols_s = st.columns(3)
        for idx, clip in enumerate(clips_publicados_pagina):
            info_pub = clip.get("info_publicado", {})
            with cols_s[idx % 3]:
                with st.container(border=True):
                    st.markdown(f"**✅ `{clip['hook']}`**")
                    st.caption(
                        f"📅 **{info_pub.get('fecha_publicacion', 'Reciente')}** | "
                        f"Redes: `{', '.join(info_pub.get('redes', ['yt', 'meta'])).upper()}`"
                    )
                    if mostrar_prev_subidos:
                        st.video(clip["ruta_mp4"])
                    st.caption(clip["titulo_yt_fb"])
                    if st.button("↩️ Devolver a Pendientes", key=f"unpub_{clip['uid']}", width="stretch"):
                        pub_d = cargar_json_seguro(PUBLICADOS_FILE, {})
                        if clip["ruta_mp4"] in pub_d:
                            del pub_d[clip["ruta_mp4"]]
                            guardar_json_seguro(PUBLICADOS_FILE, pub_d)
                            st.rerun()

with tab_metricas:
    st.subheader("📊 Rendimiento de tus Clips en YouTube Shorts y Meta (FB / IG)")
    col_met1, col_met2 = st.columns([2, 1])
    with col_met1:
        st.write("Escanea automáticamente tus paneles de **YouTube Studio** y **Meta Business Suite** para ver cuántas vistas, likes y reacciones lleva cada clip subido.")
    with col_met2:
        if st.button("🔄 Escanear Métricas Ahora (Abrir Bot Lector)", type="primary", width="stretch"):
            subprocess.Popen([sys.executable, "modulo4_publicador.py", "metricas"], creationflags=FLAGS_SUBPROCESO)
            st.toast("Escaneando YouTube Studio y Meta Business Suite (tarda ~20 segundos)...")

    datos_m = cargar_json_seguro(METRICAS_FILE, {})
    if not datos_m:
        st.info("Pulsa el botón '🔄 Escanear Métricas Ahora' arriba a la derecha para traer las estadísticas actuales de tus canales.")
    else:
        st.caption(f"🕒 Última sincronización: **{datos_m.get('ultima_actualizacion', '-')}** (Pulsa `R` o recarga tras 20s si acabas de escanear)")
        col_yt, col_meta = st.columns(2)
        with col_yt:
            st.markdown("#### 🔴 YouTube Shorts (Últimos 15 videos)")
            lista_yt = datos_m.get("youtube", [])
            if lista_yt:
                st.dataframe(lista_yt, width="stretch", hide_index=True)
            else:
                st.caption("No se detectaron videos aún o falta iniciar sesión en YouTube Studio.")

        with col_meta:
            st.markdown("#### 🔵 Meta Business Suite — FB & IG Reels (Últimos 15)")
            lista_meta = datos_m.get("meta", [])
            if lista_meta:
                st.dataframe(lista_meta, width="stretch", hide_index=True)
            else:
                st.caption("No se detectaron Reels publicados aún en Meta Business Suite.")

# =========================================================
# PESTAÑA 7: PUBLICADOR APARTE DE MEMES, NOTICIAS & CURIOSIDADES (IMAGEN)
# =========================================================
with tab_memes:
    st.subheader(
        f"🖼️ Publicador Aparte de Memes, Noticias y Curiosidades en Imagen "
        f"({len(bandeja_memes_pendientes)} en bandeja | {len(lista_memes_programados)} en cola | {len(lista_memes_publicados)} subidos)"
    )

    subtab_bandeja, subtab_cola_img, subtab_pub_img = st.tabs([
        "📥 7.1 Bandeja para Filtrar y Editar",
        "📅 7.2 Cola Programada de Memes (Imagen)",
        "✅ 7.3 Memes Ya Publicados"
    ])

    with subtab_bandeja:
        with st.container(border=True):
            col_g1, col_g2, col_g3 = st.columns([1.4, 1.2, 1.4])
            with col_g1:
                modo_busq_label = st.radio(
                    "¿Qué quieres buscar en esta tanda?",
                    options=[
                        "🔥 Mix Completo (Memes + Noticias + Curiosidades)",
                        "😂 Solo Memes en Español (Sin Marcas de Agua)",
                        "📰🔍 Solo Noticias y Curiosidades del Juego"
                    ]
                )
                if "Solo Memes" in modo_busq_label:
                    modo_busq_key = "memes"
                elif "Solo Noticias" in modo_busq_label:
                    modo_busq_key = "noticias_curiosidades"
                else:
                    modo_busq_key = "todos"

            with col_g2:
                cant_buscar_img = st.slider(
                    "Cantidad de imágenes a traer:",
                    min_value=5,
                    max_value=15,
                    value=10,
                    step=1
                )
                st.caption("Trae 10 o 15 imágenes, recorta o edita el texto blanco si quieres y programa las que elijas.")

            with col_g3:
                st.write("")
                if st.button(f"🔍 BUSCAR {cant_buscar_img} IMÁGENES NUEVAS DE GTA 6", type="primary", width="stretch"):
                    with st.status(f"Buscando y armando {cant_buscar_img} posts de GTA 6...", expanded=True) as st_img:
                        st.write("🌐 Recargando motor v3 y escaneando fuentes masivas...")
                        importlib.reload(modulo5_memes_noticias)
                        nuevos_p = modulo5_memes_noticias.generar_tanda_memes_noticias_curiosidades(
                            cantidad_deseada=int(cant_buscar_img),
                            modo_busqueda=modo_busq_key
                        )
                        st_img.update(label=f"¡{len(nuevos_p)} imágenes nuevas listas!", state="complete", expanded=False)
                    st.rerun()

                if st.button("🔄 Limpiar historial de imágenes vistas", width="stretch"):
                    importlib.reload(modulo5_memes_noticias)
                    modulo5_memes_noticias.limpiar_historial_busqueda_memes()
                    st.toast("Historial de búsqueda de imágenes reiniciado.")

        if not bandeja_memes_pendientes:
            st.info("No tienes imágenes en la bandeja. Pulsa '🔍 BUSCAR IMÁGENES NUEVAS DE GTA 6' arriba para traer un lote.")
        else:
            ids_memes_bandeja = [p["id"] for p in bandeja_memes_pendientes]

            def alternar_sel_todos_memes():
                est_m = st.session_state.get("master_sel_all_memes", False)
                for mid in ids_memes_bandeja:
                    st.session_state[f"chk_img_{mid}"] = est_m

            with st.container(border=True):
                st.markdown("#### 📅 Programar Imágenes Seleccionadas en el Publicador Aparte de Memes")
                cm_i1, cm_i2, cm_i3 = st.columns([1.3, 1.7, 1.3])
                with cm_i1:
                    tipo_prog_img = st.radio(
                        "Modo de horario para memes:",
                        options=["🎲 Auto-espaciado aleatorio (1h–2h)", "📅 Horarios Fijos del Reloj", "⏱️ Por Intervalos"],
                        key="rad_prog_img"
                    )
                    dia_prog_img = st.radio(
                        "Día a programar las imágenes:",
                        options=["🟢 Para Hoy", "🌅 Para Mañana", "📆 Elegir fecha en calendario"],
                        key="rad_dia_img"
                    )
                    if dia_prog_img == "🌅 Para Mañana":
                        fecha_img_obj = (datetime.now() + timedelta(days=1)).date()
                    elif dia_prog_img == "📆 Elegir fecha en calendario":
                        fecha_img_obj = st.date_input("Fecha para imágenes:", value=datetime.now().date() + timedelta(days=1), key="dt_inp_img")
                    else:
                        fecha_img_obj = datetime.now().date()

                with cm_i2:
                    hora_act_img = datetime.now().strftime("%H:%M")
                    if "Auto-espaciado" in tipo_prog_img:
                        horas_img_str = ""
                        interv_img = 90
                        st.info("🎲 **Automático:** cada imagen sin fecha manual se encadena **+1h a +2h** tras la última en cola.")
                    elif "Horarios Fijos" in tipo_prog_img:
                        horas_img_str = st.text_input(
                            f"Horas del reloj (Memes) — 🕒 Hora actual: {hora_act_img}",
                            value=cfg_mem.get("horarios_memes_str", "09:30, 11:30, 14:30, 17:30, 19:30, 21:30"),
                            key="inp_horas_img"
                        )
                        if horas_img_str != cfg_mem.get("horarios_memes_str"):
                            nueva_cfg_m = dict(cfg_mem)
                            nueva_cfg_m["horarios_memes_str"] = horas_img_str
                            guardar_config_sesion_si_cambio(nueva_cfg_m)
                        interv_img = 60
                    else:
                        interv_img = st.number_input(
                            f"Minutos entre cada imagen — 🕒 Hora actual: {hora_act_img}",
                            min_value=10,
                            max_value=360,
                            value=90,
                            step=15,
                            key="inp_int_img"
                        )
                        horas_img_str = ""
                    st.caption(
                        f"📌 Esta tanda se agendará para el: **{fecha_img_obj.strftime('%d/%m/%Y')}**  |  "
                        f"🕒 Hora actual: **{hora_act_img}**"
                    )
                    st.checkbox(
                        "✅ Seleccionar / Desmarcar todas las imágenes",
                        key="master_sel_all_memes",
                        on_change=alternar_sel_todos_memes
                    )

                with cm_i3:
                    st.write("")
                    btn_prog_imgs = st.button("➕ PROGRAMAR MEMES ELEGIDOS", type="primary", width="stretch")
                    btn_del_imgs = st.button("🗑️ BORRAR MEMES ELEGIDOS", width="stretch")

            imgs_elegidas_cola = []
            ids_elegidos_borrar = []
            cols_im = st.columns(3)

            for idx, p_item in enumerate(bandeja_memes_pendientes):
                pid = p_item["id"]
                chk_img_k = f"chk_img_{pid}"
                if chk_img_k not in st.session_state:
                    st.session_state[chk_img_k] = False

                cat_badge = p_item.get("categoria", "MEME")
                icono_cat = "😂" if cat_badge == "MEME" else ("📰" if cat_badge == "NOTICIA" else "🔍")

                with cols_im[idx % 3]:
                    with st.container(border=True):
                        h_c1, h_c2 = st.columns([2.2, 1.2])
                        with h_c1:
                            st.markdown(f"**{icono_cat} {cat_badge} #{idx+1}**")
                        with h_c2:
                            sel_im = st.checkbox("✅ Elegir", key=chk_img_k)

                        st.image(p_item["ruta_jpg"])

                        nuevo_txt_blanco = st.text_input(
                            "Texto del rectángulo blanco arriba (vacío = sin barra blanca):",
                            value=p_item.get("titulo_imagen", ""),
                            key=f"txt_bl_{pid}"
                        )
                        nuevo_crop_top = st.slider(
                            "✂️ Recortar franja superior (%):",
                            min_value=0,
                            max_value=55,
                            value=int(p_item.get("crop_top_pct", 0)),
                            step=2,
                            key=f"crop_t_{pid}"
                        )
                        nuevo_cap = st.text_area(
                            "Texto del post (FB / IG):",
                            value=p_item.get("caption_completo", ""),
                            height=110,
                            key=f"cap_im_{pid}"
                        )

                        usa_man_im, dt_man_im, err_man_im = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"mimg_fh_{pid}",
                            modo="disponible",
                            texto_auto="⏱️ Auto: +1h a 2h tras el último en cola",
                            max_dias=28
                        )
                        if st.button("➕ Enviar a Cola (Meta)", key=f"mimg_send1_{pid}", type="primary", width="stretch"):
                            if usa_man_im and (err_man_im or dt_man_im is None):
                                st.error(err_man_im)
                            else:
                                item_im_1 = {
                                    "id": pid,
                                    "categoria": cat_badge,
                                    "nombre": f"[{cat_badge}] {nuevo_txt_blanco[:32] or pid}",
                                    "titulo_imagen": nuevo_txt_blanco,
                                    "ruta_jpg": str(Path(p_item["ruta_jpg"]).resolve()),
                                    "caption_completo": reparar_hashtags_en_titulo_completo(nuevo_cap)
                                }
                                if usa_man_im and dt_man_im is not None:
                                    item_im_1["hora_programada"] = dt_man_im.strftime("%Y-%m-%d %H:%M:%S")
                                agregar_memes_a_cola_persistente(
                                    nuevos_memes=[item_im_1],
                                    modo_clave="auto_aleatorio",
                                    fecha_str=datetime.now().strftime("%Y-%m-%d"),
                                    intervalo_minutos=90,
                                    lista_horas=[]
                                )
                                st.toast("🖼️ Imagen enviada a la cola programada.")
                                st.rerun()

                        if sel_im:
                            item_im_s = {
                                "id": pid,
                                "categoria": cat_badge,
                                "nombre": f"[{cat_badge}] {nuevo_txt_blanco[:32] or pid}",
                                "titulo_imagen": nuevo_txt_blanco,
                                "ruta_jpg": str(Path(p_item["ruta_jpg"]).resolve()),
                                "caption_completo": reparar_hashtags_en_titulo_completo(nuevo_cap)
                            }
                            if usa_man_im and dt_man_im is not None:
                                item_im_s["hora_programada"] = dt_man_im.strftime("%Y-%m-%d %H:%M:%S")
                            imgs_elegidas_cola.append(item_im_s)
                            ids_elegidos_borrar.append(pid)

                        bi_1, bi_2, bi_3 = st.columns(3)
                        with bi_1:
                            if st.button("🎨 Re-estampar", key=f"re_im_{pid}", width="stretch"):
                                with st.spinner("Recortando y actualizando imagen..."):
                                    importlib.reload(modulo5_memes_noticias)
                                    modulo5_memes_noticias.reestampar_post_existente(
                                        pid,
                                        nuevo_txt_blanco,
                                        nuevo_cap,
                                        recorte_top_manual=int(nuevo_crop_top)
                                    )
                                st.rerun()
                        with bi_2:
                            if st.button("⚡ Subir ya", key=f"up_im_{pid}", width="stretch"):
                                subprocess.Popen(
                                    [sys.executable, "modulo5_memes_noticias.py", "subir_img", p_item["ruta_jpg"], nuevo_cap],
                                    creationflags=FLAGS_SUBPROCESO
                                )
                                st.toast(f"Subiendo imagen {pid} con modulo5_memes_noticias.py...")
                        with bi_3:
                            if st.button("🗑️ Descartar", key=f"del_im_{pid}", width="stretch"):
                                eliminar_memes_permanentemente([pid])
                                st.rerun()

            if btn_del_imgs:
                if not ids_elegidos_borrar:
                    st.warning("⚠️ Marca '✅ Elegir' en las imágenes que quieras descartar.")
                else:
                    eliminar_memes_permanentemente(ids_elegidos_borrar)
                    st.session_state["master_sel_all_memes"] = False
                    st.rerun()

            if btn_prog_imgs:
                if not imgs_elegidas_cola:
                    st.warning("⚠️ Marca '✅ Elegir' en al menos una imagen para programarla.")
                else:
                    if "Auto-espaciado" in tipo_prog_img:
                        modo_c_img = "auto_aleatorio"
                    elif "Horarios Fijos" in tipo_prog_img:
                        modo_c_img = "horarios_fijos"
                    else:
                        modo_c_img = "intervalos"
                    lista_h_img = [h.strip() for h in horas_img_str.split(",") if h.strip()] if horas_img_str else []
                    f_img_str = fecha_img_obj.strftime("%Y-%m-%d")

                    agregar_memes_a_cola_persistente(
                        nuevos_memes=imgs_elegidas_cola,
                        modo_clave=modo_c_img,
                        fecha_str=f_img_str,
                        intervalo_minutos=int(interv_img),
                        lista_horas=lista_h_img
                    )
                    for m_sel in imgs_elegidas_cola:
                        k_m = f"chk_img_{m_sel['id']}"
                        if k_m in st.session_state:
                            del st.session_state[k_m]
                    st.session_state["master_sel_all_memes"] = False
                    st.success(f"🎉 ¡{len(imgs_elegidas_cola)} imágenes agendadas en la Sub-pestaña 7.2!")
                    st.rerun()

    with subtab_cola_img:
        st.markdown(f"#### 📅 Cola Programada Exclusiva de Memes en Imagen ({len(lista_memes_programados)} en cola)")
        if not lista_memes_programados:
            st.info("No tienes memes/imágenes programados en cola en este momento.")
        else:
            cm_top1, cm_top2, cm_top3 = st.columns([2.2, 1.5, 1])
            with cm_top1:
                st.success(
                    f"🛡️ **Cola de Imágenes Activa:** Tienes **{len(lista_memes_programados)} imágenes** agendadas."
                )
            with cm_top2:
                if st.button("☁️ SUBIR Y DEJAR PROGRAMADO EN META", key="btn_nat_memes_img", type="primary", width="stretch"):
                    subprocess.Popen([sys.executable, "modulo7_programador_nativo.py", "memes_img"], creationflags=FLAGS_SUBPROCESO)
                    st.toast("☁️ Subiendo y dejando programadas todas las imágenes directamente en Meta Business Suite...")
            with cm_top3:
                if st.button("🗑️ Vaciar cola de memes", width="stretch"):
                    if COLA_PROG_MEMES_FILE.exists():
                        os.remove(COLA_PROG_MEMES_FILE)
                    st.rerun()

            mostrar_aviso_fallos_cola(
                [m.get("estado_redes", {}) for m in lista_memes_programados],
                "Memes en Imagen"
            )

            cols_mp = st.columns(3)
            ahora_dt = datetime.now()
            for idx, m_prog in enumerate(lista_memes_programados):
                hora_p = m_prog.get("hora_programada", "")
                falta_s = ""
                etiq_d = ""
                try:
                    dt_o = datetime.strptime(hora_p, "%Y-%m-%d %H:%M:%S")
                    if dt_o.date() == ahora_dt.date():
                        etiq_d = "🟢 HOY"
                    elif dt_o.date() == (ahora_dt + timedelta(days=1)).date():
                        etiq_d = "🌅 MAÑANA"
                    else:
                        etiq_d = f"📆 {dt_o.strftime('%d/%m/%Y')}"

                    seg_f = int((dt_o - ahora_dt).total_seconds())
                    if seg_f <= 0:
                        falta_s = "🔥 Subiendo"
                    else:
                        hf = seg_f // 3600
                        mf = (seg_f % 3600) // 60
                        falta_s = f"⏳ {hf}h {mf}m" if hf > 0 else f"⏳ {mf} min"
                except Exception:
                    falta_s = "En espera"

                with cols_mp[idx % 3]:
                    with st.container(border=True):
                        st.markdown(f"**🕒 #{m_prog['orden_en_cola']} ({etiq_d}) — `{m_prog['nombre']}`**")
                        st.info(f"⏰ `{hora_p}` ({falta_s})")
                        st.image(m_prog["ruta_jpg"])
                        st.caption(m_prog["caption_completo"])
                        renderizar_estado_y_reintento_redes(
                            tipo_cola="memes_img",
                            item_id=m_prog.get("id") or m_prog["ruta_jpg"],
                            estado_redes=m_prog.get("estado_redes", {}),
                            errores_redes=m_prog.get("errores_redes", {}),
                            incluye_yt=False,
                            key_prefix=f"mimg_q_{idx}"
                        )
                        try:
                            dt_ini_mq = datetime.strptime(hora_p, "%Y-%m-%d %H:%M:%S")
                        except Exception:
                            dt_ini_mq = datetime.now() + timedelta(minutes=35)
                        _, dt_edit_mq, err_edit_mq = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"colamimg_fh_{idx}_{m_prog.get('id', idx)}",
                            modo="cola",
                            dt_inicial=dt_ini_mq,
                            max_dias=28
                        )
                        mq_b1, mq_b2 = st.columns(2)
                        with mq_b1:
                            if st.button("💾 Actualizar horario", key=f"upd_m_cola_{idx}", width="stretch"):
                                if err_edit_mq or dt_edit_mq is None:
                                    st.error(err_edit_mq)
                                else:
                                    datos_cm = cargar_json_seguro(COLA_PROG_MEMES_FILE, {})
                                    for x in datos_cm.get("memes", []):
                                        if str(Path(x["ruta_jpg"]).resolve()) == m_prog["ruta_jpg"]:
                                            x["hora_programada"] = dt_edit_mq.strftime("%Y-%m-%d %H:%M:%S")
                                    datos_cm["memes"] = sorted(
                                        datos_cm.get("memes", []),
                                        key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59")
                                    )
                                    guardar_json_seguro(COLA_PROG_MEMES_FILE, datos_cm)
                                    st.rerun()
                        with mq_b2:
                            if st.button("❌ Devolver a Bandeja", key=f"rem_m_cola_{idx}", width="stretch"):
                                datos_cm = cargar_json_seguro(COLA_PROG_MEMES_FILE, {})
                                datos_cm["memes"] = [
                                    x for x in datos_cm.get("memes", [])
                                    if str(Path(x["ruta_jpg"]).resolve()) != m_prog["ruta_jpg"]
                                ]
                                guardar_json_seguro(COLA_PROG_MEMES_FILE, datos_cm)
                                st.rerun()

    with subtab_pub_img:
        st.markdown(f"#### ✅ Historial de Memes, Noticias y Curiosidades Publicados ({len(lista_memes_publicados)})")
        if not lista_memes_publicados:
            st.info("Todavía no hay imágenes registradas como publicadas.")
        else:
            cols_mpub = st.columns(3)
            for idx, m_pub in enumerate(lista_memes_publicados):
                with cols_mpub[idx % 3]:
                    with st.container(border=True):
                        st.markdown(f"**✅ `{m_pub.get('titulo_imagen') or m_pub.get('id')}`**")
                        st.caption(f"📅 Publicado: **{m_pub.get('fecha_publicacion', 'Reciente')}**")
                        if Path(m_pub.get("ruta_jpg", "")).exists():
                            st.image(m_pub["ruta_jpg"])
                        st.caption(m_pub.get("caption_completo", ""))

# =========================================================
# PESTAÑA 8: BUSCADOR DE MEMES EN VIDEO (.MP4 SIN EDICIÓN NI MARCA DE AGUA)
# =========================================================
with tab_vmemes:
    st.subheader(
        f"🎥 Buscador de Memes en Video de GTA VI — Sin Edición "
        f"({len(bandeja_vmemes_pendientes)} en bandeja | {len(lista_vmemes_programados)} en cola | {len(lista_vmemes_publicados)} subidos)"
    )

    subtab_vm_bandeja, subtab_vm_cola, subtab_vm_pub = st.tabs([
        "📥 8.1 Bandeja de Videos Meme",
        "📅 8.2 Cola Programada de Videos Meme",
        "✅ 8.3 Videos Meme Ya Publicados"
    ])

    with subtab_vm_bandeja:
        with st.container(border=True):
            cv_1, cv_2, cv_3 = st.columns([1.5, 1.2, 1.3])
            with cv_1:
                st.markdown("**🎬 Búsqueda Automática de Memes en Video (.MP4)**")
                st.caption("Busca videos cortos de memes de GTA VI sin marca de agua y los guarda tal cual, sin meterles edición ni subtítulos encima.")
            with cv_2:
                cant_buscar_vm = st.slider(
                    "Cantidad de videos meme a buscar:",
                    min_value=3,
                    max_value=15,
                    value=8,
                    step=1,
                    key="sl_cant_vm"
                )
            with cv_3:
                st.write("")
                if st.button(f"🔍 BUSCAR {cant_buscar_vm} MEMES EN VIDEO", type="primary", width="stretch"):
                    with st.status(f"Buscando y descargando {cant_buscar_vm} videos meme de GTA VI...", expanded=True) as st_vm:
                        importlib.reload(modulo6_memes_video)
                        nuevos_vm = modulo6_memes_video.buscar_y_descargar_memes_video_gta6(
                            cantidad_deseada=int(cant_buscar_vm)
                        )
                        st_vm.update(label=f"¡{len(nuevos_vm)} videos meme descargados!", state="complete", expanded=False)
                    st.rerun()

                if st.button("🔄 Limpiar historial de videos meme vistos", width="stretch"):
                    importlib.reload(modulo6_memes_video)
                    modulo6_memes_video.limpiar_historial_vmemes()
                    st.toast("Historial de búsqueda de videos meme reiniciado.")

        if not bandeja_vmemes_pendientes:
            st.info("No tienes videos meme en la bandeja. Pulsa '🔍 BUSCAR MEMES EN VIDEO' arriba para descargar un lote.")
        else:
            ids_vm_bandeja = [v["id"] for v in bandeja_vmemes_pendientes]

            def alternar_sel_todos_vmemes():
                est_vm = st.session_state.get("master_sel_all_vmemes", False)
                for vmid in ids_vm_bandeja:
                    st.session_state[f"chk_vm_{vmid}"] = est_vm

            with st.container(border=True):
                st.markdown("#### 📅 Programar Videos Meme Seleccionados")
                cvm_1, cvm_2, cvm_3 = st.columns([1.3, 1.7, 1.3])
                with cvm_1:
                    tipo_prog_vm = st.radio(
                        "Modo de horario para videos meme:",
                        options=["🎲 Auto-espaciado aleatorio (1h–2h)", "📅 Horarios Fijos del Reloj", "⏱️ Por Intervalos"],
                        key="rad_prog_vm"
                    )
                    dia_prog_vm = st.radio(
                        "Día a programar los videos meme:",
                        options=["🟢 Para Hoy", "🌅 Para Mañana", "📆 Elegir fecha en calendario"],
                        key="rad_dia_vm"
                    )
                    if dia_prog_vm == "🌅 Para Mañana":
                        fecha_vm_obj = (datetime.now() + timedelta(days=1)).date()
                    elif dia_prog_vm == "📆 Elegir fecha en calendario":
                        fecha_vm_obj = st.date_input("Fecha para videos meme:", value=datetime.now().date() + timedelta(days=1), key="dt_inp_vm")
                    else:
                        fecha_vm_obj = datetime.now().date()

                with cvm_2:
                    hora_act_vm = datetime.now().strftime("%H:%M")
                    if "Auto-espaciado" in tipo_prog_vm:
                        horas_vm_str = ""
                        interv_vm = 90
                        st.info("🎲 **Automático:** cada video meme sin fecha manual se encadena **+1h a +2h** tras el último en cola.")
                    elif "Horarios Fijos" in tipo_prog_vm:
                        horas_vm_str = st.text_input(
                            f"Horas del reloj (Videos Meme) — 🕒 Hora actual: {hora_act_vm}",
                            value=cfg_mem.get("horarios_vmemes_str", "10:30, 13:30, 16:30, 19:00, 21:00"),
                            key="inp_horas_vm"
                        )
                        if horas_vm_str != cfg_mem.get("horarios_vmemes_str"):
                            nueva_cfg_vm = dict(cfg_mem)
                            nueva_cfg_vm["horarios_vmemes_str"] = horas_vm_str
                            guardar_config_sesion_si_cambio(nueva_cfg_vm)
                        interv_vm = 60
                    else:
                        interv_vm = st.number_input(
                            f"Minutos entre cada video meme — 🕒 Hora actual: {hora_act_vm}",
                            min_value=10,
                            max_value=360,
                            value=90,
                            step=15,
                            key="inp_int_vm"
                        )
                        horas_vm_str = ""
                    st.caption(
                        f"📌 Esta tanda se agendará para el: **{fecha_vm_obj.strftime('%d/%m/%Y')}**  |  "
                        f"🕒 Hora actual: **{hora_act_vm}**"
                    )
                    st.checkbox(
                        "✅ Seleccionar / Desmarcar todos los videos meme",
                        key="master_sel_all_vmemes",
                        on_change=alternar_sel_todos_vmemes
                    )

                with cvm_3:
                    st.write("")
                    btn_prog_vms = st.button("➕ PROGRAMAR VIDEOS MEME ELEGIDOS", type="primary", width="stretch")
                    btn_del_vms = st.button("🗑️ BORRAR VIDEOS MEME ELEGIDOS", width="stretch")

            por_pag_vm = 9
            total_pags_vm = max(1, (len(bandeja_vmemes_pendientes) + por_pag_vm - 1) // por_pag_vm)
            pag_vm = 1
            if total_pags_vm > 1:
                pag_vm = int(st.number_input(
                    f"Página videos meme (1–{total_pags_vm}):",
                    min_value=1,
                    max_value=total_pags_vm,
                    value=1,
                    step=1,
                    key="pag_vmemes_bandeja"
                ))
            ini_vm = (pag_vm - 1) * por_pag_vm
            vmemes_pagina = bandeja_vmemes_pendientes[ini_vm:ini_vm + por_pag_vm]
            ids_vm_en_pagina = {v["id"] for v in vmemes_pagina}

            vms_elegidos_cola = []
            ids_vm_borrar = []
            cols_vm = st.columns(3)

            for idx, vm_item in enumerate(vmemes_pagina):
                vid_id = vm_item["id"]
                chk_vm_k = f"chk_vm_{vid_id}"
                if chk_vm_k not in st.session_state:
                    st.session_state[chk_vm_k] = False

                with cols_vm[idx % 3]:
                    with st.container(border=True):
                        hv_1, hv_2 = st.columns([2.2, 1.2])
                        with hv_1:
                            st.markdown(f"**🎥 VIDEO MEME #{idx+1}**")
                        with hv_2:
                            sel_vm = st.checkbox("✅ Elegir", key=chk_vm_k)

                        st.video(vm_item["ruta_mp4"])
                        st.caption(f"Original: {vm_item.get('titulo_original', '')[:65]}")

                        t_vm_edit = st.text_input(
                            "Título y #Hashtags (YT / IG / FB):",
                            value=vm_item.get("titulo_yt_fb", ""),
                            key=f"tit_vm_{vid_id}"
                        )

                        usa_man_vm, dt_man_vm, err_man_vm = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"vmem_fh_{vid_id}",
                            modo="disponible",
                            texto_auto="⏱️ Auto: +1h a 2h tras el último en cola",
                            max_dias=28
                        )
                        if st.button("➕ Enviar a Cola (YT/Meta)", key=f"vmem_send1_{vid_id}", type="primary", width="stretch"):
                            if usa_man_vm and (err_man_vm or dt_man_vm is None):
                                st.error(err_man_vm)
                            else:
                                item_vm_1 = {
                                    "id": vid_id,
                                    "nombre": f"[VIDEO MEME] {t_vm_edit[:32] or vid_id}",
                                    "ruta_mp4": str(Path(vm_item["ruta_mp4"]).resolve()),
                                    "titulo_yt_fb": reparar_hashtags_en_titulo_completo(t_vm_edit)
                                }
                                if usa_man_vm and dt_man_vm is not None:
                                    item_vm_1["hora_programada"] = dt_man_vm.strftime("%Y-%m-%d %H:%M:%S")
                                agregar_vmemes_a_cola_persistente(
                                    nuevos_vmemes=[item_vm_1],
                                    modo_clave="auto_aleatorio",
                                    fecha_str=datetime.now().strftime("%Y-%m-%d"),
                                    intervalo_minutos=90,
                                    lista_horas=[]
                                )
                                st.toast("🎥 Video meme enviado a la cola.")
                                st.rerun()

                        if sel_vm:
                            item_vm_s = {
                                "id": vid_id,
                                "nombre": f"[VIDEO MEME] {t_vm_edit[:32] or vid_id}",
                                "ruta_mp4": str(Path(vm_item["ruta_mp4"]).resolve()),
                                "titulo_yt_fb": reparar_hashtags_en_titulo_completo(t_vm_edit)
                            }
                            if usa_man_vm and dt_man_vm is not None:
                                item_vm_s["hora_programada"] = dt_man_vm.strftime("%Y-%m-%d %H:%M:%S")
                            vms_elegidos_cola.append(item_vm_s)
                            ids_vm_borrar.append(vid_id)

                        bvm_1, bvm_2 = st.columns(2)
                        with bvm_1:
                            if st.button("⚡ Subir ya", key=f"up_vm_{vid_id}", width="stretch"):
                                subprocess.Popen(
                                    [sys.executable, "modulo4_publicador.py", "subir", vm_item["ruta_mp4"], t_vm_edit, t_vm_edit, "yt,meta"],
                                    creationflags=FLAGS_SUBPROCESO
                                )
                                st.toast(f"Subiendo video meme {vid_id}...")
                        with bvm_2:
                            if st.button("🗑️ Descartar", key=f"del_vm_{vid_id}", width="stretch"):
                                eliminar_vmemes_permanentemente([vid_id])
                                st.rerun()

            for vm_ex in bandeja_vmemes_pendientes:
                vid_ex = vm_ex["id"]
                if vid_ex in ids_vm_en_pagina:
                    continue
                if st.session_state.get(f"chk_vm_{vid_ex}", False):
                    t_ex = st.session_state.get(f"tit_vm_{vid_ex}", vm_ex.get("titulo_yt_fb", ""))
                    vms_elegidos_cola.append({
                        "id": vid_ex,
                        "nombre": f"[VIDEO MEME] {t_ex[:32] or vid_ex}",
                        "ruta_mp4": str(Path(vm_ex["ruta_mp4"]).resolve()),
                        "titulo_yt_fb": reparar_hashtags_en_titulo_completo(t_ex)
                    })
                    ids_vm_borrar.append(vid_ex)

            if btn_del_vms:
                if not ids_vm_borrar:
                    st.warning("⚠️ Marca '✅ Elegir' en los videos meme que quieras descartar.")
                else:
                    eliminar_vmemes_permanentemente(ids_vm_borrar)
                    st.session_state["master_sel_all_vmemes"] = False
                    st.rerun()

            if btn_prog_vms:
                if not vms_elegidos_cola:
                    st.warning("⚠️ Marca '✅ Elegir' en al menos un video meme para programarlo.")
                else:
                    if "Auto-espaciado" in tipo_prog_vm:
                        modo_c_vm = "auto_aleatorio"
                    elif "Horarios Fijos" in tipo_prog_vm:
                        modo_c_vm = "horarios_fijos"
                    else:
                        modo_c_vm = "intervalos"
                    lista_h_vm = [h.strip() for h in horas_vm_str.split(",") if h.strip()] if horas_vm_str else []
                    f_vm_str = fecha_vm_obj.strftime("%Y-%m-%d")

                    agregar_vmemes_a_cola_persistente(
                        nuevos_vmemes=vms_elegidos_cola,
                        modo_clave=modo_c_vm,
                        fecha_str=f_vm_str,
                        intervalo_minutos=int(interv_vm),
                        lista_horas=lista_h_vm
                    )
                    for v_sel in vms_elegidos_cola:
                        k_v = f"chk_vm_{v_sel['id']}"
                        if k_v in st.session_state:
                            del st.session_state[k_v]
                    st.session_state["master_sel_all_vmemes"] = False
                    st.success(f"🎉 ¡{len(vms_elegidos_cola)} videos meme agendados en la Sub-pestaña 8.2!")
                    st.rerun()

    with subtab_vm_cola:
        st.markdown(f"#### 📅 Cola Programada de Videos Meme ({len(lista_vmemes_programados)} en cola)")
        if not lista_vmemes_programados:
            st.info("No tienes videos meme en la cola programada en este momento.")
        else:
            cvm_top1, cvm_top2, cvm_top3 = st.columns([2.2, 1.5, 1])
            with cvm_top1:
                st.success(
                    f"🛡️ **Cola de Videos Meme Lista:** Tienes **{len(lista_vmemes_programados)} videos** con fecha y hora asignadas."
                )
            with cvm_top2:
                if st.button("☁️ SUBIR Y DEJAR PROGRAMADO EN YOUTUBE / META", key="btn_nat_vmemes", type="primary", width="stretch"):
                    subprocess.Popen([sys.executable, "modulo7_programador_nativo.py", "memes_vid"], creationflags=FLAGS_SUBPROCESO)
                    st.toast("☁️ Subiendo y dejando programados los videos meme directamente en YouTube Studio y Meta...")
            with cvm_top3:
                if st.button("🗑️ Vaciar cola de videos meme", width="stretch"):
                    if COLA_PROG_VMEMES_FILE.exists():
                        os.remove(COLA_PROG_VMEMES_FILE)
                    st.rerun()

            mostrar_aviso_fallos_cola(
                [v.get("estado_redes", {}) for v in lista_vmemes_programados],
                "Memes en Video"
            )

            cols_vmp = st.columns(3)
            ahora_dt = datetime.now()
            for idx, vm_prog in enumerate(lista_vmemes_programados):
                hora_p = vm_prog.get("hora_programada", "")
                falta_s = ""
                etiq_d = ""
                try:
                    dt_o = datetime.strptime(hora_p, "%Y-%m-%d %H:%M:%S")
                    if dt_o.date() == ahora_dt.date():
                        etiq_d = "🟢 HOY"
                    elif dt_o.date() == (ahora_dt + timedelta(days=1)).date():
                        etiq_d = "🌅 MAÑANA"
                    else:
                        etiq_d = f"📆 {dt_o.strftime('%d/%m/%Y')}"

                    seg_f = int((dt_o - ahora_dt).total_seconds())
                    if seg_f <= 0:
                        falta_s = "🔥 En turno"
                    else:
                        hf = seg_f // 3600
                        mf = (seg_f % 3600) // 60
                        falta_s = f"⏳ {hf}h {mf}m" if hf > 0 else f"⏳ {mf} min"
                except Exception:
                    falta_s = "En espera"

                with cols_vmp[idx % 3]:
                    with st.container(border=True):
                        st.markdown(f"**🕒 #{vm_prog['orden_en_cola']} ({etiq_d}) — `{vm_prog['nombre']}`**")
                        st.info(f"⏰ `{hora_p}` ({falta_s})")
                        st.video(vm_prog["ruta_mp4"])
                        st.caption(vm_prog["titulo_yt_fb"])
                        renderizar_estado_y_reintento_redes(
                            tipo_cola="memes_vid",
                            item_id=vm_prog.get("id") or vm_prog["ruta_mp4"],
                            estado_redes=vm_prog.get("estado_redes", {}),
                            errores_redes=vm_prog.get("errores_redes", {}),
                            incluye_yt=True,
                            key_prefix=f"vmem_q_{idx}"
                        )
                        try:
                            dt_ini_vmq = datetime.strptime(hora_p, "%Y-%m-%d %H:%M:%S")
                        except Exception:
                            dt_ini_vmq = datetime.now() + timedelta(minutes=35)
                        _, dt_edit_vmq, err_edit_vmq = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"colavmem_fh_{idx}_{vm_prog.get('id', idx)}",
                            modo="cola",
                            dt_inicial=dt_ini_vmq,
                            max_dias=28
                        )
                        vmq_b1, vmq_b2 = st.columns(2)
                        with vmq_b1:
                            if st.button("💾 Actualizar horario", key=f"upd_vm_cola_{idx}", width="stretch"):
                                if err_edit_vmq or dt_edit_vmq is None:
                                    st.error(err_edit_vmq)
                                else:
                                    datos_cvm = cargar_json_seguro(COLA_PROG_VMEMES_FILE, {})
                                    for x in datos_cvm.get("videos_meme", []):
                                        if str(Path(x["ruta_mp4"]).resolve()) == vm_prog["ruta_mp4"]:
                                            x["hora_programada"] = dt_edit_vmq.strftime("%Y-%m-%d %H:%M:%S")
                                    datos_cvm["videos_meme"] = sorted(
                                        datos_cvm.get("videos_meme", []),
                                        key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59")
                                    )
                                    guardar_json_seguro(COLA_PROG_VMEMES_FILE, datos_cvm)
                                    st.rerun()
                        with vmq_b2:
                            if st.button("❌ Devolver a Bandeja", key=f"rem_vm_cola_{idx}", width="stretch"):
                                datos_cvm = cargar_json_seguro(COLA_PROG_VMEMES_FILE, {})
                                datos_cvm["videos_meme"] = [
                                    x for x in datos_cvm.get("videos_meme", [])
                                    if str(Path(x["ruta_mp4"]).resolve()) != vm_prog["ruta_mp4"]
                                ]
                                guardar_json_seguro(COLA_PROG_VMEMES_FILE, datos_cvm)
                                st.rerun()

    with subtab_vm_pub:
        st.markdown(f"#### ✅ Historial de Videos Meme Publicados ({len(lista_vmemes_publicados)})")
        if not lista_vmemes_publicados:
            st.info("Todavía no hay videos meme registrados como publicados.")
        else:
            cols_vmpub = st.columns(3)
            for idx, vm_pub in enumerate(lista_vmemes_publicados):
                with cols_vmpub[idx % 3]:
                    with st.container(border=True):
                        st.markdown(f"**✅ `{vm_pub.get('id', 'Video Meme')}`**")
                        st.caption(f"📅 Publicado: **{vm_pub.get('fecha_publicacion', 'Reciente')}**")
                        if Path(vm_pub.get("ruta_mp4", "")).exists():
                            st.video(vm_pub["ruta_mp4"])
                        st.caption(vm_pub.get("titulo_yt_fb", ""))

# =========================================================
# PESTAÑA 9: PROGRAMADOR EXCLUSIVO DE TIKTOK STUDIO (AISLADO)
# =========================================================
with tab_tiktok:
    datos_cola_tk = cargar_json_seguro(COLA_TIKTOK_FILE, {"clips": []})
    lista_cola_tk = sorted(
        list(datos_cola_tk.get("clips", [])),
        key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59")
    )
    dict_prog_tk = cargar_json_seguro(PROGRAMADOS_TIKTOK_FILE, {})
    lista_prog_tk = list(reversed(list(dict_prog_tk.values())))
    est_tk = cargar_json_seguro(ESTADO_TIKTOK_FILE, {})

    rutas_en_cola_tk = {str(Path(x["ruta_mp4"]).resolve()) for x in lista_cola_tk if x.get("ruta_mp4")}
    rutas_en_prog_tk = set(dict_prog_tk.keys())

    st.subheader(
        f"🎵 TikTok Studio — Programación Exclusiva "
        f"({len(lista_cola_tk)} en cola | {len(lista_prog_tk)} programados)"
    )
    st.caption(
        "🔒 Módulo 100% aislado de YouTube y Meta. Solo programa videos en TikTok Studio (jamás publica directo). "
        "Espaciado automático por defecto: +3h a +4h aleatorias."
    )

    subtab_tk_elegir, subtab_tk_cola, subtab_tk_prog = st.tabs([
        "📥 9.1 Elegir Clips y Horario",
        "📅 9.2 Cola Exclusiva TikTok",
        "✅ 9.3 Programados TikTok"
    ])

    # === 9.1 ELEGIR CLIPS Y HORARIO INDIVIDUAL POR TARJETA ===
    with subtab_tk_elegir:
        reusar_tk = st.checkbox(
            "♻️ Mostrar también clips ya enviados a la cola o programados en TikTok",
            value=False,
            key="chk_reusar_clips_tk"
        )
        clips_disponibles_tk = [
            c for c in todos_clips
            if reusar_tk or (c["ruta_mp4"] not in rutas_en_cola_tk and c["ruta_mp4"] not in rutas_en_prog_tk)
        ]

        if not clips_disponibles_tk:
            st.info("No hay clips disponibles sin enviar a TikTok. Activa el checkbox de arriba si quieres reutilizar alguno.")
        else:
            por_pag_tk = 9
            total_pags_tk = max(1, (len(clips_disponibles_tk) + por_pag_tk - 1) // por_pag_tk)
            pag_tk = 1
            if total_pags_tk > 1:
                pag_tk = int(st.number_input(
                    f"Página TikTok (1–{total_pags_tk}):",
                    min_value=1,
                    max_value=total_pags_tk,
                    value=1,
                    step=1,
                    key="pag_tk_elegir"
                ))
            ini_tk = (pag_tk - 1) * por_pag_tk
            clips_pag_tk = clips_disponibles_tk[ini_tk:ini_tk + por_pag_tk]

            cols_tk = st.columns(3)
            for idx_t, clip in enumerate(clips_pag_tk):
                uid_tk = clip["uid"]
                with cols_tk[idx_t % 3]:
                    with st.container(border=True):
                        st.markdown(f"**🎵 `{clip['hook']}`**")
                        st.caption(f"{clip['origen']} | ⏱️ {clip['rango_str']}")
                        st.video(clip["ruta_mp4"])

                        desc_tk = st.text_area(
                            "Descripción y #hashtags TikTok:",
                            value=clip["titulo_yt_fb"],
                            height=85,
                            key=f"tk_desc_{uid_tk}"
                        )
                        usa_man_tk, dt_man_tk, err_man_tk = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"tk_fh_{uid_tk}",
                            modo="disponible",
                            texto_auto="⏱️ Auto: +3h a 4h tras el último en cola/programado",
                            max_dias=10
                        )

                        if st.button("➕ Enviar a Cola TikTok", key=f"tk_add_{uid_tk}", type="primary", width="stretch"):
                            if usa_man_tk and (err_man_tk or dt_man_tk is None):
                                st.error(err_man_tk)
                            elif not desc_tk.strip():
                                st.error("La descripción de TikTok no puede estar vacía.")
                            else:
                                d_cola = cargar_json_seguro(COLA_TIKTOK_FILE, {"clips": []})
                                d_prog_tk_act = cargar_json_seguro(PROGRAMADOS_TIKTOK_FILE, {})
                                existentes_tk = [
                                    x for x in d_cola.get("clips", [])
                                    if str(Path(x["ruta_mp4"]).resolve()) != clip["ruta_mp4"]
                                ]
                                dt_final_tk = (
                                    dt_man_tk
                                    if (usa_man_tk and dt_man_tk is not None)
                                    else calcular_siguiente_horario_auto(
                                        existentes_tk,
                                        min_minutos=180,
                                        max_minutos=240,
                                        historial_programados=d_prog_tk_act,
                                        multiplo_min=5
                                    )
                                )
                                max_limite_tk = datetime.now() + timedelta(days=10)
                                if dt_final_tk > max_limite_tk:
                                    st.warning(
                                        f"⚠️ El horario calculado ({dt_final_tk.strftime('%d/%m %H:%M')}) supera el límite máximo "
                                        f"de 10 días de TikTok Studio ({max_limite_tk.strftime('%d/%m %H:%M')}). "
                                        "Fija una fecha/hora manual dentro de los próximos 10 días."
                                    )
                                else:
                                    existentes_tk.append({
                                        "uid": uid_tk,
                                        "nombre": f"{clip['hook']} ({clip['origen']})",
                                        "ruta_mp4": clip["ruta_mp4"],
                                        "descripcion": reparar_hashtags_en_titulo_completo(desc_tk.strip()),
                                        "hora_programada": dt_final_tk.strftime("%Y-%m-%d %H:%M:%S"),
                                        "estado": "pendiente",
                                    })
                                    existentes_tk.sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))
                                    d_cola["clips"] = existentes_tk
                                    guardar_json_seguro(COLA_TIKTOK_FILE, d_cola)
                                    st.toast(f"🎵 '{clip['hook']}' enviado a la cola de TikTok ({dt_final_tk.strftime('%d/%m %H:%M')}).")
                                    st.rerun()

    # === 9.2 COLA EXCLUSIVA TIKTOK ===
    with subtab_tk_cola:
        st.markdown(f"#### 📅 Cola Exclusiva de TikTok Studio ({len(lista_cola_tk)} en cola)")

        btk1, btk2, btk3, btk4, btk5 = st.columns([1.2, 1.0, 1.6, 0.9, 0.8])
        with btk1:
            if st.button("🔑 Conectar TikTok Studio", key="btn_tk_login", width="stretch"):
                subprocess.Popen([sys.executable, "modulo8_tiktok_studio.py", "login"], creationflags=FLAGS_SUBPROCESO)
                st.toast("🔑 Navegador abierto en TikTok Studio. Inicia sesión y ciérralo al terminar.")
        with btk2:
            if st.button("🧪 Dry-Run TikTok", key="btn_tk_dryrun", width="stretch"):
                subprocess.Popen(
                    [sys.executable, "modulo8_tiktok_studio.py", "programar", "--dry-run"],
                    creationflags=FLAGS_SUBPROCESO
                )
                st.toast("🧪 Ejecutando Dry-Run en TikTok Studio (guardará capturas en ./data/debug_bot/tiktok/).")
        with btk3:
            if st.button("🎵 ACTIVAR PROGRAMACIÓN EN TIKTOK STUDIO", key="btn_tk_run", type="primary", width="stretch"):
                subprocess.Popen(
                    [sys.executable, "modulo8_tiktok_studio.py", "programar"],
                    creationflags=FLAGS_SUBPROCESO
                )
                st.toast("🎵 Programando cola exclusiva en TikTok Studio (solo modo Programar)...")
        with btk4:
            if st.button("🗑️ Vaciar cola", key="btn_tk_clear", width="stretch"):
                if COLA_TIKTOK_FILE.exists():
                    os.remove(COLA_TIKTOK_FILE)
                st.rerun()
        with btk5:
            if st.button("🔄 Estado", key="btn_tk_refresh", width="stretch"):
                st.rerun()

        if est_tk:
            if est_tk.get("activo"):
                st.info(f"🟢 **TikTok Studio:** {est_tk.get('estado', '')} ({est_tk.get('actualizado', '')})")
            else:
                st.caption(f"Estado TikTok ({est_tk.get('actualizado', '-')}): {est_tk.get('estado', 'Sin actividad')}")

        if not lista_cola_tk:
            st.info("No hay videos en la cola exclusiva de TikTok. Ve a la sub-pestaña 9.1 para elegir clips y horarios.")
        else:
            cols_tkq = st.columns(3)
            for idx_q, tk_item in enumerate(lista_cola_tk):
                ruta_tk_i = str(Path(tk_item["ruta_mp4"]).resolve())
                hora_tk_str = tk_item.get("hora_programada", "")
                try:
                    dt_act_tk = datetime.strptime(hora_tk_str, "%Y-%m-%d %H:%M:%S")
                except Exception:
                    dt_act_tk = datetime.now() + timedelta(minutes=35)

                with cols_tkq[idx_q % 3]:
                    with st.container(border=True):
                        st.markdown(f"**🕒 #{idx_q+1} — `{tk_item.get('nombre', 'Clip TikTok')}`**")
                        st.info(f"⏰ Programado: `{hora_tk_str}`")
                        if tk_item.get("estado") == "fallo" and tk_item.get("ultimo_error"):
                            st.error(f"❌ Último fallo: {tk_item['ultimo_error']}")
                        if Path(ruta_tk_i).exists():
                            st.video(ruta_tk_i)
                        st.caption(tk_item.get("descripcion", ""))

                        _, dt_new_tk, err_new_tk = render_selector_fecha_hora_tarjeta(
                            key_prefix=f"tk_q_fh_{idx_q}_{tk_item.get('uid', idx_q)}",
                            modo="cola",
                            dt_inicial=dt_act_tk,
                            max_dias=10
                        )

                        ba1, ba2 = st.columns(2)
                        with ba1:
                            if st.button("💾 Actualizar horario", key=f"tk_q_save_{idx_q}_{tk_item.get('uid', idx_q)}", width="stretch"):
                                if err_new_tk or dt_new_tk is None:
                                    st.error(err_new_tk)
                                else:
                                    d_c = cargar_json_seguro(COLA_TIKTOK_FILE, {"clips": []})
                                    for x in d_c.get("clips", []):
                                        if str(Path(x["ruta_mp4"]).resolve()) == ruta_tk_i:
                                            x["hora_programada"] = dt_new_tk.strftime("%Y-%m-%d %H:%M:%S")
                                            x["estado"] = "pendiente"
                                            x.pop("ultimo_error", None)
                                    d_c["clips"].sort(key=lambda x: x.get("hora_programada", "9999-12-31 23:59:59"))
                                    guardar_json_seguro(COLA_TIKTOK_FILE, d_c)
                                    st.rerun()
                        with ba2:
                            if st.button("❌ Quitar", key=f"tk_q_del_{idx_q}_{tk_item.get('uid', idx_q)}", width="stretch"):
                                d_c = cargar_json_seguro(COLA_TIKTOK_FILE, {"clips": []})
                                d_c["clips"] = [
                                    x for x in d_c.get("clips", [])
                                    if str(Path(x["ruta_mp4"]).resolve()) != ruta_tk_i
                                ]
                                guardar_json_seguro(COLA_TIKTOK_FILE, d_c)
                                st.rerun()

    # === 9.3 PROGRAMADOS TIKTOK ===
    with subtab_tk_prog:
        st.markdown(f"#### ✅ Historial de Videos Programados en TikTok Studio ({len(lista_prog_tk)})")
        if not lista_prog_tk:
            st.info("Todavía no hay videos registrados como programados en TikTok Studio.")
        else:
            cols_tkp = st.columns(3)
            for idx_p, tk_pub in enumerate(lista_prog_tk):
                ruta_pub_tk = str(Path(tk_pub.get("ruta_mp4", "")).resolve()) if tk_pub.get("ruta_mp4") else ""
                with cols_tkp[idx_p % 3]:
                    with st.container(border=True):
                        st.markdown(f"**✅ `{tk_pub.get('nombre', 'Video TikTok')}`**")
                        st.caption(
                            f"⏰ Programado para: **{tk_pub.get('hora_programada', '-')}** | "
                            f"Registrado: {tk_pub.get('fecha_registro', '-')}"
                        )
                        st.caption(tk_pub.get("descripcion", ""))
                        if st.button("↩️ Devolver a disponibles", key=f"tk_unpub_{idx_p}", width="stretch"):
                            d_pub = cargar_json_seguro(PROGRAMADOS_TIKTOK_FILE, {})
                            if ruta_pub_tk in d_pub:
                                del d_pub[ruta_pub_tk]
                                guardar_json_seguro(PROGRAMADOS_TIKTOK_FILE, d_pub)
                                st.rerun()