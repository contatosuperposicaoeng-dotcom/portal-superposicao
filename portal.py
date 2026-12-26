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
from html import escape

import pandas as pd
import streamlit as st

import banco
import email_envio
import drive_docs
import marca
import portal_dados as pdados

st.set_page_config(page_title="Portal do Cliente — Superposição Engenharia", page_icon="⚡", layout="wide")

st.markdown("""
<style>
  [data-testid="stSidebar"] {display:none;}
  .sp-topo {display:flex;align-items:center;gap:14px;margin:0 0 12px}
  .sp-topo img {height:44px}
  .sp-topo h1 {font-size:1.45rem;margin:0;padding:0;color:#14233F}
  .sp-topo span {font-size:.85rem;color:#4A5468}
  button[kind^="primary"] {background:#C62A36 !important;border-color:#C62A36 !important;color:#fff !important}
  button[kind^="primary"]:hover {background:#A8222D !important;border-color:#A8222D !important}
  .sp-chip {display:inline-block;padding:2px 10px;border-radius:999px;font-size:.85rem;font-weight:600}
  .sp-ok {background:#e6f4ea;color:#137333} .sp-alerta {background:#fef7e0;color:#8a5a00}
  .sp-vencido {background:#fce8e6;color:#a50e0e} .sp-neutro {background:#eef1f4;color:#3c4043}
</style>""", unsafe_allow_html=True)


def topo(subtitulo: str = "Portal do Cliente") -> None:
    st.markdown(f'''<div class="sp-topo"><img src="{marca.SIMBOLO_VERMELHO}" alt="">
      <div><h1>Superposição Engenharia</h1>
      <span>{subtitulo} · SPDA · Aterramento · Energia · Laudos técnicos</span></div></div>''',
                unsafe_allow_html=True)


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
ESTILO_ENTRADA = """
<style>
  header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"] {display:none !important;}
  [data-testid="stAppViewContainer"] {background:#ffffff;}
  /* painel azul fixo à esquerda */
  .sp-painel {position:fixed; top:0; left:0; bottom:0; width:50vw; z-index:0;
    background:
      radial-gradient(circle at 18% 22%, rgba(198,42,54,.28), transparent 42%),
      radial-gradient(circle at 85% 90%, rgba(255,255,255,.07), transparent 40%),
      linear-gradient(160deg, #1B2E52 0%, #14233F 55%, #0E1A30 100%);
    color:#fff; display:flex; flex-direction:column; justify-content:center;
    padding:4vh 7vw 4vh 6vw; overflow:hidden;}
  .sp-painel::after {content:""; position:absolute; top:-10%; right:-9vw; width:18vw; height:120%;
    background:#ffffff; border-radius:50% 0 0 50% / 50% 0 0 50%;}
  .sp-painel .sp-raios {position:absolute; inset:0; opacity:.09; pointer-events:none;}
  .sp-painel .sp-marca {max-width:26rem; text-align:center; margin-bottom:5vh; position:relative;}
  .sp-painel .sp-logo {width:min(260px, 22vw); display:inline-block;}
  .sp-painel h2 {font-size:clamp(1.5rem, 2.4vw, 2.3rem); line-height:1.18; font-weight:700;
    margin:0 0 14px; color:#fff; position:relative; max-width:26rem;}
  .sp-painel h2 em {font-style:normal; color:#E8616B;}
  .sp-painel p.sp-sub {font-size:1rem; color:#C9D2E3; margin:0 0 26px; max-width:26rem; position:relative;}
  .sp-painel ul {list-style:none; padding:0; margin:0; position:relative;}
  .sp-painel li {display:flex; align-items:center; gap:12px; margin:0 0 12px; font-size:.98rem; color:#E7ECF5;}
  .sp-painel li i {flex:none; width:34px; height:34px; border-radius:10px; background:rgba(255,255,255,.1);
    display:flex; align-items:center; justify-content:center; font-style:normal; font-size:1rem;}
  .sp-painel .sp-rodape {position:relative; margin-top:3vh; font-size:.78rem; color:#8E9BB4;}
  /* formulário à direita */
  .block-container {padding-top:0 !important;}
  section.main > div, [data-testid="stMain"] {padding-left:50vw;}
  [data-testid="stMainBlockContainer"], .block-container {max-width:440px !important; margin:0 auto;}
  .sp-cabeca {margin-top:16vh; margin-bottom:8px; text-align:center;}
  .sp-cabeca img {height:58px; margin-bottom:22px;}
  .sp-cabeca h1 {font-size:2.1rem; font-weight:800; color:#14233F; margin:0; padding:0;}
  .sp-cabeca h1 a, .sp-cabeca [data-testid="stHeaderActionElements"] {display:none !important;}
  .sp-cabeca p {color:#4A5468; margin:6px 0 0; font-size:.97rem;}
  [data-testid="stForm"] {border:none !important; padding:0 !important;}
  [data-testid="stTextInput"] input {border-radius:10px; padding:12px 14px; font-size:1rem;}
  [data-testid="stFormSubmitButton"] button, .stButton button {border-radius:10px; padding:10px 0; font-weight:700;}
  [data-testid="stFormSubmitButton"] button[kind^="primary"] {
    background:linear-gradient(90deg, #C62A36, #E8616B) !important; border:none !important;
    box-shadow:0 8px 18px rgba(198,42,54,.25);}
  .sp-ajuda {color:#4A5468; font-size:.86rem; margin-top:18px; line-height:1.5; text-align:center;}
  .sp-ajuda b {color:#14233F;}
  @media (max-height: 720px) and (min-width: 901px) {
    .sp-painel .sp-logo {width:min(190px, 18vw);} .sp-painel .sp-marca {margin-bottom:3vh;}
    .sp-painel h2 {font-size:clamp(1.3rem, 2vw, 1.8rem);} .sp-painel p.sp-sub {margin-bottom:16px;}
    .sp-painel li {margin-bottom:8px;} .sp-painel li i {width:30px; height:30px;}
  }
  /* celular: painel vira faixa no topo */
  @media (max-width: 900px) {
    .sp-painel {position:relative; width:auto; padding:34px 24px 40px; margin:-1rem -1rem 0;}
    .sp-painel::after, .sp-painel ul, .sp-painel .sp-rodape {display:none;}
    .sp-painel .sp-logo {width:150px;} .sp-painel .sp-marca {margin-bottom:18px;}
    section.main > div, [data-testid="stMain"] {padding-left:0;}
    .sp-cabeca {margin-top:28px;} .sp-cabeca img {display:none;}
  }
</style>
"""

RAIOS_SVG = """<svg class="sp-raios" viewBox="0 0 600 800" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
<g fill="none" stroke="#fff" stroke-width="2">
<path d="M80 0 L130 180 L95 190 L160 400 L120 410 L190 640"/>
<path d="M420 40 L380 230 L415 238 L350 470 L390 480 L330 800"/>
<path d="M0 520 C150 470 260 560 600 500"/><path d="M0 600 C180 560 300 640 600 590"/>
<path d="M0 680 C200 650 320 720 600 680"/></g></svg>"""


def painel_marca() -> None:
    st.markdown(f"""{ESTILO_ENTRADA}
<div class="sp-painel">{RAIOS_SVG}
  <div class="sp-marca"><img class="sp-logo" src="{marca.LOGO_BRANCO}" alt="Superposição Engenharia"></div>
  <h2>Seus laudos, documentos e prazos <em>em um só lugar.</em></h2>
  <p class="sp-sub">Portal do Cliente da Superposição Engenharia: acompanhe os serviços de SPDA,
  aterramento e energia da sua empresa.</p>
  <ul>
    <li><i>📋</i>Etapa de cada serviço em andamento</li>
    <li><i>📄</i>Laudos, ARTs e relatórios para baixar</li>
    <li><i>⏰</i>Aviso de vencimento e renovação dos laudos</li>
    <li><i>💬</i>Pedidos de orçamento e visitas técnicas</li>
  </ul>
  <div class="sp-rodape">NBR 5419 · NBR 5410 · NR-10</div>
</div>""", unsafe_allow_html=True)


def cabeca(titulo: str, texto: str) -> None:
    st.markdown(f"""<div class="sp-cabeca"><img src="{marca.SIMBOLO_VERMELHO}" alt="">
<h1>{titulo}</h1><p>{texto}</p></div>""", unsafe_allow_html=True)


def tela_entrada() -> None:
    painel_marca()
    if not email_envio.configurado():
        cabeca("Entrar", "")
        st.warning("O portal está em configuração. Tente novamente mais tarde.")
        return
    etapa = st.session_state.get("pc_etapa", "email")
    if etapa == "email":
        cabeca("Entrar", "Acesse os serviços da sua empresa.")
        with st.form("form_entrada_email", border=False):
            email = st.text_input("E-mail", placeholder="nome@empresa.com.br", label_visibility="collapsed")
            enviar = st.form_submit_button("Receber código de acesso", type="primary", width="stretch")
        if enviar:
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
        st.markdown('<div class="sp-ajuda">Sem senha: enviamos um <b>código de 6 números</b> para o seu e-mail '
                    'a cada acesso.<br>Ainda não tem acesso? Fale com a Superposição Engenharia para liberar.</div>',
                    unsafe_allow_html=True)
    else:
        email = st.session_state.get("pc_email", "")
        cabeca("Digite o código", f"Se <b>{escape(email)}</b> estiver cadastrado, enviamos um código de 6 números. "
                                  "Confira também a caixa de spam.")
        with st.form("form_entrada_codigo", border=False):
            codigo = st.text_input("Código de acesso", max_chars=6, placeholder="000000",
                                   label_visibility="collapsed")
            entrar = st.form_submit_button("Entrar", type="primary", width="stretch")
        if entrar:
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
    try:
        drive_docs.sincronizar_cliente(cliente)   # traz arquivos novos da pasta do Drive
    except Exception:  # noqa: BLE001
        pass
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
    for proj, grupo in docs.groupby("projeto", sort=False, dropna=False):
        titulo = proj.strip() if isinstance(proj, str) else ""
        st.markdown(f"**{titulo or grupo['tipo_servico'].iloc[0] or 'Documentos'}**")
        for d in grupo.itertuples():
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"📄 {d.nome}  \n<small>{d.tipo or 'Documento'} · {br(d.enviado_em)} · "
                        f"{tamanho(d.tamanho)}</small>", unsafe_allow_html=True)
            c2.download_button("Baixar", data=lambda i=d.id, o=d.origem: pdados.baixar_documento(i, o, cliente),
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
