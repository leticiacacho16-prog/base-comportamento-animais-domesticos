#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
resumo_logs.py: resume os registros (.txt) do sistema de aquisicao.

Aceita o formato do pet_monitoring_v2.py e o formato original, publicado em
registros/.

Uso:
    python resumo_logs.py pasta_de_registros/
    python resumo_logs.py registros/recording_18.txt
"""

import csv
import os
import sys
from collections import Counter

NOVAS = {"especie_aparencia", "especie_final", "acao", "silhueta",
         "caixa_nova", "v_px_s", "truncada"}


def le(caminho):
    """Devolve (formato, registros). formato e 'v2' ou 'antigo'."""
    with open(caminho, newline="", encoding="utf-8", errors="replace") as fh:
        linhas = list(csv.reader(fh))
    if not linhas:
        return None, []
    cab = linhas[0]
    regs = [dict(zip(cab, l)) for l in linhas[1:] if len(l) == len(cab)]
    return ("v2" if NOVAS & set(cab) else "antigo"), regs


def resume_novo(nome, regs):
    print(f"\n{nome}  —  {len(regs)} registros")
    if not regs:
        return
    t = [float(r["timestamp"]) for r in regs]
    print(f"  intervalo coberto      : {min(t):.1f}s a {max(t):.1f}s")
    print(f"  tracks distintos       : {len(set(r['track_id'] for r in regs))}")

    novas = sum(1 for r in regs if r["caixa_nova"] == "1")
    print(f"  caixa de deteccao nova : {novas} ({100*novas/len(regs):.0f}%)"
          f"   reaproveitada: {len(regs)-novas}")

    trunc = sum(1 for r in regs if r["truncada"] == "1")
    print(f"  cortadas pela borda    : {trunc} ({100*trunc/len(regs):.0f}%)")

    print("  acao                   :", dict(Counter(r["acao"] for r in regs)))
    print("  silhueta               :", dict(Counter(r["silhueta"] for r in regs)))
    print("  classe do YOLO         :", dict(Counter(r["classe_yolo"] for r in regs)))
    print("  especie pela aparencia :",
          dict(Counter(r["especie_aparencia"] or "-" for r in regs)))
    print("  especie_final          :",
          dict(Counter(r["especie_final"] or "(em branco)" for r in regs)))

    # casos em que a classe do detector e a aparencia divergem
    div = [r for r in regs if r["especie_aparencia"]
           and r["especie_aparencia"] != r["classe_yolo"]]
    if div:
        print(f"  divergencias YOLO/aparencia: {len(div)}"
              f" ({100*len(div)/len(regs):.0f}%)  primeiros momentos:",
              ", ".join(r["datetime"] for r in div[:5]))

    zonas = Counter(r["zona"] for r in regs if r["zona"])
    if zonas:
        print("  interacao com zona     :", dict(zonas))
    conf = [float(r["confianca"]) for r in regs]
    baixa = sum(1 for c in conf if c < 0.55)
    print(f"  confianca media        : {sum(conf)/len(conf):.3f}"
          f"   abaixo de 0,55: {baixa} ({100*baixa/len(conf):.0f}%)")


def resume_antigo(nome, regs):
    """Formato antigo: timestamp,datetime,class,confidence,x1..y2,window_*,
    interaction_object,interaction_label,action,verdict."""
    print(f"\n{nome}  —  {len(regs)} registros (formato antigo)")
    if not regs:
        return
    print("  classe do YOLO         :",
          dict(Counter(r.get("class", "?") for r in regs)))
    print("  action                 :",
          dict(Counter(r.get("action", "?") for r in regs)))
    zonas = Counter(r.get("interaction_object", "") for r in regs
                    if r.get("interaction_object"))
    if zonas:
        print("  interacao com zona     :", dict(zonas))
    try:
        conf = [float(r["confidence"]) for r in regs if r.get("confidence")]
        baixa = sum(1 for c in conf if c < 0.55)
        print(f"  confianca media        : {sum(conf)/len(conf):.3f}"
              f"   abaixo de 0,55: {baixa} ({100*baixa/len(conf):.0f}%)")
    except (KeyError, ValueError):
        pass
    print("  (o formato antigo nao registra velocidade, caixa reaproveitada,")
    print("   truncamento nem a segunda opiniao de especie — por isso nao da")
    print("   para auditar a classificacao sem reprocessar o video.)")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    alvo = sys.argv[1]
    arquivos = []
    if os.path.isdir(alvo):
        arquivos = [os.path.join(alvo, f) for f in sorted(os.listdir(alvo))
                    if f.lower().endswith(".txt")]
    else:
        arquivos = [alvo]

    total = Counter()
    for a in arquivos:
        formato, regs = le(a)
        if formato == "v2":
            resume_novo(os.path.basename(a), regs)
            for r in regs:
                total[r["acao"]] += 1
        elif formato == "antigo":
            resume_antigo(os.path.basename(a), regs)

    if len(arquivos) > 1 and total:
        print("\n" + "=" * 60)
        print("TOTAL de todos os arquivos — acao:", dict(total))


if __name__ == "__main__":
    main()
