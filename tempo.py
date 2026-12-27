"""
tempo.py — Alerta de temporal para os clientes do portal.

* Você informa a cidade de cada cliente (🌐 Portal do cliente → ⛈️ Alerta de temporal). O sistema acha as
  coordenadas uma vez (OpenStreetMap/Nominatim) e guarda.
* Todo dia o robô (avisos.yml) consulta a previsão do MET Norway (api.met.no — gratuita, inclusive para uso
  comercial, com crédito à fonte) para hoje e amanhã. Havendo previsão de tempestade com raios:
    - aviso no celular de quem ativou os avisos no portal;
    - faixa no topo do portal com dicas e o botão de chamado urgente.
* Sensibilidade: "fortes" (padrão) só avisa tempestade forte ou várias horas de raios; "qualquer" avisa
  qualquer previsão de raios. Cada cliente recebe no máximo um aviso a cada 2 dias (ou se piorar).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd

import banco

FONTE = "Previsão: MET Norway (yr.no)"
SENSIBILIDADES = {"fortes": "Só tempestades fortes", "qualquer": "Qualquer previsão de raios"}
INTERVALO_HORAS = 48

SCHEMA = """
CREATE TABLE IF NOT EXISTS clientes_local (
    cliente        TEXT PRIMARY KEY,
    cidade         TEXT,
    uf             TEXT,
    lat            REAL,
    lon            REAL,
    local_achado   TEXT,
    atualizado_em  TEXT
);
CREATE TABLE IF NOT EXISTS alertas_tempo (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente     TEXT,
    cidade      TEXT,
    nivel       TEXT,
    quando      TEXT,
    inicio      TEXT,
    valido_ate  TEXT,
    criado_em   TEXT
);
"""

DICAS = """**Antes da tempestade**
- Recolha ou prenda objetos soltos na cobertura e no pátio.
- Desligue da tomada os equipamentos sensíveis que não estiverem em uso — o DPS ajuda, mas não elimina todo o risco.
- Confira, do chão, se não há cabo de descida do para-raios solto ou rompido. Se houver, abra um chamado.

**Durante**
- Fique em local coberto; evite telhado, piscina, áreas abertas e ficar debaixo de árvores.
- Evite usar aparelhos ligados à tomada e telefone com fio.

**Depois**
- Se o prédio foi atingido ou algo parou de funcionar, abra um **chamado urgente** pelo portal."""


def _agora() -> datetime:
    return datetime.now()


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _df(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        cur = con.execute(sql, params)
        cols = [c[0] for c in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)


def _cfg(chave: str, padrao: str = "") -> str:
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT valor FROM config WHERE chave = ?", (chave,)).fetchone()
        return r[0] if r and r[0] is not None else padrao
    except Exception:  # noqa: BLE001
        return padrao


def _cfg_salvar(chave: str, valor: str) -> None:
    with banco.conectar() as con:
        con.execute("CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT)")
        con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES (?, ?)", (chave, valor))


def ligado() -> bool:
    return _cfg("tempo_ativo", "0") == "1"


def sensibilidade() -> str:
    return _cfg("tempo_sensibilidade", "fortes")


def _user_agent() -> str:
    contato = banco._segredo("SMTP_USUARIO") or "contato@superposicaoengenharia.com.br"
    return f"SuperposicaoEngenharia-Sistema/1.0 {contato}"


def _fuso():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/Sao_Paulo")
    except Exception:  # noqa: BLE001
        return timezone(timedelta(hours=-3))


# -----------------------------------------------------------------------------
# Localização e previsão
# -----------------------------------------------------------------------------
def localizar(cidade: str, uf: str = "") -> tuple[float, float, str] | None:
    """Coordenadas da cidade (OpenStreetMap/Nominatim). Uma consulta por cidade; o resultado fica guardado."""
    import requests
    params = {"city": cidade.strip(), "country": "Brasil", "format": "json", "limit": 1,
              "accept-language": "pt-BR"}
    if uf.strip():
        params["state"] = uf.strip()
    r = requests.get("https://nominatim.openstreetmap.org/search", params=params,
                     headers={"User-Agent": _user_agent()}, timeout=15)
    r.raise_for_status()
    js = r.json()
    if not js:
        return None
    return round(float(js[0]["lat"]), 4), round(float(js[0]["lon"]), 4), str(js[0].get("display_name", ""))[:150]


def previsao(lat: float, lon: float) -> list[dict]:
    """Série horária (hora local, símbolo, horas que o símbolo cobre) do MET Norway."""
    import requests
    r = requests.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                     params={"lat": round(float(lat), 4), "lon": round(float(lon), 4)},
                     headers={"User-Agent": _user_agent()}, timeout=20)
    r.raise_for_status()
    return ler_previsao(r.json())


def ler_previsao(js: dict) -> list[dict]:
    fuso = _fuso()
    serie = []
    for t in (js.get("properties") or {}).get("timeseries") or []:
        try:
            quando = datetime.fromisoformat(t["time"].replace("Z", "+00:00")).astimezone(fuso).replace(tzinfo=None)
        except (KeyError, ValueError):
            continue
        dados = t.get("data") or {}
        for chave, horas in (("next_1_hours", 1), ("next_6_hours", 6)):
            simb = ((dados.get(chave) or {}).get("summary") or {}).get("symbol_code")
            if simb:
                serie.append({"hora": quando, "simbolo": simb, "horas": horas})
                break
    return serie


def avaliar(serie: list[dict], agora: datetime | None = None, sens: str = "fortes") -> dict | None:
    """Há tempestade com raios prevista até o fim de amanhã? Devolve nível, quando e início."""
    agora = agora or _agora()
    fim = datetime.combine(agora.date() + timedelta(days=1), datetime.max.time())
    horas_raio, forte, inicio = 0, False, None
    coberto_ate = agora
    for s in sorted(serie, key=lambda x: x["hora"]):
        if s["hora"] < agora - timedelta(hours=1) or s["hora"] > fim:
            continue
        if s["hora"] < coberto_ate and s["horas"] == 6:
            continue   # já contado pela série de 1 hora
        if "thunder" in s["simbolo"]:
            horas_raio += s["horas"]
            forte = forte or s["simbolo"].startswith("heavy")
            inicio = inicio or s["hora"]
        coberto_ate = max(coberto_ate, s["hora"] + timedelta(hours=s["horas"]))
    if not inicio:
        return None
    if sens == "fortes" and not forte and horas_raio < 3:
        return None
    if inicio.date() == agora.date():
        periodo = "madrugada" if inicio.hour < 6 else "manhã" if inicio.hour < 12 else "tarde" if inicio.hour < 18 else "noite"
        quando = f"hoje ({periodo})" if inicio > agora else "agora / nas próximas horas"
    else:
        periodo = "madrugada" if inicio.hour < 6 else "manhã" if inicio.hour < 12 else "tarde" if inicio.hour < 18 else "noite"
        quando = f"amanhã ({periodo})"
    return {"nivel": "forte" if forte or horas_raio >= 3 else "raios", "quando": quando, "inicio": inicio,
            "horas": horas_raio}


# -----------------------------------------------------------------------------
# Clientes
# -----------------------------------------------------------------------------
def clientes() -> pd.DataFrame:
    """Clientes com acesso ao portal e a cidade cadastrada (se houver)."""
    preparar()
    try:
        cli = _df("SELECT DISTINCT cliente FROM portal_acessos WHERE ativo = 1 ORDER BY cliente")
    except Exception:  # noqa: BLE001
        cli = pd.DataFrame(columns=["cliente"])
    loc = _df("SELECT * FROM clientes_local")
    return cli.merge(loc, on="cliente", how="left")


def salvar_local(cliente: str, cidade: str, uf: str, achar: bool = True) -> str:
    """Grava a cidade; se mudou, procura as coordenadas. Devolve uma mensagem."""
    preparar()
    atual = _df("SELECT cidade, uf, lat FROM clientes_local WHERE cliente = ?", (cliente,))
    mudou = atual.empty or (str(atual["cidade"].iloc[0] or "") != cidade or str(atual["uf"].iloc[0] or "") != uf) \
        or pd.isna(atual["lat"].iloc[0])
    lat = lon = None
    achado = None
    msg = ""
    if not cidade.strip():
        with banco.conectar() as con:
            con.execute("DELETE FROM clientes_local WHERE cliente = ?", (cliente,))
        return ""
    if mudou and achar:
        try:
            r = localizar(cidade, uf)
            if r:
                lat, lon, achado = r
                msg = f"{cliente}: {cidade} localizada."
            else:
                msg = f"{cliente}: não encontrei \"{cidade}\". Confira o nome e a UF."
        except Exception as e:  # noqa: BLE001
            msg = f"{cliente}: não consegui localizar agora ({type(e).__name__})."
    elif not mudou:
        return ""
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO clientes_local (cliente, cidade, uf, lat, lon, local_achado, atualizado_em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (cliente, cidade.strip(), uf.strip().upper()[:2], lat, lon, achado,
                     _agora().isoformat(timespec="seconds")))
    return msg


def alerta_ativo(cliente: str) -> dict | None:
    try:
        preparar()
        r = _df("SELECT * FROM alertas_tempo WHERE cliente = ? AND valido_ate >= ? ORDER BY id DESC LIMIT 1",
                (cliente, _agora().isoformat(timespec="seconds")))
        return None if r.empty else r.iloc[0].to_dict()
    except Exception:  # noqa: BLE001
        return None


def verificar(avisar: bool = True, agora: datetime | None = None) -> list[str]:
    """Consulta a previsão de cada cidade e avisa os clientes. Devolve um resumo."""
    preparar()
    agora = agora or _agora()
    df = clientes()
    df = df[df["lat"].notna()] if "lat" in df else df.iloc[0:0]
    saida = []
    cache: dict[tuple, list] = {}
    sens = sensibilidade()
    for r in df.itertuples():
        chave = (round(float(r.lat), 2), round(float(r.lon), 2))
        try:
            if chave not in cache:
                cache[chave] = previsao(r.lat, r.lon)
        except Exception as e:  # noqa: BLE001
            saida.append(f"{r.cliente} ({r.cidade}): previsão indisponível ({type(e).__name__})")
            continue
        av = avaliar(cache[chave], agora, sens)
        if not av:
            saida.append(f"{r.cliente} ({r.cidade}): sem tempestade prevista")
            continue
        linha = f"{r.cliente} ({r.cidade}): tempestade {av['nivel']} {av['quando']}"
        if not avisar:
            saida.append(linha + " — teste, ninguém avisado")
            continue
        ultimo = _df("SELECT nivel, criado_em FROM alertas_tempo WHERE cliente = ? ORDER BY id DESC LIMIT 1",
                     (r.cliente,))
        recente = (not ultimo.empty and ultimo["criado_em"].iloc[0] >=
                   (agora - timedelta(hours=INTERVALO_HORAS)).isoformat(timespec="seconds"))
        piorou = not ultimo.empty and ultimo["nivel"].iloc[0] == "raios" and av["nivel"] == "forte"
        if recente and not piorou:
            saida.append(linha + " — já avisado há pouco")
            continue
        valido = datetime.combine(av["inicio"].date(), datetime.max.time()).replace(microsecond=0)
        with banco.conectar() as con:
            con.execute("INSERT INTO alertas_tempo (cliente, cidade, nivel, quando, inicio, valido_ate, criado_em) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (r.cliente, r.cidade, av["nivel"], av["quando"], av["inicio"].isoformat(timespec="minutes"),
                         valido.isoformat(timespec="seconds"), agora.isoformat(timespec="seconds")))
        try:
            import notificacoes
            titulo = "⛈️ Tempestade forte prevista" if av["nivel"] == "forte" else "⛈️ Previsão de raios"
            notificacoes.avisar(r.cliente, f"{titulo} — {r.cidade}",
                                f"{av['quando'].capitalize()}. Veja no portal o que fazer antes, durante e depois.")
        except Exception:  # noqa: BLE001
            pass
        saida.append(linha + " — avisado")
    return saida


def verificar_robo() -> list[str]:
    """Para o robô diário: só roda se o alerta estiver ligado."""
    return verificar(avisar=True) if ligado() else []


# -----------------------------------------------------------------------------
# Tela do sistema (🌐 Portal do cliente → ⛈️ Alerta de temporal)
# -----------------------------------------------------------------------------
def secao_admin() -> None:
    import streamlit as st
    preparar()
    st.caption("Quando a previsão indicar tempestade com raios na cidade do cliente (hoje ou amanhã), ele recebe um "
               "aviso no celular e vê uma faixa no portal com dicas e o botão de chamado urgente. O robô verifica "
               f"todo dia de manhã. {FONTE} — gratuita, com crédito à fonte.")
    a, b = st.columns(2)
    ativo = a.toggle("Alerta de temporal ligado", value=ligado(), key="tp_ativo")
    if ativo != ligado():
        _cfg_salvar("tempo_ativo", "1" if ativo else "0")
        st.rerun()
    opcoes = list(SENSIBILIDADES)
    sens = b.selectbox("Avisar quando", opcoes, index=opcoes.index(sensibilidade()) if sensibilidade() in opcoes else 0,
                       format_func=SENSIBILIDADES.get, key="tp_sens")
    if sens != sensibilidade():
        _cfg_salvar("tempo_sensibilidade", sens)

    st.markdown("**Cidade de cada cliente**")
    df = clientes()
    if df.empty:
        st.info("Nenhum cliente com acesso ao portal ainda.")
        return
    base = pd.DataFrame({"Cliente": df["cliente"], "Cidade": df["cidade"].fillna(""), "UF": df["uf"].fillna(""),
                         "Localizada": df["lat"].notna().map({True: "✅", False: "—"})})
    ed = st.data_editor(base, hide_index=True, width="stretch", key="tp_ed", disabled=["Cliente", "Localizada"],
                        column_config={"UF": st.column_config.TextColumn(max_chars=2, width="small")})
    if st.button("Salvar cidades", type="primary", key="tp_salvar"):
        msgs = [salvar_local(r.Cliente, str(r.Cidade or ""), str(r.UF or "")) for r in ed.itertuples()]
        for m in [m for m in msgs if m]:
            (st.warning if "não" in m else st.toast)(m)
        st.rerun()
    c, d = st.columns(2)
    if c.button("Ver a previsão agora (sem avisar ninguém)", key="tp_teste"):
        with st.spinner("Consultando a previsão..."):
            for linha in verificar(avisar=False):
                st.write("•", linha)
    if d.button("Verificar e avisar agora", key="tp_avisar"):
        with st.spinner("Consultando a previsão..."):
            for linha in verificar(avisar=True):
                st.write("•", linha)
    hist = _df("SELECT cliente, cidade, nivel, quando, criado_em FROM alertas_tempo ORDER BY id DESC LIMIT 20")
    if not hist.empty:
        st.markdown("**Últimos alertas enviados**")
        st.dataframe(hist, hide_index=True, width="stretch",
                     column_config={"cliente": "Cliente", "cidade": "Cidade", "nivel": "Nível", "quando": "Quando",
                                    "criado_em": "Enviado em"})
