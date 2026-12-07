#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
classificador_pets.py: processamento offline das gravacoes.

Reproduz o protocolo de anotacao da monografia (Secao 3.4): varredura
independente dos videos com YOLOv12, deteccao de pessoas em duas passadas,
calibracao da regra de aparencia, agrupamento das deteccoes em situacoes
para rotulagem visual, identificacao da especie, corte e indexacao dos
recortes e comparacao do registro do sistema com os rotulos conferidos.

Etapas (primeiro argumento):
    varredura, pessoas, calibrar, agrupar, identificar, recortar, acuracia

Uso:
    python classificador_pets.py varredura   --videos DIR --saida DIR
    python classificador_pets.py pessoas     --videos DIR --saida DIR
    python classificador_pets.py calibrar    --videos DIR --saida DIR --exemplos exemplos.json
    python classificador_pets.py agrupar     --videos DIR --saida DIR
    python classificador_pets.py identificar --videos DIR --saida DIR
    python classificador_pets.py recortar    --videos DIR --saida DIR
    python classificador_pets.py acuracia    --videos DIR --saida DIR --txt DIR

Requer ffmpeg no PATH.
"""

import argparse
import csv
import glob
import json
import math
import os
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# PARAMETROS
# ---------------------------------------------------------------------------

PASSO = 0.5          # intervalo de amostragem do video, em segundos
CONF_ANIMAL = 0.30   # confianca minima para dog/cat na varredura
CONF_PESSOA_1 = 0.30 # confianca na primeira passada de pessoa
CONF_PESSOA_2 = 0.45 # confianca exigida na segunda passada, com modelo maior
IMGSZ = 640          # NAO aumente: o YOLO foi treinado em 640 e piora em 1280
LOTE = 16

# postura, medida sobre as caixas da varredura (nao sobre as do log)
V_ANDANDO = 50.0       # px/s do centro da caixa
V_PARADO = 18.0
MIN_AMOSTRAS_ANDANDO = 2   # precisa de 2 intervalos seguidos acima do limiar
MIN_DUR_TRECHO = 3.0       # duracao minima de um trecho parado, em segundos
TOL_FALHA = 1              # amostras sem deteccao que nao quebram um trecho

# corte de clipes
PAD = 1.5
MIN_CLIPE = 2.0
GAP_MERGE = 4.0
PESSOA_DILATA = 3.0

MODELO_RAPIDO = "yolo12s.pt"
MODELO_FORTE = "yolo12m.pt"
CLASSES_COCO = {0: "person", 15: "cat", 16: "dog"}


# ---------------------------------------------------------------------------
# UTILITARIOS
# ---------------------------------------------------------------------------

def ordem_numerica(caminho):
    m = re.search(r"(\d+)", os.path.basename(caminho))
    return int(m.group(1)) if m else 0


def lista_videos(dirv, prefixo=""):
    fs = [f for f in os.listdir(dirv)
          if f.lower().endswith((".avi", ".mp4")) and f.startswith(prefixo)]
    return sorted(fs, key=ordem_numerica)


def extrai_quadro(video, t, destino="/tmp/_q.png"):
    """Extrai um quadro com ffmpeg (seek por CAP_PROP_POS_FRAMES erra em AVI
    sem indice)."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}",
                    "-i", video, "-frames:v", "1", destino],
                   capture_output=True)
    return cv2.imread(destino) if os.path.exists(destino) else None


def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    ua = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def centro(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def wilson(k, n, z=1.96):
    """Intervalo de confianca para proporcao com amostra pequena."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(100 * (c - h), 1), round(100 * (c + h), 1))


# ---------------------------------------------------------------------------
# ASSINATURA DE COR
# ---------------------------------------------------------------------------
#
# Cinco grandezas medidas dentro da caixa, descartando 20 % de cada borda:
#   V    - brilho medio
#   S    - saturacao media
#   lar  - fracao de pixels alaranjados
#   esc  - fracao de pixels escuros
#   lap  - variancia do laplaciano (textura)
# Os limiares sao calibrados pelo comando "calibrar".

def assinatura(im, b):
    x1, y1, x2, y2 = [int(v) for v in b]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(im.shape[1], x2), min(im.shape[0], y2)
    if x2 - x1 < 12 or y2 - y1 < 12:
        return None
    mx, my = int(0.2 * (x2 - x1)), int(0.2 * (y2 - y1))
    roi = im[y1 + my:y2 - my, x1 + mx:x2 - mx]
    if roi.size == 0:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0].astype(float)
    s = hsv[:, :, 1].astype(float)
    v = hsv[:, :, 2].astype(float)
    cinza = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    return {
        "V": float(v.mean()),
        "S": float(s.mean()),
        "lar": float(((h >= 5) & (h <= 25) & (s >= 90) & (v >= 90)).mean()),
        "esc": float((v < 110).mean()),
        "lap": float(cv2.Laplacian(cinza, cv2.CV_64F).var()),
    }


# Regra calibrada para os quatro animais da coleta (gato alaranjado,
# dachshund, poodle, gato branco). Recalibrar para outros animais.
REGRA_PADRAO = {
    "lar_min": 0.30,     # acima disso: animal alaranjado
    "esc_min": 0.45,     # acima disso: animal escuro
    "V_max_escuro": 130, # ou brilho medio abaixo disso: animal escuro
    "lap_min_claro": 575,  # entre os claros, textura alta = pelo encaracolado
    "fundo_lap": 60,       # caixa lisa e sem cor: provavelmente fundo, nao animal
    "fundo_S": 25,
    "especie_alaranjado": "cat",
    "especie_escuro": "dog",
    "especie_claro_textura_alta": "dog",
    "especie_claro_textura_baixa": "cat",
}


def identifica_por_cor(sig, regra=REGRA_PADRAO, referencias=None, caixa=None):
    """Decide a especie de uma caixa pela assinatura de aparencia; entre os
    animais claros, a situacao conferida mais parecida (referencias) desempata."""
    if sig is None:
        return None
    if sig["lap"] < regra["fundo_lap"] and sig["S"] < regra["fundo_S"]:
        return None                                  # caixa sem animal dentro
    if sig["lar"] >= regra["lar_min"]:
        return regra["especie_alaranjado"]
    if sig["esc"] >= regra["esc_min"] or sig["V"] <= regra["V_max_escuro"]:
        return regra["especie_escuro"]
    if referencias and caixa is not None:
        cx, cy = centro(caixa)
        w, h = caixa[2] - caixa[0], caixa[3] - caixa[1]
        melhor, dist = None, 1e9
        for r in referencias:
            d = (((cx - r["cx"]) / 1280) ** 2 + ((cy - r["cy"]) / 720) ** 2 +
                 ((w - r["w"]) / 1280) ** 2 + ((h - r["h"]) / 720) ** 2) ** 0.5
            if d < dist:
                dist, melhor = d, r["especie"]
        if melhor and dist <= 0.22:
            return melhor
    if sig["lap"] >= regra["lap_min_claro"]:
        return regra["especie_claro_textura_alta"]
    return regra["especie_claro_textura_baixa"]


# ---------------------------------------------------------------------------
# ETAPA 1 - VARREDURA
# ---------------------------------------------------------------------------

def etapa_varredura(args):
    from ultralytics import YOLO
    destino = os.path.join(args.saida, "varredura")
    os.makedirs(destino, exist_ok=True)
    modelo = YOLO(args.modelo or MODELO_RAPIDO)
    videos = lista_videos(args.videos, args.prefixo)
    print(f"{len(videos)} videos a varrer", flush=True)

    for i, nome in enumerate(videos, 1):
        alvo = os.path.join(destino, nome.rsplit(".", 1)[0] + ".json")
        if os.path.exists(alvo):
            continue
        cap = cv2.VideoCapture(os.path.join(args.videos, nome))
        if not cap.isOpened():
            json.dump({"erro": "nao abriu"}, open(alvo, "w"))
            continue
        fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total < 1:
            # AVI sem indice: o arquivo precisa ser reindexado antes
            cap.release()
            json.dump({"erro": "indice vazio, reindexe com ffmpeg -c copy"},
                      open(alvo, "w"))
            continue

        passo_quadros = max(1, int(round(PASSO * fps)))
        amostras, buf, tempos, k = [], [], [], 0
        # leitura sequencial: confiavel mesmo em AVI sem indice
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if k % passo_quadros == 0:
                buf.append(f)
                tempos.append(k / fps)
                if len(buf) == LOTE:
                    amostras += _infere(modelo, buf, tempos)
                    buf, tempos = [], []
            k += 1
        if buf:
            amostras += _infere(modelo, buf, tempos)
        cap.release()
        json.dump({"video": nome, "fps": fps, "quadros": total,
                   "passo": PASSO, "amostras": amostras}, open(alvo, "w"))
        print(f"[{i}/{len(videos)}] {nome}: {len(amostras)} amostras", flush=True)


def _infere(modelo, buf, tempos):
    res = modelo.predict(buf, imgsz=IMGSZ, conf=min(CONF_ANIMAL, CONF_PESSOA_1),
                         verbose=False, classes=list(CLASSES_COCO))
    saida = []
    for t, r in zip(tempos, res):
        dets = []
        for b in r.boxes:
            c = int(b.cls)
            if c not in CLASSES_COCO:
                continue
            x1, y1, x2, y2 = [float(v) for v in b.xyxy[0]]
            dets.append({"c": CLASSES_COCO[c], "p": round(float(b.conf), 3),
                         "b": [round(x1), round(y1), round(x2), round(y2)]})
        saida.append({"t": round(t, 2), "d": dets})
    return saida


# ---------------------------------------------------------------------------
# ETAPA 2 - PESSOAS, EM DUAS PASSADAS
# ---------------------------------------------------------------------------
#
# Primeira passada com o modelo rapido; os instantes suspeitos sao
# confirmados com um modelo maior, porque o dachshund e confundido com
# membros humanos.

def etapa_pessoas(args):
    from ultralytics import YOLO
    varredura = os.path.join(args.saida, "varredura")
    modelo = YOLO(args.modelo or MODELO_FORTE)

    suspeitos = {}
    for p in glob.glob(os.path.join(varredura, "*.json")):
        j = json.load(open(p))
        if "amostras" not in j:
            continue
        ts = [a["t"] for a in j["amostras"]
              if any(d["c"] == "person" and d["p"] >= CONF_PESSOA_1 for d in a["d"])]
        if ts:
            suspeitos[j["video"]] = (sorted(ts), j["fps"])
    print(f"{len(suspeitos)} videos com suspeita, "
          f"{sum(len(v[0]) for v in suspeitos.values())} quadros a conferir",
          flush=True)

    confirmado = {}
    for i, (nome, (tempos, fps)) in enumerate(sorted(suspeitos.items()), 1):
        alvo = {int(round(t * fps)): t for t in tempos}
        cap = cv2.VideoCapture(os.path.join(args.videos, nome))
        if not cap.isOpened():
            continue
        buf, bts, k, ok_list = [], [], 0, []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if k in alvo:
                buf.append(f)
                bts.append(alvo[k])
                if len(buf) == 8:
                    ok_list += _confirma(modelo, buf, bts)
                    buf, bts = [], []
            k += 1
        if buf:
            ok_list += _confirma(modelo, buf, bts)
        cap.release()
        confirmado[nome] = sorted(ok_list)
        print(f"[{i}/{len(suspeitos)}] {nome}: {len(tempos)} -> {len(ok_list)}",
              flush=True)

    json.dump(confirmado, open(os.path.join(args.saida, "pessoa_confirmada.json"), "w"),
              indent=1)
    tot = sum(len(v) for v in confirmado.values())
    print(f"\nconfirmados {tot} instantes em "
          f"{len([k for k, v in confirmado.items() if v])} videos")


def _confirma(modelo, buf, bts):
    res = modelo.predict(buf, imgsz=IMGSZ, conf=0.30, verbose=False,
                         classes=list(CLASSES_COCO))
    saida = []
    for t, r in zip(bts, res):
        pp = [float(b.conf) for b in r.boxes if int(b.cls) == 0]
        if pp and max(pp) >= CONF_PESSOA_2:
            saida.append([t, round(max(pp), 3)])
    return saida


# ---------------------------------------------------------------------------
# ETAPA 3 - CALIBRAR A ASSINATURA DE COR
# ---------------------------------------------------------------------------
#
# exemplos.json deve ter a forma:
#
#   [ {"video":"recording_18.avi", "t":113.5, "b":[440,530,715,712],
#      "animal":"gato laranja", "especie":"cat"},
#     ... ]
#
# De 4 a 8 exemplos por animal, em situacoes diferentes; o comando imprime
# a assinatura de cada um e sugere limiares.

def etapa_calibrar(args):
    exemplos = json.load(open(args.exemplos))
    linhas = []
    for e in exemplos:
        im = extrai_quadro(os.path.join(args.videos, e["video"]), e["t"])
        if im is None:
            print("falhou:", e)
            continue
        sig = assinatura(im, e["b"])
        if sig is None:
            continue
        linhas.append((e.get("animal", "?"), e["especie"], sig))

    print(f"\n{'animal':20s} {'esp':4s} {'V':>5s} {'S':>5s} {'lar':>6s} "
          f"{'esc':>6s} {'lap':>7s}")
    for animal, esp, s in sorted(linhas):
        print(f"{animal:20s} {esp:4s} {s['V']:5.0f} {s['S']:5.0f} "
              f"{s['lar']:6.2f} {s['esc']:6.2f} {s['lap']:7.0f}")

    por_animal = defaultdict(list)
    for animal, esp, s in linhas:
        por_animal[animal].append(s)

    print("\nsugestao de limiares (confira contra a tabela acima):")
    lar = [max(x["lar"] for x in v) for v in por_animal.values()]
    if lar:
        alar = sorted(lar)
        print(f"  lar_min  ~ {(alar[-1] + alar[-2]) / 2:.2f}" if len(alar) > 1
              else f"  lar_min  ~ {alar[-1]/2:.2f}")
    esc = sorted(max(x["esc"] for x in v) for v in por_animal.values())
    if len(esc) > 1:
        print(f"  esc_min  ~ {(esc[-1] + esc[-2]) / 2:.2f}")
    print("  lap_min_claro: olhe so os animais CLAROS e escolha um valor entre "
          "o maior lap do animal liso e o menor lap do animal de pelo "
          "encaracolado. Se as faixas se sobrepuserem, a textura nao separa os "
          "dois e voce vai precisar da conferencia visual da etapa 'agrupar'.")

    json.dump([{"animal": a, "especie": e, **s} for a, e, s in linhas],
              open(os.path.join(args.saida, "calibracao.json"), "w"), indent=1)


# ---------------------------------------------------------------------------
# ETAPA 4 - TRECHOS DE POSTURA
# ---------------------------------------------------------------------------
#
# Movimento medido sobre as caixas da varredura:
#   andando : velocidade do centro >= V_ANDANDO em 2 amostras seguidas
#   parado  : velocidade <= V_PARADO
# A postura de repouso nao e inferida por razao de aspecto; os trechos
# parados sao rotulados visualmente na etapa "agrupar".

def carrega_varredura(saida):
    varre = {}
    for p in sorted(glob.glob(os.path.join(saida, "varredura", "*.json")),
                    key=ordem_numerica):
        j = json.load(open(p))
        if "amostras" in j:
            varre[j["video"]] = sorted(j["amostras"], key=lambda a: a["t"])
    return varre


def extrai_trechos(varre, especies_por_caixa=None):
    """Devolve trechos parados e em movimento, por classe detectada."""
    parados, movimento = [], []
    for avi, amostras in varre.items():
        for cls in ("dog", "cat"):
            ant, cur, falhas = None, None, 0
            cur_mov = None
            for a in amostras:
                ds = [d for d in a["d"] if d["c"] == cls]
                if not ds:
                    falhas += 1
                    if cur and falhas > TOL_FALHA:
                        _fecha(parados, cur)
                        cur = None
                    if cur_mov and falhas > TOL_FALHA:
                        _fecha(movimento, cur_mov, 1.0)
                        cur_mov = None
                    continue
                falhas = 0
                d = max(ds, key=lambda x: x["p"])
                v = None
                if ant is not None:
                    dt = a["t"] - ant["t"]
                    if 0 < dt <= 2.0:
                        cx, cy = centro(d["b"])
                        px, py = centro(ant["b"])
                        v = math.hypot(px - cx, py - cy) / dt
                if v is not None and v <= V_PARADO:
                    if cur is None:
                        cur = {"avi": avi, "cls": cls, "t0": ant["t"],
                               "t1": a["t"], "boxes": [ant["b"], d["b"]]}
                    else:
                        cur["t1"] = a["t"]
                        cur["boxes"].append(d["b"])
                    if cur_mov:
                        _fecha(movimento, cur_mov, 1.0)
                        cur_mov = None
                elif v is not None and v >= V_ANDANDO:
                    if cur_mov is None:
                        cur_mov = {"avi": avi, "cls": cls, "t0": ant["t"],
                                   "t1": a["t"], "boxes": [d["b"]]}
                    else:
                        cur_mov["t1"] = a["t"]
                        cur_mov["boxes"].append(d["b"])
                    if cur:
                        _fecha(parados, cur)
                        cur = None
                else:
                    if cur:
                        _fecha(parados, cur)
                        cur = None
                    if cur_mov:
                        _fecha(movimento, cur_mov, 1.0)
                        cur_mov = None
                ant = {"t": a["t"], "b": d["b"]}
            _fecha(parados, cur)
            _fecha(movimento, cur_mov, 1.0)
    return parados, movimento


def _fecha(lista, cur, dur_min=MIN_DUR_TRECHO):
    if not cur or cur["t1"] - cur["t0"] < dur_min:
        return
    bs = cur["boxes"]
    cur["cx"] = round(sum((b[0] + b[2]) / 2 for b in bs) / len(bs))
    cur["cy"] = round(sum((b[1] + b[3]) / 2 for b in bs) / len(bs))
    cur["w"] = round(sum(b[2] - b[0] for b in bs) / len(bs))
    cur["h"] = round(sum(b[3] - b[1] for b in bs) / len(bs))
    cur["dur"] = round(cur["t1"] - cur["t0"], 1)
    del cur["boxes"]
    lista.append(cur)


# ---------------------------------------------------------------------------
# ETAPA 5 - AGRUPAR E GERAR FOLHAS PARA ROTULAGEM VISUAL
# ---------------------------------------------------------------------------
#
# Os trechos sao agrupados por posicao no comodo e formato da caixa; so o
# representante de cada grupo vai para a folha de contato, e seu rotulo e
# propagado ao grupo.

def kmeans_simples(lista, k, semente=11):
    random.seed(semente)
    if len(lista) <= k:
        return [[i] for i in range(len(lista))]
    pts = [(x["cx"] / 1280, x["cy"] / 720, x["w"] / 1280, x["h"] / 720)
           for x in lista]
    cen = random.sample(pts, k)
    for _ in range(40):
        gr = defaultdict(list)
        for i, p in enumerate(pts):
            j = min(range(k), key=lambda j: sum((p[a] - cen[j][a]) ** 2
                                                for a in range(4)))
            gr[j].append(i)
        novo = [tuple(sum(pts[i][a] for i in gr[j]) / len(gr[j]) for a in range(4))
                if gr[j] else cen[j] for j in range(k)]
        if novo == cen:
            break
        cen = novo
    return [gr[j] for j in range(k) if gr[j]]


def etapa_agrupar(args):
    from PIL import Image, ImageDraw, ImageFont
    varre = carrega_varredura(args.saida)
    parados, movimento = extrai_trechos(varre)
    print(f"trechos parados: {len(parados)}  em movimento: {len(movimento)}")

    pastas = os.path.join(args.saida, "folhas")
    os.makedirs(pastas, exist_ok=True)
    try:
        F = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
        Fs = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 17)
    except Exception:
        F = Fs = ImageFont.load_default()

    gabarito = {}
    for rotulo, lista, k in (("parado", parados, args.grupos),
                             ("movimento", movimento, max(4, args.grupos // 2))):
        gabarito[rotulo] = {}
        for cls in ("dog", "cat"):
            sub = [t for t in lista if t["cls"] == cls]
            if not sub:
                continue
            grupos = kmeans_simples(sub, min(k, len(sub)))
            saida = []
            for g in grupos:
                itens = sorted((sub[i] for i in g), key=lambda t: -t["dur"])
                saida.append({"n": len(itens),
                              "dur": round(sum(t["dur"] for t in itens), 1),
                              "rep": itens[0], "itens": itens})
            saida.sort(key=lambda g: -g["dur"])
            gabarito[rotulo][cls] = saida

            imagens = []
            for i, g in enumerate(saida, 1):
                r = g["rep"]
                t = (r["t0"] + r["t1"]) / 2
                im = extrai_quadro(os.path.join(args.videos, r["avi"]), t)
                if im is None:
                    continue
                pil = Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
                dr = ImageDraw.Draw(pil)
                x1 = r["cx"] - r["w"] // 2
                y1 = r["cy"] - r["h"] // 2
                dr.rectangle([x1, y1, x1 + r["w"], y1 + r["h"]],
                             outline=(120, 255, 160), width=4)
                dr.rectangle([0, 0, pil.width, 34], fill=(0, 0, 0))
                dr.text((8, 4), f"{rotulo} {cls} g{i:02d}   {g['n']} trechos   "
                                f"{g['dur']/60:.1f} min", fill=(255, 220, 80), font=F)
                dr.rectangle([0, pil.height - 26, pil.width, pil.height], fill=(0, 0, 0))
                dr.text((6, pil.height - 23), f"{r['avi']} t={t:.1f}s",
                        fill=(255, 255, 255), font=Fs)
                imagens.append(pil)

            for n in range(0, len(imagens), 4):
                folha = Image.new("RGB", (1400, 788), (18, 18, 18))
                for j, im in enumerate(imagens[n:n + 4]):
                    folha.paste(im.resize((700, 394)), ((j % 2) * 700, (j // 2) * 394))
                folha.save(os.path.join(pastas,
                           f"{rotulo}_{cls}_{n//4+1:02d}.jpg"), quality=90)

    json.dump(gabarito, open(os.path.join(args.saida, "grupos.json"), "w"), indent=1)

    modelo_rotulos = {r: {c: {str(i + 1): {"especie": "dog|cat|null",
                                           "postura": "sentado|deitado|andando|null",
                                           "obs": ""}
                              for i in range(len(g))}
                          for c, g in gabarito[r].items()} for r in gabarito}
    alvo = os.path.join(args.saida, "rotulos_MODELO.json")
    json.dump(modelo_rotulos, open(alvo, "w"), indent=1, ensure_ascii=False)
    print(f"\nfolhas em {pastas}")
    print(f"preencha {alvo}, salve como rotulos.json e rode a etapa 'recortar'")


# ---------------------------------------------------------------------------
# ETAPA 6/7 - MONTAR CONJUNTOS E CORTAR
# ---------------------------------------------------------------------------

CONJUNTOS = [
    ("01_so_cachorro",            lambda e, p: e == {"dog"}),
    ("02_so_gato",                lambda e, p: e == {"cat"}),
    ("03_cachorro_e_gato",        lambda e, p: e == {"dog", "cat"}),
    ("04_caes_e_gatos_sentado",   lambda e, p: p == "sentado"),
    ("05_caes_e_gatos_deitado",   lambda e, p: p == "deitado"),
    ("06_caes_e_gatos_andando",   lambda e, p: p == "andando"),
]


def etapa_recortar(args):
    rot = json.load(open(args.rotulos))
    grupos = json.load(open(os.path.join(args.saida, "grupos.json")))
    pessoa = json.load(open(os.path.join(args.saida, "pessoa_confirmada.json")))
    varre = carrega_varredura(args.saida)

    # videos com pessoa sao excluidos inteiros
    com_pessoa = {k for k, v in pessoa.items() if v}
    print(f"{len(com_pessoa)} videos excluidos por conter pessoa")

    duracoes = {}
    for avi in varre:
        cap = cv2.VideoCapture(os.path.join(args.videos, avi))
        fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        duracoes[avi] = n / fps if n > 0 else 0

    trechos = []
    for tipo in grupos:
        for cls in grupos[tipo]:
            for i, g in enumerate(grupos[tipo][cls], 1):
                r = rot.get(tipo, {}).get(cls, {}).get(str(i))
                if not r or not r.get("especie") or r["especie"] == "null":
                    continue
                post = r.get("postura")
                post = None if post in (None, "null") else post
                for t in g["itens"]:
                    if t["avi"] in com_pessoa:
                        continue
                    trechos.append({**t, "especie": r["especie"], "postura": post})
    print(f"{len(trechos)} trechos rotulados e sem pessoa")

    ocup = defaultdict(list)
    for t in trechos:
        ocup[t["avi"]].append((t["t0"], t["t1"], t["especie"]))

    def especies_em(avi, t0, t1):
        return {e for a, b, e in ocup.get(avi, []) if not (t1 < a or t0 > b)}

    plano = []
    for nome, pred in CONJUNTOS:
        sel = []
        for t in trechos:
            e = especies_em(t["avi"], t["t0"], t["t1"])
            if pred(e, t["postura"]):
                sel.append((t["avi"], t["t0"], t["t1"]))
        plano += _monta(nome, sel, duracoes)
    # conjuntos por especie e postura
    for esp, pref in (("dog", "caes"), ("cat", "gatos")):
        for post, num in (("sentado", "07"), ("deitado", "08"), ("andando", "09")):
            nome = f"{num}_{pref}_{post}" if esp == "dog" else \
                   f"{int(num)+3:02d}_{pref}_{post}"
            sel = [(t["avi"], t["t0"], t["t1"]) for t in trechos
                   if t["postura"] == post and t["especie"] == esp]
            plano += _monta(nome, sel, duracoes)

    json.dump(plano, open(os.path.join(args.saida, "plano.json"), "w"), indent=1)
    _corta(plano, args)


def _monta(nome, selec, duracoes):
    porv = defaultdict(list)
    for avi, a, b in selec:
        porv[avi].append((a, b))
    saida = []
    for avi, js in porv.items():
        dur = duracoes.get(avi, 0)
        if dur <= 0:
            continue
        js.sort()
        u = []
        for a, b in js:
            if u and a - u[-1][1] <= GAP_MERGE:
                u[-1] = (u[-1][0], max(u[-1][1], b))
            else:
                u.append([a, b])
        for a, b in u:
            t0 = max(0.0, a - PAD)
            t1 = min(dur, b + PAD)
            if t1 - t0 < MIN_CLIPE:
                m = (t0 + t1) / 2
                t0 = max(0.0, m - MIN_CLIPE / 2)
                t1 = min(dur, t0 + MIN_CLIPE)
            if t1 - t0 < 1.0:
                continue
            saida.append({"conjunto": nome, "avi": avi, "t0": round(t0, 2),
                          "t1": round(t1, 2), "dur": round(t1 - t0, 2)})
    return saida


def _corta(plano, args):
    from concurrent.futures import ThreadPoolExecutor
    base = os.path.join(args.saida, "clipes")
    os.makedirs(base, exist_ok=True)

    def corta(p):
        d = os.path.join(base, p["conjunto"])
        os.makedirs(d, exist_ok=True)
        nome = (f"{p['conjunto']}__{p['avi'].rsplit('.',1)[0]}__"
                f"{p['t0']:07.1f}-{p['t1']:07.1f}.mp4").replace(" ", "0")
        dst = os.path.join(d, nome)
        if os.path.exists(dst):
            return dst
        r = subprocess.run(["ffmpeg", "-y", "-v", "error",
                            "-ss", f"{p['t0']:.2f}", "-t", f"{p['dur']:.2f}",
                            "-i", os.path.join(args.videos, p["avi"]), "-an",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst],
                           capture_output=True)
        return dst if r.returncode == 0 and os.path.exists(dst) else None

    with ThreadPoolExecutor(max_workers=4) as ex:
        feitos = list(ex.map(corta, plano))
    ok = [f for f in feitos if f]
    print(f"clipes gerados: {len(ok)} de {len(plano)}")

    with open(os.path.join(base, "indice_clipes.csv"), "w", newline="",
              encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["conjunto", "arquivo", "video_origem", "t_inicio_s",
                    "t_fim_s", "duracao_s"])
        for p, f in zip(plano, feitos):
            if f:
                w.writerow([p["conjunto"], os.path.basename(f), p["avi"],
                            p["t0"], p["t1"], p["dur"]])

    c = Counter(p["conjunto"] for p in plano)
    d = defaultdict(float)
    for p in plano:
        d[p["conjunto"]] += p["dur"]
    print(f"\n{'conjunto':34s} {'clipes':>7s} {'minutos':>9s}")
    for k in sorted(c):
        print(f"{k:34s} {c[k]:7d} {d[k]/60:9.1f}")


# ---------------------------------------------------------------------------
# ETAPA 8 - ACURACIA DO SISTEMA EM TEMPO REAL
# ---------------------------------------------------------------------------
#
# Compara o registro (.txt) do sistema com os rotulos conferidos nos mesmos
# instantes. O alinhamento assume gravacao iniciada na primeira deteccao e
# encerrada NO_DETECTION_TIMEOUT s apos a ultima; o fator k corrige a perda
# de quadros do gravador.

NO_DETECTION_TIMEOUT = 15.0
MAPA_ACAO = {"moving": "andando", "moving_slow": "andando",
             "lying": "deitado", "still": "sentado",
             "crouching": "sentado", "possible_squat": "sentado"}


def etapa_acuracia(args):
    rot = json.load(open(args.rotulos))
    grupos = json.load(open(os.path.join(args.saida, "grupos.json")))

    referencia = []
    for tipo in grupos:
        for cls in grupos[tipo]:
            for i, g in enumerate(grupos[tipo][cls], 1):
                r = rot.get(tipo, {}).get(cls, {}).get(str(i))
                if not r or not r.get("especie") or r["especie"] == "null":
                    continue
                rep = g["rep"]
                referencia.append({"avi": rep["avi"], "t0": rep["t0"],
                                   "t1": rep["t1"], "especie": r["especie"],
                                   "postura": r.get("postura")})

    logs = {}
    for p in glob.glob(os.path.join(args.txt, "*.txt")):
        nome = os.path.basename(p).rsplit(".", 1)[0]
        rs = []
        for r in csv.DictReader(open(p, newline="", encoding="utf-8", errors="replace")):
            try:
                ts = float(r["timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            rs.append({"ts": ts, "cls": (r.get("class") or "").strip(),
                       "act": (r.get("action") or "").strip()})
        if not rs:
            continue
        rs.sort(key=lambda x: x["ts"])
        cap = cv2.VideoCapture(os.path.join(args.videos, nome + ".avi"))
        fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        nq = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        dur = nq / fps if nq > 0 else 0
        span = rs[-1]["ts"] - rs[0]["ts"]
        k = dur / (span + NO_DETECTION_TIMEOUT) if span + NO_DETECTION_TIMEOUT > 0 else 1.0
        for r in rs:
            r["tv"] = max(0.0, (r["ts"] - rs[0]["ts"]) * k)
        logs[nome + ".avi"] = {"rs": rs, "k": k}

    n = det = esp_ok = post_ok = post_n = 0
    mE, mP = Counter(), Counter()
    for ref in referencia:
        n += 1
        d = logs.get(ref["avi"])
        if not d:
            continue
        rs = [x for x in d["rs"] if ref["t0"] - 0.6 <= x["tv"] <= ref["t1"] + 0.6]
        if not rs:
            mE[(ref["especie"], "nao detectado")] += 1
            continue
        det += 1
        cls = Counter(x["cls"] for x in rs).most_common(1)[0][0]
        mE[(ref["especie"], cls)] += 1
        if cls == ref["especie"]:
            esp_ok += 1
        if ref.get("postura"):
            acts = [MAPA_ACAO.get(x["act"]) for x in rs if MAPA_ACAO.get(x["act"])]
            if acts:
                dom = Counter(acts).most_common(1)[0][0]
                post_n += 1
                mP[(ref["postura"], dom)] += 1
                if dom == ref["postura"]:
                    post_ok += 1

    res = {
        "trechos_conferidos": n,
        "deteccao": {"n": det, "pct": round(100 * det / n, 1) if n else 0,
                     "ic95": wilson(det, n)},
        "especie": {"n": esp_ok, "de": det,
                    "pct": round(100 * esp_ok / det, 1) if det else 0,
                    "ic95": wilson(esp_ok, det)},
        "postura": {"n": post_ok, "de": post_n,
                    "pct": round(100 * post_ok / post_n, 1) if post_n else 0,
                    "ic95": wilson(post_ok, post_n)},
        "matriz_especie": {f"{a}->{b}": v for (a, b), v in sorted(mE.items())},
        "matriz_postura": {f"{a}->{b}": v for (a, b), v in sorted(mP.items())},
    }
    json.dump(res, open(os.path.join(args.saida, "acuracia.json"), "w"),
              ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------------------
# ETAPA 4b - IDENTIFICAR ESPECIE POR COR EM TODA A VARREDURA
# ---------------------------------------------------------------------------

def etapa_identificar(args):
    varre = carrega_varredura(args.saida)
    regra = REGRA_PADRAO
    if args.regra and os.path.exists(args.regra):
        regra = {**REGRA_PADRAO, **json.load(open(args.regra))}
    refs = None
    if args.referencias and os.path.exists(args.referencias):
        refs = json.load(open(args.referencias))

    saida = {}
    for n, (avi, amostras) in enumerate(sorted(varre.items()), 1):
        por_t = {}
        for a in amostras:
            animais = [d for d in a["d"] if d["c"] in ("dog", "cat")]
            if not animais:
                continue
            im = extrai_quadro(os.path.join(args.videos, avi), a["t"])
            if im is None:
                continue
            vistos = []
            for d in animais:
                sig = assinatura(im, d["b"])
                e = identifica_por_cor(sig, regra, refs, d["b"])
                vistos.append({"b": d["b"], "classe_yolo": d["c"],
                               "especie_cor": e,
                               **({k: round(v, 2) for k, v in sig.items()} if sig else {})})
            por_t[str(a["t"])] = vistos
        saida[avi] = por_t
        if n % 10 == 0:
            print(f"  {n}/{len(varre)}", flush=True)

    json.dump(saida, open(os.path.join(args.saida, "especies.json"), "w"), indent=1)
    c = Counter()
    for avi, pt in saida.items():
        for t, ds in pt.items():
            for d in ds:
                c[(d["classe_yolo"], d["especie_cor"])] += 1
    print("\nclasse do YOLO -> especie pela aparencia:")
    for (a, b), v in sorted(c.items(), key=lambda x: -x[1]):
        marca = "  <-- discordancia" if a != b and b else ""
        print(f"  {a} -> {b}: {v}{marca}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("etapa", choices=["varredura", "pessoas", "calibrar",
                                      "agrupar", "identificar", "recortar",
                                      "acuracia"])
    ap.add_argument("--videos", required=True, help="pasta com os .avi")
    ap.add_argument("--saida", required=True, help="pasta de trabalho")
    ap.add_argument("--txt", help="pasta com os .txt do sistema (etapa acuracia)")
    ap.add_argument("--prefixo", default="", help="filtra videos por prefixo")
    ap.add_argument("--modelo", help="caminho ou nome do peso YOLO")
    ap.add_argument("--exemplos", help="json de exemplos para calibrar")
    ap.add_argument("--rotulos", help="json de rotulos preenchido a olho")
    ap.add_argument("--regra", help="json com limiares calibrados")
    ap.add_argument("--referencias", help="json de situacoes conferidas a olho")
    ap.add_argument("--grupos", type=int, default=14,
                    help="quantos grupos gerar por especie na etapa agrupar")
    args = ap.parse_args()
    os.makedirs(args.saida, exist_ok=True)

    {"varredura": etapa_varredura, "pessoas": etapa_pessoas,
     "calibrar": etapa_calibrar, "agrupar": etapa_agrupar,
     "identificar": etapa_identificar, "recortar": etapa_recortar,
     "acuracia": etapa_acuracia}[args.etapa](args)


if __name__ == "__main__":
    main()
