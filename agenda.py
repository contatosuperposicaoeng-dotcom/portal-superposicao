"""
agenda.py — Agenda de campo: visitas, medições e obras, com equipe e equipamentos.

* Avisa quando a mesma pessoa ou o mesmo equipamento está em dois lugares no mesmo horário.
* Visitas marcadas "mostrar ao cliente" aparecem no portal (próxima visita e linha do tempo).
* Opcional: copia cada compromisso para o Google Agenda (AGENDA_GOOGLE_ID nos Secrets, com a
  agenda compartilhada com a conta de serviço do Google com permissão de fazer alterações).
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

import pandas as pd
import requests
import streamlit as st

import banco

TIPOS = ["Visita técnica", "Levantamento", "Medição de aterramento", "Inspeção de SPDA", "Análise de energia",
         "Execução de obra", "Entrega de laudo", "Reunião", "Outro"]
EQUIPE_PADRAO: list[str] = []
EQUIPAMENTOS_PADRAO = ["Terrômetro", "Microohmímetro", "Analisador de energia", "Câmera termográfica",
                       "Alicate amperímetro", "Megôhmetro", "Trena laser", "Drone"]
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS agenda (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    data            TEXT NOT NULL,
    hora_ini        TEXT,
    hora_fim        TEXT,
    projeto_id      INTEGER,
    cliente         TEXT,
    tipo            TEXT,
    local           TEXT,
    equipe          TEXT,
    equipamentos    TEXT,
    observacao      TEXT,
    mostrar_cliente INTEGER DEFAULT 1,
    google_id       TEXT,
    criado_em       TEXT
);
"""


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _ler(sql: str, params: tuple = ()) -> pd.DataFrame:
    with banco.conectar() as con:
        return pd.read_sql_query(sql, con, params=params)


def _lista(chave: str, padrao: list[str]) -> list[str]:
    with banco.conectar() as con:
        r = con.execute("SELECT valor FROM config WHERE chave = ?", (chave,)).fetchone()
    try:
        return json.loads(r[0]) if r and r[0] else list(padrao)
    except ValueError:
        return list(padrao)


def _salvar_lista(chave: str, itens: list[str]) -> None:
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES (?, ?)",
                    (chave, json.dumps(sorted({i.strip() for i in itens if i.strip()}), ensure_ascii=False)))


ORIENTACOES_PADRAO = (
    "Para a visita técnica, por favor:\n"
    "• deixe liberado o acesso à cobertura/telhado (escada, alçapão ou chave);\n"
    "• deixe acessíveis os quadros elétricos e a caixa de equipotencialização (BEP);\n"
    "• indique um responsável para acompanhar a equipe no local;\n"
    "• avise antes se o prédio exige integração de segurança, documentos da equipe ou horário específico;\n"
    "• se houver projeto ou laudo anterior do SPDA, deixe separado.")


def orientacoes() -> str:
    """Texto 'o que preparar para a visita' (⚙️ da agenda)."""
    try:
        with banco.conectar() as con:
            r = con.execute("SELECT valor FROM config WHERE chave = 'agenda_orientacoes'").fetchone()
        return r[0] if r and r[0] else ORIENTACOES_PADRAO
    except Exception:  # noqa: BLE001
        return ORIENTACOES_PADRAO


def _avisar_cliente_visita(dados: dict, quando: str, remarcada: bool) -> None:
    """E-mail para os contatos do cliente com a data e as orientações (só visitas "mostrar ao cliente")."""
    try:
        import email_envio
        if not email_envio.configurado():
            return
        emails = _ler("SELECT DISTINCT email FROM portal_acessos WHERE cliente = ? AND ativo = 1",
                      (dados["cliente"],))["email"].tolist()
        url = banco._segredo("PORTAL_URL") or ""
        for e in emails:
            email_envio.enviar(
                e, f"{'Visita remarcada' if remarcada else 'Visita marcada'}: {quando} — Superposição Engenharia",
                f"Olá!\n\n{'Remarcamos' if remarcada else 'Marcamos'} a {(dados.get('tipo') or 'visita técnica').lower()} "
                f"para {quando}" + (f" — {dados['local']}" if dados.get("local") else "") + ".\n\n"
                + orientacoes() + "\n\nSe precisar mudar a data, responda este e-mail ou peça pelo Portal do Cliente"
                + (f": {url}" if url else "") + ".\n\nSuperposição Engenharia")
    except Exception:  # noqa: BLE001
        pass


def equipe() -> list[str]:
    return _lista("agenda_equipe", EQUIPE_PADRAO)


def equipamentos() -> list[str]:
    return _lista("agenda_equipamentos", EQUIPAMENTOS_PADRAO)


def _br(v) -> str:
    try:
        return datetime.fromisoformat(str(v)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return "—"


# -----------------------------------------------------------------------------
# Google Agenda (opcional)
# -----------------------------------------------------------------------------
_tok = {"v": None, "exp": 0.0}


def google_ligado() -> bool:
    try:
        import drive_docs
        return bool(banco._segredo("AGENDA_GOOGLE_ID") and drive_docs._credenciais_info())
    except Exception:  # noqa: BLE001
        return False


def _cab() -> dict:
    import time as _t
    if not _tok["v"] or _t.time() > _tok["exp"] - 120:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
        import drive_docs
        cred = service_account.Credentials.from_service_account_info(
            drive_docs._credenciais_info(), scopes=["https://www.googleapis.com/auth/calendar.events"])
        cred.refresh(Request())
        _tok["v"] = cred.token
        _tok["exp"] = cred.expiry.timestamp() if cred.expiry else _t.time() + 3000
    return {"Authorization": f"Bearer {_tok['v']}"}


def _evento_google(a: dict) -> dict:
    titulo = f"{a['tipo']} — {a.get('cliente') or ''}".strip(" —")
    desc = "\n".join(x for x in [
        f"Equipe: {a['equipe']}" if a.get("equipe") else "",
        f"Equipamentos: {a['equipamentos']}" if a.get("equipamentos") else "",
        a.get("observacao") or ""] if x)
    corpo = {"summary": titulo, "location": a.get("local") or "", "description": desc}
    if a.get("hora_ini"):
        fim = a.get("hora_fim") or (datetime.strptime(a["hora_ini"], "%H:%M") + timedelta(hours=2)).strftime("%H:%M")
        corpo["start"] = {"dateTime": f"{a['data']}T{a['hora_ini']}:00", "timeZone": "America/Sao_Paulo"}
        corpo["end"] = {"dateTime": f"{a['data']}T{fim}:00", "timeZone": "America/Sao_Paulo"}
    else:
        fim = (date.fromisoformat(a["data"]) + timedelta(days=1)).isoformat()
        corpo["start"] = {"date": a["data"]}
        corpo["end"] = {"date": fim}
    return corpo


def _google(metodo: str, sufixo: str = "", corpo: dict | None = None) -> dict:
    cal = requests.utils.quote(str(banco._segredo("AGENDA_GOOGLE_ID")), safe="")
    url = f"https://www.googleapis.com/calendar/v3/calendars/{cal}/events{sufixo}"
    r = requests.request(metodo, url, headers=_cab(), json=corpo, timeout=30)
    if r.status_code not in (200, 204, 404, 410):
        r.raise_for_status()
    return r.json() if r.content and r.status_code == 200 else {}


def _sincronizar_google(agenda_id: int) -> str | None:
    """Cria/atualiza no Google Agenda. Devolve mensagem de erro, se houver."""
    if not google_ligado():
        return None
    try:
        a = _ler("SELECT * FROM agenda WHERE id = ?", (int(agenda_id),)).iloc[0].to_dict()
        if a.get("projeto_id") and not a.get("cliente"):
            c = _ler("SELECT cliente FROM projetos WHERE id = ?", (int(a["projeto_id"]),))
            a["cliente"] = c["cliente"].iloc[0] if not c.empty else ""
        corpo = _evento_google(a)
        if isinstance(a.get("google_id"), str) and a["google_id"]:
            _google("PUT", f"/{a['google_id']}", corpo)
        else:
            novo = _google("POST", "", corpo)
            if novo.get("id"):
                with banco.conectar() as con:
                    con.execute("UPDATE agenda SET google_id = ? WHERE id = ?", (novo["id"], int(agenda_id)))
        return None
    except Exception as e:  # noqa: BLE001
        return f"Salvo no sistema, mas não foi para o Google Agenda: {e}"


# -----------------------------------------------------------------------------
# Dados
# -----------------------------------------------------------------------------
def _sobrepoe(a_ini, a_fim, b_ini, b_fim) -> bool:
    if not a_ini or not b_ini:          # dia inteiro: conflita com qualquer horário do dia
        return True
    a_fim = a_fim or a_ini
    b_fim = b_fim or b_ini
    return a_ini < (b_fim if b_fim > b_ini else "23:59") and b_ini < (a_fim if a_fim > a_ini else "23:59")


def conflitos(dia: str, hora_ini: str | None, hora_fim: str | None, pessoas: list[str], equips: list[str],
              ignorar_id: int | None = None) -> list[str]:
    preparar()
    df = _ler("SELECT id, hora_ini, hora_fim, tipo, local, equipe, equipamentos FROM agenda WHERE data = ?", (dia,))
    avisos = []
    for r in df.itertuples():
        if ignorar_id and int(r.id) == int(ignorar_id):
            continue
        if not _sobrepoe(hora_ini, hora_fim, r.hora_ini, r.hora_fim):
            continue
        comuns_p = set(pessoas) & set((r.equipe or "").split(", "))
        comuns_e = set(equips) & set((r.equipamentos or "").split(", "))
        if comuns_p or comuns_e:
            avisos.append(f"{r.tipo} ({r.hora_ini or 'dia todo'}{' – ' + r.hora_fim if r.hora_fim else ''}, "
                          f"{r.local or 'sem local'}): " + ", ".join(sorted(comuns_p | comuns_e)))
    return avisos


def salvar(dados: dict, agenda_id: int | None = None) -> tuple[int, str | None]:
    preparar()
    campos = ["data", "hora_ini", "hora_fim", "projeto_id", "cliente", "tipo", "local", "equipe", "equipamentos",
              "observacao", "mostrar_cliente"]
    valores = [dados.get(c) for c in campos]
    antes = None
    if agenda_id:
        a = _ler("SELECT data, hora_ini FROM agenda WHERE id = ?", (int(agenda_id),))
        antes = (a["data"].iloc[0], a["hora_ini"].iloc[0]) if not a.empty else None
    with banco.conectar() as con:
        if agenda_id:
            con.execute(f"UPDATE agenda SET {', '.join(c + ' = ?' for c in campos)} WHERE id = ?",
                        (*valores, int(agenda_id)))
            novo = int(agenda_id)
        else:
            cur = con.execute(f"INSERT INTO agenda ({', '.join(campos)}, criado_em) VALUES "
                              f"({', '.join('?' * len(campos))}, ?)",
                              (*valores, datetime.now().isoformat(timespec="seconds")))
            novo = int(cur.lastrowid)
    if dados.get("mostrar_cliente") and dados.get("cliente") and (antes is None or antes != (dados.get("data"), dados.get("hora_ini"))):
        try:  # notificação no celular do cliente
            import notificacoes
            d = str(dados.get("data") or "")
            quando = f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) >= 10 else d
            if dados.get("hora_ini"):
                quando += f" às {str(dados['hora_ini'])[:5]}"
            titulo = "📅 Visita marcada" if antes is None else "📅 Visita remarcada"
            notificacoes.avisar(dados["cliente"], titulo, f"{dados.get('tipo') or 'Visita técnica'} em {quando}"
                                + (f" — {dados['local']}" if dados.get("local") else "")
                                + ". Veja no portal o que preparar.")
        except Exception:  # noqa: BLE001
            pass
        _avisar_cliente_visita(dados, quando, antes is not None)
    return novo, _sincronizar_google(novo)


def apagar(agenda_id: int) -> None:
    a = _ler("SELECT google_id FROM agenda WHERE id = ?", (int(agenda_id),))
    if not a.empty and isinstance(a["google_id"].iloc[0], str) and a["google_id"].iloc[0] and google_ligado():
        try:
            _google("DELETE", f"/{a['google_id'].iloc[0]}")
        except Exception:  # noqa: BLE001
            pass
    with banco.conectar() as con:
        con.execute("DELETE FROM agenda WHERE id = ?", (int(agenda_id),))


def periodo(ini: date, fim: date) -> pd.DataFrame:
    preparar()
    return _ler("""
        SELECT a.*, COALESCE(p.cliente, a.cliente) AS cliente_nome, p.descricao AS projeto
        FROM agenda a LEFT JOIN projetos p ON p.id = a.projeto_id
        WHERE a.data BETWEEN ? AND ? ORDER BY a.data, COALESCE(a.hora_ini, '00:00')""",
                (ini.isoformat(), fim.isoformat()))


def hoje_e_amanha() -> int:
    try:
        return len(periodo(date.today(), date.today() + timedelta(days=1)))
    except Exception:  # noqa: BLE001
        return 0


# -----------------------------------------------------------------------------
# Tela
# -----------------------------------------------------------------------------
def _hora(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def _formulario(chave: str, atual: dict | None = None) -> None:
    atual = atual or {}
    projetos = _ler("SELECT id, cliente, descricao, tipo_servico FROM projetos "
                    "WHERE status NOT IN ('Cancelado') ORDER BY cliente")
    rotulos = {"— sem projeto (só cliente) —": None}
    rotulos.update({f"{r.cliente} — {(r.descricao or r.tipo_servico or '').strip()[:50]} (#{r.id})": int(r.id)
                    for r in projetos.itertuples()})
    ids = list(rotulos.values())
    with st.form(f"ag_form_{chave}", clear_on_submit=not atual):
        a, b, c, d = st.columns([2, 1, 1, 2])
        dia = a.date_input("Data", value=date.fromisoformat(atual["data"]) if atual.get("data") else date.today(),
                           format="DD/MM/YYYY")
        hi = b.time_input("Início", value=datetime.strptime(atual["hora_ini"], "%H:%M").time()
                          if atual.get("hora_ini") else time(8, 0), step=1800)
        hf = c.time_input("Fim", value=datetime.strptime(atual["hora_fim"], "%H:%M").time()
                          if atual.get("hora_fim") else time(12, 0), step=1800)
        tipo = d.selectbox("O quê", TIPOS, index=TIPOS.index(atual["tipo"]) if atual.get("tipo") in TIPOS else 0)
        dia_todo = st.checkbox("Dia inteiro", value=bool(atual) and not atual.get("hora_ini"))
        proj = st.selectbox("Projeto", list(rotulos), index=ids.index(atual.get("projeto_id"))
                            if atual.get("projeto_id") in ids else 0)
        e, f = st.columns(2)
        cliente_livre = e.text_input("Cliente (se não tiver projeto)", value=atual.get("cliente") or "")
        local = f.text_input("Local / endereço", value=atual.get("local") or "")
        g, h = st.columns(2)
        pessoas = g.multiselect("Equipe", equipe(), default=[p for p in (atual.get("equipe") or "").split(", ")
                                                              if p in equipe()])
        equips = h.multiselect("Equipamentos", equipamentos(),
                               default=[x for x in (atual.get("equipamentos") or "").split(", ") if x in equipamentos()])
        obs = st.text_input("Observação", value=atual.get("observacao") or "")
        mostrar = st.checkbox("Mostrar ao cliente no portal", value=bool(atual.get("mostrar_cliente", 1)),
                              help="Aparece como 'Próxima visita' e, depois da data, na linha do tempo do serviço.")
        if st.form_submit_button("Salvar na agenda", type="primary"):
            h_ini, h_fim = (None, None) if dia_todo else (_hora(hi), _hora(hf))
            if h_ini and h_fim and h_fim <= h_ini:
                st.error("O horário de fim precisa ser depois do início.")
                return
            pid = rotulos[proj]
            if not pid and not cliente_livre.strip():
                st.error("Escolha um projeto ou escreva o cliente.")
                return
            choques = conflitos(dia.isoformat(), h_ini, h_fim, pessoas, equips, atual.get("id"))
            novo, erro = salvar(dict(data=dia.isoformat(), hora_ini=h_ini, hora_fim=h_fim, projeto_id=pid,
                                     cliente=None if pid else cliente_livre.strip(), tipo=tipo, local=local.strip(),
                                     equipe=", ".join(pessoas), equipamentos=", ".join(equips),
                                     observacao=obs.strip(), mostrar_cliente=1 if mostrar else 0), atual.get("id"))
            st.session_state["ag_msg"] = (choques, erro)
            st.rerun()


def pagina() -> None:
    st.header("🗓️ Agenda de campo")
    choques, erro = st.session_state.pop("ag_msg", ([], None))
    if choques:
        st.warning("Salvo, mas atenção — conflito no mesmo horário:\n\n" + "\n".join(f"- {c}" for c in choques))
    if erro:
        st.error(erro)
    if google_ligado():
        st.caption("📆 Ligada ao Google Agenda: o que você salva aqui aparece lá também.")
    if not equipe():
        st.info("Cadastre os nomes da equipe em ⚙️ Equipe e equipamentos para o sistema avisar de conflitos.")

    t1, t2, t3 = st.tabs(["📋 Próximos dias", "➕ Novo compromisso", "⚙️ Equipe e equipamentos"])
    with t1:
        a, b = st.columns(2)
        ini = a.date_input("De", value=date.today() - timedelta(days=date.today().weekday()), format="DD/MM/YYYY",
                           key="ag_ini")
        fim = b.date_input("Até", value=ini + timedelta(days=27), format="DD/MM/YYYY", key="ag_fim")
        df = periodo(ini, fim)
        if df.empty:
            st.info("Nada agendado nesse período.")
        for dia, grupo in df.groupby("data", sort=True):
            d = date.fromisoformat(dia)
            marca = " · **hoje**" if d == date.today() else ""
            st.markdown(f"#### {DIAS[d.weekday()]} {d:%d/%m}{marca}")
            for r in grupo.itertuples():
                hora = f"{r.hora_ini}–{r.hora_fim}" if r.hora_ini else "dia todo"
                extra = " · ".join(x for x in [r.equipe, r.equipamentos] if isinstance(x, str) and x)
                with st.expander(f"{hora} · {r.tipo} · {r.cliente_nome or ''}"
                                 + (f" · 📍 {r.local}" if isinstance(r.local, str) and r.local else "")):
                    if extra:
                        st.caption(extra)
                    if isinstance(r.observacao, str) and r.observacao:
                        st.write(r.observacao)
                    st.caption("👁️ aparece para o cliente" if r.mostrar_cliente else "🔒 só interno")
                    _formulario(f"ed_{r.id}", {k: (None if pd.isna(v) else v) for k, v in r._asdict().items()})
                    if st.button("Apagar compromisso", key=f"ag_del_{r.id}"):
                        apagar(int(r.id))
                        st.rerun()
    with t2:
        _formulario("novo")
    with t3:
        st.caption("Listas usadas nos campos Equipe e Equipamentos (uma por linha).")
        with st.form("ag_listas"):
            e = st.text_area("Equipe", value="\n".join(equipe()), height=120)
            q = st.text_area("Equipamentos", value="\n".join(equipamentos()), height=160)
            if st.form_submit_button("Salvar listas"):
                _salvar_lista("agenda_equipe", e.splitlines())
                _salvar_lista("agenda_equipamentos", q.splitlines())
                st.toast("Listas salvas.", icon="⚙️")
                st.rerun()
        st.markdown("**O que o cliente deve preparar para a visita**")
        st.caption("Vai no e-mail e no aviso de visita marcada (\"mostrar ao cliente\") e aparece no portal junto da "
                   "próxima visita.")
        with st.form("ag_orient"):
            texto = st.text_area("Orientações", value=orientacoes(), height=170)
            a, b = st.columns(2)
            if a.form_submit_button("Salvar orientações"):
                with banco.conectar() as con:
                    con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES ('agenda_orientacoes', ?)",
                                (texto.strip(),))
                st.toast("Orientações salvas.", icon="⚙️")
            if b.form_submit_button("Voltar ao texto padrão"):
                with banco.conectar() as con:
                    con.execute("DELETE FROM config WHERE chave = 'agenda_orientacoes'")
                st.rerun()
