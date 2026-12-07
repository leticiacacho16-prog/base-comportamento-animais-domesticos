#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pet_monitoring_v2.py: sistema de aquisicao.

Le o fluxo RTSP da camera, detecta caes e gatos com YOLOv12, rastreia cada
animal entre quadros, infere a acao (andando, andando_lento, parado), avalia
a interacao com as zonas de interesse, grava o video e o registro (.txt) de
cada permanencia, consolida episodios em SQLite e envia alertas por Telegram.

Configuracao em config.json (modelo em config.example.json); endereco da
camera e credenciais do Telegram nunca ficam no codigo.

Uso:
    python pet_monitoring_v2.py --config config.json
    python pet_monitoring_v2.py --config config.json --sem-tela
    python pet_monitoring_v2.py --config config.json --replay pasta_ou_video --saida logs_v2

Esta versao incorpora os ajustes da Secao 4.3 da monografia; os registros
publicados em registros/ foram produzidos pela versao original.
"""

import argparse
import csv
import json
import math
import os
import sys
import time
from collections import Counter, deque
from datetime import datetime

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# CONFIGURACAO PADRAO
# ---------------------------------------------------------------------------
# Valores padrao; qualquer chave pode ser sobrescrita pelo config.json.

PADRAO = {
    # --- fonte de video -----------------------------------------------------
    "rtsp_url": "",                 # preencher no config.json
    "frame_width": 1280,
    "frame_height": 720,
    "write_fps": 10,

    # --- deteccao -----------------------------------------------------------
    "modelo": "yolo12s.pt",
    "yolo_interval": 0.6,           # segundos entre inferencias
    "yolo_imgsz": 640,              # nao aumente para 1280
    "conf_presenca": 0.40,          # basta para dizer que ha um animal
    "conf_especie": 0.55,           # exigido para afirmar qual animal e
    "margem_borda": 8,              # px; caixa encostada na borda nao afirma especie

    # --- rastreamento -------------------------------------------------------
    "track_max_dist": 320,          # px; raio de associacao entre quadros
    "track_memory_seconds": 3.0,
    "box_memory_seconds": 0.8,      # retencao da caixa sem deteccao nova
    "min_detection_frames": 4,

    # --- movimento ----------------------------------------------------------
    "speed_window": 2,              # amostras na media movel de velocidade
    "moving_speed_threshold": 60.0,  # px/s
    "still_speed_threshold": 20.0,
    "min_amostras_andando": 2,      # intervalos seguidos acima do limiar

    # --- descricao de silhueta (NAO e postura) ------------------------------
    "aspect_alongado": 1.60,
    "aspect_compacto": 1.10,

    # --- zonas --------------------------------------------------------------
    "zonas": {
        "sofa": [760, 170, 1275, 640],
        "bed":  [170, 370,  510, 540]
    },
    "zona_comportamento": {"sofa": "proibido", "bed": "permitido"},
    "interaction_threshold": 0.10,

    # --- gravacao -----------------------------------------------------------
    "no_detection_timeout": 15.0,
    "txt_write_interval": 0.5,
    "saida": "gravacoes",

    # --- identificacao por aparencia ---------------------------------------
    # Limiares calibrados para os quatro animais da coleta
    # (python classificador_pets.py calibrar ...). Recalibrar em outra casa.
    "cor": {
        "lar_min": 0.30,
        "esc_min": 0.45,
        "V_max_escuro": 130,
        "lap_min_claro": 575,
        "fundo_lap": 60,
        "fundo_S": 25,
        "especie_alaranjado": "cat",
        "especie_escuro": "dog",
        "especie_claro_textura_alta": "dog",
        "especie_claro_textura_baixa": "cat"
    },

    # --- tela ao vivo -------------------------------------------------------
    "mostrar_tela": True,           # janela do OpenCV com as caixas e as zonas
    "escala_tela": 0.75,            # 1.0 = tamanho real; menor cabe melhor

    # --- alertas e banco ----------------------------------------------------
    "telegram_token": "",           # use config.json ou a variavel TELEGRAM_TOKEN
    "telegram_chat_id": "",
    "alert_cooldown": 30.0,
    "sqlite_path": "events.db",
    "evento_min_s": 1.0             # episodio mais curto que isso nao vira evento
}

CLASSES_COCO = {15: "cat", 16: "dog"}

# Cabecalho do registro (.txt). As seis ultimas colunas permitem auditar a
# classificacao a posteriori.
CABECALHO = [
    "timestamp", "datetime", "classe_yolo", "especie_aparencia", "especie_final",
    "confianca", "x1", "y1", "x2", "y2",
    "zona", "rotulo_interacao", "ri", "veredicto",
    "acao", "silhueta",
    "caixa_nova", "idade_caixa_s", "v_px_s", "r", "truncada", "track_id"
]


# ---------------------------------------------------------------------------
# ASSINATURA DE COR — identifica o individuo, nao a classe
# ---------------------------------------------------------------------------

def assinatura(frame, b):
    """Cinco grandezas de aparencia, medidas no miolo da caixa (descarta
    20 % de cada borda para nao medir o fundo)."""
    x1, y1, x2, y2 = [int(v) for v in b]
    x1, y1 = max(0, x1), max(0, y1)
    x2 = min(frame.shape[1], x2)
    y2 = min(frame.shape[0], y2)
    if x2 - x1 < 12 or y2 - y1 < 12:
        return None
    mx, my = int(0.2 * (x2 - x1)), int(0.2 * (y2 - y1))
    roi = frame[y1 + my:y2 - my, x1 + mx:x2 - mx]
    if roi.size == 0:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0].astype(np.float32)
    s = hsv[:, :, 1].astype(np.float32)
    v = hsv[:, :, 2].astype(np.float32)
    cinza = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return {
        "V": float(v.mean()),
        "S": float(s.mean()),
        "lar": float(((h >= 5) & (h <= 25) & (s >= 90) & (v >= 90)).mean()),
        "esc": float((v < 110).mean()),
        "lap": float(cv2.Laplacian(cinza, cv2.CV_64F).var()),
    }


def especie_por_aparencia(sig, cfg):
    if sig is None:
        return None
    c = cfg["cor"]
    if sig["lap"] < c["fundo_lap"] and sig["S"] < c["fundo_S"]:
        return None                       # caixa lisa e sem cor: e fundo
    if sig["lar"] >= c["lar_min"]:
        return c["especie_alaranjado"]
    if sig["esc"] >= c["esc_min"] or sig["V"] <= c["V_max_escuro"]:
        return c["especie_escuro"]
    if sig["lap"] >= c["lap_min_claro"]:
        return c["especie_claro_textura_alta"]
    return c["especie_claro_textura_baixa"]


def caixa_truncada(b, cfg):
    m = cfg["margem_borda"]
    W, H = cfg["frame_width"], cfg["frame_height"]
    return b[0] <= m or b[1] <= m or b[2] >= W - m or b[3] >= H - m


# ---------------------------------------------------------------------------
# ZONAS — razao de intersecao (NAO e IoU)
# ---------------------------------------------------------------------------

def razao_intersecao(caixa, zona):
    """Razao de Intersecao: area(caixa ∩ zona) / area(caixa)."""
    ix1, iy1 = max(caixa[0], zona[0]), max(caixa[1], zona[1])
    ix2, iy2 = min(caixa[2], zona[2]), min(caixa[3], zona[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area = (caixa[2] - caixa[0]) * (caixa[3] - caixa[1])
    return inter / area if area > 0 else 0.0


def zona_do_animal(caixa, cfg):
    melhor, ri_melhor = None, 0.0
    for nome, z in cfg["zonas"].items():
        ri = razao_intersecao(caixa, z)
        if ri > ri_melhor:
            melhor, ri_melhor = nome, ri
    if melhor and ri_melhor >= cfg["interaction_threshold"]:
        return melhor, ri_melhor
    return None, ri_melhor


# ---------------------------------------------------------------------------
# RASTREAMENTO
# ---------------------------------------------------------------------------

class Track:
    """Um animal acompanhado ao longo do tempo. box_ts guarda o instante da
    caixa atual e box_logada indica se ela ja foi escrita no registro."""
    _proximo_id = 1

    def __init__(self, caixa, classe, conf, t, sig):
        self.id = Track._proximo_id
        Track._proximo_id += 1
        self.caixa = caixa
        self.classe_yolo = classe
        self.conf = conf
        self.sig = sig
        self.box_ts = t                  # quando esta caixa foi MEDIDA
        self.box_logada = False          # esta caixa ja apareceu no log?
        self.ultima_inferencia = t       # instante da deteccao nova anterior
        self.visto_em = t
        self.n_deteccoes = 1
        self.velocidades = deque(maxlen=2)   # ajustado por speed_window
        self.rapidos_seguidos = 0
        self.votos_especie = {}

    def centro(self):
        return ((self.caixa[0] + self.caixa[2]) / 2.0,
                (self.caixa[1] + self.caixa[3]) / 2.0)

    def atualiza(self, caixa, classe, conf, t, sig, cfg):
        """Atualiza o track com uma deteccao nova."""
        cx, cy = self.centro()
        ncx, ncy = (caixa[0] + caixa[2]) / 2.0, (caixa[1] + caixa[3]) / 2.0
        dist = math.hypot(ncx - cx, ncy - cy)

        # velocidade apenas entre deteccoes novas, com o dt real
        dt = t - self.ultima_inferencia
        if 0 < dt <= 2.0:
            v = dist / dt
            self.velocidades.append(v)
            if v >= cfg["moving_speed_threshold"]:
                self.rapidos_seguidos += 1
            else:
                self.rapidos_seguidos = 0
        self.ultima_inferencia = t

        self.caixa = caixa
        self.classe_yolo = classe
        self.conf = conf
        self.sig = sig
        self.box_ts = t
        self.box_logada = False
        self.visto_em = t
        self.n_deteccoes += 1

    def velocidade(self):
        return sum(self.velocidades) / len(self.velocidades) if self.velocidades else 0.0

    def razao_aspecto(self):
        w = self.caixa[2] - self.caixa[0]
        h = self.caixa[3] - self.caixa[1]
        return w / h if h > 0 else 0.0

    def idade_caixa(self, t):
        return t - self.box_ts


def classifica_acao(track, cfg):
    """Devolve (acao, silhueta). O movimento e testado primeiro; a silhueta
    descreve a razao de aspecto da caixa e nao afirma postura."""
    v = track.velocidade()
    r = track.razao_aspecto()

    if v >= cfg["moving_speed_threshold"] and \
       track.rapidos_seguidos >= cfg["min_amostras_andando"]:
        acao = "andando"
    elif v > cfg["still_speed_threshold"]:
        acao = "andando_lento"
    else:
        acao = "parado"

    if r >= cfg["aspect_alongado"]:
        silhueta = "alongado"
    elif r <= cfg["aspect_compacto"]:
        silhueta = "compacto"
    else:
        silhueta = "indefinido"

    return acao, silhueta


def decide_especie(track, cfg):
    """Devolve (classe_yolo, especie_aparencia, especie_final). especie_final
    so e preenchida quando as duas concordam, a confianca passa do limiar de
    especie e a caixa nao esta cortada pela borda."""
    yolo = track.classe_yolo
    aparencia = especie_por_aparencia(track.sig, cfg)
    truncada = caixa_truncada(track.caixa, cfg)

    if truncada:
        final = ""
    elif track.conf < cfg["conf_especie"]:
        final = ""
    elif aparencia is None:
        final = yolo
    elif aparencia == yolo:
        final = yolo
    else:
        final = ""          # discordancia: marcado para conferencia
    return yolo, (aparencia or ""), final, truncada


# ---------------------------------------------------------------------------
# SESSAO DE GRAVACAO
# ---------------------------------------------------------------------------

class Sessao:
    """Uma gravacao: um .avi e um .txt, abertos na primeira deteccao e
    fechados no_detection_timeout segundos depois da ultima."""

    def __init__(self, cfg, indice):
        os.makedirs(cfg["saida"], exist_ok=True)
        base = os.path.join(cfg["saida"], f"recording_{indice}")
        self.video = cv2.VideoWriter(
            base + ".avi", cv2.VideoWriter_fourcc(*"XVID"),
            cfg["write_fps"], (cfg["frame_width"], cfg["frame_height"]))
        self.fh = open(base + ".txt", "w", newline="", encoding="utf-8")
        self.csv = csv.writer(self.fh)
        self.csv.writerow(CABECALHO)
        self.base = base
        self.linhas = 0

    def escreve_quadro(self, frame):
        self.video.write(frame)

    def escreve_linha(self, linha):
        self.csv.writerow(linha)
        self.linhas += 1

    def fecha(self):
        self.video.release()
        self.fh.close()
        print(f"  sessao encerrada: {self.base}.avi / .txt "
              f"({self.linhas} linhas)", flush=True)


# ---------------------------------------------------------------------------
# ALERTAS
# ---------------------------------------------------------------------------

class Alertas:
    def __init__(self, cfg):
        self.token = cfg["telegram_token"] or os.environ.get("TELEGRAM_TOKEN", "")
        self.chat = cfg["telegram_chat_id"] or os.environ.get("TELEGRAM_CHAT_ID", "")
        self.cooldown = cfg["alert_cooldown"]
        self.ultimo = {}

    def talvez_alertar(self, chave, texto):
        if not self.token or not self.chat:
            return False
        agora = time.time()
        if agora - self.ultimo.get(chave, 0) < self.cooldown:
            return False
        self.ultimo[chave] = agora
        try:
            import requests
            requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                          data={"chat_id": self.chat, "text": texto}, timeout=5)
            return True
        except Exception as e:
            print("  falha ao enviar alerta:", e, flush=True)
            return False


# ---------------------------------------------------------------------------
# EVENTOS — o que alimenta o painel
# ---------------------------------------------------------------------------

class Eventos:
    """Consolida as linhas do registro em episodios (permanencia continua do
    mesmo track na mesma zona) e grava no SQLite."""

    ESQUEMA = """
    CREATE TABLE IF NOT EXISTS eventos (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        inicio            TEXT    NOT NULL,
        fim               TEXT    NOT NULL,
        duracao_s         REAL    NOT NULL,
        track_id          INTEGER,
        especie           TEXT,
        classe_yolo       TEXT,
        zona              TEXT,
        veredicto         TEXT,
        ri_max            REAL,
        acao_predominante TEXT,
        confianca_media   REAL,
        n_registros       INTEGER,
        arquivo           TEXT,
        alertado          INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS ix_eventos_inicio ON eventos (inicio);
    CREATE INDEX IF NOT EXISTS ix_eventos_zona   ON eventos (zona);
    """

    def __init__(self, cfg):
        import sqlite3
        self.minimo = cfg["evento_min_s"]
        self.con = sqlite3.connect(cfg["sqlite_path"])
        self.con.executescript(self.ESQUEMA)
        self.con.commit()
        self.abertos = {}            # track_id -> episodio em andamento
        self.gravados = 0

    # -- um episodio e um dicionario simples ------------------------------
    def observa(self, tr, linha, agora_txt, arquivo):
        """Chamado a cada linha escrita no registro."""
        zona = linha[10] or ""
        chave = tr.id
        ep = self.abertos.get(chave)
        if ep is not None and ep["zona"] != zona:
            self._fecha(chave)
            ep = None
        if ep is None:
            self.abertos[chave] = {
                "inicio": agora_txt, "fim": agora_txt, "t0": time.time(),
                "track_id": tr.id, "zona": zona, "veredicto": linha[13],
                "especies": [], "classes": [], "acoes": [],
                "ri_max": 0.0, "confs": [], "n": 0,
                "arquivo": arquivo, "alertado": 0,
            }
            ep = self.abertos[chave]
        ep["fim"] = agora_txt
        ep["n"] += 1
        if linha[4]:
            ep["especies"].append(linha[4])
        ep["classes"].append(linha[2])
        ep["acoes"].append(linha[14])
        ep["confs"].append(float(linha[5]))
        ep["ri_max"] = max(ep["ri_max"], float(linha[12]))

    def marca_alerta(self, track_id):
        ep = self.abertos.get(track_id)
        if ep:
            ep["alertado"] = 1

    def _moda(self, lista):
        return Counter(lista).most_common(1)[0][0] if lista else ""

    def _fecha(self, chave):
        ep = self.abertos.pop(chave, None)
        if ep is None:
            return
        dur = time.time() - ep["t0"]
        if dur < self.minimo:
            return
        self.con.execute(
            "INSERT INTO eventos (inicio, fim, duracao_s, track_id, especie,"
            " classe_yolo, zona, veredicto, ri_max, acao_predominante,"
            " confianca_media, n_registros, arquivo, alertado)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ep["inicio"], ep["fim"], round(dur, 2), ep["track_id"],
             self._moda(ep["especies"]), self._moda(ep["classes"]),
             ep["zona"] or None, ep["veredicto"] or None,
             round(ep["ri_max"], 3), self._moda(ep["acoes"]),
             round(sum(ep["confs"]) / len(ep["confs"]), 4) if ep["confs"] else None,
             ep["n"], ep["arquivo"], ep["alertado"]))
        self.con.commit()
        self.gravados += 1

    def encerra_ausentes(self, ids_vivos):
        for chave in [k for k in self.abertos if k not in ids_vivos]:
            self._fecha(chave)

    def fecha(self):
        for chave in list(self.abertos):
            self._fecha(chave)
        self.con.close()


# ---------------------------------------------------------------------------
# TELA AO VIVO
# ---------------------------------------------------------------------------

VERDE = (80, 200, 80)
VERMELHO = (60, 60, 230)
AMARELO = (40, 200, 240)
CINZA = (160, 160, 160)
BRANCO = (245, 245, 245)
PRETO = (20, 20, 20)


def _texto(img, txt, x, y, cor=BRANCO, escala=0.5, fundo=True):
    """Escreve com tarja escura atras, mantendo o texto dentro do quadro."""
    f = cv2.FONT_HERSHEY_SIMPLEX
    (w, h), _ = cv2.getTextSize(txt, f, escala, 1)
    x = max(3, min(int(x), img.shape[1] - w - 4))
    y = max(h + 5, min(int(y), img.shape[0] - 4))
    if fundo:
        cv2.rectangle(img, (x - 2, y - h - 4), (x + w + 2, y + 3), PRETO, -1)
    cv2.putText(img, txt, (x, y), f, escala, cor, 1, cv2.LINE_AA)


def desenha(frame, validos, cfg, sessao_ativa, t):
    """Monta a imagem da janela ao vivo; o video gravado nao recebe marcacoes."""
    # reduz antes de desenhar, para o texto ficar legivel na janela
    e = cfg.get("escala_tela", 1.0) or 1.0
    if e != 1.0:
        vis = cv2.resize(frame, (int(frame.shape[1] * e),
                                 int(frame.shape[0] * e)))
    else:
        vis = frame.copy()

    def p(v):
        return int(v * e)

    # zonas
    for nome, z in cfg["zonas"].items():
        proibida = cfg["zona_comportamento"].get(nome) == "proibido"
        cor = VERMELHO if proibida else VERDE
        cv2.rectangle(vis, (p(z[0]), p(z[1])), (p(z[2]), p(z[3])), cor, 2)
        _texto(vis, f"{nome} ({'proibido' if proibida else 'permitido'})",
               p(z[0]) + 4, p(z[1]) + 18, cor, 0.5)

    # animais
    for tr in validos:
        yolo, aparencia, final, truncada = decide_especie(tr, cfg)
        acao, silhueta = classifica_acao(tr, cfg)
        zona, ri = zona_do_animal(tr.caixa, cfg)
        if truncada:
            cor = CINZA
        elif not final:
            cor = AMARELO              # YOLO e aparencia discordam
        elif zona and cfg["zona_comportamento"].get(zona) == "proibido":
            cor = VERMELHO
        else:
            cor = VERDE
        x1, y1, x2, y2 = [p(v) for v in tr.caixa]
        cv2.rectangle(vis, (x1, y1), (x2, y2), cor, 2)

        nome = final or f"{yolo}?"
        _texto(vis, f"#{tr.id} {nome} {tr.conf:.2f}", x1, y1 - 6, cor, 0.5)
        _texto(vis, f"{acao} · {tr.velocidade():.0f} px/s", x1, y2 + 16, cor, 0.45)
        if zona:
            _texto(vis, f"{zona} RI={ri:.2f}", x1, y2 + 32, cor, 0.45)

    # rodape — embaixo, para nao brigar com o relogio que a propria camera
    # desenha no alto do quadro
    alt = vis.shape[0]
    _texto(vis, datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
           10, alt - 54, BRANCO, 0.6)
    _texto(vis, f"animais em cena: {len(validos)}", 10, alt - 32, BRANCO, 0.5)
    _texto(vis, "GRAVANDO" if sessao_ativa else "em espera",
           10, alt - 10, VERMELHO if sessao_ativa else CINZA, 0.5)
    _texto(vis, "q encerra", vis.shape[1] - 70, alt - 10, CINZA, 0.45)
    return vis


# ---------------------------------------------------------------------------
# LACO PRINCIPAL
# ---------------------------------------------------------------------------

def processa(fonte, cfg, modelo, saida_base=None, ao_vivo=True):
    cap = cv2.VideoCapture(fonte)
    if not cap.isOpened():
        print(f"nao foi possivel abrir: {fonte}", file=sys.stderr)
        return False

    if ao_vivo:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg["frame_width"])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg["frame_height"])
        fps_fonte = cfg["write_fps"]
    else:
        fps_fonte = cap.get(cv2.CAP_PROP_FPS) or cfg["write_fps"]

    alertas = Alertas(cfg) if ao_vivo else None
    eventos = Eventos(cfg) if ao_vivo else None
    tela = bool(ao_vivo and cfg.get("mostrar_tela", True))
    tracks = []
    sessao = None
    indice = _proximo_indice(cfg["saida"]) if ao_vivo else None
    ultima_deteccao = None
    ultima_inferencia = -1e9
    ultima_escrita = -1e9
    n_quadro = 0

    # em replay o relogio e o do video; ao vivo e o relogio real
    def agora():
        return time.time() if ao_vivo else n_quadro / fps_fonte

    if not ao_vivo:
        nome = os.path.basename(fonte).rsplit(".", 1)[0]
        destino = os.path.join(saida_base, nome + ".txt")
        os.makedirs(saida_base, exist_ok=True)
        fh = open(destino, "w", newline="", encoding="utf-8")
        wr = csv.writer(fh)
        wr.writerow(CABECALHO)

    while True:
        if ao_vivo:
            ok, frame = cap.read()
            if not ok:
                break
        else:
            # Em replay so vale decodificar o quadro em que havera inferencia.
            # Os outros servem apenas para o relogio andar: grab() avanca sem
            # decodificar, o que deixa o reprocessamento varias vezes mais
            # rapido sem mudar nenhum resultado.
            ok = cap.grab()
            if not ok:
                break
            frame = None
        n_quadro += 1
        t = agora()

        inferir = (t - ultima_inferencia) >= cfg["yolo_interval"]
        if inferir and frame is None:
            ok, frame = cap.retrieve()
            if not ok:
                break

        if frame is not None and (frame.shape[1] != cfg["frame_width"]
                                  or frame.shape[0] != cfg["frame_height"]):
            frame = cv2.resize(frame, (cfg["frame_width"], cfg["frame_height"]))

        # ------------------------------------------------- inferencia
        if inferir and frame is not None:
            ultima_inferencia = t
            # quadro inteiro; o proprio modelo reduz para imgsz
            res = modelo.predict(frame, imgsz=cfg["yolo_imgsz"],
                                 conf=cfg["conf_presenca"], verbose=False,
                                 classes=list(CLASSES_COCO))[0]
            deteccoes = []
            for b in res.boxes:
                c = int(b.cls)
                if c not in CLASSES_COCO:
                    continue
                caixa = [float(v) for v in b.xyxy[0]]
                deteccoes.append({"b": caixa, "c": CLASSES_COCO[c],
                                  "p": float(b.conf),
                                  "sig": assinatura(frame, caixa)})
            tracks = _associa(tracks, deteccoes, t, cfg)
            if deteccoes:
                ultima_deteccao = t

        tracks = [tr for tr in tracks
                  if t - tr.visto_em <= cfg["track_memory_seconds"]]

        validos = [tr for tr in tracks
                   if tr.n_deteccoes >= cfg["min_detection_frames"]
                   and tr.idade_caixa(t) <= cfg["box_memory_seconds"]]

        # ------------------------------------------------- gravacao ao vivo
        if ao_vivo:
            if validos and sessao is None:
                sessao = Sessao(cfg, indice)
                print(f"  sessao {indice} iniciada", flush=True)
            if sessao is not None:
                sessao.escreve_quadro(frame)
                if ultima_deteccao is not None and \
                   t - ultima_deteccao > cfg["no_detection_timeout"]:
                    sessao.fecha()
                    sessao = None
                    indice += 1

        # ------------------------------------------------- escrita do log
        if t - ultima_escrita >= cfg["txt_write_interval"]:
            ultima_escrita = t
            for tr in validos:
                # caixa_nova = 1 na primeira linha apos cada deteccao nova
                nova = not tr.box_logada
                tr.box_logada = True
                linha = _monta_linha(tr, t, cfg, ao_vivo, nova)
                if ao_vivo and sessao is not None:
                    sessao.escreve_linha(linha)
                elif not ao_vivo:
                    wr.writerow(linha)

                if ao_vivo and eventos is not None:
                    eventos.observa(
                        tr, linha, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        os.path.basename(sessao.base) + ".avi" if sessao else "")

                if ao_vivo and alertas is not None:
                    zona, ri = zona_do_animal(tr.caixa, cfg)
                    if zona and cfg["zona_comportamento"].get(zona) == "proibido":
                        esp = linha[4] or linha[2]
                        if alertas.talvez_alertar(
                                f"{tr.id}:{zona}",
                                f"Animal ({esp}) no {zona} — "
                                f"{datetime.now():%d/%m %H:%M:%S}") \
                                and eventos is not None:
                            eventos.marca_alerta(tr.id)

            if eventos is not None:
                eventos.encerra_ausentes({tr.id for tr in validos})

        # ------------------------------------------------- tela ao vivo
        if tela and frame is not None:
            cv2.imshow("Monitoramento de animais",
                       desenha(frame, validos, cfg, sessao is not None, t))
            if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                print("  encerrado pela janela", flush=True)
                break

    cap.release()
    if tela:
        cv2.destroyAllWindows()
    if ao_vivo and sessao is not None:
        sessao.fecha()
    if ao_vivo and eventos is not None:
        eventos.fecha()
        print(f"  {eventos.gravados} evento(s) gravado(s) em "
              f"{cfg['sqlite_path']}", flush=True)
    if not ao_vivo:
        fh.close()
        print(f"  {os.path.basename(fonte)} -> {destino}", flush=True)
    return True


def _timecode(s):
    """Segundos -> HH:MM:SS.mmm, para achar o momento dentro do arquivo."""
    s = max(0.0, s)
    return f"{int(s // 3600):02d}:{int((s % 3600) // 60):02d}:{s % 60:06.3f}"


def _monta_linha(tr, t, cfg, ao_vivo, caixa_nova=True):
    yolo, aparencia, final, truncada = decide_especie(tr, cfg)
    acao, silhueta = classifica_acao(tr, cfg)
    zona, ri = zona_do_animal(tr.caixa, cfg)
    veredicto = cfg["zona_comportamento"].get(zona, "") if zona else ""
    rotulo = f"{final or yolo}_on_{zona}" if zona else ""
    x1, y1, x2, y2 = [int(v) for v in tr.caixa]
    return [
        f"{t:.3f}",
        datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] if ao_vivo
        else _timecode(t),
        yolo, aparencia, final,
        f"{tr.conf:.4f}", x1, y1, x2, y2,
        zona or "", rotulo, f"{ri:.3f}", veredicto,
        acao, silhueta,
        "1" if caixa_nova else "0",
        f"{tr.idade_caixa(t):.2f}",
        f"{tr.velocidade():.1f}",
        f"{tr.razao_aspecto():.2f}",
        "1" if truncada else "0",
        tr.id,
    ]


def _associa(tracks, deteccoes, t, cfg):
    """Associa deteccoes a tracks pelo centro mais proximo, sem exigir que a
    classe coincida (o detector troca a classe do mesmo animal entre quadros)."""
    usados = set()
    for d in deteccoes:
        dcx = (d["b"][0] + d["b"][2]) / 2.0
        dcy = (d["b"][1] + d["b"][3]) / 2.0
        melhor, dist = None, cfg["track_max_dist"]
        for i, tr in enumerate(tracks):
            if i in usados:
                continue
            cx, cy = tr.centro()
            dd = math.hypot(dcx - cx, dcy - cy)
            if dd < dist:
                dist, melhor = dd, i
        if melhor is not None:
            usados.add(melhor)
            tracks[melhor].atualiza(d["b"], d["c"], d["p"], t, d["sig"], cfg)
        else:
            novo = Track(d["b"], d["c"], d["p"], t, d["sig"])
            novo.velocidades = deque(maxlen=cfg["speed_window"])
            tracks.append(novo)
    return tracks


def _proximo_indice(pasta):
    os.makedirs(pasta, exist_ok=True)
    ns = [int(f.split("_")[1].split(".")[0])
          for f in os.listdir(pasta)
          if f.startswith("recording_") and f.endswith(".avi")
          and f.split("_")[1].split(".")[0].isdigit()]
    return max(ns) + 1 if ns else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def carrega_config(caminho):
    cfg = json.loads(json.dumps(PADRAO))      # copia profunda
    if caminho and os.path.exists(caminho):
        usuario = json.load(open(caminho, encoding="utf-8"))
        for k, v in usuario.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    cfg["rtsp_url"] = cfg["rtsp_url"] or os.environ.get("RTSP_URL", "")
    return cfg


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--replay", help="arquivo ou pasta de videos ja gravados")
    ap.add_argument("--saida", default="logs_v2",
                    help="pasta dos .txt gerados no modo replay")
    ap.add_argument("--sem-tela", dest="sem_tela", action="store_true",
                    help="nao abre a janela do OpenCV (util em servidor)")
    args = ap.parse_args()

    cfg = carrega_config(args.config)
    if args.sem_tela:
        cfg["mostrar_tela"] = False
    from ultralytics import YOLO
    modelo = YOLO(cfg["modelo"])

    if args.replay:
        alvos = []
        if os.path.isdir(args.replay):
            alvos = [os.path.join(args.replay, f)
                     for f in sorted(os.listdir(args.replay))
                     if f.lower().endswith((".avi", ".mp4"))]
        else:
            alvos = [args.replay]
        print(f"reprocessando {len(alvos)} video(s)", flush=True)
        for i, v in enumerate(alvos, 1):
            print(f"[{i}/{len(alvos)}] {os.path.basename(v)}", flush=True)
            processa(v, cfg, modelo, saida_base=args.saida, ao_vivo=False)
        return

    if not cfg["rtsp_url"]:
        print("defina rtsp_url no config.json ou a variavel RTSP_URL",
              file=sys.stderr)
        sys.exit(1)
    print("monitorando. 'q' na janela, ou Ctrl+C no terminal, encerra.",
          flush=True)
    try:
        processa(cfg["rtsp_url"], cfg, modelo, ao_vivo=True)
    except KeyboardInterrupt:
        print("\nencerrado pelo usuario")


if __name__ == "__main__":
    main()
