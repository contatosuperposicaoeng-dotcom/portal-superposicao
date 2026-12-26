"""
portal.py — Portal do Cliente da Superposição Engenharia.

O cliente entra com o e-mail cadastrado e um código enviado por e-mail, e vê só o que é dele:
serviços e etapas, documentos (laudos, ARTs, relatórios), vencimentos dos laudos e as
solicitações de orçamento / visita / manutenção.

Rodar:  streamlit run portal.py
Secrets: TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, PORTAL_SEGREDO, SMTP_USUARIO, SMTP_SENHA (ver email_envio.py)
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

import banco
import email_envio
import portal_dados as pdados

st.set_page_config(page_title="Portal do Cliente — Superposição Engenharia", page_icon="⚡", layout="wide")

st.markdown("""
<style>
  [data-testid="stSidebar"] {display:none;}
  .sp-topo {display:flex;align-items:center;gap:12px;margin-bottom:4px}
  .sp-topo h1 {font-size:1.6rem;margin:0}
  .sp-chip {display:inline-block;padding:2px 10px;border-radius:999px;font-size:.85rem;font-weight:600}
  .sp-ok {background:#e6f4ea;color:#137333} .sp-alerta {background:#fef7e0;color:#8a5a00}
  .sp-vencido {background:#fce8e6;color:#a50e0e} .sp-neutro {background:#eef1f4;color:#3c4043}
</style>""", unsafe_allow_html=True)


def topo(subtitulo: str = "Portal do Cliente") -> None:
    st.markdown(f'<div class="sp-topo"><h1>⚡ Superposição Engenharia</h1></div>', unsafe_allow_html=True)
    st.caption(f"{subtitulo} · SPDA · Aterramento · Energia · Laudos técnicos")


def br(data_iso) -> str:
    try:
        return pd.to_datetime(str(data_iso)[:10]).strftime("%d/%m/%Y")
    except Exception:
        return "—"


def tamanho(n) -> str:
    n = float(n or 0)
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"


# =============================================================================
# ENTRADA (e-mail + código)
# =============================================================================
def tela_entrada() -> None:
    topo()
    if not email_envio.configurado():
        st.warning("O portal está em configuração. Tente novamente mais tarde.")
        return
    etapa = st.session_state.get("pc_etapa", "email")
    _, meio, _ = st.columns([1, 2, 1])
    with meio:
        st.subheader("Acesse seus serviços")
        if etapa == "email":
            with st.form("form_entrada_email"):
                email = st.text_input("Seu e-mail", placeholder="nome@empresa.com.br")
                if st.form_submit_button("Receber código de acesso", type="primary", width="stretch"):
                    email = pdados.normalizar_email(email)
                    if "@" not in email or "." not in email.split("@")[-1]:
                        st.error("Digite um e-mail válido.")
                    else:
                        codigo = pdados.gerar_codigo(email)
                        if codigo:
                            try:
                                email_envio.enviar_codigo(email, codigo)
                            except Exception:
                                st.error("Não conseguimos enviar o e-mail agora. Tente de novo em alguns minutos.")
                                st.stop()
                        st.session_state.update(pc_etapa="codigo", pc_email=email)
                        st.rerun()
            st.caption("Use o e-mail cadastrado pela Superposição Engenharia. "
                       "Não tem acesso? Fale com a gente para liberar.")
        else:
            email = st.session_state.get("pc_email", "")
            st.info(f"Se **{email}** estiver cadastrado, enviamos um código de 6 números para ele. "
                    "Confira também a caixa de spam.")
            with st.form("form_entrada_codigo"):
                codigo = st.text_input("Código de acesso", max_chars=6, placeholder="000000")
                if st.form_submit_button("Entrar", type="primary", width="stretch"):
                    if pdados.conferir_codigo(email, codigo):
                        clientes = pdados.clientes_do_email(email)
                        st.session_state.update(pc_logado=True, pc_clientes=clientes,
                                                pc_cliente=clientes[0] if clientes else None)
                        st.rerun()
                    st.error("Código inválido ou vencido. Confira os números ou peça um novo código.")
            c1, c2 = st.columns(2)
            if c1.button("Pedir novo código", width="stretch"):
                codigo = pdados.gerar_codigo(email)
                if codigo:
                    try:
                        email_envio.enviar_codigo(email, codigo)
                    except Exception:
                        pass
                st.toast("Se o e-mail estiver cadastrado, um novo código foi enviado.")
            if c2.button("Usar outro e-mail", width="stretch"):
                st.session_state.update(pc_etapa="email", pc_email="")
                st.rerun()


# =============================================================================
# ÁREA DO CLIENTE
# =============================================================================
def area_cliente() -> None:
    clientes = st.session_state.get("pc_clientes") or []
    cliente = st.session_state.get("pc_cliente")
    if not cliente or cliente not in pdados.clientes_do_email(st.session_state.get("pc_email", "")):
        st.session_state.clear()   # acesso removido enquanto estava logado
        st.rerun()

    c1, c2 = st.columns([4, 1])
    with c1:
        topo()
    with c2:
        st.write("")
        if st.button("Sair", width="stretch"):
            st.session_state.clear()
            st.rerun()
    if len(clientes) > 1:
        cliente = st.selectbox("Você está vendo", clientes, index=clientes.index(cliente))
        st.session_state["pc_cliente"] = cliente
    st.markdown(f"### {cliente}")

    projetos = pdados.projetos_do_cliente(cliente)
    docs = pdados.documentos_do_cliente(cliente)
    andamento = projetos[projetos["etapa"] != "Concluído"]
    com_validade = projetos[projetos["validade_ate"].fillna("") != ""]
    alertas = sum(1 for v in com_validade["validade_ate"]
                  if pdados.situacao_validade(v)[0] in ("vencido", "vence_em_breve"))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Serviços em andamento", len(andamento))
    m2.metric("Serviços concluídos", len(projetos) - len(andamento))
    m3.metric("Documentos", len(docs))
    m4.metric("Laudos a renovar", alertas)

    abas = st.tabs(["📋 Meus serviços", "📄 Documentos", "📅 Vencimentos", "✉️ Solicitar serviço",
                    "🗂️ Minhas solicitações"])
    with abas[0]:
        aba_servicos(projetos)
    with abas[1]:
        aba_documentos(docs, cliente)
    with abas[2]:
        aba_vencimentos(com_validade, cliente)
    with abas[3]:
        aba_solicitar(cliente, projetos)
    with abas[4]:
        aba_solicitacoes(cliente)


def aba_servicos(projetos: pd.DataFrame) -> None:
    if projetos.empty:
        st.info("Nenhum serviço disponível no portal ainda.")
        return
    for p in projetos.itertuples():
        with st.container(border=True):
            titulo = (p.descricao or "").strip() or p.tipo_servico
            st.markdown(f"**{titulo}**")
            st.caption(f"{p.tipo_servico} · início em {br(p.data_inicio)}")
            etapa = p.etapa if p.etapa in pdados.ETAPAS else "Em execução"
            passo = pdados.ETAPAS.index(etapa) + 1
            st.progress(passo / len(pdados.ETAPAS), text=f"Etapa: **{etapa}**  ({passo} de {len(pdados.ETAPAS)})")
            if p.previsao and etapa != "Concluído":
                st.caption(f"Previsão de conclusão: {br(p.previsao)}")
            if p.recado:
                st.info(p.recado)


def aba_documentos(docs: pd.DataFrame, cliente: str) -> None:
    if docs.empty:
        st.info("Nenhum documento disponível ainda. Assim que laudos, ARTs ou relatórios forem liberados, "
                "eles aparecem aqui.")
        return
    tipos = ["Todos"] + sorted(docs["tipo"].dropna().unique().tolist())
    filtro = st.radio("Tipo", tipos, horizontal=True, label_visibility="collapsed")
    if filtro != "Todos":
        docs = docs[docs["tipo"] == filtro]
    for proj, grupo in docs.groupby("projeto", sort=False):
        st.markdown(f"**{(proj or '').strip() or grupo['tipo_servico'].iloc[0]}**")
        for d in grupo.itertuples():
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"📄 {d.nome}  \n<small>{d.tipo or 'Documento'} · {br(d.enviado_em)} · "
                        f"{tamanho(d.tamanho)}</small>", unsafe_allow_html=True)
            c2.download_button("Baixar", data=lambda i=int(d.id): pdados.arquivo_do_documento(i, cliente),
                               file_name=d.arquivo_nome or f"{d.nome}.pdf", mime=d.mime or "application/pdf",
                               key=f"pc_doc_{d.id}", width="stretch")
        st.divider()


def aba_vencimentos(com_validade: pd.DataFrame, cliente: str) -> None:
    if com_validade.empty:
        st.info("Nenhum laudo com data de validade cadastrada.")
        return
    st.caption("Validade dos laudos e inspeções. Peça a renovação com antecedência para não ficar sem documento válido.")
    for p in com_validade.sort_values("validade_ate").itertuples():
        situacao, dias = pdados.situacao_validade(p.validade_ate)
        chip = {"vencido": ("sp-vencido", f"Vencido há {abs(dias)} dias"),
                "vence_em_breve": ("sp-alerta", f"Vence em {dias} dias"),
                "em_dia": ("sp-ok", f"Em dia · faltam {dias} dias")}.get(situacao, ("sp-neutro", "Sem data"))
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            c1.markdown(f"**{(p.descricao or '').strip() or p.tipo_servico}**  \nVálido até **{br(p.validade_ate)}**  "
                        f"<span class='sp-chip {chip[0]}'>{chip[1]}</span>", unsafe_allow_html=True)
            if situacao in ("vencido", "vence_em_breve"):
                if c2.button("Solicitar renovação", key=f"pc_ren_{p.id}", type="primary", width="stretch"):
                    desc = f"Renovação de: {(p.descricao or p.tipo_servico).strip()} (válido até {br(p.validade_ate)})"
                    registrar_pedido(cliente, "Renovação de laudo", "", desc, int(p.id))


def registrar_pedido(cliente: str, tipo: str, local: str, descricao: str, projeto_id: int | None = None) -> None:
    email = st.session_state.get("pc_email", "")
    pdados.criar_solicitacao(cliente, email, tipo, local, descricao, projeto_id)
    try:
        email_envio.avisar_solicitacao(cliente, email, tipo, local, descricao)
    except Exception:
        pass  # o pedido já está salvo; o aviso por e-mail é só um extra
    st.success("Pedido enviado! A Superposição Engenharia vai responder por aqui e pelo seu e-mail.")


def aba_solicitar(cliente: str, projetos: pd.DataFrame) -> None:
    st.caption("Peça um orçamento, uma visita técnica ou relate algo que precisa de atenção.")
    with st.form("form_solicitar", clear_on_submit=True):
        tipo = st.selectbox("O que você precisa?", pdados.TIPOS_SOLICITACAO)
        local = st.text_input("Local / unidade", placeholder="Ex.: Bloco B, Unidade Canoas, endereço da obra")
        descricao = st.text_area("Descreva o pedido", height=140,
                                 placeholder="Ex.: Precisamos do laudo de SPDA do prédio novo até março.")
        if st.form_submit_button("Enviar pedido", type="primary"):
            if len(descricao.strip()) < 10:
                st.error("Descreva o pedido com um pouco mais de detalhe.")
            else:
                registrar_pedido(cliente, tipo, local, descricao)


def aba_solicitacoes(cliente: str) -> None:
    sol = pdados.solicitacoes_do_cliente(cliente)
    if sol.empty:
        st.info("Você ainda não fez nenhum pedido pelo portal.")
        return
    cores = {"Nova": "sp-neutro", "Em análise": "sp-alerta", "Orçamento enviado": "sp-alerta",
             "Agendada": "sp-ok", "Concluída": "sp-ok", "Cancelada": "sp-vencido"}
    for s in sol.itertuples():
        with st.container(border=True):
            st.markdown(f"**{s.tipo}** · {br(s.criado_em)}  <span class='sp-chip {cores.get(s.status, 'sp-neutro')}'>"
                        f"{s.status}</span>", unsafe_allow_html=True)
            if s.local:
                st.caption(f"Local: {s.local}")
            st.write(s.descricao)
            if s.resposta:
                st.info(f"**Resposta da Superposição:** {s.resposta}")


# =============================================================================
def main() -> None:
    try:
        pdados.preparar()
    except Exception:
        topo()
        st.error("O portal está temporariamente indisponível. Tente novamente em alguns minutos.")
        return
    if st.session_state.get("pc_logado"):
        area_cliente()
    else:
        tela_entrada()


main()
