#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
painel.py: painel em tempo real.

Le o banco events.db preenchido pelo pet_monitoring_v2.py e mostra o estado
atual, o resumo do dia e a linha do tempo dos eventos.

Uso:
    streamlit run painel.py
    streamlit run painel.py -- --db caminho/para/events.db
"""

import argparse
import os
import sqlite3
import time
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

ATUALIZA_S = 10          # intervalo de atualizacao da pagina, em segundos
RECENTE_S = 60           # evento encerrado ha menos que isso conta como atual


# ---------------------------------------------------------------------------

def caminho_banco():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="events.db")
    args, _ = ap.parse_known_args()
    return args.db


@st.cache_data(ttl=5)
def carrega(db, _assinatura):
    """_assinatura muda quando o arquivo muda, o que invalida o cache."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        df = pd.read_sql_query(
            "SELECT * FROM eventos ORDER BY inicio DESC", con,
            parse_dates=["inicio", "fim"])
    finally:
        con.close()
    return df


def duracao(segundos):
    s = int(round(segundos or 0))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {(s % 3600) // 60:02d} min"


# ---------------------------------------------------------------------------

st.set_page_config(page_title="Monitoramento de animais",
                   page_icon="🐾", layout="wide")

db = caminho_banco()
st.title("Monitoramento de animais domesticos")

with st.sidebar:
    st.header("Painel")
    auto = st.checkbox(f"Atualizar sozinho a cada {ATUALIZA_S} s", value=True)
    st.caption("Desmarque para mexer nos controles sem a pagina se refazer.")


def para_aqui():
    """Encerra esta passada, mas mantendo a atualizacao automatica."""
    if auto:
        time.sleep(ATUALIZA_S)
        st.rerun()
    st.stop()

if not os.path.exists(db):
    st.warning(
        f"Ainda nao existe o banco `{db}`. Ele e criado assim que o "
        "`pet_monitoring_v2.py` registrar o primeiro evento. "
        "Deixe esta pagina aberta: ela se atualiza sozinha.")
    para_aqui()

try:
    assinatura = (os.path.getmtime(db), os.path.getsize(db))
    df = carrega(db, assinatura)
except Exception as e:
    st.error(f"nao foi possivel ler o banco: {e}")
    para_aqui()

if df.empty:
    st.info("O banco existe, mas ainda nao ha eventos registrados.")
    para_aqui()

agora = datetime.now()
hoje = df[df["inicio"].dt.date == agora.date()]
ativos = df[(agora - df["fim"]) <= timedelta(seconds=RECENTE_S)]

# ----------------------------------------------------------------- agora
st.subheader("Agora")
if ativos.empty:
    st.success("Nenhum animal em cena no ultimo minuto.")
else:
    colunas = st.columns(min(len(ativos), 4))
    for coluna, (_, ev) in zip(colunas, ativos.head(4).iterrows()):
        especie = ev["especie"] or f"{ev['classe_yolo']} (nao confirmado)"
        onde = ev["zona"] if isinstance(ev["zona"], str) and ev["zona"] else "fora das zonas"
        with coluna:
            if ev["veredicto"] == "proibido":
                st.error(f"**{especie}** no **{onde}**")
            else:
                st.info(f"**{especie}** — {onde}")
            st.caption(f"{ev['acao_predominante']} · "
                       f"ha {duracao((agora - ev['fim']).total_seconds())} · "
                       f"confianca {ev['confianca_media']:.2f}")

# ----------------------------------------------------------------- hoje
st.subheader("Hoje")
proibidos = hoje[hoje["veredicto"] == "proibido"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Eventos", len(hoje))
c2.metric("Em zona proibida", len(proibidos))
c3.metric("Tempo em zona proibida",
          duracao(proibidos["duracao_s"].sum()))
c4.metric("Alertas enviados", int(hoje["alertado"].sum()))

if not hoje.empty:
    por_hora = (hoje.assign(hora=hoje["inicio"].dt.hour)
                    .groupby("hora")["duracao_s"].sum()
                    .reindex(range(24), fill_value=0) / 60.0)
    st.caption("Minutos de presenca por hora do dia")
    st.bar_chart(por_hora, height=180)

    col_a, col_b = st.columns(2)
    with col_a:
        st.caption("Tempo por zona (min)")
        por_zona = (hoje.fillna({"zona": "fora das zonas"})
                        .groupby("zona")["duracao_s"].sum() / 60.0)
        st.bar_chart(por_zona, height=200)
    with col_b:
        st.caption("Tempo por acao (min)")
        por_acao = hoje.groupby("acao_predominante")["duracao_s"].sum() / 60.0
        st.bar_chart(por_acao, height=200)

# ----------------------------------------------------------------- eventos
st.subheader("Linha do tempo")
limite = st.slider("Quantos eventos mostrar", 10, 300, 50, step=10)
tabela = df.head(limite)[[
    "inicio", "fim", "duracao_s", "especie", "classe_yolo", "zona",
    "veredicto", "acao_predominante", "ri_max", "confianca_media",
    "arquivo", "alertado"]].rename(columns={
        "duracao_s": "duracao (s)", "classe_yolo": "classe do YOLO",
        "acao_predominante": "acao", "ri_max": "RI maximo",
        "confianca_media": "confianca"})
st.dataframe(tabela, use_container_width=True, hide_index=True)

st.caption(
    "A coluna *especie* fica vazia quando o sistema nao confirma a especie "
    "— caixa cortada pela borda, confianca abaixo do limiar, ou divergencia "
    "entre a classe do YOLO e a aparencia do animal. Nesses casos vale a "
    "classe do YOLO, com a ressalva.")

st.download_button("Baixar todos os eventos em CSV",
                   df.to_csv(index=False).encode("utf-8"),
                   file_name=f"eventos_{agora:%Y%m%d_%H%M}.csv",
                   mime="text/csv")

# ----------------------------------------------------------------- refresh
st.caption(f"Banco: `{db}` · {len(df)} eventos · "
           f"atualizado em {agora:%H:%M:%S}")

if auto:
    time.sleep(ATUALIZA_S)
    st.rerun()
