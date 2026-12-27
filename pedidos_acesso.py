"""
pedidos_acesso.py — "Ainda não tenho acesso": pedido de acesso ao Portal do Cliente, com aprovação.

Portal: na tela de entrada, a pessoa preenche nome, e-mail, telefone, empresa/condomínio, CNPJ e cargo.
        O pedido fica pendente e a empresa é avisada (e-mail e, se configurado, ntfy no celular).
Sistema: 🌐 Portal do cliente → 🙋 Pedidos de acesso — aprovar ligando a um cliente existente (ou criando
         um cliente novo, já com os dados da Receita pelo CNPJ) ou recusar. Ao aprovar, a pessoa recebe
         o e-mail "acesso liberado" com o link do portal.

O mesmo arquivo vai no sistema e no portal. Nada é liberado sem a sua aprovação.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timedelta

import pandas as pd

import banco

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_pedidos_acesso (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    nome          TEXT NOT NULL,
    email         TEXT NOT NULL,
    telefone      TEXT,
    empresa       TEXT NOT NULL,
    cnpj          TEXT,
    cargo         TEXT,
    mensagem      TEXT,
    status        TEXT DEFAULT 'pendente',      -- pendente / aprovado / recusado
    cliente       TEXT,                         -- cliente ao qual foi ligado (na aprovação)
    criado_em     TEXT,
    decidido_em   TEXT
);
"""
CARGOS = ["Síndico(a)", "Zelador(a) / Manutenção", "Administradora", "Gestor(a) / Comprador(a)",
          "Segurança do trabalho / Engenharia", "Financeiro", "Outro"]
POR_EMAIL_24H = 3
PENDENTES_MAX = 40


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def preparar() -> None:
    with banco.conectar() as con:
        con.executescript(SCHEMA)


def _df(sql: str, params: tuple = ()) -> pd.DataFrame:
    preparar()
    with banco.conectar() as con:
        cur = con.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def _email(e: str) -> str:
    return (e or "").strip().lower()


def _digitos(t: str) -> str:
    return re.sub(r"\D", "", t or "")


# -----------------------------------------------------------------------------
# Portal: criar o pedido
# -----------------------------------------------------------------------------
def criar(nome: str, email: str, telefone: str, empresa: str, cnpj: str, cargo: str, mensagem: str) -> tuple[bool, str]:
    """Grava o pedido. Devolve (ok, mensagem para mostrar)."""
    nome, empresa, email = (nome or "").strip(), (empresa or "").strip(), _email(email)
    if len(nome) < 3 or len(empresa) < 3:
        return False, "Preencha o seu nome e o nome da empresa ou condomínio."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return False, "Digite um e-mail válido."
    d = _digitos(cnpj)
    if d and len(d) != 14:
        return False, "O CNPJ deve ter 14 números (ou deixe em branco)."
    preparar()
    desde = (datetime.now() - timedelta(hours=24)).isoformat(timespec="seconds")
    with banco.conectar() as con:
        n_mail = con.execute("SELECT COUNT(*) FROM portal_pedidos_acesso WHERE email = ? AND criado_em >= ?",
                             (email, desde)).fetchone()[0]
        n_pend = con.execute("SELECT COUNT(*) FROM portal_pedidos_acesso WHERE status = 'pendente'").fetchone()[0]
        if n_mail >= POR_EMAIL_24H or n_pend >= PENDENTES_MAX:
            return True, "Recebemos o seu pedido. Vamos analisar e responder por e-mail."   # não revela o limite
        con.execute("INSERT INTO portal_pedidos_acesso (nome, email, telefone, empresa, cnpj, cargo, mensagem, criado_em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (nome[:120], email[:160], (telefone or "").strip()[:40], empresa[:160], d, (cargo or "")[:60],
                     (mensagem or "").strip()[:800], _agora()))
    _avisar_empresa(nome, email, telefone, empresa, d, cargo)
    return True, "Pedido enviado! Vamos analisar e você recebe um e-mail assim que o acesso for liberado."


def _avisar_empresa(nome, email, telefone, empresa, cnpj, cargo) -> None:
    texto = (f"Novo pedido de acesso ao Portal do Cliente\n\nNome: {nome}\nCargo: {cargo or '-'}\n"
             f"Empresa/condomínio: {empresa}\nCNPJ: {cnpj or '-'}\nE-mail: {email}\nTelefone: {telefone or '-'}\n\n"
             "Aprovar ou recusar no sistema: Portal do cliente → Pedidos de acesso.")
    try:
        import email_envio
        destino = email_envio.para_empresa()
        if destino and email_envio.configurado():
            email_envio.enviar(destino, f"[Portal] Pedido de acesso — {empresa}", texto)
    except Exception:  # noqa: BLE001
        pass
    try:
        import urgente
        urgente.enviar_ntfy("Pedido de acesso ao portal", f"{nome} · {empresa}", prioridade="default")
    except Exception:  # noqa: BLE001
        pass


# -----------------------------------------------------------------------------
# Sistema: analisar
# -----------------------------------------------------------------------------
def pendentes() -> pd.DataFrame:
    return _df("SELECT * FROM portal_pedidos_acesso WHERE status = 'pendente' ORDER BY id")


def quantos_pendentes() -> int:
    try:
        return int(_df("SELECT COUNT(*) AS n FROM portal_pedidos_acesso WHERE status = 'pendente'")["n"].iloc[0])
    except Exception:  # noqa: BLE001
        return 0


def historico(limite: int = 30) -> pd.DataFrame:
    return _df("SELECT * FROM portal_pedidos_acesso WHERE status != 'pendente' ORDER BY decidido_em DESC LIMIT ?",
               (limite,))


def clientes_existentes() -> list[str]:
    nomes = set()
    for sql in ("SELECT DISTINCT cliente FROM projetos", "SELECT DISTINCT cliente FROM clientes_cadastro"):
        try:
            nomes |= {str(c) for c in _df(sql)["cliente"].dropna() if str(c).strip()}
        except Exception:  # noqa: BLE001
            pass
    return sorted(nomes, key=str.lower)


def sugerir_cliente(empresa: str, cnpj: str, clientes: list[str]) -> str | None:
    """Cliente mais provável: mesmo CNPJ no cadastro; senão o nome mais parecido."""
    d = _digitos(cnpj)
    if d:
        try:
            r = _df("SELECT cliente, cnpj FROM clientes_cadastro")
            for c, cn in zip(r["cliente"], r["cnpj"]):
                if _digitos(cn) == d:
                    return c
        except Exception:  # noqa: BLE001
            pass
    if not empresa or not clientes:
        return None
    baixa = {c.lower(): c for c in clientes}
    achou = difflib.get_close_matches(empresa.lower(), list(baixa), n=1, cutoff=0.55)
    if achou:
        return baixa[achou[0]]
    palavras = [p for p in re.findall(r"\w{4,}", empresa.lower()) if p not in ("condominio", "condomínio", "edificio",
                                                                                "edifício", "residencial", "ltda")]
    for c in clientes:
        if palavras and all(p in c.lower() for p in palavras[:2]):
            return c
    return None


def aprovar(pedido_id: int, cliente: str, enviar_email: bool = True) -> str:
    """Libera o acesso (portal_acessos) e avisa a pessoa. Devolve uma mensagem."""
    p = _df("SELECT * FROM portal_pedidos_acesso WHERE id = ?", (pedido_id,))
    if p.empty:
        return "Pedido não encontrado."
    p = p.iloc[0]
    cliente = (cliente or "").strip()
    if not cliente:
        return "Escolha o cliente."
    contato = f"{p['nome']}" + (f" ({p['cargo']})" if p["cargo"] else "")
    with banco.conectar() as con:
        con.execute("INSERT OR REPLACE INTO portal_acessos (email, cliente, contato, ativo, criado_em) "
                    "VALUES (?, ?, ?, 1, ?)", (p["email"], cliente, contato[:120], _agora()))
        con.execute("UPDATE portal_pedidos_acesso SET status = 'aprovado', cliente = ?, decidido_em = ? WHERE id = ?",
                    (cliente, _agora(), pedido_id))
    if not enviar_email:
        return f"Acesso liberado para {p['email']}."
    try:
        import email_envio
        url = banco._segredo("PORTAL_URL") or ""
        email_envio.enviar(
            p["email"], "Seu acesso ao Portal do Cliente foi liberado — Superposição Engenharia",
            f"Olá, {p['nome'].split()[0]}!\n\nLiberamos o seu acesso ao Portal do Cliente da Superposição Engenharia "
            f"({cliente}). Lá você acompanha os serviços, baixa laudos e ARTs, vê vencimentos e faz pedidos.\n\n"
            + (f"Acesse: {url}\n" if url else "")
            + f"Entre com este e-mail ({p['email']}); você vai receber um código de 6 números.\n\nSuperposição Engenharia")
        return f"Acesso liberado e e-mail enviado para {p['email']}."
    except Exception as e:  # noqa: BLE001
        return f"Acesso liberado, mas o e-mail não foi enviado ({type(e).__name__})."


def recusar(pedido_id: int) -> None:
    with banco.conectar() as con:
        con.execute("UPDATE portal_pedidos_acesso SET status = 'recusado', decidido_em = ? WHERE id = ?",
                    (_agora(), pedido_id))


# -----------------------------------------------------------------------------
# Tela do sistema
# -----------------------------------------------------------------------------
def secao_admin() -> None:
    import streamlit as st

    pend = pendentes()
    st.caption("Pedidos feitos pelo botão **\"Ainda não tenho acesso\"** na entrada do portal. Nada é liberado sem "
               "a sua aprovação. Ao aprovar, a pessoa recebe um e-mail com o link do portal.")
    if pend.empty:
        st.success("Nenhum pedido de acesso pendente.")
    clientes = clientes_existentes()
    NOVO = "➕ Cadastrar como cliente novo"
    for p in pend.itertuples():
        with st.container(border=True):
            st.markdown(f"**{p.nome}** · {p.cargo or 'cargo não informado'}  \n"
                        f"🏢 {p.empresa}" + (f" · CNPJ {p.cnpj}" if p.cnpj else "") +
                        f"  \n✉️ {p.email}" + (f" · 📞 {p.telefone}" if p.telefone else "") +
                        f"  \n<small>pedido em {str(p.criado_em)[:16].replace('T', ' ')}</small>",
                        unsafe_allow_html=True)
            if p.mensagem:
                st.caption(f"Mensagem: {p.mensagem}")
            sug = sugerir_cliente(p.empresa, p.cnpj, clientes)
            opcoes = clientes + [NOVO]
            idx = opcoes.index(sug) if sug in opcoes else len(opcoes) - 1
            escolha = st.selectbox("Ligar a qual cliente?", opcoes, index=idx, key=f"pda_cli_{p.id}",
                                   help="Sugestão pelo CNPJ ou pelo nome. Confira antes de aprovar.")
            nome_novo = None
            if escolha == NOVO:
                dados = {}
                if p.cnpj:
                    chave = f"pda_rf_{p.id}"
                    if chave not in st.session_state:
                        try:
                            import cnpj as _cnpj
                            st.session_state[chave] = _cnpj.consultar(p.cnpj)
                        except Exception:  # noqa: BLE001
                            st.session_state[chave] = {}
                    dados = st.session_state[chave] or {}
                    if dados.get("razao_social"):
                        st.caption(f"Receita: {dados.get('razao_social')} · {dados.get('cidade', '')}/{dados.get('uf', '')} · "
                                   f"{dados.get('situacao', '')}")
                try:
                    import cnpj as _cnpj
                    padrao = _cnpj.nome_sugerido(dados) if dados else p.empresa
                except Exception:  # noqa: BLE001
                    padrao = p.empresa
                nome_novo = st.text_input("Nome do cliente novo", value=padrao or p.empresa, key=f"pda_nome_{p.id}")
            c1, c2, c3 = st.columns([2, 1, 1])
            avisar = c1.checkbox("Enviar e-mail avisando", value=True, key=f"pda_mail_{p.id}")
            if c2.button("✅ Aprovar", type="primary", key=f"pda_ok_{p.id}", width="stretch"):
                cliente = (nome_novo or "").strip() if escolha == NOVO else escolha
                if escolha == NOVO and cliente:
                    try:
                        import cnpj as _cnpj
                        dados = st.session_state.get(f"pda_rf_{p.id}") or {}
                        if not dados.get("cnpj") and p.cnpj:
                            dados = {"cnpj": p.cnpj}
                        dados.setdefault("telefone", p.telefone or "")
                        dados.setdefault("email", p.email)
                        _cnpj.salvar(cliente, dados, consultado=bool(dados.get("razao_social")))
                    except Exception:  # noqa: BLE001
                        pass
                st.toast(aprovar(int(p.id), cliente, avisar), icon="✅")
                st.rerun()
            if c3.button("Recusar", key=f"pda_no_{p.id}", width="stretch"):
                recusar(int(p.id))
                st.toast("Pedido recusado (nenhum e-mail é enviado).")
                st.rerun()
    h = historico()
    if not h.empty:
        with st.expander(f"Pedidos já analisados ({len(h)})"):
            for r in h.itertuples():
                st.caption(f"{'✅' if r.status == 'aprovado' else '✖️'} {str(r.decidido_em)[:10]} · {r.nome} · "
                           f"{r.empresa} · {r.email}" + (f" → {r.cliente}" if r.cliente else ""))
